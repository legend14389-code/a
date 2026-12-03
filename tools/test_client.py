"""Simulate a phone so you can test the PC server without an Android device.

Examples:
    python tools/test_client.py --demo
    python tools/test_client.py --press a,b --lx 0.8 --rt 1.0 --hold 3
    python tools/test_client.py --token abc123 --demo

Open Windows' "Set up USB game controllers" (Win+R -> joy.cpl) or
https://hardwaretester.com/gamepad to watch the virtual controller react.
"""

from __future__ import annotations

import argparse
import asyncio
import math
from urllib.parse import quote

import aiohttp

BUTTONS = [
    "a", "b", "x", "y",
    "lb", "rb", "ls", "rs",
    "back", "start", "guide",
    "du", "dd", "dl", "dr",
]


def build_state(args: argparse.Namespace) -> dict:
    buttons = {key: True for key in args.press.split(",") if key}
    axes = {
        "lx": args.lx,
        "ly": args.ly,
        "rx": args.rx,
        "ry": args.ry,
        "lt": args.lt,
        "rt": args.rt,
    }
    return {"b": buttons, "a": axes}


async def send(ws, seq: int, buttons: dict | None = None, axes: dict | None = None) -> None:
    await ws.send_json(
        {"t": "input", "seq": seq, "b": buttons or {}, "a": axes or {}}
    )


async def demo(ws) -> None:
    seq = 0
    print("Cycling through buttons…")
    for key in BUTTONS:
        seq += 1
        await send(ws, seq, {key: True})
        print(f"  press {key}")
        await asyncio.sleep(0.3)
        seq += 1
        await send(ws, seq)

    print("Rotating both sticks…")
    steps = 90
    for i in range(steps):
        angle = i / steps * math.tau
        seq += 1
        await send(
            ws,
            seq,
            axes={
                "lx": round(math.cos(angle), 3),
                "ly": round(math.sin(angle), 3),
                "rx": round(math.cos(-angle), 3),
                "ry": round(math.sin(-angle), 3),
            },
        )
        await asyncio.sleep(0.03)

    print("Pulling triggers…")
    for i in range(21):
        value = i / 20
        seq += 1
        await send(ws, seq, axes={"lt": value, "rt": 1 - value})
        await asyncio.sleep(0.05)

    seq += 1
    await send(ws, seq)
    print("Demo finished, controller released.")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Fake phone client for the Xbox 360 Phone Pad server")
    parser.add_argument("--url", default="ws://127.0.0.1:8080/ws")
    parser.add_argument("--token", default=None)
    parser.add_argument("--demo", action="store_true", help="play a short scripted demo")
    parser.add_argument("--press", default="", help="comma separated buttons: a,b,du,lt…")
    parser.add_argument("--lx", type=float, default=0.0)
    parser.add_argument("--ly", type=float, default=0.0)
    parser.add_argument("--rx", type=float, default=0.0)
    parser.add_argument("--ry", type=float, default=0.0)
    parser.add_argument("--lt", type=float, default=0.0)
    parser.add_argument("--rt", type=float, default=0.0)
    parser.add_argument("--hold", type=float, default=2.0, help="seconds to hold a static state")
    args = parser.parse_args()

    url = args.url
    if args.token:
        url += ("&" if "?" in url else "?") + f"token={quote(args.token)}"

    async with aiohttp.ClientSession() as session:
        print(f"Connecting to {url} …")
        async with session.ws_connect(url, heartbeat=10) as ws:
            try:
                await ws.send_json({"t": "hello", "v": 1, "name": "test-client"})
            except (ConnectionResetError, aiohttp.ClientError):
                print("Сервер закрыл соединение. Проверьте token и адрес.")
                return

            async def reader() -> None:
                try:
                    async for message in ws:
                        if message.type == aiohttp.WSMsgType.TEXT:
                            print(f"<- {message.data}")
                        elif message.type in (
                            aiohttp.WSMsgType.CLOSED,
                            aiohttp.WSMsgType.ERROR,
                        ):
                            break
                except (ConnectionResetError, aiohttp.ClientError):
                    pass

            reader_task = asyncio.create_task(reader())
            try:
                await asyncio.sleep(0.2)

                if args.demo:
                    await demo(ws)
                else:
                    state = build_state(args)
                    await send(ws, 1, state["b"], state["a"])
                    print(f"Holding state for {args.hold:g}s …")
                    await asyncio.sleep(args.hold)
                    await send(ws, 2)
                    print("Released.")

                await asyncio.sleep(0.2)
            except (ConnectionResetError, aiohttp.ClientError):
                print("Сервер закрыл соединение. Проверьте token и адрес.")
            finally:
                reader_task.cancel()
                try:
                    await reader_task
                except asyncio.CancelledError:
                    pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
