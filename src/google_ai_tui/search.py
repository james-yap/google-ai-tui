import asyncio
import json
import os
import re
import shutil
import sys
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlparse

from playwright.async_api import Error, Page, TimeoutError as PlaywrightTimeout, async_playwright

from .client import DATA, Run, SearchError, manage

PROFILE = DATA / 'profile'
EXTRACT = Path(__file__).with_name('extract.js').read_text(encoding='utf-8')
WATCH = Path(__file__).with_name('watch.js').read_text(encoding='utf-8')
OBSERVE = f'options => ({WATCH})(({EXTRACT}), options)'
CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]')
CHECK = 'Google requires a browser check. Run google --verify or use -o.'


def search_url(query: str) -> str:
    return 'https://www.google.com/search?' + urlencode({'udm': 50, 'hl': 'en', 'q': query})


def in_rex() -> bool:
    return bool(os.environ.get('REX_BLOCK') and shutil.which('rex'))


@contextmanager
def _profile_lock():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    PROFILE.mkdir(mode=0o700, exist_ok=True)
    # Verification and a cold daemon can race to open the same profile.
    with (PROFILE / 'owner.lock').open('a') as lock:
        if os.name == 'posix':
            import fcntl

            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise SearchError('Browser profile in use. Finish verification or close open searches first.') from exc
        if sys.platform == 'linux':
            # Headless WPE uses storage/; the GTK verification window uses
            # data/storage/ for the same origins' local storage and IndexedDB.
            (PROFILE / 'storage').mkdir(mode=0o700, exist_ok=True)
            gtk_storage = PROFILE / 'data' / 'storage'
            if not gtk_storage.exists():
                gtk_storage.parent.mkdir(mode=0o700, exist_ok=True)
                gtk_storage.symlink_to('../storage', target_is_directory=True)
        yield


@asynccontextmanager
async def _profile_state(context):
    snapshot = DATA / 'session.json'
    cookies = PROFILE / 'session-cookies.json'
    if snapshot.exists():
        await context.set_storage_state(snapshot)
        snapshot.unlink()
    elif cookies.exists():
        await context.add_cookies(json.loads(cookies.read_text(encoding='utf-8')))
        cookies.unlink()

    try:
        yield
    finally:
        if not context.is_closed():
            # WebKit persists expiring cookies itself, but drops session cookies
            # when switching between verification and the background browser.
            session = [c for c in await context.cookies() if c['expires'] == -1]
            if session:
                with TemporaryDirectory(dir=PROFILE) as tmp:
                    path = Path(tmp) / cookies.name
                    path.write_text(json.dumps(session), encoding='utf-8')
                    path.chmod(0o600)
                    path.replace(cookies)


@asynccontextmanager
async def browser_session(*, headless=True):
    try:
        with _profile_lock():
            async with async_playwright() as pw:
                if not Path(pw.webkit.executable_path).exists():
                    raise SearchError('WebKit is missing. Run google --install-browser first.')
                async with await pw.webkit.launch_persistent_context(
                    PROFILE, headless=headless, locale='en-US', viewport={'width': 1024, 'height': 768},
                ) as context, _profile_state(context):
                    yield context
    except json.JSONDecodeError as exc:
        raise SearchError(f'Invalid browser session data: {exc}') from exc
    except PlaywrightTimeout as exc:
        raise SearchError('Google did not respond in time. Try -o in your browser.') from exc
    except OSError as exc:
        raise SearchError(f'Could not access the browser session: {exc}') from exc
    except Error as exc:
        raise SearchError(f'Search failed: {str(exc).splitlines()[0]}') from exc


async def verify(query: str):
    remote = in_rex()
    if os.name == 'posix':
        await manage('stop', only_if_idle=True)
    async with browser_session(headless=remote) as context:
        page = context.pages[0] if context.pages else await context.new_page()
        print('Complete any Google checks in the verification window. Do not sign in.', file=sys.stderr)
        await page.goto(search_url(query), wait_until='domcontentloaded')
        ready = '[data-subtree="aimc"] [data-xid="Gd7Hsc"]'
        if remote:
            from .remote import verify_in_rex

            await verify_in_rex(page, ready)
        else:
            await page.locator(ready).first.wait_for(state='attached', timeout=300000)
        await page.close()


async def ask(page: Page, query: str, update=None) -> list[Run]:
    try:
        async with asyncio.timeout(60):
            if page.url == 'about:blank':
                index = 0
                response = await page.goto(search_url(query), wait_until='domcontentloaded')
                url = urlparse(page.url)
                if url.hostname == 'consent.google.com' or url.path.startswith('/sorry') or (response and response.status == 429):
                    raise SearchError(CHECK)
                if response and not response.ok:
                    raise SearchError(f'Google returned HTTP {response.status}. Try -o instead.')
            else:
                index = await page.locator('[data-subtree="aimc"]').count()
                prompt = page.locator('textarea[placeholder="Ask anything"]:visible').last
                await prompt.fill(query)
                await prompt.press('Enter')

            observer = await page.evaluate_handle(OBSERVE, {'index': index, 'stream': update is not None})
            try:
                while True:
                    message = await observer.evaluate('observer => observer.next()')
                    if message.get('challenge'):
                        raise SearchError(CHECK)
                    runs = [(CONTROL.sub('', style), CONTROL.sub('', text)) for style, text in message['runs']]
                    if message['done']:
                        if not any(text.strip() for _, text in runs):
                            raise SearchError('Google returned an empty answer. Try -o in your browser.')
                        return runs
                    update(runs)
            finally:
                await observer.dispose()
    except (TimeoutError, PlaywrightTimeout) as exc:
        raise SearchError('No complete AI Mode answer arrived. Try -o in your browser.') from exc
    except Error as exc:
        url = urlparse(page.url)
        if url.hostname == 'consent.google.com' or url.path.startswith('/sorry'):
            raise SearchError(CHECK) from exc
        raise SearchError(f'Search failed: {str(exc).splitlines()[0]}') from exc
