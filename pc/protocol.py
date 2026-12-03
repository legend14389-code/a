"""Protocol shared by the phone UI and the PC server.

The phone sends small JSON envelopes over a WebSocket.  Every value is
validated/clamped here so a malformed or stale packet can never leave a
stuck button in a game.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

BUTTON_KEYS = (
    "a", "b", "x", "y",
    "lb", "rb", "ls", "rs",
    "back", "start", "guide",
    "du", "dd", "dl", "dr",
)

AXIS_KEYS = ("lx", "ly", "rx", "ry", "lt", "rt")
STICK_KEYS = ("lx", "ly", "rx", "ry")
TRIGGER_KEYS = ("lt", "rt")

MESSAGE_KINDS = ("hello", "input", "ping", "pong", "status", "rumble", "error")


@dataclass
class ControllerState:
    """Normalized XInput-like state: buttons are bools, axes are floats."""

    buttons: dict[str, bool] = field(
        default_factory=lambda: {key: False for key in BUTTON_KEYS}
    )
    axes: dict[str, float] = field(
        default_factory=lambda: {key: 0.0 for key in AXIS_KEYS}
    )
    seq: int = 0

    def signature(self) -> tuple:
        """Cheap 'did anything change?' key used to avoid redundant reports."""
        return (
            tuple(self.buttons[key] for key in BUTTON_KEYS),
            tuple(self.axes[key] for key in AXIS_KEYS),
        )


def neutral_state() -> ControllerState:
    return ControllerState()


def _clamp(value: object, low: float, high: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return max(low, min(high, number))


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 1
    return False


def parse_envelope(text: str) -> tuple[str, dict] | None:
    """Parse the outer JSON envelope.  Returns (kind, payload) or None."""
    try:
        message = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(message, dict):
        return None
    kind = message.get("t")
    if kind not in MESSAGE_KINDS:
        return None
    return kind, message


def state_from_payload(payload: dict) -> ControllerState | None:
    """Build a safe ControllerState from an 'input' message payload."""
    if not isinstance(payload, dict):
        return None
    raw_buttons = payload.get("b", {})
    raw_axes = payload.get("a", {})
    if not isinstance(raw_buttons, dict) or not isinstance(raw_axes, dict):
        return None

    buttons = {
        key: _as_bool(raw_buttons.get(key, False)) for key in BUTTON_KEYS
    }
    axes = {
        key: _clamp(raw_axes.get(key, 0.0), -1.0, 1.0) for key in AXIS_KEYS
    }
    axes.update(
        {key: _clamp(raw_axes.get(key, 0.0), 0.0, 1.0) for key in TRIGGER_KEYS}
    )

    seq = payload.get("seq", 0)
    seq = int(seq) if isinstance(seq, (int, float)) and math.isfinite(seq) else 0
    return ControllerState(buttons=buttons, axes=axes, seq=seq)
