"""
Windows USB 驱动自动安装（Zadig / libwdi 自动化入口）。

安装顺序：
  1. wdi-simple（libwdi，与 Zadig 相同能力，可强制替换 MTP 驱动）
  2. pnputil + WinUSB INF（备用）
"""

from __future__ import annotations

import ctypes
import logging
import platform
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .constants import AOA_PIDS, GOOGLE_VID
from .device_guard import DeviceProfile, UnsafeDeviceError, format_profile, validate_install_target
from .diagnose import diagnose_device
from .driver_wdi import download_wdi_simple, install_winusb_wdi

logger = logging.getLogger(__name__)

LIBUSB_DEVICE_INTERFACE_GUID = "{E6F5B0C4-0BEF-435E-9AD4-8F99E7FCEC36}"


@dataclass
class DriverInstallResult:
    success: bool
    message: str
    elevated: bool = False


@dataclass
class InstallReport:
    success: bool
    message: str
    method: str = ""
    elevated: bool = False


def is_windows() -> bool:
    return platform.system() == "Windows"


def is_admin() -> bool:
    if not is_windows():
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(extra_args: list[str] | None = None) -> DriverInstallResult:
    if not is_windows():
        return DriverInstallResult(False, "仅 Windows 支持自动安装 WinUSB")

    argv = extra_args if extra_args is not None else sys.argv[1:]
    params = " ".join(f'"{a}"' if " " in a else a for a in argv)
    executable = sys.executable
    script = Path(sys.argv[0]).resolve()
    if script.suffix.lower() in (".py", ".pyw"):
        cmd = f'"{script}" {params}'.strip()
    else:
        cmd = params

    logger.info("请求管理员权限…")
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", executable, cmd, None, 1,
    )
    if rc <= 32:
        return DriverInstallResult(
            False,
            f"UAC 提权失败 (ShellExecute={rc})。请右键「以管理员身份运行」终端。",
        )
    return DriverInstallResult(True, "已启动提权进程，请在 UAC 窗口点「是」", elevated=True)


def build_winusb_inf(vid: int, pid: int, device_name: str = "Android AOA WinUSB") -> str:
    vid_s = f"{vid:04X}"
    pid_s = f"{pid:04X}"
    hw_id = f"USB\\VID_{vid_s}&PID_{pid_s}"
    return f"""[Version]
Signature   = "$WINDOWS NT$"
Class       = USBDevice
ClassGuid   = {{88BAE032-5A81-49f0-BC3D-A4FF138216D6}}
Provider    = %ManufacturerName%
DriverVer   = 06/01/2024,1.0.0.0

[Manufacturer]
%ManufacturerName% = Standard,NTamd64

[Standard.NTamd64]
%DeviceName% = USB_Install, {hw_id}

[USB_Install]
Include = winusb.inf
Needs   = WINUSB.NT

[USB_Install.Services]
Include = winusb.inf
Needs   = WINUSB.NT.Services

[USB_Install.HW]
AddReg = Dev_AddReg

[Dev_AddReg]
HKR,,DeviceInterfaceGUIDs,0x10000,"{LIBUSB_DEVICE_INTERFACE_GUID}"

[Strings]
ManufacturerName = "gov-edf-agent"
DeviceName = "{device_name}"
"""


def _run_pnputil(inf_path: Path) -> tuple[int, str]:
    proc = subprocess.run(
        ["pnputil", "/add-driver", str(inf_path), "/install"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out.strip()


def zadig_manual_steps(vid: int, pid: int) -> str:
    return (
        "Zadig 手工步骤（自动安装失败时）：\n"
        "  1. https://zadig.akeo.ie/\n"
        "  2. Options → List All Devices\n"
        f"  3. 选择 {vid:04x}:{pid:04x} 或手机名称（含 MTP 的接口）\n"
        "  4. 驱动选 WinUSB → Replace Driver\n"
        "  5. 重新插拔手机"
    )


def _driver_targets(phone_vid: int, phone_pid: int) -> list[tuple[int, int, str]]:
    """手机正常模式 + AOA 切换后的 18d1:2d00 等 PID 均需 WinUSB。"""
    targets: list[tuple[int, int, str]] = [
        (phone_vid, phone_pid, "Android Phone"),
    ]
    seen = {(phone_vid, phone_pid)}
    for pid in AOA_PIDS:
        key = (GOOGLE_VID, pid)
        if key not in seen:
            targets.append((GOOGLE_VID, pid, "Android AOA Accessory"))
            seen.add(key)
    return targets


def install_driver(
    vid: int,
    pid: int,
    *,
    allow_elevate: bool = True,
    verify: bool = True,
    force: bool = False,
    confirmed: bool = False,
) -> InstallReport:
    """自动安装 WinUSB（等同 Zadig Replace Driver）。"""
    if not is_windows():
        return InstallReport(False, "仅 Windows 支持自动安装 WinUSB")

    try:
        profile = validate_install_target(vid, pid, force=force)
    except UnsafeDeviceError as exc:
        return InstallReport(False, str(exc) + "\n\n" + format_profile(exc.profile))

    if not confirmed and not force:
        return InstallReport(
            False,
            "安装前请确认目标设备：\n"
            + format_profile(profile)
            + "\n\n确认后请加参数: --install-driver --yes",
            method="need_confirm",
        )

    if not is_admin():
        if allow_elevate:
            r = relaunch_as_admin([
                "--install-driver",
                "--vid", f"{vid:04x}",
                "--pid", f"{pid:04x}",
                "--yes",
            ] + (["--force"] if force else []))
            return InstallReport(r.success, r.message, elevated=r.elevated)
        return InstallReport(False, "需要管理员权限。请以管理员运行终端。")

    lines: list[str] = [f"已校验目标: {profile.label}", ""]
    all_ok = True
    for t_vid, t_pid, name in _driver_targets(vid, pid):
        logger.info("安装 WinUSB: %04x:%04x (%s)", t_vid, t_pid, name)
        wdi = install_winusb_wdi(t_vid, t_pid, device_name=name)
        if wdi.success:
            lines.append(f"[OK] {t_vid:04x}:{t_pid} - {wdi.message.split(chr(10))[0]}")
        else:
            all_ok = False
            lines.append(f"[FAIL] {t_vid:04x}:{t_pid} - {wdi.message.split(chr(10))[0]}")

    msg = "\n".join(lines) + "\n\n请重新插拔 USB 线后运行: python demo.py --diagnose"

    if verify:
        time.sleep(1)
        diag = diagnose_device(vid, pid)
        if diag.ok:
            msg += f"\n\n手机模式验证: AOA v{diag.aoa_version}"
        else:
            msg += f"\n\n手机模式验证未通过: {diag.error_detail}"

    if not all_ok:
        return InstallReport(False, msg + "\n\n" + zadig_manual_steps(vid, pid), method="wdi-simple")

    return InstallReport(True, msg, method="wdi-simple")


def ensure_wdi_tool(download: bool = True) -> str:
    if download:
        return str(download_wdi_simple())
    from .driver_wdi import locate_wdi_simple
    path = locate_wdi_simple()
    if path is None:
        raise FileNotFoundError("未找到 wdi-simple.exe，请先运行 --fetch-wdi")
    return str(path)


install_winusb = install_driver
