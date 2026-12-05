# XRBench Architecture

## 1. Layered Overview

XRBench builds its OpenXR simulation runtime on top of [elliotttate/OpenXR-Simulator](https://github.com/elliotttate/OpenXR-Simulator) (MIT) and adds an out-of-process native Windows frontend + dual-backend Python diagnostics harness:

```text
User Entry Points
  ├── XRBench.exe (`native/xrbench_launcher.cpp`)
  │     └── Modern Light/Dark Win32+GDI+ GUI launcher, live PID/UEVR badges,
  │         auto/manual UEVR injection, global Ctrl+Alt+U hotkey, runtime switcher
  ├── xrbench_viewer.exe (`native/xrbench_viewer.cpp`)
  │     └── Decoupled HiDPI 60 FPS viewer, 4-corner translucent shortcut HUD,
  │         6DOF + 360° barrel roll + GamePlay body-turn/trigger mode, anti-IME,
  │         per-game keybinding settings, JSON Game Tools menu (`adapters/*.json`)
  └── Python CLI (`python -m xrbench`)
        ├── Profile Loader (`xrbench.config`: profiles/*.json + gitignored local_config.json)
        ├── Runtime Backends (`xrbench.backends`)
        │     ├── OpenXRSimBackend        -> patched `openxr_simulator.dll` + dual SHM + JSON IPC
        │     └── SteamVRDeskEarthBackend -> DeskEarth SHM + OpenVR IVRSystem/IVRScreenshots
        ├── Injectors (`xrbench.injectors`)
        │     ├── UEVRInjector            -> UEVRBackend + openxr_loader + PluginNullifier + dual-path EOSOVH check
        │     ├── ReviveInjector          -> LibRevive64 + GammonRevive64 + ovrhook
        │     └── dll_injector            -> CreateRemoteThread(LoadLibraryW)
        └── Diagnostics (`xrbench.diagnostics`)
              ├── stereo_analyzer         -> L/R parallax-aligned stereo diff + A->B->A flicker heatmaps
              ├── video_recorder          -> real-time & slow-motion stereo MP4 encoder
              ├── uevr_ipc                -> background CVar/Lua command bridge (`data/xrbench_cmd.json`)
              ├── window_automation       -> PrintWindow grid screenshots + background PostMessageW
              └── log_collector           -> synchronized UEVR / Engine.ini / OpenXR-Sim log bundler
```

## 2. Out-of-Process Dual Shared-Memory Protocol (`native/xrbench_shm.h`)

- **`Local\XRBenchFrameShmV1`** (`openxr_simulator.dll` → `xrbench_viewer.exe`):
  - Double-buffered `1920×1080` (`960×1080`/eye) BGRA8 stereo frames + host PID + frame sequence + head pose metadata.
  - When an external viewer heartbeat is active, `openxr_simulator.dll` hides its in-process preview window so the host game stays cleanly in the background.
- **`Local\XRBenchInputShmV1`** (`xrbench_viewer.exe` / Python → `openxr_simulator.dll`):
  - Seqlock-protected 6DOF head pose (X/Y/Z + Yaw/Pitch/continuous 360° Roll) + full dual VR controller poses, triggers, grips, thumbsticks, and buttons.

## 3. Why Dual Backends?

| Game Category | Examples | Best Virtual Backend | Why |
|---|---|---|---|
| **UEVR (OpenXR) & Native OpenXR** | UE4/UE5 UEVR titles, native OpenXR apps | **`openxr_sim`** (`OpenXR-Simulator` + XRBench SHM) | Native D3D11/D3D12/Vulkan/OpenGL, `1920×1080` decoupled out-of-process viewer, GPU burst capture, projection logs |
| **SteamVR / OpenVR & Oculus PC (via Revive)** | Legacy OpenVR / Oculus PC titles | **`steamvr_deskearth`** (SteamVR + DeskEarth) | External OpenVR HMD/controller driver (`Local\DesktopEarthVRSharedStateV1`), Revive injection, `IVRScreenshots_001` |

## 4. Stereo Mismatch & Flicker Debugging Pipeline

1. Run the target game against `openxr_sim` and position the camera facing the suspected shader/material.
2. Run:
   ```powershell
   python -m xrbench record -p hogwarts_legacy_uevr --source burst --frames 60 --tag baseline
   ```
3. XRBench captures 60 consecutive GPU-composed stereo L+R frames, dumps `projection_log.json` and synchronized engine/UEVR logs, generates stereo-diff & temporal-flicker heatmaps, and encodes real-time + slow-motion `.mp4` videos.
4. Toggle one CVar live via `python -m xrbench cvar` and re-capture to quantify the exact before/after delta.
