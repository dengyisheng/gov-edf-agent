"""为 pyusb 加载 libusb-1.0 后端（Windows 上必须安装 libusb-package）。"""

from __future__ import annotations

from typing import Any, Optional

import usb.backend.libusb1
import usb.core

_BACKEND: Optional[Any] = None


def get_usb_backend():
    """返回可用的 libusb1 后端，找不到时返回 None。"""
    global _BACKEND
    if _BACKEND is not None:
        return _BACKEND

    backend = usb.backend.libusb1.get_backend()
    if backend is not None:
        _BACKEND = backend
        return backend

    try:
        import libusb_package

        backend = usb.backend.libusb1.get_backend(
            find_library=libusb_package.find_library,
        )
    except ImportError:
        return None

    if backend is not None:
        _BACKEND = backend
    return backend


def ensure_usb_backend():
    """确保后端可用，否则抛出带安装说明的异常。"""
    backend = get_usb_backend()
    if backend is None:
        raise RuntimeError(
            "pyusb 找不到 USB 后端 (libusb-1.0)。\n"
            "请执行: pip install libusb-package\n"
            "若已安装仍报错，请确认与运行 demo.py 的是同一个 Python 环境。"
        )
    return backend
