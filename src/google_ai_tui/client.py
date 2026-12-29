import asyncio
import json
import os
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

DATA = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')) / 'google-ai-tui'
RUNTIME = Path(os.environ.get('XDG_RUNTIME_DIR', DATA)) / 'google-ai-tui-run'
SOCKET = RUNTIME / 'browser.sock'
Run = tuple[str, str]


class SearchError(Exception):
    pass


def _launch():
    import fcntl

    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Publish a listening socket before spawning. Concurrent cold clients can
    # queue on it while WebKit starts; only the creator launches a process.
    with (RUNTIME / 'start.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with socket.socket(socket.AF_UNIX) as probe:
            try:
                probe.connect(str(SOCKET))
            except (FileNotFoundError, ConnectionRefusedError):
                SOCKET.unlink(missing_ok=True)
            else:
                return
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(SOCKET))
            SOCKET.chmod(0o600)
            listener.listen()
            fd = listener.fileno()
            subprocess.Popen(
                [sys.executable, '-m', 'google_ai_tui.daemon', str(fd)], pass_fds=(fd,),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, cwd=Path.home(),
            )


@asynccontextmanager
async def connection(*, start=True):
    if os.name != 'posix':
        raise SearchError('The search daemon requires macOS or Linux.')
    try:
        if RUNTIME.exists():
            info = RUNTIME.lstat()
            if RUNTIME.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise SearchError(f'Expected a private directory owned by you: {RUNTIME}')
        try:
            reader, writer = await asyncio.open_unix_connection(SOCKET, limit=8 << 20)
        except (FileNotFoundError, ConnectionRefusedError):
            if not start:
                yield None
                return
            _launch()
            reader, writer = await asyncio.open_unix_connection(SOCKET, limit=8 << 20)
        try:
            yield reader, writer
        finally:
            writer.close()
    except OSError as exc:
        raise SearchError(f'Daemon connection failed: {exc}') from exc


async def receive(reader):
    line = await reader.readline()
    if not line:
        raise SearchError('The search daemon disconnected. Run google daemon restart.')
    message = json.loads(line)
    if 'error' in message:
        raise SearchError(message['error'])
    return message


class Conversation:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer

    async def submit(self, query, *, stream=True):
        self.writer.write(json.dumps({'query': query, 'stream': stream}).encode() + b'\n')
        await self.writer.drain()

    async def answer(self, update=None):
        while True:
            message = await receive(self.reader)
            if message['done']:
                return message['runs']
            if update is not None:
                update(message['runs'])


async def search(query, *, interactive=False):
   # Each connection owns one conversation tab, including any follow-ups.
   while True:
       async with connection() as streams:
           chat = Conversation(*streams)
           await chat.submit(query, stream=interactive)
           if not interactive:
               return await chat.answer()

           # Overlap viewer imports and terminal setup with the first navigation.
           from .viewer import view

           result = await view(query, chat)
           if isinstance(result, int):
               return result
           query = result


async def manage(action, *, only_if_idle=False):
    if action == 'restart':
        await manage('stop')
        action = 'start'
    async with connection(start=action == 'start') as streams:
        if streams is None:
            return 'Daemon stopped.'
        reader, writer = streams
        request = {'stop': True, 'only_if_idle': only_if_idle} if action == 'stop' else {'status': True}
        writer.write(json.dumps(request).encode() + b'\n')
        await writer.drain()
        try:
            async with asyncio.timeout(35):
                result = await receive(reader)
        except TimeoutError as exc:
            raise SearchError('Timed out waiting for the search daemon.') from exc
        if action == 'stop':
            return 'Daemon stopped.'
        return (f"Daemon running (PID {result['pid']}). {result['active']} active conversations. "
                f"Idle timeout: {result['idle']}s.")
