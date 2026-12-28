import asyncio
import json
import os
import signal
import socket
import sys
from contextlib import AsyncExitStack, suppress

from playwright.async_api import Error

from .client import SOCKET, SearchError
from .search import SESSION, ask, browser_session, new_page

IDLE_SECONDS = 15 * 60


def session_version():
    try:
        return SESSION.stat().st_mtime_ns
    except FileNotFoundError:
        return None


class Daemon:
    def __init__(self):
        self.stop = asyncio.Event()
        self.clients = set()
        self.active = 0
        self.idle = None
        self.spare = None
        self.stoppers = []

    def arm_timer(self):
        if self.idle:
            self.idle.cancel()
        if not self.active:
            self.idle = asyncio.get_running_loop().call_later(IDLE_SECONDS, self.stop.set)

    async def prepare(self, stack):
        self.browser = await stack.enter_async_context(browser_session())
        self.browser.on('disconnected', lambda _: self.stop.set())
        self.replenish()
        await asyncio.shield(self.spare)

    def replenish(self):
        self.version = session_version()
        self.spare = asyncio.create_task(new_page(self.browser))

    async def take_page(self):
        # Claim before awaiting: two terminals must never share a conversation.
        spare = self.spare
        fresh = self.version == session_version()
        self.replenish()
        page = await spare
        if not fresh:
            await page.close()
            return await new_page(self.browser)
        return page

    async def queries(self, reader, writer, request):
        page = await self.take_page()
        try:
            while request:
                def update(runs):
                    send(writer, {'runs': runs, 'done': False})

                # Closing a viewer also cancels navigation or an in-flight reply.
                next_line = asyncio.create_task(reader.readline())
                reply = asyncio.create_task(ask(page, request['query'], update if request['stream'] else None))
                try:
                    await asyncio.wait((reply, next_line), return_when=asyncio.FIRST_COMPLETED)
                    if next_line.done():
                        return
                    send(writer, {'runs': reply.result(), 'done': True})
                    await writer.drain()
                    line = await next_line
                finally:
                    next_line.cancel()
                    reply.cancel()
                    await asyncio.gather(next_line, reply, return_exceptions=True)
                request = json.loads(line) if line else None
        finally:
            await page.close()

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.clients.add(task)
        try:
            line = await reader.readline()
            if not line:
                return
            request = json.loads(line)
            if request.get('stop'):
                self.stoppers.append(writer)
                self.stop.set()
                return
            await asyncio.shield(self.ready)
            if request.get('status'):
                send(writer, {'pid': os.getpid(), 'active': self.active, 'idle': IDLE_SECONDS})
            else:
                self.active += 1
                self.arm_timer()
                try:
                    await self.queries(reader, writer, request)
                finally:
                    self.active -= 1
                    self.arm_timer()
        except (SearchError, Error, OSError, ValueError) as exc:
            if not writer.is_closing():
                send(writer, {'error': str(exc).splitlines()[0]})
            if self.ready.done() and self.ready.exception() is not None:
                self.stop.set()
        finally:
            self.clients.discard(task)
            if writer not in self.stoppers:
                writer.close()

    async def run(self, listener):
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stop.set)
        async with AsyncExitStack() as stack:
            self.ready = asyncio.create_task(self.prepare(stack))
            self.arm_timer()
            server = await asyncio.start_unix_server(self.handle, sock=listener, limit=1 << 20)
            await self.stop.wait()
            SOCKET.unlink(missing_ok=True)
            server.close()
            tasks = [self.ready, *self.clients]
            if self.spare:
                tasks.append(self.spare)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        for writer in self.stoppers:
            with suppress(ConnectionError):
                send(writer, {'stopped': True})
                await writer.drain()
            writer.close()
        await server.wait_closed()


def send(writer, message):
    writer.write(json.dumps(message, ensure_ascii=False).encode() + b'\n')


if __name__ == '__main__':
    os.umask(0o077)
    asyncio.run(Daemon().run(socket.socket(fileno=int(sys.argv[1]))))
