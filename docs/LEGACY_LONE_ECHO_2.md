# Lone Echo II 无头 VR 自动化测试台

本目录是一套“无物理头显 + 后台运行”的 Lone Echo II（LE2）自动化测试环境：用 DeskEarth 虚拟 HMD 驱动 + SteamVR + Revive 启动 Oculus 版游戏，通过共享内存注入虚拟 Touch 手柄的位姿与按键，自动完成 **主菜单 → 点击“继续” → 加载场景 → 截图取证** 的闭环。

本 README 面向接手汉化/测试工作的另一个 agent，按“快速开始”即可直接跑；原理、约定和排障在后续章节。

> **重要约束**
> - 本项目**不修改游戏任何本地化数据**（`_local` 等）；汉化补丁由你们自己的流程处理，这里只负责启动、输入、截图和验证。
> - 自动化必须**后台运行，不占用用户的桌面**：窗口最小化/隐藏，截图只取 VR 合成器画面，不抓整个桌面。
> - 不要移动/隐藏 `Headset Window` 到屏幕外（用户会无法从任务栏恢复）；应最小化，保留任务栏入口。
> - 系统级改动（驱动安装、电源、BIOS、注册表）先问用户，不要擅自执行。当前机器上的驱动已安装好，通常不需要重装。

---

## 1. 快速开始（TL;DR）

前置条件：

- Windows 10 x64，Python 3.11（`D:\Python\Python311\python.exe`），已安装 `psutil`、`Pillow`。
- SteamVR 位于 `C:\Program Files (x86)\Steam\steamapps\common\SteamVR`，deskearth 驱动已注册。
- 游戏位于 `C:\Games\LoneEcho2\bin\win10\loneecho2.exe`。
- 没有物理头显也可以；SteamVR 必须能被启动（agent 会自动启动 `vrstartup.exe`）。

一条命令跑完整闭环（会先结束正在运行的游戏再重开）：

```powershell
cd <XRBENCH_ROOT>
python scripts\le2_agent.py run --version v70 --relaunch
```

也可以从 `cmd.exe` 运行同样的命令。脚本会自己：

1. 确保 SteamVR 已启动；
2. 以挂起方式启动 LE2，注入 `LibRevive64.dll`、`GammonRevive64.dll`、`ovrhook.dll`，然后恢复运行；
3. 把游戏窗口 / SteamVR `Headset Window` 最小化、隐藏 `VR 视图`，启动后台守护；
4. 隐藏 SteamVR dashboard、检查输入焦点与左右控制器角色（失效则自动补一次扳机）；
5. 等待真正的主菜单（右下角虚拟手特征），悬停 + 扳机点击“继续”；
6. 等待场景（约 30–90 秒，屏幕会经历灰色 `LOADING BANK`）；
7. 用 VR 合成器左眼预览截图 4 张：`scene / head_yaw25 / hmd_forward / hmd_restored`。

成功时日志结尾为：

```text
closed loop OK; 4 evidence shots
```

产物：

- 日志：`run/le2_agent_v70.log`
- 截图：`screenshots/phase4/v70_scene_ev.png` 等 4 张
- 游戏 stdout：`run/le2_launch_<HHMMSS>.log`

如果游戏已经在运行，只想点击/截图，可去掉 `--relaunch`：

```powershell
python scripts\le2_agent.py run --version v71
```

停止游戏（守护进程会在约 20 秒后自动退出）：

```powershell
taskkill /IM loneecho2.exe /F
```

失败时先看 `run/le2_agent_vNN.log`，再按第 9 节排查。

只想自己用手柄/键鼠玩、用大屏看画面，不跑自动点击：按 **6.8–6.10** 启动 Bridge + `launch`，然后点任务栏的 `Headset Window`。手动模式不会点击菜单，也不会自动截图。

---

## 2. 验收标准

当前阶段验收口径（已达成）：

> 进入主菜单，完成一次菜单点击，并加载到游戏场景 = 闭环完成。

以 `v67` 为例：

| 证据 | 路径 |
|---|---|
| 场景初始视角 | `screenshots/phase4/v67_scene_ev.png` |
| 头部偏转 25° | `screenshots/phase4/v67_head_yaw25_ev.png` |
| HMD 前移 1.5 m | `screenshots/phase4/v67_hmd_forward_ev.png` |
| HMD 复位 | `screenshots/phase4/v67_hmd_restored_ev.png` |

四张图都是合成器左眼预览（1440×1440），不含 SteamVR 叠加层、不含桌面。后三张用于证明头显位姿实时生效、游戏仍在渲染。

最小化状态下的渲染验证：`v68_minimized_base_shot.png` → `v68_minimized_yaw20_shot.png`，偏转 HMD 后画面实时变化。

---

## 3. 架构与原理

```text
LE2 (Oculus PC, 2021, R16 引擎)
  │  OVR 运行时 API（legacy ovrInputState）
  ▼
LibRevive64.dll（官方 Revive 3.2.0）
  + GammonRevive64.dll（兼容补丁）
  │  OpenVR
  ▼
SteamVR 2.17.10
  │  IVRDriverContext
  ▼
deskearth 虚拟 HMD 驱动（DeskEarth / DesktopEarthVR）
  ├─ 虚拟 HMD：LHR-DESKEARTH-HMD
  ├─ 虚拟控制器：LHR-DESKEARTH-L / R（Vive controller profile + 左右角色）
  └─ 共享内存：Local\DesktopEarthVRSharedStateV1
        ▲
        │ 心跳 50 Hz，写入 HMD/双手位姿 + 扳机/触摸/按键
        │
scripts/deskearth_state.py 或 le2_agent.py 内置 Bridge
```

