"""Xbox 360 Phone Pad — PC server.

Serves the touch controller UI over HTTP and bridges WebSocket input from the
phone to a virtual Xbox 360 controller (ViGEmBus) on Windows.

Run:
    python pc/server.py                # auto token + QR code in the console
    python pc/server.py --mock         # no driver, for development
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import secrets
import socket
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from gamepad import create_backend
from protocol import parse_envelope, state_from_payload

LOG = logging.getLogger("server")

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_WEB_DIR = ROOT_DIR / "web"

# Files the browser is allowed to ask for (prevents path traversal).
ASSETS = {
    "index.html": ("text/html", "utf-8"),
    "styles.css": ("text/css", "utf-8"),
    "controller.js": ("application/javascript", "utf-8"),
    "manifest.webmanifest": ("application/manifest+json", "utf-8"),
    "icon.svg": ("image/svg+xml", "utf-8"),
}

INPUT_TIMEOUT = 0.5  # seconds without input before we release everything
WATCHDOG_PERIOD = 0.05


class Session:
    """One connected phone."""

    def __init__(self, ws: web.WebSocketResponse) -> None:
        self.ws = ws
        self.name = "Телефон"
        self.connected_at = time.monotonic()
        self.last_seen = self.connected_at


class Hub:
    """Owns the single virtual gamepad and decides which phone controls it."""

    def __init__(self, backend, token: str, loop: asyncio.AbstractEventLoop) -> None:
        self.backend = backend
        self.token = token
        self.loop = loop
        self.sessions: set[Session] = set()
        self.active: Session | None = None
        self.last_input = 0.0
        self.neutral_sent = True
        self._last_rumble = 0.0

    # ---------- gamepad state ----------

    def reset(self) -> None:
        try:
            self.backend.reset()
        except Exception:
            LOG.exception("backend reset failed")

    def on_input(self, session: Session, state) -> None:
        if session is not self.active:
            return
        self.last_input = time.monotonic()
        self.neutral_sent = False
        try:
            self.backend.apply(state)
        except Exception:
            LOG.exception("backend apply failed; resetting controller")
            self.reset()
            self.neutral_sent = True

    # ---------- session bookkeeping ----------

    def claim(self, session: Session) -> bool:
        if self.active is None:
            self.active = session
            self.last_input = time.monotonic()
            self.neutral_sent = True
            return True
        return False

    def release(self, session: Session) -> None:
        if session is not self.active:
            return
        self.reset()
        self.active = next(iter(self.sessions), None)
        if self.active is not None:
            self.last_input = time.monotonic()
            self.neutral_sent = True

    # ---------- networking ----------

    async def send(self, session: Session, message: dict) -> None:
        try:
            await session.ws.send_json(message)
        except (ConnectionError, RuntimeError):
            pass

    async def broadcast(self, message: dict) -> None:
        for session in list(self.sessions):
            await self.send(session, message)

    async def broadcast_status(self, event: str = "update") -> None:
        for session in list(self.sessions):
            await self.send(
                session,
                {
                    "t": "status",
                    "you_active": session is self.active,
                    "clients": len(self.sessions),
                    "backend": self.backend.name,
                    "event": event,
                },
            )

    def install_rumble(self) -> None:
        """Forward game rumble to the phones (called from a driver thread)."""

        def on_rumble(large: float, small: float) -> None:
            now = time.monotonic()
            if now - self._last_rumble < 0.06:
                return
            self._last_rumble = now
            message = {
                "t": "rumble",
                "l": round(max(0.0, min(1.0, large)), 3),
                "s": round(max(0.0, min(1.0, small)), 3),
            }

            def schedule() -> None:
                asyncio.ensure_future(self.broadcast(message))

            self.loop.call_soon_threadsafe(schedule)

        try:
            self.backend.register_rumble(on_rumble)
        except Exception:
            LOG.warning("rumble feedback is unavailable", exc_info=True)

    # ---------- watchdog ----------

    def check_timeout(self) -> None:
        """Release everything if the active phone stopped sending input."""
        if self.active is None or self.neutral_sent:
            return
        if time.monotonic() - self.last_input > INPUT_TIMEOUT:
            LOG.info("input timeout: releasing all controls")
            self.reset()
            self.neutral_sent = True

    async def watchdog(self) -> None:
        while True:
            await asyncio.sleep(WATCHDOG_PERIOD)
            self.check_timeout()


def make_static_handler(web_dir: Path):
    async def handler(request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        if name == "favicon.ico":
            name = "icon.svg"
        if name not in ASSETS:
            raise web.HTTPNotFound()
        content_type, charset = ASSETS[name]
        path = web_dir / name
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.Response(
            body=path.read_bytes(), content_type=content_type, charset=charset
        )

    return handler


def make_index_handler(web_dir: Path):
    async def handler(request: web.Request) -> web.StreamResponse:
        path = web_dir / "index.html"
        if not path.is_file():
            raise web.HTTPNotFound(text="index.html not found")
        return web.Response(
            body=path.read_bytes(), content_type="text/html", charset="utf-8"
        )

    return handler


def make_ws_handler(hub: Hub):
    async def handler(request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=8192)
        await ws.prepare(request)

        if hub.token:
            supplied = request.query.get("token", "")
            if not secrets.compare_digest(supplied, hub.token):
                await ws.send_json(
                    {"t": "error", "message": "Неверный код доступа (token)."}
                )
                await ws.close(code=4003, message=b"bad token")
                return ws

        session = Session(ws)
        hub.sessions.add(session)
        became_active = hub.claim(session)

        LOG.info(
            "phone connected from %s (%s)",
            request.remote,
            "active" if became_active else "waiting",
        )

        await hub.send(
            session,
            {
                "t": "hello",
                "v": 1,
                "backend": hub.backend.name,
                "active": became_active,
            },
        )
        await hub.broadcast_status(event="connected")

        try:
            async for message in ws:
                if message.type == WSMsgType.TEXT:
                    session.last_seen = time.monotonic()
                    parsed = parse_envelope(message.data)
                    if parsed is None:
                        continue
                    kind, payload = parsed
                    if kind == "hello":
                        name = payload.get("name")
                        if isinstance(name, str) and name.strip():
                            session.name = name.strip()[:48]
                    elif kind == "input":
                        state = state_from_payload(payload)
                        if state is not None:
                            hub.on_input(session, state)
                    elif kind == "ping":
                        await hub.send(
                            session,
                            {"t": "pong", "ts": payload.get("ts"), "now": time.time()},
                        )
                elif message.type in (
                    WSMsgType.CLOSED,
                    WSMsgType.CLOSE,
                    WSMsgType.ERROR,
                ):
                    break
        finally:
            hub.sessions.discard(session)
            hub.release(session)
            LOG.info("phone disconnected (%s)", request.remote)
            await hub.broadcast_status(event="disconnected")

        return ws

    return handler


def make_health_handler(hub: Hub):
    async def handler(request: web.Request) -> web.StreamResponse:
        return web.json_response(
            {
                "ok": True,
                "backend": hub.backend.name,
                "clients": len(hub.sessions),
                "active": hub.active is not None,
                "token_required": bool(hub.token),
            }
        )

    return handler


def build_app(hub: Hub, web_dir: Path) -> web.Application:
    app = web.Application()
    app.router.add_get("/", make_index_handler(web_dir))
    app.router.add_get("/ws", make_ws_handler(hub))
    app.router.add_get("/health", make_health_handler(hub))
    app.router.add_get("/{name}", make_static_handler(web_dir))

    watchdog_task: asyncio.Task | None = None

    async def start_watchdog(app: web.Application) -> None:
        nonlocal watchdog_task
        watchdog_task = asyncio.create_task(hub.watchdog())

    async def stop_watchdog(app: web.Application) -> None:
        nonlocal watchdog_task
        if watchdog_task is None:
            return
        watchdog_task.cancel()
        try:
            await watchdog_task
        except asyncio.CancelledError:
            pass
        watchdog_task = None

    app.on_startup.append(start_watchdog)
    app.on_cleanup.append(stop_watchdog)
    return app


def lan_addresses() -> list[str]:
    found: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            found.add(sock.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                found.add(ip)
    except OSError:
        pass
    return sorted(found)


def print_banner(host: str, port: int, token: str, mock: bool) -> None:
    if host in ("0.0.0.0", "::", ""):
        hosts = lan_addresses()
    else:
        hosts = [host]
    if not hosts:
        hosts = ["127.0.0.1"]

    urls = []
    for ip in hosts:
        url = f"http://{ip}:{port}/"
        if token:
            url += f"?token={token}"
        urls.append(url)

    line = "=" * 62
    print(f"\n{line}")
    print(" Xbox 360 Phone Pad — сервер запущен")
    print(line)
    backend_label = "MOCK (без драйвера)" if mock else "Xbox 360 (ViGEmBus)"
    print(f" Геймпад: {backend_label}")
    print(" Откройте на телефоне (ПК и телефон в одной Wi-Fi сети):\n")
    for url in urls:
        print(f"   {url}")
    print("\n Проверить геймпад на ПК: Win+R -> joy.cpl")
    print(" Остановить сервер: Ctrl+C")
    print(f"{line}\n")

    try:
        import segno

        segno.make(urls[0]).terminal()
        print()
    except Exception:
        print(" (Установите segno, чтобы видеть QR-код в консоли: pip install segno)\n")


async def run(args: argparse.Namespace) -> None:
    web_dir = Path(args.web).resolve() if args.web else DEFAULT_WEB_DIR
    if not (web_dir / "index.html").is_file():
        raise SystemExit(f"web UI not found at {web_dir / 'index.html'}")

    if args.no_token:
        token = ""
    elif args.token is not None:
        token = args.token
    else:
        token = secrets.token_urlsafe(6)

    backend = create_backend(mock=args.mock)
    loop = asyncio.get_running_loop()
    hub = Hub(backend, token, loop)
    app = build_app(hub, web_dir)

    runner = web.AppRunner(app, access_log=LOG if args.verbose else None)
    await runner.setup()
    site = web.TCPSite(runner, args.host, args.port)
    await site.start()

    hub.install_rumble()
    print_banner(args.host, args.port, token, args.mock)

    try:
        await asyncio.Event().wait()
    finally:
        hub.reset()
        await runner.cleanup()
        backend.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Turn an Android phone into an Xbox 360 controller (Windows + ViGEmBus)."
    )
    parser.add_argument("--host", default="0.0.0.0", help="bind address (default: all interfaces)")
    parser.add_argument("--port", type=int, default=8080, help="TCP port (default: 8080)")
    parser.add_argument("--token", default=None, help="require this access token")
    parser.add_argument("--no-token", action="store_true", help="disable the access token")
    parser.add_argument("--mock", action="store_true", help="do not use ViGEmBus (development)")
    parser.add_argument("--web", default=None, help="path to the web UI directory")
    parser.add_argument("-v", "--verbose", action="store_true", help="verbose logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\nСервер остановлен.")


if __name__ == "__main__":
    main()
