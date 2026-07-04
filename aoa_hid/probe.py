"""逐台探测 USB 设备，找出支持 AOA 且能 HID 控制的手机。"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable, Optional

import usb.core
import usb.util

from .constants import (
    AOA_PIDS,
    GOOGLE_VID,
    KNOWN_ANDROID_VIDS,
)
from .controller import PhoneController
from .diagnose import OpenDiagnosis, diagnose_device
from .protocol import AoaSession
from .usb_backend import ensure_usb_backend, get_usb_backend

logger = logging.getLogger(__name__)

# 探测时跳过的常见非手机设备（hub / 键鼠 / 摄像头 / 芯片组）
SKIP_PROBE_VIDS = {
    0x05E3,  # Genesys Logic hub
    0x046D,  # Logitech
    0x04F2,  # Chicony (摄像头等)
    0x8086,  # Intel
    0x8087,  # Intel wireless
    0x1D6B,  # Linux Foundation hub
}


@dataclass
class ProbeCandidate:
    vid: int
    pid: int
    vid_hex: str
    pid_hex: str
    serial: str
    product: str
    android_vid: bool


@dataclass
class ProbeResult:
    candidate: ProbeCandidate
    aoa_version: Optional[int] = None
    hid_ok: bool = False
    error: str = ""

    @property
    def label(self) -> str:
        extra = f" {self.candidate.product!r}" if self.candidate.product else ""
        serial = (
            f" serial={self.candidate.serial!r}"
            if self.candidate.serial
            else ""
        )
        return f"{self.candidate.vid_hex}:{self.candidate.pid_hex}{serial}{extra}"


def list_probe_candidates(android_only: bool = False) -> list[ProbeCandidate]:
    """列出待探测设备。默认包含全部非 hub 类设备；android_only 仅厂商 VID。"""
    backend = ensure_usb_backend()
    seen: set[tuple[int, int]] = set()
    out: list[ProbeCandidate] = []

    for dev in usb.core.find(find_all=True, backend=backend):
        try:
            vid = dev.idVendor
            pid = dev.idProduct
        except Exception:
            continue

        if vid == GOOGLE_VID and pid in AOA_PIDS:
            continue
        if vid in SKIP_PROBE_VIDS:
            continue
        if android_only and vid not in KNOWN_ANDROID_VIDS:
            continue

        key = (vid, pid)
        if key in seen:
            continue
        seen.add(key)

        serial = ""
        product = ""
        try:
            if dev.iSerialNumber:
                serial = usb.util.get_string(dev, dev.iSerialNumber) or ""
            if dev.iProduct:
                product = usb.util.get_string(dev, dev.iProduct) or ""
        except Exception:
            pass

        out.append(
            ProbeCandidate(
                vid=vid,
                pid=pid,
                vid_hex=f"{vid:04x}",
                pid_hex=f"{pid:04x}",
                serial=serial,
                product=product,
                android_vid=vid in KNOWN_ANDROID_VIDS,
            )
        )

    out.sort(key=lambda c: (not c.android_vid, c.vid, c.pid))
    return out


def read_aoa_protocol(vid: int, pid: int) -> Optional[int]:
    """轻量检测 AOA 版本；无法打开时返回 None。"""
    diag = diagnose_device(vid, pid)
    return diag.aoa_version if diag.ok or (diag.aoa_version and diag.aoa_version >= 1) else None


def read_aoa_protocol_detail(vid: int, pid: int) -> OpenDiagnosis:
    return diagnose_device(vid, pid)


def probe_hid(
    candidate: ProbeCandidate,
    settle_s: float = 2.5,
) -> ProbeResult:
    """对单台设备做完整连接并发送测试移动。"""
    result = ProbeResult(candidate=candidate)
    diag = diagnose_device(candidate.vid, candidate.pid)
    result.aoa_version = diag.aoa_version

    if not diag.found:
        result.error = diag.error_detail or "设备未找到"
        return result
    if not diag.opened or diag.aoa_version is None:
        result.error = diag.error_detail or "无法打开设备"
        if diag.fix_hint:
            result.error += f"\n{diag.fix_hint}"
        return result
    if result.aoa_version < 2:
        result.error = f"AOA 版本过低 ({result.aoa_version})，HID 需要 >=2"
        return result

    try:
        with AoaSession(switch_wait_s=settle_s) as session:
            session.connect(vid=candidate.vid, pid=candidate.pid)
            ctrl = PhoneController(session)
            ctrl.move_rel(40, 0)
            time.sleep(0.15)
            ctrl.move_rel(-40, 0)
            result.hid_ok = True
    except Exception as exc:
        result.error = str(exc)

    time.sleep(settle_s)
    return result


def run_interactive_probe(
    android_only: bool = False,
    on_confirm: Optional[Callable[[ProbeResult], bool]] = None,
) -> Optional[ProbeCandidate]:
    """
    逐台探测，连接成功后提示用户看手机屏幕确认。
    返回用户确认的手机；未找到则返回 None。
    """
    candidates = list_probe_candidates(android_only=android_only)
    if not candidates:
        print("没有可探测的 USB 设备。")
        return None

    print(f"共 {len(candidates)} 台候选设备，将依次尝试连接并发送测试移动。\n")
    print("请观察哪台设备的屏幕上出现鼠标指针移动。\n")

    for i, cand in enumerate(candidates, 1):
        tag = " [Android 厂商]" if cand.android_vid else ""
        print(f"[{i}/{len(candidates)}] 尝试 {cand.vid_hex}:{cand.pid_hex}{tag} …")

        result = probe_hid(cand)
        if not result.hid_ok:
            print(f"  [FAIL] {result.error}\n")
            continue

        print(f"  [OK] 已连接 (AOA v{result.aoa_version})，已发送左右测试移动")
        print("  >> 请看手机屏幕：是否出现鼠标指针并移动？")

        if on_confirm is not None:
            ok = on_confirm(result)
        else:
            while True:
                ans = input("  是你的手机吗？[y]是 / [n]否 / [q]退出: ").strip().lower()
                if ans in ("y", "yes", "是"):
                    ok = True
                    break
                if ans in ("n", "no", "否"):
                    ok = False
                    break
                if ans in ("q", "quit", "退出"):
                    return None
                print("  请输入 y / n / q")

        if ok:
            print(f"\n找到手机: {result.label}")
            print(
                f"后续连接命令: python demo.py --vid {cand.vid_hex} "
                f"--pid {cand.pid_hex} --demo tap"
            )
            return cand

        print("  继续尝试下一台…\n")

    print("已尝试全部候选设备，未确认到手机。")
    return None


@dataclass
class ScanReport:
    results: list[ProbeResult]
    any_aoa2: bool


def run_scan(android_only: bool = False) -> ScanReport:
    """仅扫描 AOA 协议支持（不切换配件模式），用于快速筛选。"""
    results: list[ProbeResult] = []
    any_aoa2 = False
    for cand in list_probe_candidates(android_only=android_only):
        diag = diagnose_device(cand.vid, cand.pid)
        if diag.aoa_version and diag.aoa_version >= 2:
            any_aoa2 = True
        err = ""
        if diag.ok:
            err = ""
        elif diag.error_type == "driver":
            err = "无法打开（需 WinUSB 驱动，见 --diagnose）"
        elif diag.error_type == "usb_error":
            err = f"USB 错误: {diag.error_detail}"
        elif diag.error_type == "no_aoa":
            err = "不是 Android / 不支持 AOA"
        else:
            err = diag.error_detail or "检测失败"
        results.append(
            ProbeResult(
                candidate=cand,
                aoa_version=diag.aoa_version,
                hid_ok=False,
                error=err,
            )
        )
    return ScanReport(results=results, any_aoa2=any_aoa2)