- **没有物理头显**：deskearth 驱动向 SteamVR 报告一个 HMD 和两个控制器；SteamVR 认为头显在线，游戏正常初始化 VR。
- **输入是原生 VR 输入**：不是屏幕坐标点击。Agent 写入控制器位姿 + 扳机，游戏自己做射线命中菜单。窗口被最小化、分辨率变化都不影响点击。
- **自动模式与手动模式是两条输入路径**：`run` 用 `le2_agent.py` 内置 Bridge 写共享内存；手动模式用 `DesktopEarthVRBridge.exe`（Xbox/键鼠）写同一块内存。两者**不能同时运行**，否则输入互相覆盖。`launch`/`shot`/`status` 不写共享内存，可以和手动 Bridge 共存。
- **截图是合成器画面**：通过 `IVRScreenshots::TakeStereoScreenshot()`（`IVRScreenshots_001`，vtable index 5）拿左眼预览，不需要窗口可见，也不受用户切换窗口影响。
- **后台运行**：游戏窗口和 `Headset Window` 启动后最小化一次，任务栏保留；用户可手动点击恢复；`VR 视图` 冗余窗口隐藏。守护进程只“停靠”一次，不会和用户抢窗口。
- **输入焦点**：SteamVR dashboard 自动弹出时会偷走输入焦点；`vrcmd --hidedashboard` 可释放焦点。脚本每轮都会检查并处理。
- **控制器角色**：SteamVR 的 `power.turnOffControllersTimeout=0` 已设置为禁止空闲休眠；否则控制器会掉角色，游戏弹出“left touch controller is paired and powered”硬件错误。角色丢失时注入一次扳机点击即可恢复。

已知版本：

| 组件 | 版本/位置 |
|---|---|
| SteamVR | 2.17.10 |
| 官方 Revive | `tools/Revive-3.2.0` |
| GammonRevive | `tools/Revive-gammon/GammonRevive64.dll` |
| 游戏 | build `559649.rad16_dev`，已带中文文本 |
| DeskEarth | `tools/DesktopEarthVR/release/deskearth`（`vrpathreg` 已注册） |
| Python | 3.11（`D:\Python\Python311`） |

---

## 4. 关键路径

| 用途 | 路径 |
|---|---|
| 项目根 | `<XRBENCH_ROOT>` |
| 游戏 exe | `C:\Games\LoneEcho2\bin\win10\loneecho2.exe` |
| SteamVR | `C:\Program Files (x86)\Steam\steamapps\common\SteamVR` |
| SteamVR 配置 | `C:\Program Files (x86)\Steam\config\steamvr.vrsettings` |
| `vrstartup` | `C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\vrstartup.exe` |
| `vrcmd` | `C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\vrcmd.exe` |
| `vrpathreg` | `C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\vrpathreg.exe` |
| OpenVR API | `C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\openvr_api.dll` |
| deskearth 驱动 | `<XRBENCH_ROOT>\tools\DesktopEarthVR\release\deskearth` |
| Revive 官方 DLL | `<XRBENCH_ROOT>\tools\Revive-3.2.0\LibRevive64.dll` |
| GammonRevive DLL | `<XRBENCH_ROOT>\tools\Revive-gammon\GammonRevive64.dll` |
| OVR 输入 hook（诊断） | `<XRBENCH_ROOT>\tools\ovrhook\build\Release\ovrhook.dll` |
| Revive action manifest | `<XRBENCH_ROOT>\tools\Revive-3.2.0\Input\action_manifest.json` |
| 主 agent | `<XRBENCH_ROOT>\scripts\le2_agent.py` |
| 共享内存状态写入 | `<XRBENCH_ROOT>\scripts\deskearth_state.py` |
| 启动 + 注入 | `<XRBENCH_ROOT>\scripts\inject_multi.py` |
| 角色监视 | `<XRBENCH_ROOT>\scripts\openvr_role_monitor.py` |
| Overlay 工具 | `<XRBENCH_ROOT>\scripts\openvr_overlay_tool.py` |
| 游戏崩溃转储 | `C:\Games\LoneEcho2\_temp\crashes` |
| 运行日志 | `<XRBENCH_ROOT>\run` |
| 截图 | `<XRBENCH_ROOT>\screenshots\phase4` |

SteamVR 注册信息确认：

```powershell
& "C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\vrpathreg.exe" show
```

应能看到：

```text
deskearth : <XRBENCH_ROOT>\tools\DesktopEarthVR\release\deskearth
```

---

## 5. 一次性环境配置（新机器/重装才需要）

### 5.1 驱动

deskearth 驱动已通过 `vrpathreg adddriver` 注册到：

```text
<XRBENCH_ROOT>\tools\DesktopEarthVR\release\deskearth
```

如需重装/修复（会先关闭 SteamVR，属于系统级操作，先征得用户同意）：

```powershell
<XRBENCH_ROOT>\tools\DesktopEarthVR\release\Install.bat
```

或只修复注册：

```powershell
powershell -ExecutionPolicy Bypass -File <XRBENCH_ROOT>\tools\DesktopEarthVR\scripts\repair-steamvr.ps1
```

### 5.2 SteamVR 配置

`C:\Program Files (x86)\Steam\config\steamvr.vrsettings` 中必须保持以下键（当前机器已设置）：

