import asyncio
import secrets
import sys
from pathlib import Path
from urllib.parse import urlparse

from aiohttp import WSMsgType, web
from playwright.async_api import Page

VERIFY_FPS = 15


async def open_in_rex(url: str) -> bool:
    process = await asyncio.create_subprocess_exec('rex', 'open', url, stdout=asyncio.subprocess.DEVNULL)
    return await process.wait() == 0


async def verify_in_rex(page: Page, ready: str) -> None:
    """Share only this verification tab, for the lifetime of the browser check."""
    prefix = '/' + secrets.token_urlsafe(32) + '/'
    html = Path(__file__).with_name('verify.html').read_text(encoding='utf-8')
    headers = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
               'Content-Security-Policy': "default-src 'none'; img-src blob:; connect-src 'self'; "
                                          "script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'"}
    active = None
    finished = False

    async def index(request):
        return web.Response(text=html, content_type='text/html', headers=headers)

    async def frames(request):
        nonlocal active
        if request.headers.get('Origin') != 'http://' + request.host or active is not None:
            raise web.HTTPForbidden()
        socket = web.WebSocketResponse(max_msg_size=1024, compress=False)
        active = socket
        try:
            await socket.prepare(request)
            loop = asyncio.get_running_loop()
            while not finished and not socket.closed:
                deadline = loop.time() + 1 / VERIFY_FPS
                url = urlparse(page.url)
                if url.scheme != 'https' or url.hostname not in {'www.google.com', 'consent.google.com'}:
                    await socket.close(message=b'Outside Google Search')
                    break
                frame = await page.screenshot(type='jpeg', quality=82)
                if finished or socket.closed:
                    break
                try:
                    await socket.send_bytes(frame)
                except ConnectionResetError:
                    break  # The client closed its tab while the frame was being sent.
                try:
                    # Include screenshot and network time in the frame budget.
                    message = await socket.receive(timeout=max(0.001, deadline - loop.time()))
                except asyncio.TimeoutError:
                    continue
                if message.type != WSMsgType.TEXT:
                    break
                command, *args = message.data.split(':')
                if command == 'click' and len(args) == 2 and all(n.isdecimal() for n in args):
                    x, y = map(int, args)
                    if x < 1024 and y < 768:
                        await page.mouse.click(x, y)
                elif command in ('up', 'down'):
                    await page.mouse.wheel(0, 360 if command == 'down' else -360)
        finally:
            active = None
        return socket

    server = web.Application()
    server.router.add_get(prefix, index)
    server.router.add_get(prefix + 'view', frames)
    runner = web.AppRunner(server, access_log=None, shutdown_timeout=1)
    await runner.setup()
    try:
        await web.TCPSite(runner, '127.0.0.1', 0).start()
        port = runner.addresses[0][1]
        link = f'http://localhost:{port}{prefix}'
        if not await open_in_rex(link):
            print(f'Open this private link through a local port forward: {link}', file=sys.stderr)
        await page.locator(ready).first.wait_for(state='attached', timeout=300000)
    finally:
        finished = True
        await runner.cleanup()
