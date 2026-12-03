import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pc"))

from gamepad import MockBackend  # noqa: E402
from protocol import (  # noqa: E402
    AXIS_KEYS,
    BUTTON_KEYS,
    parse_envelope,
    state_from_payload,
)


class ProtocolTests(unittest.TestCase):
    def test_envelope_parsing(self):
        self.assertEqual(parse_envelope('{"t":"input"}'), ("input", {"t": "input"}))
        self.assertEqual(parse_envelope('{"t":"ping","ts":5}'), ("ping", {"t": "ping", "ts": 5}))
        self.assertIsNone(parse_envelope("not json"))
        self.assertIsNone(parse_envelope("[]"))
        self.assertIsNone(parse_envelope('{"t":"nonsense"}'))
        self.assertIsNone(parse_envelope("null"))

    def test_full_state_round_trip(self):
        payload = {
            "t": "input",
            "b": {key: True for key in BUTTON_KEYS},
            "a": {"lx": 0.5, "ly": -0.5, "rx": 0.25, "ry": -0.25, "lt": 0.3, "rt": 0.7},
            "seq": 12,
        }
        state = state_from_payload(payload)
        self.assertIsNotNone(state)
        self.assertTrue(all(state.buttons[key] for key in BUTTON_KEYS))
        self.assertAlmostEqual(state.axes["lx"], 0.5)
        self.assertAlmostEqual(state.axes["ly"], -0.5)
        self.assertAlmostEqual(state.axes["lt"], 0.3)
        self.assertEqual(state.seq, 12)

    def test_missing_values_default_to_neutral(self):
        state = state_from_payload({"t": "input"})
        self.assertIsNotNone(state)
        self.assertFalse(any(state.buttons.values()))
        self.assertTrue(all(state.axes[key] == 0.0 for key in AXIS_KEYS))

    def test_axes_are_clamped(self):
        state = state_from_payload(
            {"b": {}, "a": {"lx": 99, "ly": -99, "rx": 12, "ry": -12, "lt": -5, "rt": 5}}
        )
        self.assertEqual(state.axes["lx"], 1.0)
        self.assertEqual(state.axes["ly"], -1.0)
        self.assertEqual(state.axes["rx"], 1.0)
        self.assertEqual(state.axes["ry"], -1.0)
        self.assertEqual(state.axes["lt"], 0.0)
        self.assertEqual(state.axes["rt"], 1.0)

    def test_non_finite_values_are_neutral(self):
        state = state_from_payload(
            {"b": {}, "a": {"lx": "nan", "ly": "inf", "rx": "-inf", "ry": None}}
        )
        self.assertEqual(state.axes["lx"], 0.0)
        self.assertEqual(state.axes["ly"], 0.0)
        self.assertEqual(state.axes["rx"], 0.0)
        self.assertEqual(state.axes["ry"], 0.0)

    def test_buttons_are_strictly_coerced(self):
        state = state_from_payload(
            {
                "b": {
                    "a": True,
                    "b": 1,
                    "x": 0,
                    "y": 2,
                    "lb": "yes",
                    "rb": None,
                },
                "a": {},
            }
        )
        self.assertTrue(state.buttons["a"])
        self.assertTrue(state.buttons["b"])
        self.assertFalse(state.buttons["x"])
        self.assertFalse(state.buttons["y"])
        self.assertFalse(state.buttons["lb"])
        self.assertFalse(state.buttons["rb"])

    def test_malformed_containers_are_rejected(self):
        self.assertIsNone(state_from_payload({"b": [], "a": {}}))
        self.assertIsNone(state_from_payload({"b": {}, "a": []}))
        self.assertIsNone(state_from_payload("nope"))
        self.assertIsNone(state_from_payload(None))

    def test_signature_changes_with_state(self):
        first = state_from_payload({"b": {"a": True}, "a": {"lx": 0.5}})
        second = state_from_payload({"b": {"a": True}, "a": {"lx": 0.5}})
        third = state_from_payload({"b": {"a": False}, "a": {"lx": 0.5}})
        self.assertEqual(first.signature(), second.signature())
        self.assertNotEqual(first.signature(), third.signature())


class MockBackendTests(unittest.TestCase):
    def test_apply_and_reset(self):
        backend = MockBackend()
        state = state_from_payload({"b": {"a": True}, "a": {"lt": 1.0}})
        backend.apply(state)
        self.assertEqual(backend.applies, 1)
        self.assertTrue(backend.state.buttons["a"])
        self.assertEqual(backend.state.axes["lt"], 1.0)

        backend.reset()
        self.assertEqual(backend.resets, 1)
        self.assertFalse(any(backend.state.buttons.values()))
        self.assertEqual(backend.state.axes["lt"], 0.0)

    def test_rumble_callback(self):
        backend = MockBackend()
        seen = []
        backend.register_rumble(lambda large, small: seen.append((large, small)))
        backend.simulate_rumble(0.5, 1.0)
        self.assertEqual(seen, [(0.5, 1.0)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