```json
{
  "steamvr": {
    "forcedDriver": "deskearth",
    "activateMultipleDrivers": false,
    "enableHomeApp": false,
    "requireHmd": false,
    "showMirrorView": true
  },
  "dashboard": {
    "autoShowGameTheater": false,
    "allowDashboardAutoLaunchWithSteamVRHome": false
  },
  "power": {
    "turnOffControllersTimeout": 0,
    "pauseCompositorOnStandby": false,
    "turnOffScreensTimeout": 86400
  }
}
```

关键项说明：

- `turnOffControllersTimeout=0`：**必须**。默认 300 秒会让空闲控制器进入待机并清空角色，游戏会报硬件错误；恢复只能靠一次扳机点击。
- `autoShowGameTheater=false`：避免 dashboard 影院模式自动弹出抢焦点。
- `forcedDriver=deskearth`：SteamVR 只用虚拟驱动，不需要真实头显。
- `showMirrorView=true` 可以保留；agent 会把 `VR 视图` 隐藏、`Headset Window` 最小化。若希望彻底不创建 VR 视图，可改为 `false`，但需要重启 SteamVR。

### 5.3 Python 依赖

```powershell
python -m pip install psutil pillow
```

### 5.4 游戏与汉化

- 游戏安装即可，不需要额外 Oculus 客户端。
- **不要修改 `_local` 下的本地化数据**；汉化补丁请走你们自己的资产替换/注入流程。
- 汉化后如果改变了菜单布局、字体或 UI 缩放，需要重新校准“继续”按钮的控制器位姿（见 8.3）。

---

## 6. 手动操作配方（Agent 内部就是这套）

### 6.1 启动 SteamVR

```powershell
Start-Process "C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\vrstartup.exe"
```

等待 `vrserver.exe` 出现。`le2_agent.py` 会自动完成这一步。

### 6.2 启动游戏并注入 DLL

必须通过 `inject_multi.py` 以挂起方式启动，注入顺序：

1. `LibRevive64.dll`（官方 Revive 3.2.0）
2. `GammonRevive64.dll`
3. `ovrhook.dll`（诊断，可选；去掉它不影响输入，只少输入日志）

PowerShell：

```powershell
$env:REVIVE_ACTION_MANIFEST = "<XRBENCH_ROOT>\tools\Revive-3.2.0\Input\action_manifest.json"
python <XRBENCH_ROOT>\scripts\inject_multi.py `
  "C:\Games\LoneEcho2\bin\win10\loneecho2.exe" `
  "<XRBENCH_ROOT>\tools\Revive-3.2.0\LibRevive64.dll" `
  "<XRBENCH_ROOT>\tools\Revive-gammon\GammonRevive64.dll" `
  "<XRBENCH_ROOT>\tools\ovrhook\build\Release\ovrhook.dll"
```

`cmd.exe`：

```bat
set REVIVE_ACTION_MANIFEST=<XRBENCH_ROOT>\tools\Revive-3.2.0\Input\action_manifest.json
python <XRBENCH_ROOT>\scripts\inject_multi.py "F:\...\loneecho2.exe" "...\LibRevive64.dll" "...\GammonRevive64.dll" "...\ovrhook.dll"
```

Agent 的 `launch_game()` 会自动设置环境变量、选择工作目录并注入，无需手动。

### 6.3 释放输入焦点

```powershell
& "C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\vrcmd.exe" --hidedashboard
```

验证：`openvr_role_monitor.py` 输出中 `input=True`，或 `le2_agent.py status` 显示 `input_focus=True`。dashboard 可能视觉上仍留在 VR 画面里，但只要没有输入焦点，游戏就能收到扳机。

### 6.4 检查/恢复控制器角色

```powershell
python <XRBENCH_ROOT>\scripts\openvr_role_monitor.py --seconds 2
```

正常输出：

```text
left=1 right=2 input=True desktop=True
```

- `1` = 左手，`2` = 右手，`4294967295` = 该手没有角色。
- 某只手无效时，对它做一次扳机点击，角色会恢复，硬件错误也会自动消失：

```powershell
python <XRBENCH_ROOT>\scripts\deskearth_state.py --hand left --trigger 1.0 --buttons TriggerClick,TrackpadTouch --hold 0.3
```

### 6.5 悬停 + 点击“继续”

必须分成两次写入（先悬停，再扣扳机）；同一次写入里同时改位姿和扳机，游戏可能来不及做射线命中。

```powershell
# 1) 悬停 1 秒
python <XRBENCH_ROOT>\scripts\deskearth_state.py --hand right --hand-pos 0.25,1.5,-0.6 --hand-rot 0.9239,0.3827,0,0 --hold 1

# 2) 同一位置扣扳机 0.4 秒
python <XRBENCH_ROOT>\scripts\deskearth_state.py --hand right --hand-pos 0.25,1.5,-0.6 --hand-rot 0.9239,0.3827,0,0 --trigger 1.0 --buttons TriggerClick,TrackpadTouch --hold 0.4
```

位置与旋转是 (x,y,z) 米和四元数 (w,x,y,z)，HMD 默认位姿为 `(0,1.65,0)`、单位旋转。该位姿是在当前菜单布局下标定的；如果汉化后菜单缩放/位置变了，见 8.3 重新标定。

### 6.6 等待场景

点击后屏幕会变灰（`LOADING BANK`），约 30–90 秒后进入飞船场景。不要在此期间重复点击；如果 90 秒仍未进入，agent 会重试（最多 3 次）。

### 6.7 截图

