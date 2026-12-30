# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Pace native Open Skydive pointer events in global desktop coordinates."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from openskydive.act.events import HeldState, OSEvent
from openskydive.act.executor import ExecResult

Position = Callable[[], tuple[float, float]]
_FRAME = 1 / 90
# GetCursorPos returns whole pixels. Quartz and the screenshot mapping can
# retain fractional points, including for displays above or left of the main one.
_ROUNDING = 1.0


def _position(read: Position) -> tuple[float, float] | None:
    try:
        x, y = read()
        if math.isfinite(x) and math.isfinite(y):
            return x, y
    except Exception:
        # A lost display or a locked desktop must never imply (0, 0).
        pass
    return None


def _near(point: tuple[float, float], x: float, y: float) -> bool:
    return abs(point[0] - x) <= _ROUNDING and abs(point[1] - y) <= _ROUNDING


def cursor_matches(position: Position, x: float, y: float) -> bool:
    """Check an observed system cursor against a global point, allowing pixel rounding."""
    point = _position(position)
    return point is not None and _near(point, x, y)


class _Interrupted(Exception):
    """Abort the gesture and let Executor.execute release any held input."""


@dataclass
class _Pointer:
    result: ExecResult
    post: Callable[[OSEvent], None]
    position: Position
    stopped: Callable[[], bool]
    held: HeldState
    is_current: Callable[[], bool]
    verify_press: Callable[[], bool] | None

    def check(self) -> None:
        if self.stopped():
            raise _Interrupted("stopped by kill switch")

    def check_display(self) -> None:
        self.check()
        try:
            current = self.is_current()
        except Exception:
            current = False
        if not current:
            raise _Interrupted("display changed")
        self.check()

    async def wait(self, seconds: float) -> None:
        # Keep the drag's button-down delay interruptible even without task cancellation.
        while seconds > _FRAME:
            await asyncio.sleep(_FRAME)
            self.check()
            seconds -= _FRAME
        await asyncio.sleep(max(0.0, seconds))
        self.check()

    def emit(self, event: OSEvent) -> None:
        guarded = event.kind in {"mouse_down", "scroll"} and self.verify_press is not None
        if guarded:
            self.check()
            try:
                valid = self.verify_press()
            except Exception:
                valid = False
            self.check()
            if not valid:
                raise _Interrupted("pointer target changed")
        if event.kind in {"mouse_down", "scroll"}:
            self.check_display()
        else:
            self.check()
        if guarded:
            # AX/UIA can block. Do not correct cursor drift or retry a failed hit.
            if event.x is None or event.y is None or not cursor_matches(self.position, event.x, event.y):
                raise _Interrupted("pointer moved during target check")
            self.check()
        # Always go through FilteredInput and the native backend. Its tagged
        # events are distinguishable from a physical takeover by the input tap.
        moving = event.kind in {"mouse_move", "mouse_drag"}
        # Press, release and scroll at the observed cursor. Supplying x/y here
        # would cause SendInput to issue a second absolute move with each press.
        self.post(event if moving else replace(event, x=None, y=None))
        if event.kind == "mouse_down":
            self.held.button = event.button
        elif event.kind == "mouse_up":
            self.held.button = None
        self.result.events.append(event)
        self.check()

    async def confirm(self, target: OSEvent) -> None:
        # A CGEventPost may still be in the WindowServer queue. Observe for a
        # bounded interval without re-posting any input or correcting user motion.
        for attempt in range(5):
            if attempt:
                await self.wait(0.005)
            point = _position(self.position)
            if point is None:
                raise _Interrupted("pointer position unavailable")
            if _near(point, target.x, target.y):
                self.check()
                return
        raise _Interrupted("pointer position unconfirmed")

    async def move(self, target: OSEvent) -> None:
        self.check_display()
        start = _position(self.position)
        if start is None or target.x is None or target.y is None:
            raise _Interrupted("pointer position unavailable")
        dx, dy = target.x - start[0], target.y - start[1]
        distance = math.hypot(dx, dy)
        if not math.isfinite(distance):
            raise _Interrupted("invalid pointer destination")
        # More samples on longer moves. A short adjustment needs no extra wait.
        frames = 1 if distance <= 4 else min(18, math.ceil(2 + math.sqrt(distance) / 3))
        if target.kind == "mouse_drag":
            frames = max(9, frames)
        for step in range(1, frames):
            tick = time.monotonic()
            t = step / frames
            progress = t * t * (3 - 2 * t)
            sample = replace(target, x=start[0] + dx * progress, y=start[1] + dy * progress)
            self.emit(sample)
            # The focus guard and native event post are part of the frame budget.
            await self.wait(_FRAME - (time.monotonic() - tick))
            await self.confirm(sample)
        self.emit(target)


async def post_pointer_events(
    result: ExecResult,
    *,
    post: Callable[[OSEvent], None],
    position: Position,
    stopped: Callable[[], bool],
    held: HeldState,
    is_current: Callable[[], bool] = lambda: True,
    verify_press: Callable[[], bool] | None = None,
) -> None:
    """Execute one live pointer plan and record just the samples actually sent.

    Open Skydive has already mapped the screenshot to Quartz points or physical
    Windows pixels. Its Executor owns release_all on error, stop or cancellation.
    """
    pointer = _Pointer(result, post, position, stopped, held, is_current, verify_press)
    planned, result.events = result.events, []
    if not planned or (held.button and result.command.verb != "move"):
        result.error = "invalid pointer state"
        return
    if result.command.verb == "scroll" and not (planned[-1].dx or planned[-1].dy):
        result.error = "empty scroll"
        return
    if result.command.verb == "drag" and (planned[0].x, planned[0].y) == (planned[-1].x, planned[-1].y):
        # A zero-length drag can unintentionally activate the item as a click.
        result.error = "empty drag"
        return
    try:
        pointer.check()
        target = planned[0]
        await pointer.move(target)
        if len(planned) > 1 and planned[1].kind == "mouse_down":
            await pointer.wait(0.015)  # Let the target process hover before pressing.
        await pointer.confirm(target)
        if result.command.verb == "drag":
            # Replace the pinned backend's fixed linear drag samples with one
            # eased segment. Keep its press, pickup delay and release semantics.
            pointer.emit(planned[1])
            await pointer.wait(0.050)
            await pointer.confirm(target)
            destination = planned[-1]
            await pointer.move(replace(destination, kind="mouse_drag"))
            await pointer.wait(_FRAME)
            await pointer.confirm(destination)
            pointer.emit(destination)
        else:
            for event in planned[1:]:
                if event.kind == "mouse_down" and event.click_state > 1:
                    await pointer.confirm(target)
                pointer.emit(event)
    except _Interrupted as exc:
        result.error = str(exc)
