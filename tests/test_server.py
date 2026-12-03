import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pc"))

from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from gamepad import MockBackend  # noqa: E402
from server import DEFAULT_WEB_DIR, Hub, build_app  # noqa: E402


class ServerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.backend = MockBackend()
        self.token = "secret-token"
        self.hub = Hub(self.backend, token=self.token, loop=asyncio.get_running_loop())
        app = build_app(self.hub, DEFAULT_WEB_DIR)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_index_and_assets_are_served(self):
        response = await self.client.get("/")
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.headers["Content-Type"])
        body = await response.text()
        self.assertIn("controller.js", body)

        response = await self.client.get("/controller.js")
        self.assertEqual(response.status, 200)
        await response.release()

        response = await self.client.get("/nope.txt")
        self.assertEqual(response.status, 404)
        await response.release()

    async def test_websocket_rejects_bad_token(self):
        ws = await self.client.ws_connect("/ws?token=wrong")
        message = await ws.receive_json()
        self.assertEqual(message["t"], "error")
        await ws.close()

    async def test_input_reaches_backend(self):
        ws = await self.client.ws_connect(f"/ws?token={self.token}")
        hello = await ws.receive_json()
        self.assertEqual(hello["t"], "hello")
        status = await ws.receive_json()
        self.assertTrue(status["you_active"])

        await ws.send_json(
            {"t": "input", "b": {"a": True, "du": True}, "a": {"lx": 0.75, "rt": 1.0}}
        )
        await asyncio.sleep(0.1)

        self.assertEqual(self.backend.applies, 1)
        self.assertTrue(self.backend.state.buttons["a"])
        self.assertTrue(self.backend.state.buttons["du"])
        self.assertEqual(self.backend.state.axes["lx"], 0.75)
        self.assertEqual(self.backend.state.axes["rt"], 1.0)

        await ws.send_json({"t": "ping", "ts": 123})
        pong = await ws.receive_json()
        self.assertEqual(pong["t"], "pong")
        self.assertEqual(pong["ts"], 123)

        await ws.close()
        await asyncio.sleep(0.1)
        self.assertEqual(self.backend.resets, 1)

    async def test_stale_input_is_released(self):
        ws = await self.client.ws_connect(f"/ws?token={self.token}")
        await ws.receive_json()  # hello
        await ws.receive_json()  # status

        await ws.send_json({"t": "input", "b": {"a": True}})
        await asyncio.sleep(0.1)
        self.assertTrue(self.backend.state.buttons["a"])

        # Stay connected but stop sending: watchdog should release the controls.
        await asyncio.sleep(0.7)
        self.assertEqual(self.backend.resets, 1)
        self.assertFalse(self.backend.state.buttons["a"])

        await ws.close()

    async def test_second_client_waits(self):
        first = await self.client.ws_connect(f"/ws?token={self.token}")
        await first.receive_json()
        await first.receive_json()

        second = await self.client.ws_connect(f"/ws?token={self.token}")
        await second.receive_json()  # hello
        status = await second.receive_json()
        self.assertFalse(status["you_active"])
        self.assertEqual(status["clients"], 2)

        await first.close()
        await second.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