```powershell
python <XRBENCH_ROOT>\scripts\le2_agent.py shot --version v70 --label check
```

输出 `screenshots/phase4/v70_check_shot.png`（1440×1440 左眼预览）。**不要**用 `win_probe.py shot` 抓整块桌面来判定游戏状态。

### 6.8 手柄手动控制（推荐，Xbox 已实测 v80；A/X/Y 真按键 v81）

适合你自己操作、目视验证汉化效果；不会自动点击菜单。当前验证结果：Bridge 选中 `Xbox Series X Controller`，游戏内可用，中文对话字幕正常显示；v81 起 `A/X/Y` 为驱动新增的真实 Touch 按键，不再占用虚拟触控板。

前提：Xbox 手柄已配对并唤醒（按一下 Xbox 键），SteamVR 已启动。

#### 6.8.1 启动 Bridge

```powershell
cd <XRBENCH_ROOT>\tools\DesktopEarthVR\release
.\DesktopEarthVRBridge.exe --headless --input-monitor
```

- `--headless` 不创建 Bridge 窗口，手柄仍然工作；`--input-monitor` 每 250 ms 往日志写一次输入采样，便于确认。
- 如果要用**鼠标看视角 / 小键盘移动**，去掉 `--headless`：会出现一个 720×180 的 Bridge 小窗口，按 `F8` 捕获鼠标。
- 想后台启动并记录 PID：

```powershell
cd <XRBENCH_ROOT>\tools\DesktopEarthVR\release
$p = Start-Process .\DesktopEarthVRBridge.exe -ArgumentList '--headless','--input-monitor' `
  -WorkingDirectory (Get-Location) -PassThru
$p.Id | Set-Content <XRBENCH_ROOT>\run\manual_bridge.pid
"bridge pid=$($p.Id)"
```

确认手柄被选中（日志路径固定）：

```powershell
Get-Content <XRBENCH_ROOT>\tools\DesktopEarthVR\logs\bridge.log -Tail 30
```

应包含：

```text
SDL detected 1 gamepad(s) | Xbox Series X Controller [Xbox One/Series]
Selected one input source to prevent double input: Xbox Series X Controller [Xbox One/Series]
```

没有的话见 9.10。

#### 6.8.2 启动游戏（与自动模式共用启动器）

```powershell
cd <XRBENCH_ROOT>
python scripts\le2_agent.py launch --version v80
```

- `launch` 只负责启动/注入游戏并启动窗口守护，**不写共享内存**，所以可以和 Bridge 共存。
- **不要**在 Bridge 运行时执行 `run`：`run` 内置的 Bridge 会和手动 Bridge 同时写共享内存，输入会互相覆盖。
- 启动后释放 dashboard 焦点：

```powershell
& "C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\vrcmd.exe" --hidedashboard
```

- 点任务栏 **`Headset Window`** 看单画面全屏大屏（游戏自身的 `Lone Echo 2` 窗口已被守护最小化）。等待加载到主菜单/场景即可。
- 如果引擎或误操作把游戏窗口重新显示出来，守护只停靠一次、不会再次自动最小化；重新执行一次 `launch` 可让它再停靠新出现的窗口，或手动把 `Lone Echo 2` 最小化。

#### 6.8.3 Xbox 手柄映射

| 功能 | Xbox 按键 |
|---|---|
| 观察/转头 | 右摇杆 |
| 移动/飞行 | 左摇杆 |
| 选择/扳机点击（菜单按钮） | `RT` |
| 抓取 | `LT` |
| 返回/应用菜单 | `B` |
| 右手 Touch `A` 键 | `A` |
| 左手 Touch `X` 键 | `X` |
| 左手 Touch `Y` 键 | `Y` |
| 飞行 / 固定指针切换 | `View` |
| 世界拖动模式 | `LT + View` |
| 选择左手（默认右手） | 按住 `LB` |
| 双手缩放 | `LB + RB + 左摇杆上下` |
| 手部指针对准微调 | 方向键（代码支持，文档表未列出） |
| 重置当前手部指针 | `R3`（右摇杆按下） |
| 重置全部姿态 | `Menu`（三横线键，即 Start） |
| 退出 Bridge | `Esc`（headless 下也生效） |

实测要点：

- 姿态被左摇杆带偏时，按 **Menu** 复位 HMD 到 `(0,1.65,0)`、双手默认位姿与指针。
- 菜单/场景按钮：右摇杆转头 + 方向键微调手部指针，`RT` 触发。
- 这个 Bridge 的“左摇杆飞行”是**直接移动虚拟 HMD**（为 Google Earth VR 设计），不是 LE2 原生的零重力手部推进；在 LE2 里赶路请用 `LT` 抓取 + 手部推拉，长距离用左摇杆飞行可能穿模型。
- `RT/LT`、`B` 和虚拟触控板作用于当前选中的手（默认右手；按住 `LB` 切左手）；`A` 固定为右手 Touch A，`X/Y` 固定为左手 Touch X/Y。
- 虚拟设备在 SteamVR 里仍是 Vive wand，但驱动已经额外暴露 `/input/a`、`/input/x`、`/input/y` 输入组件，Revive 把它们绑定为 Oculus Touch 的 `Button_AX` / `Button_BY`，所以游戏收到的是真正的 A/X/Y 按键，不再依赖触控板点击或触摸。

#### 6.8.4 手动模式收尾

```powershell
# 关闭游戏；守护进程约 20 秒后自行退出
taskkill /IM loneecho2.exe /F

