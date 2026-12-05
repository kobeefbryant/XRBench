#pragma once

#include <Windows.h>
#include <cstdint>
#include <cstring>
#include <cstdlib>

// XRBench Out-of-Process Shared-Memory IPC (MIT License)
// Decouples rendering preview & input capture from the host VR game process:
//   - Local\XRBenchFrameShmV1 : runtime DLL -> standalone xrbench_viewer.exe (double-buffered BGRA8)
//   - Local\XRBenchInputShmV1 : xrbench_viewer.exe / XRBench Python -> runtime DLL (seqlock 6DOF + full controllers)

namespace xrbench_shm {

inline constexpr wchar_t kFrameShmName[] = L"Local\\XRBenchFrameShmV1";
inline constexpr wchar_t kInputShmName[] = L"Local\\XRBenchInputShmV1";

inline constexpr uint32_t kFrameMagic = 0x46425258u; // 'XRBF'
inline constexpr uint32_t kInputMagic = 0x49425258u; // 'XRBI'
inline constexpr uint32_t kProtocolVersion = 1u;

inline constexpr uint32_t kMaxFrameWidth = 1920u;
inline constexpr uint32_t kMaxFrameHeight = 1080u;
inline constexpr size_t kMaxFrameBytes = (size_t)kMaxFrameWidth * (size_t)kMaxFrameHeight * 4u;

enum InputFlags : uint32_t {
    kFlagViewerAlive    = 1u << 0,
    kFlagHeadOverride   = 1u << 1,
    kFlagForceBothEyes  = 1u << 2,
};

enum HandButtonBits : uint32_t {
    kBtnTrigger         = 1u << 0,
    kBtnGrip            = 1u << 1,
    kBtnMenu            = 1u << 2,
    kBtnPrimary         = 1u << 3, // A / X
    kBtnSecondary       = 1u << 4, // B / Y
    kBtnThumbstickClick = 1u << 5,
};

#pragma pack(push, 8)
struct FrameShm {
    uint32_t magic;
    uint32_t version;
    uint32_t maxWidth;
    uint32_t maxHeight;
    volatile LONG writeIndex; // 0 or 1: latest completed buffer
    volatile LONG frameSeq;   // monotonically increasing completed frame count
    uint32_t hostPid;
    uint32_t reserved0;
    uint32_t width[2];
    uint32_t height[2];
    uint32_t format[2];       // 0 = BGRA8 top-down
    uint32_t frameIndex[2];
    uint64_t timestampMs[2];
    float headPose[2][6];     // x, y, z, yaw, pitch, roll (radians)
    uint8_t pixels[2][kMaxFrameBytes];
};

struct HandInput {
    float posX, posY, posZ;
    float yaw, pitch, roll;   // radians, relative to head
    float trigger;            // 0..1
    float grip;               // 0..1
    float thumbstickX;        // -1..1
    float thumbstickY;        // -1..1
    uint32_t buttons;         // HandButtonBits
    uint32_t active;          // 1 = override controller state
};

struct InputPayload {
    uint64_t heartbeatMs;
    uint32_t flags;           // InputFlags
    uint32_t viewerPid;
    float headX, headY, headZ;
    float headYaw, headPitch, headRoll; // radians
    HandInput hands[2];       // 0 = left, 1 = right
};

struct InputShm {
    uint32_t magic;
    uint32_t version;
    uint32_t structSize;
    volatile LONG seq;        // seqlock: odd = writing, even = stable
    InputPayload payload;
};
#pragma pack(pop)

// ---------------- Runtime-side helpers (used inside openxr_simulator.dll) ----------------

struct RuntimeBridge {
    HANDLE frameMap = nullptr;
    FrameShm* frameView = nullptr;
    HANDLE inputMap = nullptr;
    InputShm* inputView = nullptr;
    bool envExternalViewer = false;
    bool initialized = false;

    void EnsureInit() {
        if (initialized) return;
        initialized = true;
        char envBuf[16]{};
        if (GetEnvironmentVariableA("XRBENCH_EXTERNAL_VIEWER", envBuf, sizeof(envBuf)) > 0) {
            envExternalViewer = (envBuf[0] == '1' || envBuf[0] == 't' || envBuf[0] == 'T');
        }
        // Create or open the frame shared memory so any viewer launched before or after attaches immediately.
        const DWORD sizeHi = (DWORD)((uint64_t)sizeof(FrameShm) >> 32);
        const DWORD sizeLo = (DWORD)((uint64_t)sizeof(FrameShm) & 0xFFFFFFFFull);
        frameMap = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, sizeHi, sizeLo, kFrameShmName);
        if (frameMap) {
            frameView = reinterpret_cast<FrameShm*>(MapViewOfFile(frameMap, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(FrameShm)));
            if (frameView && frameView->magic != kFrameMagic) {
                frameView->version = kProtocolVersion;
                frameView->maxWidth = kMaxFrameWidth;
                frameView->maxHeight = kMaxFrameHeight;
                frameView->writeIndex = 0;
                frameView->frameSeq = 0;
                frameView->hostPid = GetCurrentProcessId();
                MemoryBarrier();
                frameView->magic = kFrameMagic;
            } else if (frameView) {
                frameView->hostPid = GetCurrentProcessId();
            }
        }
        TryOpenInput();
    }

