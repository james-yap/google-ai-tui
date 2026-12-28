import asyncio
import os
import re
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlparse

from playwright.async_api import Browser, Error, Page, TimeoutError as PlaywrightTimeout, async_playwright

from .client import DATA, Run, SearchError

SESSION = DATA / 'session.json'
EXTRACT = Path(__file__).with_name('extract.js').read_text(encoding='utf-8')
WATCH = Path(__file__).with_name('watch.js').read_text(encoding='utf-8')
OBSERVE = f'options => ({WATCH})(({EXTRACT}), options)'
CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]')
CHECK = 'Google requires a browser check. Run google --verify or use -o.'


def search_url(query: str) -> str:
    return 'https://www.google.com/search?' + urlencode({'udm': 50, 'hl': 'en', 'q': query})


def in_rex() -> bool:
    return bool(os.environ.get('REX_BLOCK') and shutil.which('rex'))


@asynccontextmanager
async def browser_session(*, headless=True):
    try:
        async with async_playwright() as pw:
            if not Path(pw.webkit.executable_path).exists():
                raise SearchError('WebKit is missing. Run google --install-browser first.')
            async with await pw.webkit.launch(headless=headless) as browser:
                yield browser
    except PlaywrightTimeout as exc:
        raise SearchError('Google did not respond in time. Try -o in your browser.') from exc
    except OSError as exc:
        raise SearchError(f'Could not access the browser session: {exc}') from exc
    except Error as exc:
        raise SearchError(f'Search failed: {str(exc).splitlines()[0]}') from exc


async def new_page(browser: Browser) -> Page:
    return await browser.new_page(
        locale='en-US', storage_state=SESSION if SESSION.exists() else None,
        viewport={'width': 1024, 'height': 768},
    )


async def verify(query: str):
    remote = in_rex()
    async with browser_session(headless=remote) as browser:
        page = await new_page(browser)
        print('Complete any Google checks in the verification window. Do not sign in.', file=sys.stderr)
        await page.goto(search_url(query), wait_until='domcontentloaded')
        ready = '[data-subtree="aimc"] [data-xid="Gd7Hsc"]'
        if remote:
            from .remote import verify_in_rex

            await verify_in_rex(page, ready)
        else:
            await page.locator(ready).first.wait_for(state='attached', timeout=300000)
        DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=DATA) as tmp:
            state = Path(tmp) / 'session.json'
            await page.context.storage_state(path=state)
            state.chmod(0o600)
            state.replace(SESSION)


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