# 关闭 Bridge（Esc 也可以）
Stop-Process -Name DesktopEarthVRBridge -Force -ErrorAction SilentlyContinue
```

如果这里报“找不到名为 DesktopEarthVRBridge 的进程”，说明 Bridge 已经先退出了（例如你按过 `Esc`），属于正常现象，不需要处理；`-ErrorAction SilentlyContinue` 可以让它静默。

SteamVR 可以保留。想切换回自动闭环时，确保 Bridge 已停，再执行 `le2_agent.py run`。

### 6.9 键鼠手动控制

#### 6.9.1 内置 Bridge 的键鼠备用（能看/能转头，不能点扳机）

Bridge 本身是**手柄优先**的；键鼠只是备用：

| 功能 | 键鼠 |
|---|---|
| 捕获/释放鼠标（捕获后移动鼠标=转头） | `F8` |
| 头部平移 | 小键盘 `4/6`（X）、`8/2`（Z）、`9/3`（Y） |
| 复位姿态 | `F6` |
| 退出 Bridge | `Esc` |

限制：

- **没有 WASD**，也**没有鼠标左右键 → 扳机/抓取**的映射。
- 菜单点击、抓取、触控板等仍需要 Xbox 手柄；或用 `deskearth_state.py` 注入，但注入和 Bridge 不能同时写共享内存（Bridge 每帧覆盖，命令点击会被立即清零）。正确顺序是：先停 Bridge → 用命令注入点击 → 再启动 Bridge（会复位姿态）。

键鼠备用必须让 Bridge **带窗口**运行（不要 `--headless`），否则 `F8` 的鼠标捕获没有可用的 SDL 窗口：

```powershell
cd <XRBENCH_ROOT>\tools\DesktopEarthVR\release
.\DesktopEarthVRBridge.exe
```

#### 6.9.2 想要完整“纯键鼠”

LE2 不会原生接受鼠标键盘控制 VR 手部，所有输入必须变成虚拟控制器输入。两个可行方案：

1. **键鼠 → 虚拟 Xbox 手柄**（推荐，零代码）：用 reWASD / DS4Windows 把 WASD、鼠标、左键映射成一个虚拟 Xbox 手柄；Bridge 已经完整支持 Xbox 映射（见 6.8.3）。注意关闭其他独占手柄映射软件，避免 Bridge 选错设备。
2. **自定义共享内存映射器**：写一个脚本，把 WASD/鼠标/左键/右键直接映射为 HMD 位姿、右手扳机、抓取（类似 `deskearth_state.py` 的实时版）。本项目当前**没有**内置这个脚本；需要时可以再加，但必须保证它和 Bridge/`run` 三者中只有一个在写共享内存。

### 6.10 观看 VR 视图（单画面大屏）

可用的两个“单画面”窗口（都不是左右眼并排）：

#### 6.10.1 `Headset Window`（推荐，全屏单画面）

- 合成器的 HMD 输出窗口，任务栏里有同名按钮，显示的是**一块完整画面**（单眼/单屏，不是立体并排）。
- 守护在启动时把它**最小化一次**并保留任务栏；点击任务栏即可恢复/置顶，守护不会把用户手动恢复的窗口再次最小化。
- 这是手动玩/看汉化最方便的窗口；恢复位置已设在 `(0,0)` 全屏。

#### 6.10.2 `VR 视图`（窗口化 SteamVR 镜像）

- vrmonitor 的 SteamVR 桌面镜像窗口（约 894×626），同样是单画面；守护默认**持续隐藏**它。
- 想在本次会话里使用它：
  1. 先用 9.9 的命令结束现有 guard（否则它会继续隐藏）；
  2. 从 SteamVR 状态窗口菜单打开 **Display → VR View / 显示 VR 视图**；
  3. 如果希望以后每次启动都保留它，在启动时加 `--keep-mirror-visible`（见下）。已经隐藏的窗口不会因为加参数自动出现，仍需第 2 步手动打开。

```powershell
# 先停掉现有 guard，再保留 VR 视图启动/接续
python scripts\le2_agent.py launch --version v81 --keep-mirror-visible
```

  这会让 `VR 视图` 和 `Headset Window` 都保持可见（游戏自身的窗口仍会被最小化）。也可以先停掉 guard，再从 SteamVR 状态窗口菜单里打开 VR View；守护运行时它会再次被隐藏。
- 不要用 `SetWindowPos(-3000)` 把 `Headset Window` 移到屏幕外：任务栏恢复会失效（这是已踩过的坑）。

#### 6.10.3 关于“左右眼并排”

- 左右眼并排是**原始立体纹理**的排布方式（例如立体截图/双眼纹理），不是 SteamVR 桌面镜像的正常显示。
- 合成器证据截图是 **1440×1440 单眼预览**（左眼），用于自动化判定；手动观看请用 `Headset Window` 或 `VR 视图`，它们都是单画面。
- 这些桌面视图都是**单目**的，没有立体深度；真正的立体只有虚拟 HMD 内部的双眼渲染。

---

## 7. Agent 命令参考

```text
python scripts\le2_agent.py <command> [options]

commands:
  run      完整闭环：启动/注入 → 焦点/角色 → 等菜单 → 点击 → 等场景 → 4 张截图
  status   打印游戏/SteamVR 进程、角色、焦点，并截一张合成器图
  shot     只截一张合成器图
  launch   启动/接续游戏，启动后台守护，隐藏/最小化窗口（不点击）
  guard    常驻守护：保持窗口最小化/隐藏，直到游戏退出后约 20 秒
