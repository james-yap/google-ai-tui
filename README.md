# google-ai-tui

Read Google AI Mode answers in your terminal. The `google` command opens a keyboard-driven viewer with syntax highlighting and text selection. Pipe it to another command for plain text instead.

## Running it

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run:

```sh
uv tool install git+https://github.com/james-yap/google-ai-tui.git
google --install-browser
google how to read a file in Python with pathlib
```

The browser install downloads Playwright’s WebKit runtime. On Linux you may also need [system libraries for WebKit](https://playwright.dev/python/docs/browsers#install-system-dependencies) and a clipboard utility such as `wl-copy` or `xclip`.

To run from a checkout instead, use `uv run google --install-browser` and `uv run google 'your query'`.

## Using it

```sh
google 'rust sort a vector by two fields'
google -o 'C++ std::span examples'
google --plain how does git bisect work
google what is a DNS resolver | less
```

`-o` opens the query in your default browser. Use quotes around shell punctuation, and `--` before a query that starts with a dash.

Press `i` while reading an answer to ask a follow-up. For example, after asking how to sort a Rust vector, type `What if one field needs to be descending?` and press `Enter`. The new reply appears below the previous answer. Scroll up to compare them.

| Key | Action |
| --- | --- |
| `i` | Start a follow-up question |
| `Enter` / `Esc` | Send the question or discard the draft |
| `h` `j` `k` `l` or arrows | Move left, down, up, right |
| `g` / `G` | Jump to the start or end |
| `0` / `$` | Jump to the start or end of a line |
| `Ctrl-U` / `Ctrl-D` | Move up or down half a page |
| `Space` or `v` | Start a selection, then move to extend it |
| `y` / `Esc` | Copy the selection or cancel it |
| `q` | Quit, including during a search |

## How it works

1. The command sends your query to Google Search in headless WebKit. It doesn't need an API key or access to your regular browser profile.
2. The viewer keeps the page open and sends follow-ups through Google’s own question box. Quitting closes the browser. The next command starts a new conversation.
3. The viewer highlights code locally without running it. With `--plain` or redirected input or output, the command prints one answer and exits.

## When Google asks for verification

Run `google --verify` and complete the check in the separate WebKit window. Once an answer loads, the window closes. You can also pass a query to verify with, for example `google --verify 'Python pathlib'`. Verification saves cookies and local storage in `~/.local/share/google-ai-tui/session.json` (under `$XDG_DATA_HOME` if set). Keep that file private. Delete it to forget the session.

In a Rex terminal, `--verify` opens a private localhost link on the connected device. Rex forwards the link to the host. You can click and scroll in the verification window without a monitor on the host. Don't sign in or share the link. The viewer stops when the answer arrives, after five minutes, or when you press `Ctrl-C`.

`google -o` also opens on the connected device. Both actions need Remote Control in Rex Settings under General. If Rex refuses to open the verification link, forward the printed port manually and visit the private URL before it expires.

This is an unofficial client. Google can change the page or limit AI Mode by region. If you can't get an answer, use `google -o` to search in your browser.

## Files

- `src/google_ai_tui/__init__.py` parses the command and selects the output mode.
- `src/google_ai_tui/search.py` loads the search page and waits for a complete answer.
- `src/google_ai_tui/extract.js` reads text and formatting from the reply.
- `src/google_ai_tui/viewer.py` draws the answer and handles keyboard input.
- `src/google_ai_tui/remote.py` and `verify.html` show the temporary verification window over Rex.
