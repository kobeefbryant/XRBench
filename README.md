<p align="center">
  <img src="assets/xrbench_icon.svg" width="96" height="96" alt="XRBench Icon" />
</p>

<h1 align="center">XRBench — Headless VR Debug, Launcher & Stereo-Inspection Harness</h1>

<p align="center">
  A modular Windows headless VR launcher, debugging viewer, and stereo-inspection harness for <b>OpenXR</b>, <b>UEVR</b>, <b>OpenVR / SteamVR</b>, and <b>Oculus (Revive)</b> games — no physical headset required.
</p>

<p align="center">
  <a href="README_zh.md">简体中文</a> · <b>English</b> · <a href="AGENTS.md">AGENTS.md</a> · <a href="docs/ARCHITECTURE.md">Architecture</a> · <a href="THIRD_PARTY_NOTICES.md">Third-Party Notices</a>
</p>

---

## Foundation & Architecture

XRBench's OpenXR runtime layer is built on top of **[elliotttate/OpenXR-Simulator](https://github.com/elliotttate/OpenXR-Simulator)** (MIT License), extended with an out-of-process dual-shared-memory bridge ([openxr_simulator_outofproc.patch](native/openxr_simulator_outofproc.patch)) and paired with a custom native Win32/GDI+ GUI launcher, standalone viewer, and Python VR diagnostics suite:

1. **Native Modern GUI Launcher (`XRBench.exe`, `native/xrbench_launcher.cpp`)**:
   - Zero-console Win32 + GDI+ desktop launcher with **1-click Light / Dark mode** (auto-follows Windows 11 system theme + DWM titlebar styling), extracted game icons, live running/UEVR-injected badges, **Launch & Auto-Inject UEVR** (5/8/12/18/25s segmented delay pills, max-RSS bootstrapper filter, cancel countdown anytime), **Launch Only (wait for Main Menu)** + **Inject Now / global `Ctrl+Alt+U`**, **Close Game** (graceful `WM_CLOSE` with force-terminate fallback), **Uninject UEVR** (clean flat-screen relaunch or full unload, since UEVR lacks `DLL_PROCESS_DETACH` and cannot be safely hot-ejected via `FreeLibrary`), 1-click viewer launch, OpenXR ActiveRuntime switcher, and **Add Game (.exe)**.
2. **`openxr_sim` backend** (patched `openxr_simulator.dll` + standalone `xrbench_viewer.exe`):
   - Ideal for **UEVR (Unreal Engine 4/5)** games and native **OpenXR** titles.
   - True **out-of-process decoupled architecture**: `openxr_simulator.dll` hides its in-process window and streams double-buffered **`1920×1080` BGRA8** stereo frames over `Local\XRBenchFrameShmV1`, while `xrbench_viewer.exe` streams 6DOF head (with `Q/E` 360° barrel roll) + full dual VR controller poses/buttons + Xbox Gamepad (DeskEarth mode) over `Local\XRBenchInputShmV1`.
3. **`steamvr_deskearth` backend** (SteamVR + DesktopEarthVR + optional Revive):
   - Ideal for **OpenVR/SteamVR** games and legacy **Oculus PC** games via Revive.

---

## Highlights (v0.3.0)

- **Modern Light & Dark GUI Launcher (`XRBench.exe`)**: Double-click to browse configured games, launch & auto-inject UEVR, or wait for the main menu and hit `Ctrl+Alt+U`.
- **Per-Monitor V2 HiDPI + `1920×1080` External RT + Aspect-Preserving Zero-Artifact Double Buffer**: Crisp scaling on 125%/150% displays, zero stretching, zero side-margin artifacts or flicker.
- **Customizable 4-Corner Translucent Shortcut HUD (`F11`)**: Top-Left / Top-Right / Bottom-Left / Bottom-Right / Hidden with 3 opacity levels and unfocused-window warning indicator.
- **Dual Control Modes (`F10`), Dedicated Body Turn Keys, Non-Space Camera Elevation (`T / G`), & Anti-IME Lock**:
  - **Free-Cam 6DOF (default)**: `WASD` + `T/G` camera up/down (freeing `Space` for in-game Jump/A), Right-Drag look, `Q/E` 360° barrel roll, `R` level roll, `Home` reset.
  - **Game Control Mode**: `WASD` → Left VR Thumbstick walk, **`← / →` → Right VR Thumbstick character body turn (rotates HUD with body without twisting head)**, `T/G` camera elevation, `LMB` Attack / Right Trigger, `Ctrl` Left Trigger, `X` Grip, `Shift` Sprint, `Space/C/F/V` ABXY, `Esc/Insert` forwarded to host game.
  - **Anti-IME Lock**: Disables CJK IME composition on the viewer canvas (`ImmAssociateContext(hwnd, nullptr)`) so movement keys never trigger IME popups.
- **Native DPI-Aware Settings Dialog (`F12`) & Per-Game Custom Keybindings**: Persisted in `config/xrbench_settings.json` with auto-switching per detected game executable stem.
- **Dynamic Per-Game Adapter Menu (`Game Tools`, `adapters/<ExeStem>.json`)**: Zero-recompile JSON adapters auto-loaded by process stem (includes `adapters/HogwartsLegacy.json` and `adapters/_template_uevr.json`).
- **Automated Stereo-Mismatch & Temporal Flicker Analysis (`xrbench burst` / `xrbench record`)**: Parallax-aligned L/R stereo diff heatmaps, `A→B→A` oscillation detection, real-time + slow-motion `.mp4` encoding, and synchronized log bundling.

---

## Quick Start

### 1. Install Python Package & Local Config

```powershell
python -m pip install -e .
Copy-Item local_config.example.json local_config.json
# Edit local_config.json with your local game / UEVR / SteamVR paths (gitignored)
```

### 2. Build Native Runtime, Viewer & Launcher (Windows / VS2022)

```powershell
powershell -ExecutionPolicy Bypass -File native\build_native.ps1
powershell -ExecutionPolicy Bypass -File native\activate_xrbench_runtime.ps1
```

### 3. Launch via GUI (`XRBench.exe`) or CLI

Double-click **`XRBench.exe`** in the repository root, or use the CLI:

```powershell
# Preflight checks (including dual-path Epic EOSOVH detection)
python -m xrbench doctor -p hogwarts_legacy_uevr

# Launch standalone out-of-process viewer (detaches by default; F11 HUD corner, F12 Settings)
python -m xrbench viewer --mode both

# Inject UEVR into running game
python -m xrbench inject -p hogwarts_legacy_uevr

# Query/set UE4/UE5 CVars or UEVR values live in the background
python -m xrbench cvar -p hogwarts_legacy_uevr --set r.LightCulling.Quality=0 --get r.LightCulling.Quality

# Record 60 GPU-composed stereo frames -> stereo_realtime.mp4 + stereo_slowmo.mp4 + flicker/stereo heatmaps
python -m xrbench record -p hogwarts_legacy_uevr --source burst --frames 60 --tag glass_burst
```

### 4. Restore Physical Headset (Virtual Desktop / SteamVR / Oculus)

Click **Restore Real HMD** in `XRBench.exe`, or run:

```powershell
powershell -ExecutionPolicy Bypass -File native\deactivate_xrbench_runtime.ps1
```

---

## License

MIT License — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