```

常用参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--version vNN` | `v62` | 日志/截图前缀；每次实机测试用新编号 |
| `--relaunch` | off | 先结束已运行的 `loneecho2.exe` 再启动 |
| `--attempts N` | 3 | 菜单点击重试次数 |
| `--menu-wait S` | 180 | 等待菜单出现的最长秒数 |
| `--scene-timeout S` | 90 | 点击后等待场景的秒数 |
| `--keep-mirror-visible` | off | 不隐藏/最小化 VR 视图（调试用；会占屏） |
| `--desktop-grab` | off | 合成器截图失败时回退到整桌面截图（**不要**用于正式测试） |
| `--hide-seconds S` | 10 | `launch` 后台守护启动后同步隐藏窗口的秒数 |

日志：`run/le2_agent_vNN.log`。`snapshot()` 会打印图片尺寸和分类统计，便于校准。

### 7.1 `run` 的状态机

| 分类 | 特征 | 动作 |
|---|---|---|
| `boot` | Oculus 闪屏、SteamVR dashboard/桌面视图、白屏 | 不点击，继续等 |
| `menu` | 亮灰背景，`p50>=40`，右下角有虚拟手（RB 区域高亮） | 悬停 + 扳机点击“继续” |
| `loading` | `p50==0` 的黑屏，或平坦灰色 `LOADING BANK` | 继续等 |
| `scene` | 暗色有纹理，`p50>=3`，`8<=mean<=42`，`std<=45` | 成功，抓 4 张证据 |
| `game_down` | 游戏进程消失 | 明确失败，不拿桌面画面瞎判 |

分类器阈值（基于 480×270 灰度图和右下 RB 区域 `x 264–480, y 121–270`）：

```text
p50 == 0                                             -> loading
mean >= 40 and std < 18 and p99 < 130                -> loading
mean >= 40 and p50 >= 40 and RB.std >= 20
    and RB.p99 >= 145 and RB.bright(>=150) >= 0.008  -> menu
mean >= 40                                           -> boot
p50 >= 3 and 8 <= mean <= 42 and std <= 45           -> scene
否则                                                  -> unknown
```

阈值是在当前 1440×1440 合成器预览 + 当前菜单布局下标定的。若 HMD 分辨率、UI 缩放或汉化布局变化导致误判，先跑 `shot` 收集样本，再调整 `classify()`，**不要**改成按屏幕坐标点击。

---

## 8. 后台运行与窗口行为

### 8.1 设计目标

- 启动/加载/游戏运行时，**不遮挡用户的显示屏**。
- `Headset Window` 必须留在任务栏，用户点击缩略图即可恢复并置顶。
- 用户手动恢复后，守护**不再**自动最小化，避免抢窗口。
- 截图不受用户切窗口影响（合成器预览）。

### 8.2 具体行为

| 窗口 | 行为 |
|---|---|
| 游戏窗口 `Lone Echo 2`（`WindowsClass`） | 启动后**最小化一次**，保留任务栏；用户可点任务栏恢复。引擎再次显示时守护不会重复干预，可重新 `launch` 或手动最小化 |
| `Headset Window`（vrcompositor，`Headset Window` 类） | 启动后**最小化一次**；先把恢复位置设到 `(0,0)` 全屏再最小化，保证点击任务栏能回到屏幕内；用户手动恢复后不再干预 |
| `VR 视图`（vrmonitor，`Qt5QWindowIcon`，标题 `VR 视图` / `VR View`） | 隐藏（冗余镜像，避免占屏） |
| SteamVR dashboard / systemui | 用 `vrcmd --hidedashboard` 释放输入焦点；视觉残留不影响输入 |

守护实现要点：

- `_parked_hwnds` 记录已停靠的窗口句柄；每个句柄只处理一次。用户恢复后守护不再干预。
- `BackgroundGuard` 线程随 `run` 启动；`launch` 会另起一个独立 `guard` 进程（命名互斥量防止重复），游戏退出约 20 秒后自行退出。
- 最小化后合成器仍在出帧（已验证）；不要改成 `SetWindowPos(-3000)` 移出屏幕——那样任务栏恢复会失效。
- 手动观看/调出大屏、以及手柄/键鼠操作见 **6.8–6.10**。

### 8.3 菜单位姿重标定（汉化后可能用到）

如果汉化后的主菜单布局改变，`(0.25, 1.5, -0.6)` 的“继续”射线可能落空：

1. 启动游戏到主菜单，`vrcmd --hidedashboard` 释放焦点。
2. 用 `deskearth_state.py --hand right --hand-pos X,Y,Z --hand-rot W,X,Y,Z --hold 2` 微调，直到截图里白色指针落在“继续”上。
3. 记录该位姿，改 `le2_agent.py` 里的 `MENU_HAND_POS` / `MENU_HAND_ROT`。
4. 仍用“先悬停、再扳机”的两步写入，不要用屏幕坐标点击。

---

## 9. 排障

### 9.1 游戏没有窗口 / 截图是桌面 / 误判为 menu

- 说明游戏已退出或截图走了桌面。正式流程必须用合成器预览；`--desktop-grab` 仅限本机调试，且会受用户窗口干扰。
- 检查 `loneecho2.exe` 是否还在；不在就是 `game_down`，见 9.6。

### 9.2 点击“继续”没反应

按顺序检查：

