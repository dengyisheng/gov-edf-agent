"""高层鼠标控制：点击、滑动、移动（维护逻辑光标）。"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass

from .constants import BTN_LEFT
from .protocol import AoaSession

logger = logging.getLogger(__name__)


@dataclass
class PhoneController:
    """
    在已建立的 AOA HID 会话上提供 tap / swipe / move。

    使用相对坐标 HID，内部维护逻辑光标 (cursor_x, cursor_y)。
    屏幕分辨率仅用于 API 语义，不影响 USB 协议。
    """

    session: AoaSession
    screen_width: int = 1080
    screen_height: int = 1920
    cursor_x: int = 0
    cursor_y: int = 0
    step_delay_s: float = 0.005

    def move_to(self, x: int, y: int) -> None:
        """将逻辑光标移动到目标坐标（分步发送相对位移）。"""
        dx = int(x) - self.cursor_x
        dy = int(y) - self.cursor_y
        self._move_rel(dx, dy)
        self.cursor_x = int(x)
        self.cursor_y = int(y)

    def move_rel(self, dx: int, dy: int) -> None:
        self._move_rel(dx, dy)
        self.cursor_x += dx
        self.cursor_y += dy

    def click(self, button: int = BTN_LEFT) -> None:
        self.session.send_mouse_report(buttons=button)
        time.sleep(0.02)
        self.session.send_mouse_report(buttons=0)

    def tap(self, x: int, y: int) -> None:
        self.move_to(x, y)
        self.click()

    def swipe(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration_s: float = 0.4,
        steps: int = 20,
    ) -> None:
        self.move_to(x1, y1)
        self.session.send_mouse_report(buttons=BTN_LEFT)
        time.sleep(0.02)

        steps = max(steps, 1)
        for i in range(1, steps + 1):
            t = i / steps
            tx = int(x1 + (x2 - x1) * t)
            ty = int(y1 + (y2 - y1) * t)
            self.move_to(tx, ty)
            time.sleep(duration_s / steps)

        self.session.send_mouse_report(buttons=0)

    def long_press(self, x: int, y: int, duration_s: float = 1.0) -> None:
        self.move_to(x, y)
        self.session.send_mouse_report(buttons=BTN_LEFT)
        time.sleep(duration_s)
        self.session.send_mouse_report(buttons=0)

    def draw_circle(
        self,
        cx: int,
        cy: int,
        radius: int,
        *,
        duration_s: float = 2.0,
        steps: int = 72,
        drag: bool = False,
    ) -> None:
        """沿圆周移动指针；drag=True 时按住左键（需在可绘制界面使用）。"""
        steps = max(steps, 8)
        start_x = cx + radius
        start_y = cy
        self.move_to(start_x, start_y)
        if drag:
            self.session.send_mouse_report(buttons=BTN_LEFT)
            time.sleep(0.02)

        for i in range(1, steps + 1):
            angle = 2 * math.pi * i / steps
            x = int(round(cx + radius * math.cos(angle)))
            y = int(round(cy + radius * math.sin(angle)))
            self.move_to(x, y)
            if duration_s > 0:
                time.sleep(duration_s / steps)

        if drag:
            self.session.send_mouse_report(buttons=0)

    def reset_cursor(self, x: int = 0, y: int = 0) -> None:
        """仅更新逻辑光标，不移动手机上的物理指针。"""
        self.cursor_x = x
        self.cursor_y = y

    def home_top_left(self) -> None:
        """
        尽力将指针移到左上角（仅适用于边缘停止、不穿帮的设备）。

        多数 Android 手机在撞边后会环绕到对侧，此方法反而会导致失步，默认勿用。
        """
        steps_x = self.screen_width // 127 + 2
        steps_y = self.screen_height // 127 + 2
        for _ in range(steps_x):
            self._move_rel(-127, 0)
        for _ in range(steps_y):
            self._move_rel(0, -127)
        self.cursor_x = 0
        self.cursor_y = 0
        logger.info("指针已归位左上角")

    def _move_rel(self, dx: int, dy: int) -> None:
        remaining_x, remaining_y = dx, dy
        while remaining_x != 0 or remaining_y != 0:
            step_x = _clamp_step(remaining_x)
            step_y = _clamp_step(remaining_y)
            self.session.send_mouse_report(dx=step_x, dy=step_y)
            remaining_x -= step_x
            remaining_y -= step_y
            if self.step_delay_s > 0:
                time.sleep(self.step_delay_s)


def _clamp_step(delta: int) -> int:
    if delta > 127:
        return 127
    if delta < -127:
        return -127
    return delta
