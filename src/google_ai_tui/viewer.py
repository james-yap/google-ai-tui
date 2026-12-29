import asyncio
from bisect import bisect_right
from itertools import count

from prompt_toolkit import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.formatted_text import FormattedText, fragment_list_to_text, fragment_list_width
from prompt_toolkit.formatted_text.utils import split_lines
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import BufferControl, ConditionalContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.margins import Margin
from prompt_toolkit.layout.processors import BeforeInput
from prompt_toolkit.lexers import Lexer
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.utils import get_cwidth

from .appearance import run_with_theme
from .client import Conversation, Run, SearchError
from .tables import layout_tables

COLORS = ('class:blue', 'class:red', 'class:yellow', 'class:green')

_KEYBINDS = """Keybindings

  j / k, ↓ / ↑       Scroll down / up one row
  d/u, Ctrl-D/Ctrl-U Down / up half a page
  PgDn / PgUp        Down / up half a page
  g / G              Top / bottom
  v                  Start visual selection
  i                  Ask a follow-up (Enter send, Esc cancel)
  n                  Start a new chat (Enter send, Esc cancel)
  ?                  Toggle this help
  q                  Quit

Visual mode

  h j k l, arrows    Move and extend selection
  0 / $              Start / end of line
  y                  Copy selection
  v / Esc            Cancel selection"""


def fragments(runs: list[Run]) -> FormattedText:
    result = FormattedText()
    for style, text in runs:
        if not style.startswith('code:'):
            result.append(('class:' + style if style else '', text))
            continue
        from pygments import lex
        from pygments.lexers import get_lexer_by_name
        from pygments.token import Comment, Keyword, Name, Number, String
        from pygments.util import ClassNotFound

        language = style[5:]
        if language:
            result.append(('class:heading', language + '\n'))
        try:
            lexer = get_lexer_by_name(language, stripnl=False, ensurenl=False)
        except ClassNotFound:
            result.append(('class:code', text))
            continue
        for token, value in lex(text, lexer):
            color = ''
            if token in Keyword:
                color = 'keyword'
            elif token in Comment:
                color = 'comment'
            elif token in String or token in Number:
                color = 'literal'
            elif token in Name.Function or token in Name.Builtin:
                color = 'function'
            result.append(('class:code' + (',' + color if color else ''), value))
    return result


class AnswerLexer(Lexer):
    def lex_document(self, document):
        return self.lines.__getitem__


class Gutter(Margin):
    width = 2

    def get_width(self, get_ui_content):
        return self.width

    def create_margin(self, window_render_info, width, height):
        return [('', (' ' * width + '\n') * height)]


class _Pager(Window):
    """Scroll by screen rows, including partway through a wrapped paragraph."""

    bottom = (0, 0)

    def _starts(self, line):
        """Character offsets of screen rows, including BufferControl's trailing space."""
        text = self.content.buffer.document.lines[line]
        width = self._page_width
        if self.get_line_prefix:
            width -= fragment_list_width(self.get_line_prefix(line, 0))
        if len(text) * 2 < width:
            return (0,)
        if text.isascii() and text.isprintable():
            return range(0, len(text) + 1, width)

        starts = [0]
        col = 0
        for i, char in enumerate(text):
            size = get_cwidth(char)
            if col + size > width:
                starts.append(i)
                col = 0
            col += size
        if col == width:
            starts.append(len(text))
        return starts

    def _offset(self, line, wrap):
        if wrap < 0:
            while wrap < 0 and line:
                line -= 1
                wrap += len(self._starts(line))
            return line, max(0, wrap)
        last = self.content.buffer.document.line_count - 1
        while line < last and wrap > 0:
            rows = len(self._starts(line))
            if wrap < rows:
                break
            wrap -= rows
            line += 1
        return line, wrap

    def _scroll_when_linewrapping(self, ui_content, width, height):
        # Window normally scrolls to keep the entire cursor line in view.
        # In pager mode the viewport is independent of the buffer cursor.
        self._page_width = max(1, width)
        self.bottom = self._offset(ui_content.line_count, -height)
        line, wrap = min((self.vertical_scroll, self.vertical_scroll_2), self.bottom)
        if wrap:
            wrap = min(wrap, len(self._starts(line)) - 1)
        top = line, wrap
        if self.content.buffer.selection_state:
            cursor = ui_content.cursor_position
            wrap = bisect_right(self._starts(cursor.y), cursor.x) - 1
            first = self._offset(cursor.y, wrap + 1 - height)
            top = max(first, min(top, (cursor.y, wrap)))
        self.jump(top)

    def jump(self, top):
        self.vertical_scroll, self.vertical_scroll_2 = top

    def scroll(self, rows):
        top = self._offset(self.vertical_scroll, self.vertical_scroll_2 + rows)
        self.jump(min(top, self.bottom))

    def selection_start(self):
        line = self.vertical_scroll
        col = self._starts(line)[self.vertical_scroll_2]
        return self.content.buffer.document.translate_row_col_to_index(line, col)