1. `le2_agent.py status --version vX`：`input_focus=True`？不是就 `vrcmd --hidedashboard`。
2. `openvr_role_monitor.py`：左右角色是否 `1/2`；缺角色先扳机恢复。
3. 菜单是否真的是主菜单（`screen=menu`），而不是 Oculus 闪屏（`boot`）。
4. 悬停和点击是否分两次写入；同一次写入可能来不及命中。
5. 位姿是否被汉化后的布局改变（8.3）。

### 9.3 硬件错误：`left/right touch controller is paired and powered`

- 角色被 SteamVR 清空。注入一次对应手的扳机点击即可恢复（6.4）。
- 确认 `power.turnOffControllersTimeout=0`；改配置后需重启 SteamVR。

### 9.4 输入焦点被 dashboard 抢走

- 现象：`ovrhook.log` 里 `inputfocus=0 overlay=1`，菜单不响应。
- 处理：`vrcmd --hidedashboard`；agent 每轮会自动调用。
- dashboard 的视觉残留（世界锁定面板）可能出现在旧版桌面镜像截图里；合成器左侧预览通常不含它。

### 9.5 合成器截图失败

- `TakeStereoScreenshot rc=108` / `Failed to get the correct textures`：通常是没有游戏在提交纹理（未启动或已崩溃），或瞬时无帧。Agent 会重试 3 次；持续失败就检查游戏进程。
- **不要**因此切回整桌面截图；先确认游戏在运行、SteamVR 正常。

### 9.6 游戏崩溃（LEVELLOAD / BugSplat）

- 转储目录：`C:\Games\LoneEcho2\_temp\crashes`
  - `rad_crashdump_*.dmp`、`.json`、`.log`
- 游戏自己的 `_local/r14logs/*.log` 可能长期 0 字节，不要依赖它判断状态。
- 偶发在加载关卡时崩溃；重跑 `run --relaunch` 通常可恢复。若 SteamVR 侧状态异常（例如 master process 丢失、角色反复丢失），关闭 SteamVR 后重新 `vrstartup.exe` 再跑。
- 若出现 `BsSndRpt64.exe` / BugSplat 窗口，关掉它后重试；它会占桌面。

### 9.7 SteamVR 找不到驱动 / 没有 HMD

```powershell
& "C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\vrpathreg.exe" show
```

确认 `deskearth` 指向 `<XRBENCH_ROOT>\tools\DesktopEarthVR\release\deskearth`。不对就运行修复脚本（需用户同意，会重启 SteamVR）。

### 9.8 `deskearth_state.py` 报 `OpenFileMapping failed`

- SteamVR / deskearth 驱动没起来，或驱动未注册；先确认 `vrserver.exe` 在运行、`vrpathreg show` 正常。
- 出现 `struct_size=384 local=368` 警告是正常的：驱动结构体尾部有扩展字段，脚本写入的前 368 字节字段偏移一致，不影响使用。

### 9.9 屏幕又被游戏盖住 / 任务栏点不开

- 不要移屏/隐藏 `Headset Window`；必须最小化。若旧守护还在移屏，先结束它：

