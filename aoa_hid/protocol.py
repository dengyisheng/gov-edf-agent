"""AOA 模式切换与 HID 注册/事件发送。"""

from __future__ import annotations

import logging
import time
from typing import Iterable, Optional

import usb.core
import usb.util

from .usb_backend import ensure_usb_backend, get_usb_backend
from .constants import (
    ACCESSORY_GET_PROTOCOL,
    ACCESSORY_REGISTER_HID,
    ACCESSORY_SEND_HID_EVENT,
    ACCESSORY_SEND_STRING,
    ACCESSORY_SET_HID_REPORT_DESC,
    ACCESSORY_START,
    ACCESSORY_UNREGISTER_HID,
    AOA_PIDS,
    DEFAULT_TIMEOUT_MS,
    GOOGLE_VID,
    HID_ID_MOUSE,
    KNOWN_ANDROID_VIDS,
    MOUSE_REPORT_DESCRIPTOR,
    REQ_TYPE_VENDOR_IN,
    REQ_TYPE_VENDOR_OUT,
    STRING_DESCRIPTION,
    STRING_MANUFACTURER,
    STRING_MODEL,
    STRING_SERIAL,
    STRING_URI,
    STRING_VERSION,
)

logger = logging.getLogger(__name__)


class AoaError(RuntimeError):
    """AOA 协议错误。"""


def _to_signed_byte(value: int) -> int:
    value = max(-127, min(127, value))
    return value & 0xFF


