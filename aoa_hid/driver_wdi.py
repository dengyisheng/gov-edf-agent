"""
通过 libwdi 的 wdi-simple（与 Zadig 相同引擎）自动安装 WinUSB 驱动。

wdi-simple 来源：
  - 优先使用 tools/wdi-simple.exe（发布包内置）
  - 否则下载到 %LOCALAPPDATA%/gov-edf-agent/tools/
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 第三方镜像（libwdi 官方不发布 wdi-simple；发布时建议自行编译并打入安装包）
WDI_SIMPLE_DOWNLOAD_URLS = (
    "https://github.com/rogerclarkmelbourne/Arduino_STM32/raw/master/drivers/win/wdi-simple.exe",
)

PROJECT_TOOLS = Path(__file__).resolve().parent.parent / "tools" / "wdi-simple.exe"
USER_TOOLS = Path(os.environ.get("LOCALAPPDATA", "")) / "gov-edf-agent" / "tools" / "wdi-simple.exe"


@dataclass
class WdiInstallResult:
    success: bool
    message: str
    return_code: int = 0
    interface_id: Optional[int] = None


def locate_wdi_simple() -> Optional[Path]:
    if PROJECT_TOOLS.is_file():
        return PROJECT_TOOLS
    if USER_TOOLS.is_file():
        return USER_TOOLS
    return None


def download_wdi_simple(force: bool = False) -> Path:
    """下载 wdi-simple.exe 到用户目录。"""
    if not force and USER_TOOLS.is_file():
        return USER_TOOLS
    if not force and PROJECT_TOOLS.is_file():
        return PROJECT_TOOLS

    USER_TOOLS.parent.mkdir(parents=True, exist_ok=True)
    last_err: Optional[Exception] = None
    for url in WDI_SIMPLE_DOWNLOAD_URLS:
        try:
            logger.info("正在下载 wdi-simple: %s", url)
            with urllib.request.urlopen(url, timeout=120) as resp:
                data = resp.read()
            if len(data) < 100_000:
                raise RuntimeError(f"下载文件过小 ({len(data)} bytes)")
            USER_TOOLS.write_bytes(data)
            return USER_TOOLS
        except Exception as exc:
            last_err = exc
            logger.warning("下载失败: %s", exc)
    raise RuntimeError(f"无法下载 wdi-simple.exe: {last_err}")


def ensure_wdi_simple() -> Path:
    found = locate_wdi_simple()
    if found is not None:
        return found
    return download_wdi_simple()


def _interface_attempts() -> list[Optional[int]]:
    """Android 复合设备可能需指定 MI；None 表示整设备。"""
    return [None, 0, 1, 2, 3]


def _run_wdi_simple(
    wdi_exe: Path,
    vid: int,
    pid: int,
    *,
    device_name: str,
    interface_id: Optional[int],
    work_dir: Path,
) -> tuple[int, str]:
    args = [
        str(wdi_exe),
        "--type", "0",
        "--vid", f"0x{vid:04x}",
        "--pid", f"0x{pid:04x}",
        "--name", device_name,
        "--dest", str(work_dir),
        "--stealth-cert",
        "--silent",
        "--timeout", "120000",
    ]
    if interface_id is not None:
        args.extend(["--iid", str(interface_id)])

    logger.debug("执行: %s", " ".join(args))
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        cwd=str(work_dir),
    )
    out = "\n".join(
        x for x in [(proc.stdout or "").strip(), (proc.stderr or "").strip()] if x
    )
    return proc.returncode, out


def install_winusb_wdi(
    vid: int,
    pid: int,
    *,
    device_name: str = "Android Phone (AOA)",
) -> WdiInstallResult:
    """
    使用 wdi-simple 自动安装 WinUSB（等同 Zadig Replace Driver）。
    需已以管理员身份运行。
    """
    try:
        wdi_exe = ensure_wdi_simple()
    except Exception as exc:
        return WdiInstallResult(False, f"缺少 wdi-simple.exe: {exc}")

    last_code = -1
    last_out = ""
    with tempfile.TemporaryDirectory(prefix="wdi_") as tmp:
        work = Path(tmp)
        for iid in _interface_attempts():
            label = "整设备" if iid is None else f"接口 MI_{iid}"
            logger.info("wdi-simple 尝试 %s …", label)
            code, out = _run_wdi_simple(
                wdi_exe, vid, pid,
                device_name=device_name,
                interface_id=iid,
                work_dir=work,
            )
            last_code, last_out = code, out
            if code == 0:
                return WdiInstallResult(
                    True,
                    f"WinUSB 驱动安装成功 ({label})。\n{out}".strip(),
                    return_code=0,
                    interface_id=iid,
                )
            logger.debug("wdi-simple 失败 (%s) code=%s\n%s", label, code, out)

    return WdiInstallResult(
        False,
        "wdi-simple 全部尝试失败。\n"
        f"退出码: {last_code}\n{last_out}\n\n"
        "请确认手机已连接，并关闭占用 USB 的手机助手类软件。",
        return_code=last_code,
    )


def copy_bundled_wdi_to(dest: Path) -> bool:
    """将项目 tools/wdi-simple.exe 复制到指定路径（安装包用）。"""
    if not PROJECT_TOOLS.is_file():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_TOOLS, dest)
    return True
