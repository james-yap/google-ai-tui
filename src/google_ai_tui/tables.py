from itertools import zip_longest

from prompt_toolkit.formatted_text import FormattedText, fragment_list_width
from prompt_toolkit.formatted_text.utils import split_lines
from prompt_toolkit.layout.utils import explode_text_fragments
from prompt_toolkit.utils import get_cwidth

BORDER = 'class:table-border'


def _rows(source):
    rows = []
    for style, text in source:
        if style == 'class:end-table':
            break
        if style == 'class:row':
            rows.append([])
        elif style == 'class:cell':
            rows[-1].append([])
        elif style == 'class:table':
            # Keep nested rows inside their parent cell, without another frame.
            for i, row in enumerate(_rows(source)):
                if i:
                    rows[-1][-1].append(('', '\n'))
                for j, cell in enumerate(row):
                    if j:
                        rows[-1][-1].append(('', ' | '))
                    rows[-1][-1].extend(cell)
        else:
            rows[-1][-1].append((style, text.expandtabs(4)))
    return [row for row in rows if row]


def _wrap(lines, width):
    for line in lines:
        if fragment_list_width(line) <= width:
            yield line
            continue
        chars = explode_text_fragments(line)
        start = 0
        while start < len(chars):
            used = 0
            space = None
            for end in range(start, len(chars)):
                char = chars[end][1]
                if char == ' ':
                    space = end
                used += get_cwidth(char)
                if used > width:
                    break
            else:
                yield chars[start:]
                break
            if space is not None and space > start:
                end = space
            yield chars[start:end]
            start = end
            while start < len(chars) and chars[start][1] == ' ':
                start += 1


def _table(rows, width):
    if not rows:
        return
    count = max(map(len, rows))
    available = width - 3 * count - 1
    if available < 4 * count:
        # Stack cells rather than splitting every word into tiny columns.
        for i, row in enumerate(rows):
            if i:
                yield BORDER, '\n' + '─' * width + '\n'
            for j, cell in enumerate(row):
                if j:
                    yield '', '\n'
                for k, line in enumerate(_wrap(split_lines(cell), max(2, width))):
                    if k:
                        yield '', '\n'
                    yield from line
        return

    widths = [1] * count
    for row in rows:
        for col, cell in enumerate(row):
            lines = row[col] = list(split_lines(cell))
            widths[col] = max(widths[col], *map(fragment_list_width, lines))
    # Give short columns their natural width, sharing the rest among long ones.
    for i, col in enumerate(sorted(range(count), key=widths.__getitem__)):
        widths[col] = min(widths[col], available // (count - i))
        available -= widths[col]

    rule = ['─' * (size + 2) for size in widths]
    yield BORDER, '┌' + '┬'.join(rule) + '┐\n'
    for i, row in enumerate(rows):
        if i:
            yield BORDER, '├' + '┼'.join(rule) + '┤\n'
        row.extend([[]] * (count - len(row)))
        cells = (_wrap(lines, size) for lines, size in zip(row, widths))
        for line in zip_longest(*cells, fillvalue=[]):
            yield BORDER, '│ '
            for col, (part, size) in enumerate(zip(line, widths)):
                if col:
                    yield BORDER, ' │ '
                yield from part
                yield '', ' ' * (size - fragment_list_width(part))
            yield BORDER, ' │\n'
    yield BORDER, '└' + '┴'.join(rule) + '┘'


def layout_tables(content: FormattedText, width: int) -> FormattedText:
    if not any(style == 'class:table' for style, _ in content):
        return content
    result = FormattedText()
    source = iter(content)
    for style, text in source:
        if style == 'class:table':
            result.extend(_table(_rows(source), width))
        else:
            result.append((style, text))
    return result
