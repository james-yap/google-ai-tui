import argparse
import asyncio
import subprocess
import sys

from .client import SearchError, manage, search


def main() -> int:
    parser = argparse.ArgumentParser(
        prog='google', description='Search Google AI Mode from the terminal.',
        epilog='Manage the browser: google daemon {start,status,stop,restart}',
    )
    if sys.argv[1:2] == ['daemon']:
        control = argparse.ArgumentParser(prog='google daemon', description='Manage the local search browser.')
        control.add_argument('action', choices=['start', 'status', 'stop', 'restart'])
        args = control.parse_args(sys.argv[2:])
        try:
            print(asyncio.run(manage(args.action)))
        except SearchError as exc:
            control.exit(1, f'google: {exc}\n')
        return 0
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
            from .search import verify

            asyncio.run(verify(query or 'how to use Google AI Mode'))
            print('Browser session saved.', file=sys.stderr)
        elif args.open:
            import webbrowser

            from .search import in_rex, search_url

            url = search_url(query)
            if in_rex():
                from .remote import open_in_rex

                opened = asyncio.run(open_in_rex(url))
            else:
                opened = webbrowser.open(url)
            if not opened:
                raise SearchError('Could not open your browser.')
        elif args.plain or not (sys.stdin.isatty() and sys.stdout.isatty()):
            runs = asyncio.run(search(query))
            print(''.join(text for _, text in runs).strip())
        else:
            return asyncio.run(search(query, interactive=True))
    except SearchError as exc:
        print(f'google: {exc}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
