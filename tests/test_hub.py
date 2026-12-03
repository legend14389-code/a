import asyncio
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pc"))

from gamepad import MockBackend  # noqa: E402
from protocol import state_from_payload  # noqa: E402
from server import Hub  # noqa: E402


class Phone:
    def __init__(self, name: str = "phone") -> None:
        self.name = name
        self.ws = None
        self.last_seen = time.monotonic()


def phone(name: str = "phone") -> Phone:
    return Phone(name)


class HubTests(unittest.TestCase):
    def setUp(self):
        self.backend = MockBackend()
        self.hub = Hub(self.backend, token="", loop=None)
        self.first = phone("first")
        self.second = phone("second")
        self.hub.sessions.update({self.first, self.second})

    def test_first_client_controls_gamepad(self):
        self.assertTrue(self.hub.claim(self.first))
        self.assertFalse(self.hub.claim(self.second))

        state = state_from_payload({"b": {"a": True}, "a": {"lx": 0.5}})
        self.hub.on_input(self.second, state)
        self.assertEqual(self.backend.applies, 0, "non-active phone must not move the pad")

        self.hub.on_input(self.first, state)
        self.assertEqual(self.backend.applies, 1)
        self.assertTrue(self.backend.state.buttons["a"])
        self.assertEqual(self.backend.state.axes["lx"], 0.5)

    def test_timeout_releases_controls_once(self):
        self.hub.claim(self.first)
        self.hub.on_input(self.first, state_from_payload({"b": {"a": True}}))
        self.assertFalse(self.hub.neutral_sent)

        self.hub.last_input = time.monotonic() - 10
        self.hub.check_timeout()
        self.assertEqual(self.backend.resets, 1)
        self.assertTrue(self.hub.neutral_sent)

        # A second watchdog tick must not keep resetting.
        self.hub.check_timeout()
        self.assertEqual(self.backend.resets, 1)

        # Fresh input re-arms the watchdog.
        self.hub.on_input(self.first, state_from_payload({"b": {"b": True}}))
        self.assertFalse(self.hub.neutral_sent)

    def test_disconnect_promotes_next_phone_and_resets(self):
        self.hub.claim(self.first)
        self.hub.on_input(self.first, state_from_payload({"b": {"a": True}}))

        self.hub.sessions.discard(self.first)
        self.hub.release(self.first)

        self.assertEqual(self.backend.resets, 1)
        self.assertIs(self.hub.active, self.second)

    def test_last_disconnect_leaves_no_active_client(self):
        self.hub.claim(self.first)
        self.hub.sessions = {self.first}

        self.hub.sessions.discard(self.first)
        self.hub.release(self.first)

        self.assertIsNone(self.hub.active)
        self.assertEqual(self.backend.resets, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
