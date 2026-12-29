import asyncio
from itertools import count

from prompt_toolkit import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document
from prompt_toolkit.filters import has_focus
from prompt_toolkit.formatted_text import FormattedText, fragment_list_to_text
from prompt_toolkit.formatted_text.utils import split_lines
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import BufferControl, ConditionalContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.margins import Margin
from prompt_toolkit.layout.processors import BeforeInput
from prompt_toolkit.lexers import Lexer
from prompt_toolkit.output import ColorDepth

from .appearance import run_with_theme
from .client import Conversation, Run, SearchError
from .tables import layout_tables

COLORS = ('class:blue', 'class:red', 'class:yellow', 'class:green')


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


def loading(query: str, tick: int, width: int) -> FormattedText:
    title = [(COLORS[i] + ' bold', c) for i, c in zip((0, 1, 2, 0, 3, 1), 'Google')]
    title.append(('class:heading', ' AI Search\n'))
    size = max(1, min(64, width - 5))
    # A single moving band tracks the outstanding request, not a percent estimate.
    band = [(COLORS[((x + tick) * 4 // size) % 4], '━') for x in range(size)]
    return FormattedText(title + band + [('', '\n\nSearching for ' + query)])


async def view(query: str, chat: Conversation) -> int:
    buf = Buffer(read_only=True)
    lexer = AnswerLexer()
    keys = KeyBindings()
    editor_keys = KeyBindings()
    question = Buffer(multiline=False)
    editing = has_focus(question)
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
        body.vertical_scroll = buf.document.cursor_position_row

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
        if editing():
            return ' Enter send  Esc cancel'
        doc = buf.document
        row = doc.cursor_position_row + 1
        pos = 'Top' if row == 1 else f'{row * 100 // doc.line_count}%'
        visual = buf.selection_state is not None
        left = 'Streaming…' if pending and readable else 'Google AI'
        left = notice or ('-- VISUAL --' if visual else left)
        if visual:
            right = 'y copy  Esc cancel'
        elif pending:
            right = 'Space visual  q quit' if readable else 'q quit'
        elif failed:
            right = 'Space visual  q quit'
        else:
            right = 'i follow-up  Space visual  q quit'
        width = app.output.get_size().columns - 2
        details = f' · {row}:{doc.cursor_position_col + 1}  {pos}'
        if not pending and len(left + details + right) + 2 <= width:
            left += details
        if len(left + right) + 1 > width:
            right = 'y copy' if visual else 'q quit' if pending or failed else 'i ask  q quit'
        return ' ' + left.ljust(max(0, width - len(right))) + right

    @keys.add('q')
    @keys.add('c-c')
    @editor_keys.add('c-c')
    def quit_viewer(event):
        event.app.exit(result=130 if event.data == '\x03' else int(failed))

    @keys.add('i')
    def compose(event):
        nonlocal notice
        if not pending and not failed:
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
        cancel(event)
        pending = True
        notice = ''
        questions.put_nowait(text)

    @keys.add(' ')
    @keys.add('v')
    @keys.add('escape', eager=True)
    def select(event):
        nonlocal notice
        notice = ''
        if buf.selection_state:
            buf.exit_selection()
        elif readable and event.data != '\x1b':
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

    def bind(names, action):
        def move(event):
            nonlocal notice
            notice = ''
            if readable:
                action()
        for name in names:
            keys.add(name)(move)

    def jump(position):
        buf.cursor_position = position

    bind(['h', 'left'], buf.cursor_left)
    bind(['l', 'right'], buf.cursor_right)
    bind(['j', 'down'], buf.cursor_down)
    bind(['k', 'up'], buf.cursor_up)
    bind(['g'], lambda: jump(0))
    bind(['G'], lambda: jump(len(buf.text)))
    bind(['0', 'home'], lambda: jump(buf.cursor_position + buf.document.get_start_of_line_position()))
    bind(['$', 'end'], lambda: jump(buf.cursor_position + buf.document.get_end_of_line_position()))
    bind(['pagedown', 'c-d'], lambda: buf.cursor_down(max(1, app.output.get_size().rows // 2)))
    bind(['pageup', 'c-u'], lambda: buf.cursor_up(max(1, app.output.get_size().rows // 2)))

    body = Window(BufferControl(buffer=buf, lexer=lexer, key_bindings=keys),
                  wrap_lines=True, get_line_prefix=line_prefix, ignore_content_height=True,
                  left_margins=[Gutter()], style='class:page')
    editor = Window(BufferControl(buffer=question, key_bindings=editor_keys,
                                  input_processors=[BeforeInput(' Ask: ', style='class:heading')]),
                    height=1, style='class:page')
    footer = Window(FormattedTextControl(status), height=1, style='class:status')
    layout = Layout(HSplit([body, ConditionalContainer(editor, filter=editing), footer]))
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
