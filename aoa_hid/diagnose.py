"""USB 设备打开诊断（区分驱动问题 vs 非 Android 设备）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import usb.core
import usb.util

from .constants import ACCESSORY_GET_PROTOCOL, REQ_TYPE_VENDOR_IN
from .protocol import _detach_kernel_driver
from .usb_backend import ensure_usb_backend, get_usb_backend


@dataclass
class OpenDiagnosis:
    vid_hex: str
    pid_hex: str
    found: bool
    opened: bool
    aoa_version: Optional[int] = None
    error_type: str = ""
    error_detail: str = ""
    fix_hint: str = ""

    @property
    def ok(self) -> bool:
        return self.opened and self.aoa_version is not None and self.aoa_version >= 1


def diagnose_device(vid: int, pid: int) -> OpenDiagnosis:
    """尝试打开设备并读取 AOA 协议版本，返回详细诊断。"""
    diag = OpenDiagnosis(
        vid_hex=f"{vid:04x}",
        pid_hex=f"{pid:04x}",
        found=False,
        opened=False,
    )
    backend = get_usb_backend() or ensure_usb_backend()
    dev = usb.core.find(idVendor=vid, idProduct=pid, backend=backend)
    if dev is None:
        diag.error_type = "not_found"
        diag.error_detail = "总线上找不到该 VID:PID（可能已拔线或刚切换模式）"
        diag.fix_hint = "重新插拔 USB 线后重试 python demo.py --list"
        return diag

    diag.found = True
    try:
        _detach_kernel_driver(dev)
        try:
            dev.set_configuration()
        except usb.core.USBError as exc:
            # 部分设备无配置仍可发控制传输，记录但不中断
            diag.error_detail = f"set_configuration: {exc}"

        raw = dev.ctrl_transfer(
            REQ_TYPE_VENDOR_IN,
            ACCESSORY_GET_PROTOCOL,
            0,
            0,
            2,
            1000,
        )
        version = int.from_bytes(bytes(raw), "little")
        diag.opened = True
        if version >= 1:
            diag.aoa_version = version
            diag.error_type = ""
            if version < 2:
                diag.fix_hint = "设备 AOA 版本 < 2，可能无法使用 HID 鼠标模式"
        else:
            diag.error_type = "no_aoa"
            diag.error_detail = f"GET_PROTOCOL 返回 {version}，不是 Android 手机"
            diag.fix_hint = "该 USB 设备可能不是手机，或当前 USB 模式不支持配件协议"
    except NotImplementedError as exc:
        diag.error_type = "driver"
        diag.error_detail = str(exc)
        diag.fix_hint = _winusb_hint(diag.vid_hex, diag.pid_hex)
    except usb.core.USBError as exc:
        diag.error_type = "usb_error"
        diag.error_detail = str(exc)
        err = str(exc).lower()
        if "access denied" in err or "insufficient" in err:
            diag.fix_hint = _winusb_hint(diag.vid_hex, diag.pid_hex)
        elif "busy" in err or "resource" in err:
            diag.fix_hint = (
                "设备被其他程序占用。关闭手机助手/相册同步，"
                "若有 adb 请执行 adb kill-server 后重试。"
            )
        else:
            diag.fix_hint = _winusb_hint(diag.vid_hex, diag.pid_hex)
    except Exception as exc:
        diag.error_type = "unknown"
        diag.error_detail = f"{type(exc).__name__}: {exc}"
        diag.fix_hint = _winusb_hint(diag.vid_hex, diag.pid_hex)
    finally:
        usb.util.dispose_resources(dev)

    if diag.opened and diag.aoa_version is None and not diag.error_type:
        diag.error_type = "no_aoa"
        diag.error_detail = "设备已打开但 GET_PROTOCOL 无效"
    return diag


def _winusb_hint(vid: str, pid: str) -> str:
    return (
        "Windows 需用 Zadig 为手机安装 WinUSB 驱动（替换默认 MTP 驱动）：\n"
        "  1. 下载 https://zadig.akeo.ie/\n"
        "  2. Options → 勾选 List All Devices\n"
        f"  3. 选中手机对应项（{vid}:{pid}，或含 MTP/ADB 的接口）\n"
        "  4. 右侧选 WinUSB → Replace Driver / 安装驱动\n"
        "  5. 重新插拔手机，再运行 python demo.py --scan"
    )


def format_diagnosis(diag: OpenDiagnosis) -> str:
    lines = [f"设备 {diag.vid_hex}:{diag.pid_hex}"]
    if not diag.found:
        lines.append(f"  状态: 未找到")
    elif diag.ok:
        lines.append(f"  状态: 正常，AOA v{diag.aoa_version}")
    elif diag.opened and diag.aoa_version is None:
        lines.append(f"  状态: 可打开，但不支持 AOA")
    else:
        lines.append(f"  状态: 无法完成检测 ({diag.error_type})")
    if diag.error_detail:
        lines.append(f"  详情: {diag.error_detail}")
    if diag.fix_hint:
        lines.append(f"  处理: {diag.fix_hint}")
    return "\n".join(lines)
