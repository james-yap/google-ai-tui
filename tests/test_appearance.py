import unittest

from prompt_toolkit import Application
from prompt_toolkit.input import DummyInput
from prompt_toolkit.keys import Keys
from prompt_toolkit.output import DummyOutput

from google_ai_tui.appearance import DARK, LIGHT, _AppearanceParser


class AppearanceTest(unittest.TestCase):
    def setUp(self):
        self.app = Application(input=DummyInput(), output=DummyOutput())
        self.keys = []
        self.parser = _AppearanceParser(self.keys.append, self.app)

    def test_split_replies_during_typing(self):
        for report, style in [('\x1b[?997;1n', DARK), ('\x1b[?997;2n', LIGHT),
                              ('\x1b]11;rgb:12/23/34\x1b\\', DARK),
                              ('\x1b]11;rgb:eeee/ffff/eeee\x07', LIGHT)]:
            with self.subTest(report=report):
                self.parser.feed('a')
                for char in report:
                    self.parser.feed(char)
                self.parser.feed('b\x1b[D\x1b')
                self.parser.flush()
                self.assertIs(self.app.style, style)
                self.assertEqual([key.key for key in self.keys], ['a', 'b', Keys.Left, Keys.Escape])
                self.keys.clear()

    def test_terminal_background_overrides_desktop_changes(self):
        self.parser.feed('\x1b[?997;2n\x1b]11;rgb:0/0/0\x07')
        self.assertIs(self.app.style, DARK)
        self.parser.feed('\x1b[?997;2n')
        self.assertIs(self.app.style, DARK)
        self.parser.feed('\x1b]11;rgb:ff/ff/ff\x07')
        self.assertIs(self.app.style, LIGHT)
        self.assertEqual(self.keys, [])
