import argparse
import asyncio
import subprocess
import sys
import webbrowser

from .remote import open_in_rex
from .search import SearchError, in_rex, search, search_url


def main() -> int:
    parser = argparse.ArgumentParser(prog='google', description='Search Google AI Mode from the terminal.')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('-o', '--open', action='store_true', help='open the search in your browser')
    mode.add_argument('-p', '--plain', action='store_true', help='print the answer without the viewer')
    mode.add_argument('--install-browser', action='store_true', help='install the WebKit runtime')
    mode.add_argument('--verify', action='store_true', help='complete Google checks in WebKit and save the session')
    parser.add_argument('query', nargs='*', help='words to search for')
    args = parser.parse_args()
    if args.install_browser:
        if args.query:
            parser.error('--install-browser takes no query')
        return subprocess.call([sys.executable, '-m', 'playwright', 'install', 'webkit'])
    query = ' '.join(args.query).strip()
    if not query and not args.verify:
        parser.error('enter a search query')
    try:
        if args.verify:
            asyncio.run(search(query or 'how to use Google AI Mode', verify=True))
            print('Browser session saved.', file=sys.stderr)
        elif args.open:
            url = search_url(query)
            opened = asyncio.run(open_in_rex(url)) if in_rex() else webbrowser.open(url)
            if not opened:
                raise SearchError('Could not open your browser.')
        elif args.plain or not (sys.stdin.isatty() and sys.stdout.isatty()):
            runs = asyncio.run(search(query))
            print(''.join(text for _, text in runs).strip())
        else:
            from .viewer import view

            return asyncio.run(view(query))
    except SearchError as exc:
        print(f'google: {exc}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
