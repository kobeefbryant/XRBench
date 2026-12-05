# Third-Party Notices

XRBench orchestrates external VR runtimes, drivers, and injectors on the user's machine.
It does **not** bundle proprietary game files or third-party binaries in its Git repository.

The following open-source projects are supported as external backends or optional tools:

1. **OpenXR-Simulator** (`elliotttate/OpenXR-Simulator`, MIT License)
   - Lightweight desktop OpenXR 1.0 runtime (D3D11/D3D12/Vulkan/OpenGL) with side-by-side stereo preview,
     burst capture, and JSON IPC control.
   - Used as XRBench's `openxr_sim` backend, extended via `native/openxr_simulator_outofproc.patch` and `native/xrbench_shm.h` for decoupled out-of-process rendering and full controller input.

2. **Khronos Vulkan-Headers** (Apache-2.0 License)
   - Header-only build dependency for compiling `openxr_simulator.dll` locally.

2. **DesktopEarthVR / deskearth** (MIT License)
   - OpenVR external virtual HMD & controller driver + SDL3 bridge.
   - Used as XRBench's `steamvr_deskearth` backend (for SteamVR / OpenVR / Revive games).

3. **Revive** (BSD-3-Clause License) & **GammonRevive**
   - Compatibility layer translating Oculus PC SDK calls to OpenVR/OpenXR.
   - Used optionally via XRBench's `revive` injector for legacy Oculus PC titles (e.g., Lone Echo II).

4. **UEVR** (praydog/UEVR, MIT License)
   - Universal Unreal Engine VR Injector.
   - Supported via XRBench's `uevr` injector adapter.

5. **MinHook** (BSD-2-Clause License)
   - Optional hooking library used in diagnostic DLLs such as `ovrhook`.
