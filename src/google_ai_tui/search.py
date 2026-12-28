import os
import re
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlparse

from playwright.async_api import Error, TimeoutError, async_playwright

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
                if verify:
                    print('Complete any Google checks in the verification window. Do not sign in.', file=sys.stderr)
                response = await page.goto(search_url(query), wait_until='domcontentloaded')
                if response and not response.ok and response.status != 429:
                    raise SearchError(f'Google returned HTTP {response.status}. Try -o instead.')

                # Google can redirect to verification *after* the initial document loads.
                ready = '[data-subtree="aimc"] [data-xid="Gd7Hsc"]'
                if remote:
                    await verify_in_rex(page, ready)
                elif verify:
                    await page.locator(ready).first.wait_for(state='attached', timeout=300000)
                else:
                    await page.locator(f'{ready}, #captcha-form, .g-recaptcha, form[action*="consent.google"]').first.wait_for(
                        state='attached', timeout=60000
                    )
                    url = urlparse(page.url)
                    if url.hostname == 'consent.google.com' or url.path.startswith('/sorry') or not await page.locator(ready).count():
                        raise SearchError('Google requires a browser check. Run google --verify or use -o.')

                root = page.locator('[data-subtree="aimc"]').first
                body = root.locator('.pWvJNd').first
                runs = await (body if await body.count() else root).evaluate(EXTRACT)
                if verify:
                    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
                    with TemporaryDirectory(dir=DATA) as tmp:
                        state = Path(tmp) / 'session.json'
                        await page.context.storage_state(path=state)
                        state.chmod(0o600)
                        state.replace(SESSION)
    except TimeoutError as exc:
        raise SearchError('No complete AI Mode answer arrived. Try -o in your browser.') from exc
    except OSError as exc:
        raise SearchError(f'Could not access the browser session: {exc}') from exc
    except Error as exc:
        raise SearchError(f'Search failed: {str(exc).splitlines()[0]}') from exc

    answer = [(CONTROL.sub('', style), CONTROL.sub('', text)) for style, text in runs]
    if not any(text.strip() for _, text in answer):
        raise SearchError('Google returned an empty answer. Try -o in your browser.')
    return answer
