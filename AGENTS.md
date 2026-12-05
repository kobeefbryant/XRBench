# AGENTS.md — XRBench Engineering & Handoff Guide

> Last Updated: 2026-12-05 (v0.3.0)
> Purpose: Concise architecture, build, and troubleshooting reference for contributors and AI agents.

---

## 1. Architecture & Components

`XRBench` is a Windows 10/11 headless VR launcher, out-of-process viewer, and stereo-inspection harness with four layers:

1. **OpenXR Simulated Runtime Layer (based on [elliotttate/OpenXR-Simulator](https://github.com/elliotttate/OpenXR-Simulator))**
   - Source checkout: `native/openxr_simulator/` (built artifacts: `native/openxr_simulator/bin/openxr_simulator.dll` & `openxr_simulator.json`)
   - Out-of-process bridge: `native/openxr_simulator_outofproc.patch` + `native/xrbench_shm.h`
   - Key behavior:
     - Hides the in-process preview window whenever an external viewer is alive;
     - Renders `1920×1080` (`960×1080`/eye) BGRA8 stereo frames double-buffered into `Local\XRBenchFrameShmV1`;
     - Reads 6DOF HMD pose (including continuous 360° barrel roll) and dual VR controller poses/thumbsticks/buttons via seqlock from `Local\XRBenchInputShmV1`.
2. **Native Zero-Console GUI Launcher (`native/xrbench_launcher.cpp` → `XRBench.exe`)**
   - Built with MSVC `/SUBSYSTEM:WINDOWS /utf-8`, Per-Monitor V2 HiDPI, Windows 11 DWM chrome, 100% double-buffered GDI+ UI with **Light & Dark theme toggle** (auto-detects `AppsUseLightTheme`, persists to `config/xrbench_launcher.json`), and embedded multi-res icon (`native/xrbench.ico` generated from `assets/xrbench_icon.svg` via `native/gen_icon.py`).
   - Loads `profiles/*.json` merged with gitignored `local_config.json`, extracts `.exe` icons, monitors live PIDs (max-RSS picker skips small launcher bootstrappers) and `UEVRBackend.dll` status, supports Launch & Auto-Inject (with cancel), Launch Only (wait for main menu), Inject Now / global `Ctrl+Alt+U`, **Close Game** (graceful `WM_CLOSE` → force fallback), **Uninject UEVR** (clean flat relaunch / full unload), OpenXR runtime switching (`activate_xrbench_runtime.ps1` / `deactivate_xrbench_runtime.ps1`), and Add Game (`.exe`).
3. **Standalone Out-of-Process Viewer (`native/xrbench_viewer.cpp` → `native/openxr_simulator/bin/xrbench_viewer.exe`)**
   - Per-Monitor V2 HiDPI + persistent offscreen double buffer (`backDC`) + aspect-preserving scaling;
   - Customizable 4-corner translucent shortcut HUD (`F11`) with focus warning;
   - Dual control modes (`F10`): Free-Cam 6DOF (`WASD` + `T/G` elevation, `Q/E` 360° roll) ↔ Game Control (`WASD` left stick walk, `←/→` right stick character body turn, `LMB` attack/right trigger, `Ctrl` left trigger, `X` grip, `Space/C/F/V` ABXY);
   - Anti-CJK-IME lock (`ImmAssociateContext(hwnd, nullptr)`), native DPI-aware Settings dialog (`F12`, persisted to `config/xrbench_settings.json` with per-game overrides), dynamic Per-Game Adapter Menu (`adapters/<ExeStem>.json`), and off-screen background game parking (`F7` / `F8`).
4. **Python CLI, Injectors & Stereo/Flicker Diagnostics (`xrbench/`)**
   - Entry point: `python -m xrbench`
   - Backends: `xrbench/backends/openxr_sim.py` and `xrbench/backends/steamvr_deskearth.py`
   - Injectors: `xrbench/injectors/uevr.py` (dual-path Epic `EOSOVH` check), `dll_injector.py`, `revive.py`
   - Diagnostics: `uevr_ipc.py` (`data/xrbench_cmd.json` bridge writing `{"id":"idle"}` after execution), `stereo_analyzer.py`, `video_recorder.py`, `window_automation.py`
   - Unit tests: `python -m unittest discover -s tests -v` (9/9 PASS)

---

## 2. Build & Test Commands

```powershell
# Full native build (openxr_simulator.dll + xrbench_viewer.exe + XRBench.exe)
powershell -ExecutionPolicy Bypass -File native\build_native.ps1

# Regenerate multi-resolution Windows .ico from assets/xrbench_icon.svg
python native\gen_icon.py

# Activate / deactivate XRBench OpenXR runtime (elevates via UAC)
powershell -ExecutionPolicy Bypass -File native\activate_xrbench_runtime.ps1
powershell -ExecutionPolicy Bypass -File native\deactivate_xrbench_runtime.ps1

# Run unit tests
python -m unittest discover -s tests -v
```

---

## 3. Known Gotchas & Conventions

1. **Never minimize UE4/DXGI games during VR preview**: Minimizing collapses the swapchain viewport to `0×0` and halts `Present()`, freezing frames and stalling UEVR injection (`Last chance encountered for hooking`). Use `F7` off-screen parking instead.
2. **Epic `EOSOVH` vs UEVR `XInputHook`**: Epic's overlay DLL (in either `Epic Online Services\managedArtifacts` or `%LOCALAPPDATA%\Epic Games\Launcher\Overlay`) hooks `GetProcAddress` / IAT for `XInputGetState`, which can prevent vanilla UEVR from spoofing gamepad connection and trigger repeated `activate_window()` focus stealing. Use a PE-export-resolving `XInputHook` build of `UEVRBackend.dll` or disable the overlay DLL.
3. **Avoid runtime batch-toggling pipeline-rebuild CVars**: In Unreal Engine 4/5 games, avoid batch-mutating `r.EarlyZPass`, `r.SeparateTranslucency`, or `r.NGX.DLSS.Enable` while rendering live frames.
4. **Adding a new game's debug menu**: Copy `adapters/_template_uevr.json` to `adapters/<ExeStem>.json` — no C++ rebuild required.
5. **Keeping personal paths out of Git**: Machine-specific game/tool paths belong strictly in gitignored `local_config.json`, `config/xrbench_settings.json`, and `config/xrbench_launcher.json`.
