import unittest

from prompt_toolkit.formatted_text import fragment_list_to_text
from prompt_toolkit.utils import get_cwidth

from google_ai_tui.tables import layout_tables
from google_ai_tui.viewer import fragments


class TableTest(unittest.TestCase):
    def test_wrapped_cells_keep_styles_and_column_positions(self):
        content = fragments([
            ('table', ''), ('row', ''), ('cell', ''), ('strong', 'Item'),
            ('cell', '  |  '), ('strong', 'Notes'),
            ('row', '\n'), ('cell', ''), ('', '東京'),
            ('cell', '  |  '), ('', 'a | '), ('link', 'long word'),
            ('row', '\n'), ('cell', ''), ('', 'e\u0301'),
            ('cell', '  |  '), ('inline', '123456789'), ('end-table', ''),
        ])
        table = layout_tables(content, 19)
        lines = fragment_list_to_text(table).splitlines()
        self.assertTrue(all(get_cwidth(line) == 19 for line in lines))
        self.assertIn('│ 東京 │ a | long │', lines)
        self.assertIn('│      │ word     │', lines)
        self.assertIn('│ e\u0301    │ 12345678 │', lines)
        self.assertIn('│      │ 9        │', lines)
        self.assertEqual(''.join(t for s, t in table if s == 'class:link'), 'longword')
        self.assertIn('│ 東京 │ a | long word │', fragment_list_to_text(layout_tables(content, 80)))

    def test_streaming_empty_and_missing_cells(self):
        content = fragments([
            ('table', ''), ('row', ''), ('cell', ''), ('', 'A'),
            ('cell', '  |  '), ('cell', '  |  '), ('', 'C'),
            ('row', '\n'), ('cell', ''), ('', 'x\ny'), ('row', '\n'), ('end-table', ''),
        ])
        text = fragment_list_to_text(layout_tables(content, 40))
        self.assertIn('│ A │   │ C │', text)
        self.assertIn('│ x │   │   │\n│ y │   │   │', text)
        stacked = fragment_list_to_text(layout_tables(content, 12))
        self.assertEqual(stacked, 'A\n\nC\n────────────\nx\ny')