class AoaSession:
    """管理 USB 连接：切换 AOA 配件模式 → 注册 HID 鼠标 → 发送事件。"""

    def __init__(
        self,
        manufacturer: str = "gov-edf-agent",
        model: str = "AOA-HID-Mouse",
        description: str = "Python AOAv2 HID prototype",
        version: str = "1.0",
        uri: str = "https://github.com/",
        serial: str = "0001",
        switch_wait_s: float = 8.0,
        post_register_wait_s: float = 0.1,
    ) -> None:
        self._identity = {
            STRING_MANUFACTURER: manufacturer,
            STRING_MODEL: model,
            STRING_DESCRIPTION: description,
            STRING_VERSION: version,
            STRING_URI: uri,
            STRING_SERIAL: serial,
        }
        self._switch_wait_s = switch_wait_s
        self._post_register_wait_s = post_register_wait_s
        self._device: Optional[usb.core.Device] = None
        self._hid_registered = False
        self.fresh_aoa_switch = False

    # ------------------------------------------------------------------ USB 发现

    @staticmethod
    def list_devices() -> list[dict]:
        """枚举可能的目标设备，便于 --list 调试。"""
        backend = ensure_usb_backend()
        rows: list[dict] = []
        for dev in usb.core.find(find_all=True, backend=backend):
            try:
                vid = dev.idVendor
                pid = dev.idProduct
            except Exception:
                continue
            serial = ""
            product = ""
            try:
                if dev.iSerialNumber:
                    serial = usb.util.get_string(dev, dev.iSerialNumber) or ""
                if dev.iProduct:
                    product = usb.util.get_string(dev, dev.iProduct) or ""
            except Exception:
                # 无权限或未安装 WinUSB 驱动时无法读取字符串，VID/PID 仍可用
                pass
            rows.append({
                "vid": f"{vid:04x}",
                "pid": f"{pid:04x}",
                "serial": serial,
                "product": product,
                "aoa": vid == GOOGLE_VID and pid in AOA_PIDS,
            })
        return rows

    def connect(
        self,
        vid: Optional[int] = None,
        pid: Optional[int] = None,
        serial: Optional[str] = None,
    ) -> None:
        """
        连接手机并进入 AOA 配件模式，注册 HID 鼠标。

        :param vid: 未切换模式时的厂商 ID（可选，如 0x04e8）
        :param pid: 未切换模式时的产品 ID（可选）
        :param serial: USB 序列号（多设备时推荐指定）
        """
        self.fresh_aoa_switch = False
        dev = self._find_aoa_device(serial)
        if dev is None:
            dev = self._find_android_device(vid, pid, serial)
            if dev is None:
                raise AoaError(
                    "未找到 Android 设备。请确认 USB 已连接、驱动已安装，"
                    "或使用 --vid/--pid/--serial 指定设备。"
                )
            self._switch_to_accessory_mode(dev)
            usb.util.dispose_resources(dev)
            time.sleep(0.5)
            dev = self._wait_aoa_device(serial)
            if dev is None:
                raise AoaError(
                    f"已发送 AOA 切换命令，但 {self._switch_wait_s}s 内未检测到 "
                    f"{GOOGLE_VID:04x}:{AOA_PIDS[0]:04x} 配件设备。\n"
                    "请运行: python demo.py --install-driver --vid <vid> --pid <pid>\n"
                    "（会同时为 18d1:2d00 配件模式安装 WinUSB）"
                )
            self.fresh_aoa_switch = True

        self._device = dev
        self._open_device(dev)
        self._register_mouse_hid()
        logger.info(
            "AOA HID 鼠标已就绪 (%04x:%04x)",
            dev.idVendor,
            dev.idProduct,
        )

    @property
    def device_serial(self) -> str:
        if self._device is None:
            return ""
        return _read_serial(self._device)

    def close(self) -> None:
        if self._device is None:
            return
        if self._hid_registered:
            try:
                self._ctrl_out(ACCESSORY_UNREGISTER_HID, HID_ID_MOUSE, 0, b"")
            except usb.core.USBError as exc:
                logger.warning("注销 HID 失败: %s", exc)
        usb.util.dispose_resources(self._device)
        self._device = None
        self._hid_registered = False

    def __enter__(self) -> "AoaSession":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    # ------------------------------------------------------------------ HID 事件

    def send_mouse_report(
        self,
        buttons: int = 0,
        dx: int = 0,
        dy: int = 0,
        wheel: int = 0,
        hscroll: int = 0,
    ) -> None:
        """发送 5 字节相对鼠标 HID 报告（与 scrcpy hid_mouse.c 一致）。"""
        if self._device is None:
            raise AoaError("未连接设备，请先调用 connect()")
        report = bytes([
            buttons & 0xFF,
            _to_signed_byte(dx),
            _to_signed_byte(dy),
            _to_signed_byte(wheel),
            _to_signed_byte(hscroll),
        ])
        self._ctrl_out(
            ACCESSORY_SEND_HID_EVENT,
            HID_ID_MOUSE,
            0,
            report,
        )

    # ------------------------------------------------------------------ 内部实现

    def _open_device(self, dev: usb.core.Device) -> None:
        try:
            dev.set_configuration()
        except usb.core.USBError as exc:
            logger.debug("set_configuration: %s", exc)
        _detach_kernel_driver(dev)

    def _ctrl_out(self, request: int, value: int, index: int, data: bytes) -> None:
        assert self._device is not None
        payload = data if data else b""
        ret = self._device.ctrl_transfer(
            REQ_TYPE_VENDOR_OUT,
            request,
            value,
            index,
            payload,
            DEFAULT_TIMEOUT_MS,
        )
        if ret < 0:
            raise AoaError(f"控制传输失败 request={request} ret={ret}")

    def _ctrl_in(self, request: int, length: int) -> bytes:
        assert self._device is not None
        data = self._device.ctrl_transfer(
            REQ_TYPE_VENDOR_IN,
            request,
            0,
            0,
            length,
            DEFAULT_TIMEOUT_MS,
        )
        return bytes(data)

    def _register_mouse_hid(self) -> None:
        desc = MOUSE_REPORT_DESCRIPTOR
        self._ctrl_out(ACCESSORY_REGISTER_HID, HID_ID_MOUSE, len(desc), b"")
        self._set_hid_report_descriptor(desc)
        time.sleep(self._post_register_wait_s)
        self._hid_registered = True

    def _set_hid_report_descriptor(self, descriptor: bytes) -> None:
        assert self._device is not None
        max_packet = self._device.bMaxPacketSize0 or 64
        offset = 0
        while offset < len(descriptor):
            chunk = descriptor[offset : offset + max_packet]
            self._device.ctrl_transfer(
                REQ_TYPE_VENDOR_OUT,
                ACCESSORY_SET_HID_REPORT_DESC,
                HID_ID_MOUSE,
                offset,
                chunk,
                DEFAULT_TIMEOUT_MS,
            )
            offset += len(chunk)

    def _switch_to_accessory_mode(self, dev: usb.core.Device) -> None:
        _detach_kernel_driver(dev)
        try:
            dev.set_configuration()
        except usb.core.USBError:
            pass

        protocol = dev.ctrl_transfer(
            REQ_TYPE_VENDOR_IN,
            ACCESSORY_GET_PROTOCOL,
            0,
            0,
            2,
            DEFAULT_TIMEOUT_MS,
        )
        version = int.from_bytes(bytes(protocol), "little")
        if version < 1:
            raise AoaError(f"设备不支持 AOA 协议 (version={version})")
        if version < 2:
            logger.warning("设备 AOA 版本为 %d，HID 需要 AOAv2 (>=2)", version)

        logger.info("AOA 协议版本: %d", version)

        for string_id, text in self._identity.items():
            payload = text.encode("utf-8") + b"\x00"
            dev.ctrl_transfer(
                REQ_TYPE_VENDOR_OUT,
                ACCESSORY_SEND_STRING,
                0,
                string_id,
                payload,
                DEFAULT_TIMEOUT_MS,
            )

        dev.ctrl_transfer(
            REQ_TYPE_VENDOR_OUT,
            ACCESSORY_START,
            0,
            0,
            None,
            DEFAULT_TIMEOUT_MS,
        )
        logger.info("已发送 ACCESSORY_START，等待设备重新枚举…")

    def _usb_find(self, **kwargs) -> Optional[usb.core.Device]:
        backend = get_usb_backend() or ensure_usb_backend()
        return usb.core.find(backend=backend, **kwargs)

    def _find_aoa_device(self, serial: Optional[str]) -> Optional[usb.core.Device]:
        for pid in AOA_PIDS:
            dev = self._usb_find(idVendor=GOOGLE_VID, idProduct=pid)
            if dev is None:
                continue
            if serial and not _match_serial(dev, serial):
                continue
            return dev
        return None

    def _find_android_device(
        self,
        vid: Optional[int],
        pid: Optional[int],
        serial: Optional[str],
    ) -> Optional[usb.core.Device]:
        if vid is not None:
            kwargs: dict = {"idVendor": vid}
            if pid is not None:
                kwargs["idProduct"] = pid
            dev = self._usb_find(**kwargs)
            if dev is not None and (not serial or _match_serial(dev, serial)):
                return dev
            return None

        backend = get_usb_backend() or ensure_usb_backend()
        candidates: list[usb.core.Device] = []
        for dev in usb.core.find(find_all=True, backend=backend):
            if dev.idVendor in KNOWN_ANDROID_VIDS and dev.idVendor != GOOGLE_VID:
                if serial and not _match_serial(dev, serial):
                    continue
                candidates.append(dev)
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            raise AoaError(
                "检测到多台 Android 设备，请用 --serial 指定。"
                f" 候选: {_summarize(candidates)}"
            )
        return None

    def _wait_aoa_device(self, serial: Optional[str]) -> Optional[usb.core.Device]:
        deadline = time.time() + self._switch_wait_s
        while time.time() < deadline:
            dev = self._find_aoa_device(serial)
            if dev is not None:
                return dev
            time.sleep(0.2)
        return None


def _detach_kernel_driver(dev: usb.core.Device) -> None:
    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except (usb.core.USBError, NotImplementedError):
        pass


def _read_serial(dev: usb.core.Device) -> str:
    try:
        if dev.iSerialNumber:
            return usb.util.get_string(dev, dev.iSerialNumber) or ""
    except (usb.core.USBError, ValueError):
        pass
    return ""


def _match_serial(dev: usb.core.Device, serial: str) -> bool:
    return _read_serial(dev) == serial


def _summarize(devices: Iterable[usb.core.Device]) -> str:
    parts = []
    for dev in devices:
        try:
            s = usb.util.get_string(dev, dev.iSerialNumber) if dev.iSerialNumber else "?"
        except (usb.core.USBError, ValueError):
            s = "?"
        parts.append(f"{dev.idVendor:04x}:{dev.idProduct:04x} serial={s}")
    return "; ".join(parts)
