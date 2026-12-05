<p align="center">
  <img src="assets/xrbench_icon.svg" width="96" height="96" alt="XRBench Icon" />
</p>

<h1 align="center">XRBench（无头显 VR 调试与双眼立体画面分析套件）</h1>

<p align="center">
  模块化的 Windows 无头显 VR 启动、调试与立体渲染排查套件，统一支持 <b>OpenXR</b>、<b>UEVR</b>、<b>OpenVR / SteamVR</b> 与 <b>Oculus（Revive）</b> 游戏——无需佩戴实体 VR 头显即可进行立体画面排错、操控调试与自动化回归。
</p>

<p align="center">
  <b>简体中文</b> · <a href="README.md">English</a> · <a href="AGENTS.md">开发者指南 AGENTS.md</a> · <a href="docs/ARCHITECTURE.md">架构文档</a> · <a href="THIRD_PARTY_NOTICES.md">第三方开源许可</a>
</p>

---

## 技术基础与架构定位

**XRBench 的 OpenXR 运行时层以开源项目 [elliotttate/OpenXR-Simulator](https://github.com/elliotttate/OpenXR-Simulator)（MIT 许可）为基础**，在其之上做了跨进程双共享内存改造，并配套自研了现代化原生 Win32 图形启动器、独立预览器与 Python 立体分析套件：

| 组件 | 基础与职责 |
| :--- | :--- |
| **图形化游戏启动与注入器**（`native/xrbench_launcher.cpp` → `XRBench.exe`） | 类似 UEVRDeluxe 的无控制台原生 Win32 + GDI+ 桌面启动器：支持 **浅色 / 深色双主题实时切换**（默认跟随 Windows 11 系统主题）、自动提取游戏图标与实时运行/注入状态、**一键启动并自动注入 UEVR**、**启动后等进主菜单手动注入**、**全局热键 `Ctrl+Alt+U` 直接注入**、**一键关闭游戏**、**取消注入 UEVR（倒计时取消 / 已注入时纯平无注入重启或彻底卸载）**、一键拉起独立预览器、一键切换 OpenXR 运行时与添加任意 `.exe` 游戏。 |
| **OpenXR 模拟运行时**（`native/openxr_simulator` → `openxr_simulator.dll`） | 基于 `elliotttate/OpenXR-Simulator` 打跨进程双共享内存补丁（[openxr_simulator_outofproc.patch](native/openxr_simulator_outofproc.patch)）：隐藏进程内旧预览窗，将 **1920×1080 双眼并排 BGRA8 画面**写入 `Local\XRBenchFrameShmV1`，并从 `Local\XRBenchInputShmV1` 无锁读取外部 6DOF 头显与双 VR 手柄状态。 |
| **独立跨进程预览器**（`native/xrbench_viewer.cpp` → `xrbench_viewer.exe`） | 自研原生 Win32 C++ 独立进程查看与控制器：Per-Monitor V2 高 DPI 自适应、离屏双缓冲零残影渲染、四角半透明快捷键浮窗、防卡中文输入法、后台驻留/弹出游戏窗口管理、DeskEarth 风格 Xbox 手柄、按游戏独立自定义键位设置窗与数据驱动游戏工具菜单。 |
| **SteamVR / OpenVR 后端**（`xrbench/backends/steamvr_deskearth.py`） | 面向 OpenVR 与 Oculus（Revive）游戏，驱动 `Local\DesktopEarthVRSharedStateV1` 与 `IVRScreenshots_001`。 |
| **Python 调试与立体分析套件**（`xrbench/`） | 统一双语 CLI、UEVR/Revive 注入器、`xrbench cvar` 后台 Lua/CVar IPC 桥、`xrbench doctor` 环境体检（含双路径 Epic `EOSOVH` 检测）、立体视差补偿双眼差异分析与 `A→B→A` 奇偶帧闪烁热力图/MP4 录制。 |

---

## v0.3.0 主要特性

- **现代双主题原生图形启动器（`XRBench.exe`）**：
  - 支持 **现代浅色模式 / 暗黑赛博视镜模式** 一键切换（同步适配 Windows 11 原生 DWM 标题栏），自动记忆主题与延迟偏好；
  - 支持 **一键启动并自动注入（5/8/12/18/25s 分段延迟胶囊，智能跳过启动器壳子进程）** 与 **手动等主菜单注入（全局 `Ctrl+Alt+U`）**。
- **高 DPI 清晰度与比例画质**：
  - 独立预览器启用 **Per-Monitor V2 DPI 感知**，外部预览在线时自动以 **1920×1080（单眼 960×1080）** 渲染；
  - 默认**保持原始画面比例缩放**，采用**持久化离屏双缓冲（`backDC`）**彻底消除缩放/最大化黑边残影与闪烁。
- **四角半透明快捷键浮窗（`F11`）**：
  - 可在 **左上角 / 右上角 / 左下角 / 右下角 / 隐藏** 间切换，三档透明度（55% / 72% / 86%），失焦时标题栏黄色警示。
- **双操控模式（`F10`）+ 人物转身 + 非空格相机升降 + 防卡中文输入法**：
  - **自由相机 6DOF 模式（默认）**：`WASD` 平面漫游、`T / G` 相机上升/下降（不占空格）、`鼠标右键拖拽` 转动视角、`Q / E` 连续 360° 桶滚、`R` 水平回正、`Home` 重置头部；
  - **游戏操控模式**：`WASD` 驱动左 VR 摇杆（角色走路）、`← / →` 驱动右 VR 摇杆（**人物身体左右转身**，连带游戏 HUD 转向，不叠加扭头）、`T / G` 调节相机高度、`鼠标左键 (LMB)` 攻击/右扳机、`Ctrl` 左扳机、`X` 握持、`Shift` 冲刺、`Space/C/F/V` 对应 ABXY、`Esc/Insert` 转发至游戏；
  - **防卡中文输入法**：预览窗默认禁用 IME 组合框（`ImmAssociateContext(hwnd, NULL)`），按方向/移动键不弹拼音候选框。
- **原生「设置(S)」窗口（`F12`）与分游戏独立快捷键**：
  - 支持全局默认与按游戏进程名独立自定义（保存于 `config/xrbench_settings.json`，检测到游戏自动切换）。
- **数据驱动「游戏工具(G)」菜单（`adapters/<ExeStem>.json`）**：
  - 无需重编 C++ 即可为任意游戏扩展调试菜单。内置 [HogwartsLegacy.json](adapters/HogwartsLegacy.json)（昼夜切换、锁定白天、玻璃闪烁修复 `r.LightCulling.Quality=0/1`、高帧率开关、`UI_FollowView` 开关）与通用模板 [_template_uevr.json](adapters/_template_uevr.json)。
- **窗口与驻留管理**：
  - `F8` 弹出原游戏窗口到前台操作 Esc 菜单；`F7` 移出屏幕后台驻留保持 UE4/DXGI 满帧渲染不最小化断帧。

---

## 快捷键速查（均可在 `F12` 设置窗按游戏自定义）

| 快捷键 | 功能 |
| :--- | :--- |
| **`Ctrl+Alt+U`**（全局） | 启动器运行时，在游戏主菜单随时一键注入 UEVR |
| **`F1` – `F5`** | 仅左眼 / 双眼并排(SBS) / 仅右眼 / 实时双眼差异热力图 / 红青 3D |
| **`F6`** | 开关 Xbox 手柄（DeskEarth 模式，`Back` 切换头部漫游 / 双 VR 手柄） |
| **`F7` / `F8` / `F9`** | 隐藏游戏到屏幕外驻留（不断帧） / 弹出原游戏窗口到前台 / 强制释放鼠标锁定 |
| **`F10`** | 切换 **自由相机 6DOF 模式** ↔ **游戏操控模式** |
| **`F11` / `F12`** | 循环切换四角半透明快捷键浮窗位置 / 打开设置与分游戏键位自定义窗口 |
| **`W A S D` + `T / G`** | 前后左右移动（游戏模式为角色走路） + **相机上升 / 下降（双模式通用，不占空格）** |
| **`鼠标右键拖拽` / `← →`** | 转动头显视角（扭头） / 游戏模式下 `← →` 控制**人物身体左右转身** |
| **`Q / E` / `R` / `Home`** | 360° 桶滚 / 桶滚水平回正 / 重置头部姿态 |
| **`左键` / `Ctrl` / `X` / `Space F C V`** | 游戏操控模式：攻击(右扳机) / 瞄准(左扳机) / 握持 / A X B Y 键 |

---

## 快速上手

### 1. 安装依赖与本地路径配置

```powershell
python -m pip install -e .
Copy-Item local_config.example.json local_config.json
# 编辑 local_config.json 填入本机游戏目录、UEVR 与 SteamVR 路径（该文件已被 .gitignore 忽略）
```

### 2. 编译跨进程运行时、独立预览器与图形启动器（Windows / VS2022）

```powershell
# 克隆上游 OpenXR-Simulator 与 Vulkan-Headers 后应用补丁构建（详见 docs/ARCHITECTURE.md）
powershell -ExecutionPolicy Bypass -File native\build_native.ps1
powershell -ExecutionPolicy Bypass -File native\activate_xrbench_runtime.ps1
```

### 3. 日常使用（推荐直接双击图形启动器 `XRBench.exe`）

双击项目根目录的 **`XRBench.exe`**（零控制台黑框）：
- 在左侧选择游戏（或点击 **`+ 添加游戏`** 选择任意 UE/VR 游戏 `.exe`）；
- **自动模式**：点击 **「启动游戏并自动注入 UEVR」**（自动拉起预览器 → 启动游戏 → 等待延迟 → 自动识别真实主进程并注入 UEVR；倒计时中可随时点 **「取消自动注入」**）；
- **手动等主菜单模式**：点击 **「启动游戏（等加载到主菜单后手动注入）」**，进入主菜单后点击 **「立即注入 UEVR」** 或直接按全局热键 **`Ctrl+Alt+U`**；
- **关闭游戏 / 取消注入 UEVR**：游戏运行时可一键点击 **「关闭游戏」**（先发 `WM_CLOSE` 安全退出，超时自动清理残余游戏进程，绝不误杀 Epic 等启动器）；若游戏已注入 UEVR，注入按钮会自动变为 **「取消注入 UEVR（纯平重启 / 彻底卸载）」**，支持一键关闭并重启为纯平无注入模式（因 UEVR 深度挂钩 D3D12/引擎且无 `DLL_PROCESS_DETACH`，强行热卸载 DLL 会导致游戏崩溃；如只需临时暂停 VR 画面不退游戏，可在游戏内按 `Insert` 勾选 `Disable VR Entirely`）。

也支持命令行自动化调试：

```powershell
# 环境体检
python -m xrbench doctor -p hogwarts_legacy_uevr

# 启动独立预览器（默认后台分离；--wait 阻塞等待）
python -m xrbench viewer --mode both

# 注入 UEVR 到运行中游戏
python -m xrbench inject -p hogwarts_legacy_uevr

# 后台读写 UE 渲染参数（零焦点抢占）
python -m xrbench cvar -p hogwarts_legacy_uevr --set r.LightCulling.Quality=0 --get r.LightCulling.Quality

# 录制 60 帧 GPU 立体连拍 + 慢动作 MP4 + 闪烁/双眼差异热力图
python -m xrbench record -p hogwarts_legacy_uevr --source burst --frames 60 --tag glass_test
```

### 4. 恢复实体 VR 头显（Virtual Desktop / SteamVR / Oculus）

在 `XRBench.exe` 右上角点击 **「切回实体头显」**，或执行：

```powershell
powershell -ExecutionPolicy Bypass -File native\deactivate_xrbench_runtime.ps1
```

---

## 开源许可

MIT License — 详见 [LICENSE](LICENSE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
