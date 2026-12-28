import os
import re
import shutil
import sys
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlparse

from playwright.async_api import Error, Page, TimeoutError, async_playwright

from .remote import verify_in_rex

Run = tuple[str, str]
DATA = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')) / 'google-ai-tui'
SESSION = DATA / 'session.json'
EXTRACT = Path(__file__).with_name('extract.js').read_text(encoding='utf-8')
CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]')


class SearchError(Exception):
    pass


def search_url(query: str) -> str:
    return 'https://www.google.com/search?' + urlencode({'udm': 50, 'hl': 'en', 'q': query})


def in_rex() -> bool:
    return bool(os.environ.get('REX_BLOCK') and shutil.which('rex'))


async def search(query: str, *, verify: bool = False) -> list[Run]:
    async with conversation(verify=verify) as ask:
        return await ask(query)


@asynccontextmanager
async def conversation(*, verify: bool = False):
    """Keep one Google AI Mode page alive until the caller leaves the conversation."""
    try:
        async with async_playwright() as pw:
            if not Path(pw.webkit.executable_path).exists():
                raise SearchError('WebKit is missing. Run google --install-browser first.')
            remote = verify and in_rex()
            async with await pw.webkit.launch(headless=not verify or remote) as browser:
                page = await browser.new_page(
                    locale='en-US', storage_state=SESSION if SESSION.exists() else None,
                    viewport={'width': 1024, 'height': 768},
                )
                yield partial(_ask, page, verify=verify, remote=remote)
    except TimeoutError as exc:
        raise SearchError('No complete AI Mode answer arrived. Try -o in your browser.') from exc
    except OSError as exc:
        raise SearchError(f'Could not access the browser session: {exc}') from exc
    except Error as exc:
        raise SearchError(f'Search failed: {str(exc).splitlines()[0]}') from exc


async def _ask(page: Page, query: str, *, verify: bool, remote: bool) -> list[Run]:
    replies = page.locator('[data-subtree="aimc"]')
    if page.url == 'about:blank':
        index = 0
        if verify:
            print('Complete any Google checks in the verification window. Do not sign in.', file=sys.stderr)
        response = await page.goto(search_url(query), wait_until='domcontentloaded')
        if response and not response.ok and response.status != 429:
            raise SearchError(f'Google returned HTTP {response.status}. Try -o instead.')
    else:
        # Count before submitting: prior replies keep their completion markers.
        index = await replies.count()
        prompt = page.locator('textarea[placeholder="Ask anything"]:visible').last
        await prompt.fill(query)
        await prompt.press('Enter')

    root = replies.nth(index)
    marker = '[data-xid="Gd7Hsc"]'
    ready = root.locator(marker).first
    if remote:
        await verify_in_rex(page, f'[data-subtree="aimc"] {marker}')
    elif verify:
        await ready.wait_for(state='attached', timeout=300000)
    else:
        challenge = page.locator('#captcha-form, .g-recaptcha, form[action*="consent.google"]')
        await ready.or_(challenge).first.wait_for(state='attached', timeout=60000)
        url = urlparse(page.url)
        if url.hostname == 'consent.google.com' or url.path.startswith('/sorry') or not await ready.count():
            raise SearchError('Google requires a browser check. Run google --verify or use -o.')

    body = root.locator('.pWvJNd').first
    runs = await (body if await body.count() else root).evaluate(EXTRACT)
    answer = [(CONTROL.sub('', style), CONTROL.sub('', text)) for style, text in runs]
    if not any(text.strip() for _, text in answer):
        raise SearchError('Google returned an empty answer. Try -o in your browser.')
    if verify:
        DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=DATA) as tmp:
            state = Path(tmp) / 'session.json'
            await page.context.storage_state(path=state)
            state.chmod(0o600)
            state.replace(SESSION)
    return answer
