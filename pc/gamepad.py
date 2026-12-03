"""Backends that turn a ControllerState into real controller input.

VGamepadBackend is the production backend (Windows + ViGEmBus).
MockBackend exists so the server and protocol can be developed/tested on any OS.
"""

from __future__ import annotations

import logging
from typing import Callable

from protocol import ControllerState, neutral_state

log = logging.getLogger("gamepad")

# Our short names -> vgamepad's XUSB_BUTTON members.
BUTTON_MAP = {
    "a": "XUSB_GAMEPAD_A",
    "b": "XUSB_GAMEPAD_B",
    "x": "XUSB_GAMEPAD_X",
    "y": "XUSB_GAMEPAD_Y",
    "lb": "XUSB_GAMEPAD_LEFT_SHOULDER",
    "rb": "XUSB_GAMEPAD_RIGHT_SHOULDER",
    "ls": "XUSB_GAMEPAD_LEFT_THUMB",
    "rs": "XUSB_GAMEPAD_RIGHT_THUMB",
    "back": "XUSB_GAMEPAD_BACK",
    "start": "XUSB_GAMEPAD_START",
    "guide": "XUSB_GAMEPAD_GUIDE",
    "du": "XUSB_GAMEPAD_DPAD_UP",
    "dd": "XUSB_GAMEPAD_DPAD_DOWN",
    "dl": "XUSB_GAMEPAD_DPAD_LEFT",
    "dr": "XUSB_GAMEPAD_DPAD_RIGHT",
}


class VGamepadBackend:
    """Creates one virtual wired Xbox 360 controller via ViGEmBus."""

    name = "Xbox 360 (ViGEm)"

    def __init__(self) -> None:
        try:
            import vgamepad as vg
        except ImportError as exc:  # pragma: no cover - depends on host OS
            raise RuntimeError(
                "vgamepad is not installed. Run: pip install vgamepad"
            ) from exc

        self._vg = vg
        self._pad = vg.VX360Gamepad()
        self._buttons = {
            key: getattr(vg.XUSB_BUTTON, enum_name)
            for key, enum_name in BUTTON_MAP.items()
        }
        self._last_signature: tuple | None = None
        self._rumble_registered = False

    def apply(self, state: ControllerState) -> None:
        signature = state.signature()
        if signature == self._last_signature:
            return

        for key, flag in self._buttons.items():
            if state.buttons[key]:
                self._pad.press_button(flag)
            else:
                self._pad.release_button(flag)

        # These setters need BOTH components on every call (no defaults).
        self._pad.left_joystick_float(
            x_value_float=state.axes["lx"], y_value_float=state.axes["ly"]
        )
        self._pad.right_joystick_float(
            x_value_float=state.axes["rx"], y_value_float=state.axes["ry"]
        )
        self._pad.left_trigger_float(value_float=state.axes["lt"])
        self._pad.right_trigger_float(value_float=state.axes["rt"])
        self._pad.update()
        self._last_signature = signature

    def reset(self) -> None:
        self._pad.reset()
        self._pad.update()
        self._last_signature = None

    def register_rumble(self, callback: Callable[[float, float], None]) -> None:
        def on_notification(client, target, large, small, led, user_data):
            try:
                callback(large / 255.0, small / 255.0)
            except Exception:  # never let a driver thread kill the process
                log.exception("rumble callback failed")

        self._pad.register_notification(on_notification)
        self._rumble_registered = True

    def close(self) -> None:
        self.reset()
        if self._rumble_registered:
            try:
                self._pad.unregister_notification()
            except Exception:
                log.debug("unregister_notification failed", exc_info=True)
            self._rumble_registered = False
        del self._pad


class MockBackend:
    """Records the last state instead of touching real hardware."""

    name = "Mock (no driver)"

    def __init__(self) -> None:
        self.state = neutral_state()
        self.applies = 0
        self.resets = 0
        self._rumble_callback: Callable[[float, float], None] | None = None

    def apply(self, state: ControllerState) -> None:
        self.state = state
        self.applies += 1

    def reset(self) -> None:
        self.state = neutral_state()
        self.resets += 1

    def register_rumble(self, callback: Callable[[float, float], None]) -> None:
        self._rumble_callback = callback

    def simulate_rumble(self, large: float, small: float) -> None:
        if self._rumble_callback:
            self._rumble_callback(large, small)

    def close(self) -> None:
        self.reset()


def create_backend(mock: bool = False):
    if mock:
        return MockBackend()
    try:
        return VGamepadBackend()
    except Exception as exc:
        raise RuntimeError(
            f"Could not create a virtual Xbox 360 controller: {exc}\n"
            "Install ViGEmBus / vgamepad, or use --mock to test without a driver."
        ) from exc
