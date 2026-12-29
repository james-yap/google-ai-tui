import asyncio
import os
import re
import subprocess
import sys

from prompt_toolkit.input.vt100 import Vt100Input
from prompt_toolkit.input.vt100_parser import Vt100Parser
from prompt_toolkit.styles import Style

LIGHT = Style.from_dict({
    'page': 'bg:#eaeaf2 #232332',
    'heading': '#193e83 bold',
    'table-border': '#83869e',
    'prompt': 'bg:#cce8e3 #104e49 bold',
    'prompt-label': 'bg:#146566 #ffffff bold',
    'strong': '#254884 bold',
    'em': '#146566 italic',
    'link': '#1358a6 underline',
    'inline': 'bg:#dcdde9 #94295c',
    'code': 'bg:#d6dce7 #24283d',
    'keyword': '#80328c bold',
    'literal': '#066453',
    'function': '#214596',
    'comment': '#505d71 italic',
    'status': 'bg:#f0e2ba #3b3229',
    'selected': 'bg:#9cbfff #122448 noreverse',
    'blue': '#205ebb', 'red': '#b62c2c', 'yellow': '#a06300', 'green': '#167645',
})
DARK = Style.from_dict({
    'page': 'bg:#181b23 #e2e5ee',
    'heading': '#a9c7ff bold',
    'table-border': '#69758e',
    'prompt': 'bg:#193c3d #b8ece5 bold',
    'prompt-label': 'bg:#86d7cc #102e2c bold',
    'strong': '#bed4ff bold',
    'em': '#85dace italic',
    'link': '#8fc3ff underline',
    'inline': 'bg:#323544 #ffaccf',
    'code': 'bg:#242937 #e2e6f2',
    'keyword': '#dda9fa bold',
    'literal': '#91dfc4',
    'function': '#98beff',
    'comment': '#abb4ca italic',
    'status': 'bg:#403927 #f5e4b8',
    'selected': 'bg:#a8c9ff #122448 noreverse',
    'blue': '#8ab4f8', 'red': '#ff918a', 'yellow': '#fdd663', 'green': '#81c995',
})


def _fallback_style():
    background = os.environ.get('COLORFGBG', '').rsplit(';', 1)[-1]
    if re.fullmatch(r'[0-9]|1[0-5]', background):
        return DARK if int(background) in (0, 1, 2, 3, 4, 5, 6, 8) else LIGHT

    if sys.platform == 'darwin':
        command = ['defaults', 'read', '-g', 'AppleInterfaceStyle']
    elif sys.platform == 'linux':
        command = ['gsettings', 'get', 'org.gnome.desktop.interface', 'color-scheme']
    else:
        return LIGHT
    try:
        value = subprocess.check_output(command, stderr=subprocess.DEVNULL, timeout=0.5)
    except (OSError, subprocess.SubprocessError):
        return LIGHT
    return DARK if value.strip() in (b'Dark', b"'prefer-dark'") else LIGHT


# OSC 11 reports the actual background. Mode 2031 reports appearance changes.
_BACKGROUND = '\x1b]11;?\x1b\\'
_REPORT = re.compile(r'\x1b(?:\[\?997;([12])n|\]11;([^\x07\x1b]{0,64})(?:\x07|\x1b\\))')
_RGB = re.compile(r'rgb:([0-9a-f]{1,4})/([0-9a-f]{1,4})/([0-9a-f]{1,4})', re.I)
_PARTIAL_COLOR = re.compile(r'\x1b\]11;[^\x07\x1b]{0,64}\x1b?\Z')


class _AppearanceParser(Vt100Parser):
    """Consume terminal replies before prompt_toolkit interprets them as keystrokes."""

    def __init__(self, callback, app):
        super().__init__(callback)
        self.app = app
        self.pending = ''
        self.has_background = False

    def _report(self, match):
        scheme, color = match.groups()
        if scheme:
            if self.has_background:
                # A terminal profile can stay dark even when the desktop switches.
                self.app.output.write_raw(_BACKGROUND)
                self.app.output.flush()
                return ''
            dark = scheme == '1'
        elif rgb := _RGB.fullmatch(color):
            self.has_background = True
            r, g, b = (int(c, 16) / (16 ** len(c) - 1) for c in rgb.groups())
            dark = 0.299 * r + 0.587 * g + 0.114 * b < 0.5
        else:
            return ''
        self.app.style = DARK if dark else LIGHT
        self.app.invalidate()
        return ''

    def feed(self, data):
        if self.pending or '\x1b' in data:
            data = _REPORT.sub(self._report, self.pending + data)
            self.pending = ''
            # A read can end anywhere in a reply, even inside the two-byte terminator.
            partial = _PARTIAL_COLOR.search(data)
            start = partial.start() if partial else data.rfind('\x1b')
            if start >= 0:
                tail = data[start:]
                if partial or any(seq.startswith(tail) for seq in ('\x1b]11;', '\x1b[?997;1n', '\x1b[?997;2n')):
                    self.pending = tail
                    data = data[:start]
        super().feed(data)

    def flush(self):
        if self.pending:
            super().feed(self.pending)
            self.pending = ''
        super().flush()


async def run_with_theme(app, pre_run):
    terminal = app.input
    if not isinstance(terminal, Vt100Input) or not terminal.stdin.isatty():
        app.style = await asyncio.to_thread(_fallback_style)
        return await app.run_async(pre_run=pre_run)

    async def detect():
        # Start in the terminal's own colors, without delaying search or input.
        app.output.write_raw('\x1b[?2031h\x1b[?996n' + _BACKGROUND)
        app.output.flush()
        await asyncio.sleep(0.05)
        if app.style is None:
            fallback = await asyncio.to_thread(_fallback_style)
            if app.style is None:
                app.style = fallback
                app.invalidate()

    def start():
        app.create_background_task(detect())
        pre_run()

    parser = terminal.vt100_parser
    terminal.vt100_parser = _AppearanceParser(parser.feed_key_callback, app)
    try:
        return await app.run_async(pre_run=start)
    finally:
        terminal.vt100_parser = parser
        app.output.write_raw('\x1b[?2031l')
        app.output.flush()
