"""安装 WinUSB 前校验目标 USB 设备是否为 Android 手机。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .constants import AOA_PIDS, GOOGLE_VID, KNOWN_ANDROID_VIDS
from .diagnose import diagnose_device
from .probe import SKIP_PROBE_VIDS

# 产品名含以下关键词时更可能是手机（辅助判断，非硬性）
PHONE_PRODUCT_HINTS = (
    "android", "phone", "mobile", "mtp", "adb",
    "vivo", "oppo", "realme", "oneplus", "xiaomi", "redmi",
    "huawei", "honor", "samsung", "pixel", "meizu",
)


@dataclass
class DeviceProfile:
    vid: int
    pid: int
    vid_hex: str
    pid_hex: str
    serial: str
    product: str
    manufacturer: str
    on_bus: bool
    aoa_version: Optional[int]
    is_skip_vid: bool
    is_android_vid: bool
    is_aoa_mode: bool
    product_looks_like_phone: bool

    @property
    def label(self) -> str:
        parts = [f"{self.vid_hex}:{self.pid_hex}"]
        if self.product:
            parts.append(repr(self.product))
        if self.serial:
            parts.append(f"serial={self.serial!r}")
        return " ".join(parts)

    @property
    def safe_for_winusb_install(self) -> bool:
        """是否建议对该 VID:PID 安装 WinUSB。"""
        if self.is_skip_vid:
            return False
        if self.is_aoa_mode:
            return True
        if not self.on_bus:
            return False
        if self.aoa_version is not None and self.aoa_version >= 1:
            return True
        if self.is_android_vid and self.product_looks_like_phone:
            return True
        return False

    def rejection_reason(self) -> str:
        if self.is_skip_vid:
            return f"VID {self.vid_hex} 在保护列表中（hub/键鼠/摄像头等），拒绝安装"
        if not self.on_bus:
            return "设备未连接，无法确认身份；请插上手机后再安装"
        if self.aoa_version is not None and self.aoa_version < 1:
            return "不支持 AOA，可能不是 Android 手机"
        if self.opened_but_not_android():
            return "已连接但不支持 AOA 协议，可能不是手机"
        if not self.is_android_vid and not self.is_aoa_mode:
            return (
                f"VID {self.vid_hex} 不在已知 Android 厂商列表中；"
                "若确认是手机请使用 --force"
            )
        return "无法确认该设备为 Android 手机"

    def opened_but_not_android(self) -> bool:
        return self.on_bus and self.aoa_version is None and not self.is_aoa_mode


def _read_usb_strings(vid: int, pid: int) -> tuple[bool, str, str, str]:
    import usb.core
    import usb.util

    from .usb_backend import get_usb_backend, ensure_usb_backend

    backend = get_usb_backend() or ensure_usb_backend()
    dev = usb.core.find(idVendor=vid, idProduct=pid, backend=backend)
    if dev is None:
        return False, "", "", ""
    serial = product = manufacturer = ""
    try:
        if dev.iSerialNumber:
            serial = usb.util.get_string(dev, dev.iSerialNumber) or ""
        if dev.iProduct:
            product = usb.util.get_string(dev, dev.iProduct) or ""
        if dev.iManufacturer:
            manufacturer = usb.util.get_string(dev, dev.iManufacturer) or ""
    except Exception:
        pass
    finally:
        usb.util.dispose_resources(dev)
    return True, serial, product, manufacturer


def inspect_device(vid: int, pid: int) -> DeviceProfile:
    """读取设备信息并判断是否像 Android 手机。"""
    on_bus, serial, product, manufacturer = _read_usb_strings(vid, pid)
    diag = diagnose_device(vid, pid) if on_bus else None
    aoa_version = diag.aoa_version if diag and diag.opened else None
    if diag and diag.ok:
        aoa_version = diag.aoa_version

    text = f"{product} {manufacturer}".lower()
    looks_phone = any(h in text for h in PHONE_PRODUCT_HINTS)

    return DeviceProfile(
        vid=vid,
        pid=pid,
        vid_hex=f"{vid:04x}",
        pid_hex=f"{pid:04x}",
        serial=serial,
        product=product,
        manufacturer=manufacturer,
        on_bus=on_bus,
        aoa_version=aoa_version,
        is_skip_vid=vid in SKIP_PROBE_VIDS,
        is_android_vid=vid in KNOWN_ANDROID_VIDS,
        is_aoa_mode=vid == GOOGLE_VID and pid in AOA_PIDS,
        product_looks_like_phone=looks_phone,
    )


class UnsafeDeviceError(RuntimeError):
    """目标设备未通过安全校验。"""

    def __init__(self, profile: DeviceProfile, message: str) -> None:
        self.profile = profile
        super().__init__(message)


def validate_install_target(
    vid: int,
    pid: int,
    *,
    force: bool = False,
) -> DeviceProfile:
    """
    安装 WinUSB 前校验。通过条件（满足其一）：
    - GET_PROTOCOL 返回 AOA >= 1
    - 已是 18d1:2d00 配件模式
    - 已知 Android VID + 产品名像手机

    force=True 时仅拒绝 SKIP_PROBE_VIDS 中的设备。
    """
    profile = inspect_device(vid, pid)
    if profile.is_skip_vid:
        raise UnsafeDeviceError(
            profile,
            f"拒绝安装：{profile.rejection_reason()}",
        )
    if force:
        if not profile.on_bus:
            raise UnsafeDeviceError(
                profile,
                "设备未连接。force 模式也需插上目标手机以确认 VID:PID。",
            )
        return profile
    if profile.safe_for_winusb_install:
        return profile
    raise UnsafeDeviceError(
        profile,
        f"拒绝安装：{profile.rejection_reason()}",
    )


def format_profile(profile: DeviceProfile) -> str:
    lines = [
        f"设备: {profile.label}",
        f"  制造商 VID 已知: {'是' if profile.is_android_vid else '否'}",
        f"  AOA 协议: {profile.aoa_version if profile.aoa_version else '未检测到'}",
        f"  产品名像手机: {'是' if profile.product_looks_like_phone else '否'}",
    ]
    return "\n".join(lines)
