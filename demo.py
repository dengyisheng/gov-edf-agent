#!/usr/bin/env python3
"""
AOAv2 + pyusb 最小可运行原型 — 演示入口。

用法:
  python demo.py --list
  python demo.py --probe              # 逐台连接，靠屏幕确认找手机
  python demo.py --scan               # 快速扫描哪台支持 AOA（不切换模式）
  python demo.py --diagnose
  python demo.py --install-driver --vid 2d95 --pid 6014  # 自动 Zadig/WinUSB
  python demo.py --vid 2d95 --pid 6012 --tap 540,1200
  python demo.py --vid 2d95 --pid 6012 --move 300,800
  python demo.py --vid 2d95 --pid 6012 --center --demo circle --slow
  python demo.py --vid 2d95 --pid 6012 --goto 540,1200 --tap 300,800
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
import time

from aoa_hid import AoaSession, PhoneController, run_interactive_probe, run_scan
from aoa_hid.cursor_store import clear as clear_cursor, load as load_cursor, save as save_cursor
from aoa_hid.diagnose import diagnose_device, format_diagnosis
from aoa_hid.probe import list_probe_candidates


def kill_adb_server() -> None:
    """Windows 上 adb 会占用 USB 设备，与 AOA 冲突（scrcpy OTG 同样处理）。"""
    try:
        subprocess.run(
            ["adb", "kill-server"],
            check=False,
            capture_output=True,
            timeout=5,
        )
        logging.info("已执行 adb kill-server")
    except FileNotFoundError:
        logging.debug("未找到 adb，跳过 kill-server")
    except subprocess.TimeoutExpired:
        logging.warning("adb kill-server 超时")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AOAv2 HID 手机控制原型")
    parser.add_argument("--list", action="store_true", help="列出 USB 设备")
    parser.add_argument(
        "--probe",
        action="store_true",
        help="逐台尝试连接并移动鼠标，交互确认哪台是手机",
    )
    parser.add_argument(
        "--scan",
        action="store_true",
        help="快速扫描各设备是否支持 AOA（不进入配件模式）",
    )
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="诊断手机 USB 能否被 libusb 打开（驱动问题排查）",
    )
    parser.add_argument(
        "--android-only",
        action="store_true",
        help="与 --probe/--scan 联用，只测常见 Android 厂商 VID",
    )
    parser.add_argument(
        "--install-driver",
        action="store_true",
        help="(Windows) 自动安装 WinUSB（需 --yes 确认目标为手机）",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="与 --install-driver 联用，确认对指定设备安装 WinUSB",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="跳过 Android VID 校验（仍拒绝 hub/摄像头等保护列表设备）",
    )
    parser.add_argument(
        "--fetch-wdi",
        action="store_true",
        help="下载 wdi-simple.exe（Zadig 同款命令行工具）",
    )
    parser.add_argument("--serial", help="USB 序列号（多设备时可选）")
    parser.add_argument("--vid", type=lambda x: int(x, 16), help="厂商 ID，如 2d95")
    parser.add_argument("--pid", type=lambda x: int(x, 16), help="产品 ID")
    parser.add_argument(
        "--demo",
        choices=("tap", "swipe", "circle", "gestures"),
        default="tap",
        help="演示动作（gestures=慢速上下左右+多次滑动）",
    )
    parser.add_argument("--slow", action="store_true", help="放慢移动与滑动速度")
    parser.add_argument(
        "--cursor",
        metavar="X,Y",
        help="仅设置逻辑光标起点（不移动物理指针），如 540,1200",
    )
    parser.add_argument(
        "--goto",
        metavar="X,Y",
        help="测试开始时物理移动指针到指定坐标，如 540,1200",
    )
    parser.add_argument(
        "--center",
        action="store_true",
        help="测试开始时物理移动指针到屏幕中心",
    )
    parser.add_argument(
        "--reset-cursor",
        action="store_true",
        help="清除已保存的指针位置并假定在屏幕中心（请先拔插 USB）",
    )
    parser.add_argument("--tap", metavar="X,Y", help="在指定坐标点击，如 540,1200")
    parser.add_argument("--move", metavar="X,Y", help="移动指针到指定坐标")
    parser.add_argument("--move-rel", metavar="DX,DY", help="相对移动，如 100,-50")
    parser.add_argument(
        "--swipe",
        metavar="X1,Y1,X2,Y2",
        help="滑动，如 540,1800,540,600",
    )
    parser.add_argument("--width", type=int, default=1080, help="逻辑屏宽")
    parser.add_argument("--height", type=int, default=2400, help="逻辑屏高")
    parser.add_argument(
        "--radius",
        type=int,
        default=0,
        help="画圆半径（像素，0=自动取屏幕短边的 18%%）",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser.parse_args()


def _parse_xy(text: str, name: str = "坐标") -> tuple[int, int]:
    """解析 '540,1200' 或 '540 1200'。"""
    sep = "," if "," in text else " "
    parts = text.replace(",", " ").split()
    if len(parts) != 2:
        raise ValueError(f"{name} 格式应为 X,Y，例如 540,1200")
    return int(parts[0]), int(parts[1])


def _parse_swipe(text: str) -> tuple[int, int, int, int]:
    parts = text.replace(",", " ").split()
    if len(parts) != 4:
        raise ValueError("滑动格式应为 X1,Y1,X2,Y2，例如 540,1800,540,600")
    return int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])


def _has_custom_action(args: argparse.Namespace) -> bool:
    return bool(args.tap or args.move or args.move_rel or args.swipe)


def _init_cursor(
    ctrl: PhoneController,
    session: AoaSession,
    args: argparse.Namespace,
) -> str:
    """根据会话状态恢复逻辑光标，使其与物理指针对齐。"""
    serial = args.serial or session.device_serial or "default"
    cx, cy = args.width // 2, args.height // 2

    if args.reset_cursor:
        clear_cursor(serial)
        if args.cursor:
            cx, cy = _parse_xy(args.cursor, "光标")
        ctrl.reset_cursor(cx, cy)
        logging.info(
            "已重置逻辑光标为 (%d, %d)；请确认刚拔插过 USB",
            cx,
            cy,
        )
    elif args.cursor:
        x, y = _parse_xy(args.cursor, "光标")
        ctrl.reset_cursor(x, y)
        logging.info("逻辑光标设为 (%d, %d)", x, y)
    elif session.fresh_aoa_switch:
        ctrl.reset_cursor(cx, cy)
        logging.info("新 AOA 切换，假设指针在屏幕中心 (%d, %d)", cx, cy)
    else:
        saved = load_cursor(serial, args.width, args.height)
        if saved:
            ctrl.reset_cursor(*saved)
            logging.info("恢复上次指针位置 (%d, %d)", *saved)
        else:
            ctrl.reset_cursor(cx, cy)
            logging.info("无历史记录，假设指针在屏幕中心 (%d, %d)", cx, cy)
    return serial


def _goto_start(ctrl: PhoneController, args: argparse.Namespace) -> None:
    """测试开始前将物理指针移动到指定坐标。"""
    if args.center:
        x, y = args.width // 2, args.height // 2
        logging.info("移动指针到屏幕中心 (%d, %d)", x, y)
        ctrl.move_to(x, y)
    elif args.goto:
        x, y = _parse_xy(args.goto, "移动目标")
        logging.info("移动指针到 (%d, %d)", x, y)
        ctrl.move_to(x, y)


def run_custom_action(ctrl: PhoneController, args: argparse.Namespace) -> None:
    """执行命令行指定的点击/移动/滑动。"""
    if args.slow:
        ctrl.step_delay_s = 0.02

    dur = 1.2 if args.slow else 0.5
    steps = 40 if args.slow else 20

    if args.tap:
        x, y = _parse_xy(args.tap, "点击")
        logging.info("点击 (%d, %d)", x, y)
        ctrl.tap(x, y)
    elif args.move:
        x, y = _parse_xy(args.move, "移动")
        logging.info("移动到 (%d, %d)", x, y)
        ctrl.move_to(x, y)
    elif args.move_rel:
        dx, dy = _parse_xy(args.move_rel, "相对移动")
        logging.info("相对移动 (%d, %d)", dx, dy)
        ctrl.move_rel(dx, dy)
    elif args.swipe:
        x1, y1, x2, y2 = _parse_swipe(args.swipe)
        logging.info("滑动 (%d,%d) -> (%d,%d)", x1, y1, x2, y2)
        ctrl.swipe(x1, y1, x2, y2, duration_s=dur, steps=steps)


def _default_circle_radius(width: int, height: int) -> int:
    return max(80, int(min(width, height) * 0.18))


def run_demo(ctrl: PhoneController, name: str, *, slow: bool = False, radius: int = 0) -> None:
    w, h = ctrl.screen_width, ctrl.screen_height
    cx, cy = w // 2, h // 2
    if slow:
        ctrl.step_delay_s = 0.02

    if name == "tap":
        logging.info("演示: 屏幕中央点击 (%d, %d)", cx, cy)
        ctrl.tap(cx, cy)
    elif name == "swipe":
        logging.info("演示: 上滑 (%d,%d) -> (%d,%d)", cx, int(h * 0.75), cx, int(h * 0.25))
        dur = 1.2 if slow else 0.5
        ctrl.swipe(cx, int(h * 0.75), cx, int(h * 0.25), duration_s=dur, steps=40 if slow else 20)
    elif name == "circle":
        r = radius or _default_circle_radius(w, h)
        dur = 3.0 if slow else 1.5
        steps = 90 if slow else 60
        logging.info(
            "演示: 屏幕中心画圆 圆心(%d,%d) 半径=%d 步数=%d",
            cx,
            cy,
            r,
            steps,
        )
        ctrl.draw_circle(cx, cy, r, duration_s=dur, steps=steps)
    elif name == "gestures":
        _run_gestures_demo(ctrl, w, h, slow=slow)


def _pause(seconds: float) -> None:
    time.sleep(seconds)


def _run_gestures_demo(ctrl: PhoneController, w: int, h: int, *, slow: bool) -> None:
    """慢速：上下左右移动 + 多次滑动，便于肉眼观察。"""
    cx, cy = w // 2, h // 2
    step = 280 if slow else 150
    move_pause = 0.8 if slow else 0.3
    swipe_dur = 1.5 if slow else 0.6
    swipe_steps = 50 if slow else 25
    between = 1.0 if slow else 0.4

    # main() 已在会话开始时 sync_pointer 到屏幕中心，此处直接相对移动
    logging.info("=== 1/2 四方向移动（观察鼠标指针）===")

    moves = [
        ("右移", step, 0),
        ("下移", 0, step),
        ("左移", -step, 0),
        ("上移", 0, -step),
        ("右移", step, 0),
        ("下移", 0, step),
    ]
    for label, dx, dy in moves:
        logging.info("  %s %d px", label, abs(dx or dy))
        ctrl.move_rel(dx, dy)
        _pause(move_pause)

    margin_x = int(w * 0.2)
    margin_y = int(h * 0.2)
    x_lo, x_hi = margin_x, w - margin_x
    y_lo, y_hi = margin_y, h - margin_y

    swipes = [
        ("上滑", cx, int(y_hi * 0.95), cx, int(y_lo * 1.05)),
        ("下滑", cx, int(y_lo * 1.05), cx, int(y_hi * 0.95)),
        ("左滑", int(x_hi * 0.95), cy, int(x_lo * 1.05), cy),
        ("右滑", int(x_lo * 1.05), cy, int(x_hi * 0.95), cy),
        ("上滑", cx, int(y_hi * 0.9), cx, int(y_lo * 1.1)),
    ]

    logging.info("=== 2/2 五次滑动 ===")
    for i, (label, x1, y1, x2, y2) in enumerate(swipes, 1):
        logging.info("  [%d/5] %s (%d,%d) -> (%d,%d)", i, label, x1, y1, x2, y2)
        ctrl.swipe(x1, y1, x2, y2, duration_s=swipe_dur, steps=swipe_steps)
        _pause(between)

    logging.info("手势演示结束")


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )

    if args.list:
        for row in AoaSession.list_devices():
            tag = " [AOA]" if row["aoa"] else ""
            print(
                f"{row['vid']}:{row['pid']}  serial={row['serial']!r}  "
                f"{row['product']!r}{tag}"
            )
        return 0

    if args.scan:
        kill_adb_server()
        print("快速 AOA 扫描（不切换配件模式）:\n")
        report = run_scan(android_only=args.android_only)
        for r in report.results:
            if r.aoa_version:
                print(f"  [OK] {r.label} -> AOA v{r.aoa_version}")
            else:
                print(f"  [--] {r.label} -> {r.error}")
        if report.any_aoa2:
            print("\n可继续: python demo.py --probe")
        else:
            print("\n尚无设备通过检测。请先: python demo.py --install-driver --vid <vid> --pid <pid>")
        return 0

    if args.install_driver:
        if args.vid is None or args.pid is None:
            cands = list_probe_candidates(android_only=True)
            if len(cands) == 1:
                args.vid, args.pid = cands[0].vid, cands[0].pid
                print(f"自动选择设备 {cands[0].vid_hex}:{cands[0].pid_hex}")
            else:
                print("请指定 --vid 和 --pid，例如:")
                print("  python demo.py --install-driver --vid 2d95 --pid 6014")
                return 1
        from aoa_hid.driver_win import install_driver

        result = install_driver(
            args.vid,
            args.pid,
            force=args.force,
            confirmed=args.yes,
        )
        print(result.message)
        if result.elevated:
            return 0
        return 0 if result.success else 1

    if args.fetch_wdi:
        from aoa_hid.driver_win import ensure_wdi_tool
        path = ensure_wdi_tool(download=True)
        print(f"wdi-simple 已就绪: {path}")
        return 0

    if args.diagnose:
        print("USB 打开诊断:\n")
        if args.vid is not None and args.pid is not None:
            targets = [(args.vid, args.pid)]
        else:
            cands = list_probe_candidates(android_only=True)
            if not cands:
                cands = list_probe_candidates(android_only=False)
            targets = [(c.vid, c.pid) for c in cands]
        if not targets:
            print("未找到可诊断的 USB 设备")
            return 1
        for vid, pid in targets:
            print(format_diagnosis(diagnose_device(vid, pid)))
            print()
        return 0

    kill_adb_server()

    if args.probe:
        found = run_interactive_probe(android_only=args.android_only)
        return 0 if found else 1

    try:
        with AoaSession() as session:
            session.connect(vid=args.vid, pid=args.pid, serial=args.serial)
            ctrl = PhoneController(
                session=session,
                screen_width=args.width,
                screen_height=args.height,
            )
            serial = _init_cursor(ctrl, session, args)
            _goto_start(ctrl, args)
            if _has_custom_action(args):
                run_custom_action(ctrl, args)
            else:
                run_demo(
                    ctrl,
                    args.demo,
                    slow=args.slow or args.demo == "gestures",
                    radius=args.radius,
                )
            save_cursor(
                serial,
                ctrl.cursor_x,
                ctrl.cursor_y,
                args.width,
                args.height,
            )
    except Exception as exc:
        logging.error("%s", exc)
        if args.verbose:
            raise
        return 1

    logging.info("完成。若无反应请检查驱动/OTG/厂商限制。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
