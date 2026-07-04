# gov-edf-agent

通过 **USB AOAv2 + HID 鼠标** 在 PC 上控制 Android 手机（点击、滑动、移动），**无需开启 USB 调试**。技术路线与 [scrcpy](https://github.com/Genymobile/scrcpy) 的 `--otg` / `--mouse=aoa` 一致：PC 作为 USB Host，将手机切换为 Google 配件模式后注册虚拟鼠标。

> 当前为可运行原型，面向开发与验证；尚未封装为面向普通用户的产品。

## 功能概览

| 能力 | 说明 |
|------|------|
| AOA 模式切换 | `GET_PROTOCOL` → 发送配件字符串 → `ACCESSORY_START` |
| HID 鼠标 | 注册标准相对坐标鼠标，发送点击/移动/滑动 |
| 高层 API | `PhoneController`：`tap` / `swipe` / `move_to` / `draw_circle` |
| 设备发现 | `--list` / `--scan` / `--probe` / `--diagnose` |
| WinUSB 驱动 | Windows 下通过 `wdi-simple`（libwdi）自动安装，替代手动 Zadig |
| 安全校验 | 安装驱动前校验目标设备是否为 Android 手机 |

## 环境要求

- **操作系统**：Windows 10/11（驱动安装与 libusb 后端）；Linux/macOS 可尝试运行控制逻辑，但驱动安装模块仅支持 Windows
- **Python**：3.10+
- **手机**：支持 AOAv2（Android 4.4+ 多数机型），USB 连接 PC
- **权限**：安装 WinUSB 需管理员权限（UAC）

## 安装

```powershell
git clone <repo-url> gov-edf-agent
cd gov-edf-agent
pip install -r requirements.txt
```

依赖：

- `pyusb` — USB 通信
- `libusb-package` — Windows 下提供 libusb 后端（避免 `NoBackendError`）

## 快速开始

### 1. 查看已连接 USB 设备

```powershell
python demo.py --list
```

记下手机的 `VID:PID`（例如 `339b:107d`、`2d95:6012`）。

### 2. 扫描 AOA 支持情况

```powershell
python demo.py --scan
```

若提示无法打开设备，需先安装 WinUSB 驱动。

### 3. 安装 WinUSB 驱动（仅 Windows，首次）

```powershell
# 下载 wdi-simple（Zadig 同款命令行工具）
python demo.py --fetch-wdi

# 为手机普通模式 + AOA 配件模式 (18d1:2d00~2d03) 安装 WinUSB
python demo.py --install-driver --vid 339b --pid 107d --yes

# 若 VID 不在已知 Android 厂商列表（如荣耀 339b），加 --force
python demo.py --install-driver --vid 339b --pid 107d --yes --force
```

安装完成后**拔插 USB**，再执行诊断：

```powershell
python demo.py --diagnose --vid 339b --pid 107d
```

期望输出：`已连接，AOA v2`。

### 4. 运行控制演示

```powershell
# 点击屏幕中心
python demo.py --vid 339b --pid 107d --tap 540,1200

# 慢速手势演示（四向移动 + 五次滑动）
python demo.py --vid 339b --pid 107d --center --demo gestures --slow

# 屏幕中心画圆
python demo.py --vid 339b --pid 107d --center --demo circle --slow
```

## 命令行参考

### 设备与驱动

| 命令 | 说明 |
|------|------|
| `--list` | 枚举 USB 设备 |
| `--scan` | 快速检测各设备 AOA 协议版本（不切换模式） |
| `--probe` | 逐台连接并移动鼠标，交互确认目标手机 |
| `--diagnose` | 诊断 libusb 能否打开设备 |
| `--fetch-wdi` | 下载 `tools/wdi-simple.exe` |
| `--install-driver --vid X --pid Y --yes` | 自动安装 WinUSB |
| `--force` | 跳过 Android VID 白名单（仍拒绝 hub/摄像头等） |
| `--serial` | 多设备时指定 USB 序列号 |

### 控制与演示

| 命令 | 说明 |
|------|------|
| `--vid` / `--pid` | 指定普通模式下手机的厂商/产品 ID |
| `--tap X,Y` | 点击 |
| `--move X,Y` | 移动到坐标 |
| `--move-rel DX,DY` | 相对移动 |
| `--swipe X1,Y1,X2,Y2` | 滑动 |
| `--demo tap\|swipe\|circle\|gestures` | 内置演示 |
| `--center` | 测试开始前物理移动到屏幕中心 |
| `--goto X,Y` | 测试开始前物理移动到指定坐标 |
| `--cursor X,Y` | 仅设置逻辑光标（不移动物理指针） |
| `--reset-cursor` | 清除已保存指针位置；**请先拔插 USB** |
| `--width` / `--height` | 逻辑分辨率（默认 1080×2400） |
| `--radius` | 画圆半径（`--demo circle`，0 为自动） |
| `--slow` | 放慢移动与滑动 |
| `-v` / `--verbose` | 详细日志 |

### 示例

```powershell
# 指定坐标点击
python demo.py --vid 2d95 --pid 6012 --goto 540,1200 --tap 300,800

# 自定义分辨率画圆
python demo.py --vid 339b --pid 107d --width 1200 --height 2664 --center --demo circle --radius 200

# 拔插 USB 后重新对齐指针
python demo.py --vid 339b --pid 107d --reset-cursor --center --demo gestures --slow
```

## 项目结构

```
gov-edf-agent/
├── demo.py                 # CLI 入口
├── requirements.txt
├── tools/
│   └── wdi-simple.exe      # libwdi 命令行工具（已随仓库提供，也可用 --fetch-wdi 更新）
└── aoa_hid/
    ├── constants.py        # AOA 协议常量、鼠标 Report Descriptor
    ├── protocol.py         # AoaSession：模式切换、HID 注册与事件
    ├── controller.py       # PhoneController：tap / swipe / draw_circle
    ├── cursor_store.py     # 按序列号持久化逻辑光标位置
    ├── usb_backend.py      # Windows libusb 后端加载
    ├── diagnose.py         # USB 打开与 AOA 诊断
    ├── probe.py            # --probe / --scan 设备探测
    ├── device_guard.py     # 驱动安装前安全校验
    ├── driver_wdi.py       # wdi-simple 封装
    └── driver_win.py       # WinUSB 安装统一入口
```

## 编程接口

```python
from aoa_hid import AoaSession, PhoneController

with AoaSession() as session:
    session.connect(vid=0x339b, pid=0x107d)
    ctrl = PhoneController(session, screen_width=1080, screen_height=2400)
    ctrl.reset_cursor(540, 1200)   # 新 AOA 切换后，物理指针通常在中心
    ctrl.tap(540, 1200)
    ctrl.swipe(540, 1800, 540, 600, duration_s=1.0, steps=40)
    ctrl.draw_circle(540, 1200, radius=200, duration_s=2.0, steps=72)
```

## 指针坐标说明

AOA HID 鼠标使用**相对坐标**，手机不会回传指针真实位置。本项目在 PC 侧维护**逻辑光标** `(cursor_x, cursor_y)`，每次 `move_to` 计算相对位移后发送。

| 场景 | 建议做法 |
|------|----------|
| 刚拔插 USB、完成 AOA 切换 | 逻辑指针假定在屏幕中心，或使用 `--reset-cursor` |
| 同一会话内连续操作 | 逻辑光标自动跟踪，会话结束会按序列号保存 |
| 再次连接且仍在 AOA 模式 | 自动恢复上次保存的位置；可用 `--center` / `--goto` 物理移动 |
| 指针明显失步 | 拔插 USB + `--reset-cursor`，不要使用角落归位（边缘会穿帮） |

> **注意**：多数 Android 机型在指针撞边后会**环绕到对侧**，因此无法通过「先移到左上角」来校准。vivo、荣耀等机型均已验证此行为。

## 已验证设备

| 机型 | VID:PID | 备注 |
|------|---------|------|
| vivo X100 | `2d95:6012` / `6014` | AOA v2，需 WinUSB |
| 荣耀 AMG-AN00 | `339b:107d` | AOA v2，安装驱动需 `--force` |

## 常见问题

**`NoBackendError`**

安装 `libusb-package`：`pip install libusb-package`。

**`Entity not found` / 无法打开设备**

Windows 上手机默认使用 MTP 驱动，需先 `--install-driver` 安装 WinUSB，并同时为 `18d1:2d00` 配件模式安装。

**AOA 切换后找不到设备**

为 `18d1:2d00~2d03` 安装 WinUSB；切换后 PID 会变化，属正常现象。

**鼠标沿屏幕边缘移动、穿帮到对侧**

逻辑光标与物理指针不同步。拔插 USB 后使用 `--reset-cursor --center` 重新开始。

**adb 占用 USB**

运行控制命令前会自动 `adb kill-server`；若仍冲突，手动结束 adb 进程。

## 限制与后续方向

- 仅实现**相对 HID 鼠标**，无键盘 HID、无绝对坐标
- 逻辑分辨率需与手机实际分辨率接近，否则坐标会有偏差
- WinUSB 安装对普通用户门槛较高；产品化可考虑伴侣 App + WiFi（无障碍）作为主线，USB AOA 作为高级模式
- 驱动安装误操作可能影响其他 USB 设备；已加入 `device_guard` 与 `--yes` 确认

## 参考

- [Android Open Accessory (AOAv2)](https://source.android.com/docs/core/interaction/accessories/aoa)
- [scrcpy](https://github.com/Genymobile/scrcpy) — `app/src/hid/hid_mouse.c`、`--mouse=aoa`
- [libwdi](https://github.com/pbatard/libwdi) / [Zadig](https://zadig.akeo.ie/)

## 许可

待定（请根据仓库实际情况补充）。