```powershell
# 只结束我们自己的守护进程，不要杀别的 python
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*le2_agent.py*guard*' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

- 用 `le2_agent.py launch --version vX` 重新启动新守护；它会最小化窗口并保留任务栏。
- 想看窗口化的 `VR 视图`（SteamVR 镜像）：按 **6.10** 用 `--keep-mirror-visible` 或停掉守护后再打开。

### 9.10 手柄没反应 / Bridge 没检测到手柄

1. 先按一下 Xbox 键唤醒手柄；Bluetooth LE 手柄在待机时 Windows 能看到设备，但 XInput/`SDL` 会报未连接。
2. 看 Bridge 日志：

```powershell
Get-Content <XRBENCH_ROOT>\tools\DesktopEarthVR\logs\bridge.log -Tail 30
```

   正常应出现：

```text
SDL detected 1 gamepad(s) | Xbox Series X Controller [Xbox One/Series]
Selected one input source to prevent double input: Xbox Series X Controller ...
```

3. 如果日志里没有任何 `SDL detected`：
   - 重新启动 Bridge（热插拔每秒会刷新，但刚启动时更稳）；
   - 关闭 reWASD / DS4Windows / Virtual Desktop 等可能独占或虚拟化手柄的软件；
   - 换 USB 线直连试试；
   - 检查 `tools\DesktopEarthVR\release\config.json` 的 `preferredController` 是否为 `xbox`。
4. 如果日志里有 `INPUT ...` 但按键全是 0：
   - 确认按的是 Bridge 支持的手柄；
   - 确认没有另一个程序（包括 `run` 的内置 Bridge 或 `deskearth_state.py`）同时写共享内存。
5. XInput 自检（可选）：`XInputGetState(0)` 返回 `1167` 表示未连接；返回 `0` 且 `packet` 递增表示手柄活动。

### 9.11 清理残留

- 关闭游戏：`taskkill /IM loneecho2.exe /F`；守护约 20 秒后退出。
- 关闭崩溃报告器：`taskkill /IM BsSndRpt64.exe /F`（如存在）。
- 关闭手动 Bridge：`Stop-Process -Name DesktopEarthVRBridge -Force`（或按 `Esc`）。
- SteamVR 可以保留；没有测试任务时可不关。
- 不要结束用户自己的应用（Qoder、浏览器、QQ 等）。

---

## 10. 给汉化 agent 的测试要求

1. **每次实机测试用新的版本号**：`--version vNN`，并在截图/日志中保留，便于回溯。
2. **不要修改游戏本地化数据**；汉化资产/文本由你们自己的流程处理。测试只负责启动、输入、截图。
3. **优先用 `run` 自动闭环**；只有调试才用 `shot`/`status`/`launch`。
4. **不要按屏幕坐标点击**；输入是虚拟手柄扳机，与窗口位置/分辨率无关。菜单布局变化时按 8.3 重标定位姿。
5. **保持后台运行**：不要恢复/移动 `Headset Window` 到屏幕外；让守护最小化，用户需要时自己从任务栏打开。
6. **截图只取合成器预览**：不要 `win_probe.py shot` 抓桌面；不要用桌面截图判断菜单/场景。
7. 汉化后至少验证：
   - 主菜单文本显示正常、无豆腐块；
   - “继续”可点击并进入场景；
   - 场景内 HUD/字幕（如有）可见；
   - 4 张证据图均为 `scene`，yaw/forward 画面有变化。
8. 若汉化补丁需要重启游戏/SteamVR，按 9.6 的流程处理；不要擅自改电源/驱动/注册表，先问用户。
9. 测试结束关闭游戏和守护；SteamVR 可留给用户。
10. 用户要亲自用手柄看/玩时，按 6.8 启动手动 Bridge；**Bridge 与 `run` 不可同时运行**。观看大屏/VR 视图按 6.10，不要移屏。

---

## 11. 脚本与文件索引

| 文件 | 作用 |
|---|---|
| `scripts/le2_agent.py` | 主 agent：启动/注入、后台守护、焦点/角色、菜单点击、场景等待、合成器截图、状态分类 |
| `scripts/deskearth_state.py` | 直接写共享内存：HMD/手部位姿、扳机、触摸、按键；`--hold` 维持心跳 |
| `scripts/inject_multi.py` | 挂起启动进程 → 依次 `LoadLibraryW` 注入 DLL → 恢复 |
| `scripts/inject_dll.py` | 对已运行进程注入单个 DLL |
| `scripts/openvr_role_monitor.py` | 监控左右控制器角色、输入焦点、IsDisplayOnDesktop |
| `scripts/openvr_overlay_tool.py` | 查找/显示/隐藏 overlay；查看 dashboard 可见性 |
| `scripts/win_probe.py` | 窗口枚举/整桌面截图（仅调试，正式测试不要用） |
| `scripts/pad_server.py` | ViGEm 虚拟 Xbox 手柄（备用方案，当前闭环不需要） |
| `tools/ovrhook/` | MinHook 注入 DLL，记录 `ovr_GetInputState`/`ovr_GetSessionStatus` 到 `run/ovrhook.log` |
| `tools/DesktopEarthVR/` | 虚拟 HMD 驱动、安装/修复脚本、release |
| `tools/DesktopEarthVR/release/DesktopEarthVRBridge.exe` | 手动输入桥：Xbox 手柄（完整映射）/ 键鼠备用 → 共享内存 |
| `tools/DesktopEarthVR/release/config.json` | Bridge 配置（`preferredController`、灵敏度、飞行速度、渲染分辨率等） |
| `tools/DesktopEarthVR/logs/bridge.log` | Bridge 日志：选中的手柄、输入采样、错误 |
| `tools/DesktopEarthVR/release/docs/CONTROLLER_MAPPING_zh-CN.md` | 官方手柄/键鼠映射表 |
| `run/manual_bridge.pid` | 手动启动 Bridge 时记录的 PID（可选；用于收尾） |
| `tools/Revive-3.2.0/` | 官方 Revive |
| `tools/Revive-gammon/` | GammonRevive 兼容 DLL |
| `run/le2_agent_vNN.log` | 每次运行的 agent 日志 |
| `run/le2_launch_*.log` | 游戏 stdout（MQTT 连接失败等是正常噪声） |
| `run/ovrhook.log` | OVR 输入/会话状态诊断 |
| `screenshots/phase4/*.png` | 合成器预览证据 |

---

## 12. 当前状态与后续

已完成：

- Phase 0–2：基线、无头显 SteamVR、官方 Revive + LE2 启动与手柄覆盖。
- Phase 3：虚拟 Touch 位姿/扳机/按键注入，菜单可点击。
- Phase 4：后台闭环（菜单点击 → 场景加载 → 合成器截图），`v67` 验证成功；窗口最小化/任务栏恢复方案 `v68` 验证成功。
- 手动模式：`v80` 用 Xbox Series X Controller + DesktopEarthVR Bridge 实测成功，游戏内可操作，中文字幕正常显示。
- `v81`：驱动新增右侧 `a`、左侧 `x/y` 输入组件，Bridge 将 Xbox `A/X/Y` 映射为右手 Touch A、左手 Touch X/Y；LE2 的 `ovr_GetInputState` 实测收到 `buttons=0x1/0x100/0x200`。

未自动化/后续可做：

- 场景内移动（摇杆/手部零重力推进）与任务交互；手动模式可用手柄，但 Bridge 的左摇杆是虚拟 HMD 飞行，不等同 LE2 原生零重力推进；
- 任意菜单按钮的位姿标定；
- 场景内 HUD/字幕的自动 OCR 验证（可基于合成器截图）；
- 若需要“直接调用游戏内部按钮事件”，要逆向 R16 UI 派发链，成本和风险都高，不建议。

手动玩按 **6.8** 启动，观看大屏按 **6.10**；自动测试仍执行第 1 节的 `run`。测试结束后关闭游戏/守护/Bridge，SteamVR 可保留。