    void TryOpenInput() {
        if (inputView) return;
        inputMap = OpenFileMappingW(FILE_MAP_READ, FALSE, kInputShmName);
        if (inputMap) {
            inputView = reinterpret_cast<InputShm*>(MapViewOfFile(inputMap, FILE_MAP_READ, 0, 0, sizeof(InputShm)));
        }
    }

    bool ReadInput(InputPayload& out) {
        EnsureInit();
        if (!inputView) TryOpenInput();
        if (!inputView || inputView->magic != kInputMagic || inputView->version != kProtocolVersion) {
            return false;
        }
        for (int attempt = 0; attempt < 4; ++attempt) {
            MemoryBarrier();
            const LONG s1 = inputView->seq;
            if (s1 & 1) {
                YieldProcessor();
                continue;
            }
            MemoryBarrier();
            InputPayload tmp = inputView->payload;
            MemoryBarrier();
            const LONG s2 = inputView->seq;
            if (s1 == s2) {
                const uint64_t now = GetTickCount64();
                if (tmp.heartbeatMs != 0 && now >= tmp.heartbeatMs && (now - tmp.heartbeatMs) <= 2500ull) {
                    out = tmp;
                    return true;
                }
                return false;
            }
        }
        return false;
    }

    bool IsExternalViewerActive() {
        EnsureInit();
        if (envExternalViewer) return true;
        InputPayload p{};
        return ReadInput(p) && ((p.flags & kFlagViewerAlive) != 0);
    }

    void PublishFrame(const uint8_t* bgra, uint32_t w, uint32_t h, uint32_t pitch,
                      uint32_t frameIndex, const float headPose[6]) {
        EnsureInit();
        if (!frameView || !bgra || w == 0 || h == 0) return;
        const uint32_t dstW = (w <= kMaxFrameWidth) ? w : kMaxFrameWidth;
        const uint32_t dstH = (h <= kMaxFrameHeight) ? h : kMaxFrameHeight;
        const LONG slot = (frameView->writeIndex == 0) ? 1 : 0;

        uint8_t* dst = frameView->pixels[slot];
        const size_t rowBytes = (size_t)dstW * 4u;
        if (dstW == w && dstH == h && pitch == rowBytes) {
            std::memcpy(dst, bgra, rowBytes * dstH);
        } else if (dstW == w && dstH == h) {
            for (uint32_t y = 0; y < dstH; ++y) {
                std::memcpy(dst + (size_t)y * rowBytes, bgra + (size_t)y * pitch, rowBytes);
            }
        } else {
            // Simple nearest-neighbor downscale if source exceeds 1920x1080
            for (uint32_t y = 0; y < dstH; ++y) {
                const uint32_t sy = (uint32_t)(((uint64_t)y * h) / dstH);
                const uint8_t* srow = bgra + (size_t)sy * pitch;
                uint8_t* drow = dst + (size_t)y * rowBytes;
                for (uint32_t x = 0; x < dstW; ++x) {
                    const uint32_t sx = (uint32_t)(((uint64_t)x * w) / dstW);
                    std::memcpy(drow + (size_t)x * 4u, srow + (size_t)sx * 4u, 4u);
                }
            }
        }

        frameView->width[slot] = dstW;
        frameView->height[slot] = dstH;
        frameView->format[slot] = 0;
        frameView->frameIndex[slot] = frameIndex;
        frameView->timestampMs[slot] = GetTickCount64();
        frameView->hostPid = GetCurrentProcessId();
        if (headPose) {
            std::memcpy(frameView->headPose[slot], headPose, sizeof(float) * 6u);
        }
        MemoryBarrier();
        InterlockedExchange(&frameView->writeIndex, slot);
        InterlockedIncrement(&frameView->frameSeq);
    }
};

inline RuntimeBridge& Bridge() {
    static RuntimeBridge g_bridge;
    return g_bridge;
}

} // namespace xrbench_shm
