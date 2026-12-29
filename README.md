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

The viewer matches your terminal’s light or dark background. If the terminal reports theme changes, the viewer updates while you read. Otherwise it checks at startup. When the terminal doesn’t report its colors, the viewer uses the macOS or GNOME appearance setting and defaults to light if neither is available.

Tables wrap within each column and reflow when you resize the terminal. If the columns won’t fit, the viewer stacks the cells of each row.

Press `i` while reading an answer to ask a follow-up. For example, after asking how to sort a Rust vector, type `What if one field needs to be descending?` and press `Enter`. The new reply appears below the previous answer. Scroll up to compare them.

Press `n` to ask a question without the current chat’s context. `Enter` replaces the current chat with a new one. `Esc` keeps the current chat.

The viewer starts in pager mode. Scroll without a cursor, then press `v` to start selecting at the top of the visible text.

| Key | Action |
| --- | --- |
| `j` / `k` or `↓` / `↑` | Scroll down or up one screen row |
| `u` / `d` or `Ctrl-U` / `Ctrl-D` | Scroll up or down half a page |
| `g` / `G` | Jump to the start or end |
| `?` | Show keybindings; press `?` or `Esc` to return |
| `v` | Enter or leave visual mode |
| `h` `j` `k` `l` or arrows | In visual mode, extend the selection left, down, up or right |
| `0` / `$` | In visual mode, move to the start or end of a line |
| `y` / `Esc` | Copy the selection or cancel it and return to pager mode |
| `i` | Start a follow-up question |
| `n` | Start a new chat, even during a search |
| `Enter` / `Esc` | Send the question or discard the draft |
| `q` | Quit, including during a search |

## Managing the browser

On macOS and Linux, the first search starts a local background process that keeps WebKit ready. Run `google daemon start` ahead of time if you want the first search to use a warm browser too.

```sh
google daemon start
google daemon status
google daemon restart
google daemon stop
```

`status` reports the process ID, open conversations and idle timeout without starting the browser. `stop` and `restart` end open conversations. The daemon stops automatically after 15 minutes without an open search. To search for a phrase starting with the word “daemon”, use `google -- daemon example`.

For local development, run `uv tool install --force --editable .` from the checkout. Restart the daemon after changing browser or extraction code so it picks up the changes.

## How it works

1. The command sends your query to Google Search in headless WebKit. It uses a dedicated, persistent profile, not your regular browser profile. No API key is needed.
2. Each viewer gets its own tab. Tabs share cookies and site storage, but follow-ups go through Google’s question box in that conversation’s tab. Quitting closes the tab. The daemon keeps a blank tab ready for the next search and uses a Unix socket accessible only to your user.
3. The viewer shows text as it arrives. You can scroll and select text during the reply. Once the reply finishes, press `i` to continue. With `--plain` or redirected input or output, the command prints the completed answer once and exits.

## When Google asks for verification

Close open searches, run `google --verify` and complete the check in the separate WebKit window. Don't sign in. Once an answer loads, the window closes. You can also pass a query to verify with, for example `google --verify 'Python pathlib'`. Verification stops the idle daemon so it can use the same profile. The next search starts the daemon again.

The dedicated profile at `~/.local/share/google-ai-tui/profile/` (under `$XDG_DATA_HOME` if set) keeps site data, including session cookies, between searches and clean restarts. On upgrade, the old `session.json` is imported once and removed. Keep the profile private. To forget the session, finish verification, run `google daemon stop` and delete the profile directory.

In a Rex terminal, `--verify` opens a private localhost link on the connected device. Rex forwards the link to the host. You can click and scroll in the verification window without a monitor on the host. The viewer targets 15 frames per second and stops when the answer arrives, after five minutes, or when you press `Ctrl-C`. Don't share the link.

`google -o` also opens on the connected device. Both actions need Remote Control in Rex Settings under General. If Rex refuses to open the verification link, forward the printed port manually and visit the private URL before it expires.

This is an unofficial client. Google can change the page or limit AI Mode by region. If you can't get an answer, use `google -o` to search in your browser.

## Files

- `src/google_ai_tui/__init__.py` parses the command and selects the output mode.
- `src/google_ai_tui/client.py` starts the daemon and exchanges messages over its socket.
- `src/google_ai_tui/daemon.py` manages the browser, open conversations and idle shutdown.
- `src/google_ai_tui/search.py` submits searches, follow-ups and verification requests.
- `src/google_ai_tui/watch.js` watches for updates. `extract.js` reads text and formatting from each reply.
- `src/google_ai_tui/viewer.py` draws the answer and handles keyboard input. `tables.py` lays out tables. `appearance.py` picks the colors.
- `src/google_ai_tui/remote.py` and `verify.html` show the temporary verification window over Rex.