def loading(query: str, tick: int, width: int) -> FormattedText:
    title = [(COLORS[i] + ' bold', c) for i, c in zip((0, 1, 2, 0, 3, 1), 'Google')]
    title.append(('class:heading', ' AI Search\n'))
    size = max(1, min(64, width - 5))
    # A single moving band tracks the outstanding request, not a percent estimate.
    band = [(COLORS[((x + tick) * 4 // size) % 4], '━') for x in range(size)]
    return FormattedText(title + band + [('', '\n\nSearching for ' + query)])


async def view(query: str, chat: Conversation) -> int | str:
    """Return an exit code or the first query for a new conversation."""
    buf = Buffer(read_only=True)
    lexer = AnswerLexer()
    keys = KeyBindings()
    editor_keys = KeyBindings()
    help_keys = KeyBindings()
    help_buffer = Buffer(document=Document(_KEYBINDS, 0), read_only=True)
    helping = has_focus(help_buffer)
    question = Buffer(multiline=False)
    editing = has_focus(question)
    new_chat = False
    questions: asyncio.Queue[str] = asyncio.Queue()
    prompt_rows: set[int] = set()
    history = FormattedText()
    current = FormattedText()
    prefix = ''
    prompt_length = 0
    row = 0
    width = 0
    notice = ''
    pending = True
    readable = False
    failed = False

    def display(content):
        lexer.lines = list(split_lines(content))
        buf.set_document(Document(fragment_list_to_text(content), 0), bypass_readonly=True)

    def line_prefix(row, wrap_count):
        if row not in prompt_rows or app.output.get_size().columns <= 8:
            return []
        label = '     ' if wrap_count else ' You '
        return [('class:prompt-label', label), ('class:prompt', ' ')]

    def begin_turn(prompt):
        nonlocal prefix, prompt_length, row, current
        content = FormattedText([('class:prompt', prompt), ('', '\n\n')])
        history.extend(current)
        history.append(('', '\n\n'))
        history.extend(content)
        current = FormattedText()
        previous = buf.text + '\n\n'
        lexer.lines.append([])
        prompt_rows.add(len(lexer.lines))
        lexer.lines.extend(split_lines(content))
        prefix = previous + fragment_list_to_text(content)
        prompt_length = len(prefix) - len(previous)
        row = len(lexer.lines) - 1
        buf.set_document(Document(prefix, len(previous)), bypass_readonly=True)
        body.jump((buf.document.cursor_position_row, 0))

    def render(content, old_prefix=None):
        text = prefix + fragment_list_to_text(content)
        lexer.lines[row:] = split_lines(content)

        def position(offset):
            if old_prefix is not None:
                # The prompt moves with its answer when earlier tables reflow.
                if offset == len(buf.text):
                    return len(text)
                if offset >= old_prefix - prompt_length:
                    offset += len(prefix) - old_prefix
            return min(offset, len(text))

        selection = buf.selection_state
        if selection:
            selection.original_cursor_position = position(selection.original_cursor_position)
        cursor = position(buf.cursor_position) if readable else 0
        buf.set_document(Document(text, cursor), bypass_readonly=True)
        # prompt_toolkit clears selection_state whenever the text changes.
        buf.selection_state = selection

    def resize(app):
        nonlocal width, prefix, row
        # Leave room for the gutter and BufferControl's end-of-line cursor.
        columns = max(1, app.output.get_size().columns - Gutter.width - 1)
        if columns == width:
            return
        width = columns
        if not readable:
            return
        past = layout_tables(history, width)
        active = layout_tables(current, width)
        if past is history and active is current:
            return
        old_prefix = len(prefix)
        if past is not history:
            prefix = fragment_list_to_text(past)
            lexer.lines = list(split_lines(past))
            row = len(lexer.lines) - 1
            prompt_rows.clear()
            prompt_rows.update(i for i, line in enumerate(lexer.lines)
                               if any(style == 'class:prompt' for style, _ in line))
        render(active, old_prefix)

    def status():
        if helping():
            return ' ? / Esc close  j/k scroll'
        if editing():
            return ' Enter send  Esc cancel'
        doc = buf.document
        visual = buf.selection_state is not None
        left = 'Streaming…' if pending and readable else 'Google AI'
        left = notice or ('-- VISUAL --' if visual else left)
        if visual:
            right = 'y copy  Esc cancel  ? keybinds'
            details = f' · {doc.cursor_position_row + 1}:{doc.cursor_position_col + 1}'
        else:
            right = '? keybinds  q quit'
            if readable:
                right = 'u/d scroll  v visual  ' + right
            right = 'n new chat  ' + right
            if not pending and not failed:
                right = 'i follow-up  ' + right
            top = body.vertical_scroll, body.vertical_scroll_2
            if top == (0, 0):
                details = ' · Top'
            elif top == body.bottom:
                details = ' · Bottom'
            else:
                details = f' · Line {top[0] + 1}'
        width = app.output.get_size().columns - 2
        if not pending and len(left + details + right) + 2 <= width:
            left += details
        if len(left + right) + 1 > width:
            right = 'y copy  ? help' if visual else '? help  q quit'
        return ' ' + left.ljust(max(0, width - len(right))) + right

    @keys.add('q')
    @keys.add('c-c')
    @editor_keys.add('c-c')
    @help_keys.add('c-c')
    def quit_viewer(event):
        event.app.exit(result=130 if event.data == '\x03' else int(failed))

    @keys.add('?')
    def show_help(event):
        help_window.jump((0, 0))
        app.layout.focus(help_window)

    @help_keys.add('?')
    @help_keys.add('q')
    @help_keys.add('escape', eager=True)
    def close_help(event):
        app.layout.focus(body)

    @keys.add('n')
    @keys.add('i')
    def compose(event):
        nonlocal notice, new_chat
        new_chat = event.data == 'n'
        if new_chat or not pending and not failed:
            notice = ''
            buf.exit_selection()
            app.layout.focus(editor)

    @editor_keys.add('escape', eager=True)
    def cancel(event):
        question.reset()
        app.layout.focus(body)

    @editor_keys.add('enter')
    def submit(event):
        nonlocal pending, notice
        text = ' '.join(question.text.splitlines()).strip()
        if not text:
            return
        if new_chat:
            event.app.exit(result=text)
            return
        cancel(event)
        pending = True
        notice = ''
        questions.put_nowait(text)

    @keys.add('v')
    @keys.add('escape', eager=True)
    def select(event):
        nonlocal notice
        notice = ''
        if buf.selection_state:
            buf.exit_selection()
        elif readable and event.data != '\x1b':
            buf.cursor_position = body.selection_start()
            buf.start_selection()

    @keys.add('y')
    def copy(event):
        nonlocal notice
        if not buf.selection_state:
            return
        import pyperclip

        start, end = buf.document.selection_range()
        if start == end:
            notice = 'Move to select text'
            return
        try:
            pyperclip.copy(buf.text[start:end])
        except (pyperclip.PyperclipException, OSError):
            notice = 'Clipboard unavailable'
        else:
            buf.exit_selection()
            notice = 'Copied'

    def bind(names, extend, page=None):
        def move(event):
            nonlocal notice
            if helping():
                if help_window.render_info:
                    page(help_window)
                return
            notice = ''
            if readable and buf.selection_state:
                extend()
            elif readable and page:
                page(body)
        for name in names:
            keys.add(name)(move)
            if page:
                help_keys.add(name)(move)

    def jump(position):
        buf.cursor_position = position

    def half_page(window):
        return max(1, window.render_info.window_height // 2)

    bind(['h', 'left'], buf.cursor_left)
    bind(['l', 'right'], buf.cursor_right)
    bind(['j', 'down'], buf.cursor_down, lambda w: w.scroll(1))
    bind(['k', 'up'], buf.cursor_up, lambda w: w.scroll(-1))
    bind(['g'], lambda: jump(0), lambda w: w.jump((0, 0)))
    bind(['G'], lambda: jump(len(buf.text)), lambda w: w.jump(w.bottom))
    bind(['0', 'home'], lambda: jump(buf.cursor_position + buf.document.get_start_of_line_position()))
    bind(['$', 'end'], lambda: jump(buf.cursor_position + buf.document.get_end_of_line_position()))
    bind(['d', 'pagedown', 'c-d'], lambda: buf.cursor_down(half_page(body)),
         lambda w: w.scroll(half_page(w)))
    bind(['u', 'pageup', 'c-u'], lambda: buf.cursor_up(half_page(body)),
         lambda w: w.scroll(-half_page(w)))

    body = _Pager(BufferControl(buffer=buf, lexer=lexer, key_bindings=keys),
                  wrap_lines=True, get_line_prefix=line_prefix, ignore_content_height=True,
                  always_hide_cursor=Condition(lambda: buf.selection_state is None),
                  left_margins=[Gutter()], style='class:page')
    help_window = _Pager(BufferControl(buffer=help_buffer, key_bindings=help_keys),
                         always_hide_cursor=True, wrap_lines=True, ignore_content_height=True,
                         left_margins=[Gutter()], style='class:page')
    prompt = BeforeInput(lambda: ' New chat: ' if new_chat else ' Ask: ', style='class:heading')
    editor = Window(BufferControl(buffer=question, key_bindings=editor_keys, input_processors=[prompt]),
                    height=1, style='class:page')
    footer = Window(FormattedTextControl(status), height=1, style='class:status')
    layout = Layout(HSplit([ConditionalContainer(body, filter=~helping),
                            ConditionalContainer(help_window, filter=helping),
                            ConditionalContainer(editor, filter=editing), footer]), focused_element=body)
    app = Application(layout=layout, full_screen=True, color_depth=ColorDepth.TRUE_COLOR,
                      before_render=resize)

    async def animate():
        for tick in count(1):
            await asyncio.sleep(0.1)
            display(loading(query, tick, app.output.get_size().columns))
            app.invalidate()

    async def fetch():
        nonlocal pending, notice, failed
        spinner = app.create_background_task(animate())

        def update(runs):
            nonlocal readable, current
            if not readable:
                spinner.cancel()
            current = fragments(runs)
            render(layout_tables(current, width))
            readable = True
            app.invalidate()

        try:
            while True:
                update(await chat.answer(update))
                pending = False
                app.invalidate()
                prompt = await questions.get()
                begin_turn(prompt)
                app.invalidate()
                await chat.submit(prompt)
        except (SearchError, ConnectionError) as exc:
            if not readable:
                app.exit(exception=SearchError(str(exc)))
            else:
                # Keep earlier replies readable even if Google ends the session.
                update([('em', str(exc))])
                pending = False
                failed = True
                notice = 'Search failed'
                app.invalidate()
        finally:
            spinner.cancel()

    display(loading(query, 0, app.output.get_size().columns))
    return await run_with_theme(app, pre_run=lambda: app.create_background_task(fetch()))
