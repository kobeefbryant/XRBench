// XRBench Modern Native Win32 + GDI+ Game Launcher & UEVR Injector (MIT License)
// Zero-console dark Cyber-Visor GUI matching XRBench's visor-terminal brand identity.
//
// Features:
//   - Windows 11 native dark titlebar (DWM) + Per-Monitor V2 HiDPI + embedded multi-res visor icon
//   - 100% double-buffered anti-aliased GDI+ modern UI (rounded cards, gradients, pill switches, hover states)
//   - Auto-loads profiles/*.json merged with local_config.json + extracts game .exe icons
//   - Live process & UEVR injection status detection (max-RSS picker skips Epic bootstrapper stubs)
//   - Three workflows:
//       1) Launch game & auto-inject UEVR (with segmented delay pills 5/8/12/18/25s)
//       2) Launch game only (wait until main menu, then manually inject)
//       3) Inject UEVR into running game immediately (button or global hotkey Ctrl+Alt+U)
//   - One-click XRBench Viewer launch, OpenXR ActiveRuntime status/switch, Add Custom Game (.exe)

#define WIN32_LEAN_AND_MEAN
#include <Windows.h>
#include <windowsx.h>
#include <commdlg.h>
#include <dwmapi.h>
#include <psapi.h>
#include <shellapi.h>
#include <tlhelp32.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

using std::max;
using std::min;
#include <objidl.h>
#include <gdiplus.h>

#include "json.h"

#pragma comment(lib, "user32.lib")
#pragma comment(lib, "gdi32.lib")
#pragma comment(lib, "gdiplus.lib")
#pragma comment(lib, "dwmapi.lib")
#pragma comment(lib, "shell32.lib")
#pragma comment(lib, "comdlg32.lib")
#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "psapi.lib")

namespace {

constexpr int IDI_APP_ICON = 101;
constexpr UINT WM_APP_LOG = WM_APP + 1;
constexpr UINT WM_APP_WORKER_DONE = WM_APP + 2;
constexpr int HOTKEY_INJECT_ID = 9001;
constexpr UINT_PTR TIMER_REFRESH_ID = 1;

enum class UiLang : int { Zh = 0, En = 1 };

enum class HitId : int {
    None = 0,
    BtnSwitchRt,
    BtnTheme,
    BtnLang,
    BtnRescan,
    BtnAddGame,
    BtnLaunchAuto,
    BtnLaunchManual,
    BtnInjectNow,
    BtnOpenViewer,
    BtnCloseGame,
    BtnCancel,
    ToggleViewer,
    DelayPill0,
    DelayPill1,
    DelayPill2,
    DelayPill3,
    DelayPill4,
    GameCardBase = 1000,
};

struct HitZone {
    HitId id = HitId::None;
    int index = -1;
    Gdiplus::RectF rect{};
    bool enabled = true;
};

struct LogEntry {
    std::wstring timeStr;
    std::wstring text;
    int level = 0; // 0=info, 1=ok, 2=warn, 3=err
};

struct GameEntry {
    std::string id;
    std::wstring displayName;
    std::wstring displayNameZh;
    std::string backend;
    std::string injector;
    std::wstring processName;
    std::wstring exePath;
    std::wstring workingDir;
    std::wstring epicAppUri;
    std::wstring uevrBackendDll;
    std::wstring openxrLoaderDll;
    std::wstring nullifierDll;
    bool nullifyPlugins = true;
    int injectDelaySec = 12;

    bool exeExists = false;
    DWORD runningPid = 0;
    bool uevrLoaded = false;
    HICON hIcon = nullptr;
};

// ---------------- String & Path Utilities ----------------

std::wstring Utf8ToWide(const std::string& s) {
    if (s.empty()) return L"";
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    if (n <= 0) return L"";
    std::wstring w(n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), w.data(), n);
    return w;
}

std::string WideToUtf8(const std::wstring& w) {
    if (w.empty()) return "";
    int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), nullptr, 0, nullptr, nullptr);
    if (n <= 0) return "";
    std::string out(n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), out.data(), n, nullptr, nullptr);
    return out;
}

std::string JsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 16);
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default: out += (char)c; break;
        }
    }
    return out;
}

std::string GetEnvUtf8(const char* name) {
    DWORD needed = GetEnvironmentVariableA(name, nullptr, 0);
    if (needed == 0) return "";
    std::string buf(needed, '\0');
    DWORD got = GetEnvironmentVariableA(name, buf.data(), needed);
    if (got > 0 && got < needed) buf.resize(got);
    else buf.clear();
    return buf;
}

std::string ExpandVars(std::string s, const std::unordered_map<std::string, std::string>& vars) {
    for (int pass = 0; pass < 4; ++pass) {
        bool changed = false;
        size_t pos = 0;
        while ((pos = s.find("${", pos)) != std::string::npos) {
            size_t end = s.find('}', pos + 2);
            if (end == std::string::npos) break;
            std::string key = s.substr(pos + 2, end - pos - 2);
            std::string val;
            auto it = vars.find(key);
            if (it != vars.end()) val = it->second;
            else val = GetEnvUtf8(key.c_str());
            if (!val.empty()) {
                s.replace(pos, end - pos + 1, val);
                pos += val.size();
                changed = true;
            } else {
                pos = end + 1;
            }
        }
        if (!changed) break;
    }
    for (char& c : s) if (c == '/') c = '\\';
    return s;
}

std::vector<std::pair<std::string, std::string>> EnumJsonStringPairs(const char* objText) {
    std::vector<std::pair<std::string, std::string>> out;
    if (!objText) return out;
    const char* p = strchr(objText, '{');
    if (!p) return out;
    p = json::detail::SkipWs(p + 1);
    while (*p && *p != '}') {
        if (*p != '"') break;
        const char* name = p + 1;
        const char* afterName = json::detail::SkipString(p);
        if (!afterName) break;
        std::string key(name, (size_t)(afterName - 1 - name));
        p = json::detail::SkipWs(afterName);
        if (*p != ':') break;
        const char* val = json::detail::SkipWs(p + 1);
        if (*val == '"') {
            const char* afterVal = json::detail::SkipString(val);
            if (!afterVal) break;
            std::string s;
            for (const char* q = val + 1; q < afterVal - 1; ++q) {
                if (*q == '\\' && q + 1 < afterVal - 1) {
                    ++q;
                    switch (*q) {
                        case '"': s.push_back('"'); break;
                        case '\\': s.push_back('\\'); break;
                        case '/': s.push_back('/'); break;
                        case 'n': s.push_back('\n'); break;
                        case 'r': s.push_back('\r'); break;
                        case 't': s.push_back('\t'); break;
                        default: s.push_back(*q); break;
                    }
                } else {
                    s.push_back(*q);
                }
            }
            out.push_back({key, s});
            p = afterVal;
        } else {
            p = json::detail::SkipValue(val);
            if (!p) break;
        }
        p = json::detail::SkipWs(p);
        if (*p == ',') p = json::detail::SkipWs(p + 1);
    }
    return out;
}

const char* FindNamedSubObjectPtr(const char* objText, const char* keyName) {
    if (!objText || !keyName) return nullptr;
    const char* p = strchr(objText, '{');
    if (!p) return nullptr;
    size_t klen = strlen(keyName);
    p = json::detail::SkipWs(p + 1);
    while (*p && *p != '}') {
        if (*p != '"') break;
        const char* name = p + 1;
        const char* afterName = json::detail::SkipString(p);
        if (!afterName) break;
        size_t nlen = (size_t)(afterName - 1 - name);
        p = json::detail::SkipWs(afterName);
        if (*p != ':') break;
        const char* val = json::detail::SkipWs(p + 1);
        if (nlen == klen && strncmp(name, keyName, klen) == 0 && *val == '{') return val;
        p = json::detail::SkipValue(val);
        if (!p) break;
        p = json::detail::SkipWs(p);
        if (*p == ',') p = json::detail::SkipWs(p + 1);
    }
    return nullptr;
}

std::string ReadWholeFile(const std::filesystem::path& p) {
    std::ifstream f(p, std::ios::binary);
    if (!f) return "";
    std::ostringstream ss;
    ss << f.rdbuf();
    return ss.str();
}

std::filesystem::path ResolveRepoRoot() {
    wchar_t selfPath[MAX_PATH * 2]{};
    GetModuleFileNameW(nullptr, selfPath, MAX_PATH * 2);
    std::filesystem::path exeDir = std::filesystem::path(selfPath).parent_path();
    std::vector<std::filesystem::path> candidates = {
        exeDir,
        exeDir.parent_path(),
        exeDir.parent_path().parent_path(),
        exeDir.parent_path().parent_path().parent_path(),
        std::filesystem::current_path(),
    };
    for (const auto& c : candidates) {
        std::error_code ec;
        if (std::filesystem::exists(c / L"profiles", ec) &&
            std::filesystem::exists(c / L"native", ec)) {
            return c;
        }
    }
    return exeDir;
}

void EnablePerMonitorDpiV2() {
    HMODULE u32 = GetModuleHandleW(L"user32.dll");
    if (u32) {
        using Fn = BOOL(WINAPI*)(DPI_AWARENESS_CONTEXT);
        auto fn = reinterpret_cast<Fn>(GetProcAddress(u32, "SetProcessDpiAwarenessContext"));
        if (fn && fn(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)) return;
    }
    SetProcessDPIAware();
}

UINT GetWindowDpiSafe(HWND hwnd) {
    HMODULE u32 = GetModuleHandleW(L"user32.dll");
    if (u32 && hwnd) {
        using Fn = UINT(WINAPI*)(HWND);
        auto fn = reinterpret_cast<Fn>(GetProcAddress(u32, "GetDpiForWindow"));
        if (fn) {
            UINT d = fn(hwnd);
            if (d >= 96) return d;
        }
    }
    return 96;
}

bool DetectSystemDarkMode() {
    HKEY hk = nullptr;
    if (RegOpenKeyExW(HKEY_CURRENT_USER,
                      L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
                      0, KEY_READ, &hk) != ERROR_SUCCESS) {
        return false;
    }
    DWORD val = 1;
    DWORD sz = sizeof(val);
    DWORD type = 0;
    bool dark = false;
    if (RegQueryValueExW(hk, L"AppsUseLightTheme", nullptr, &type, reinterpret_cast<LPBYTE>(&val), &sz) == ERROR_SUCCESS &&
        type == REG_DWORD) {
        dark = (val == 0);
    }
    RegCloseKey(hk);
    return dark;
}

void ApplyWin11Chrome(HWND hwnd, bool darkMode) {
    BOOL dark = darkMode ? TRUE : FALSE;
    DwmSetWindowAttribute(hwnd, 20 /*DWMWA_USE_IMMERSIVE_DARK_MODE*/, &dark, sizeof(dark));
    COLORREF caption = darkMode ? RGB(14, 19, 29) : RGB(255, 255, 255);
    DwmSetWindowAttribute(hwnd, 35 /*DWMWA_CAPTION_COLOR*/, &caption, sizeof(caption));
    COLORREF border = darkMode ? RGB(30, 41, 59) : RGB(203, 213, 225);
    DwmSetWindowAttribute(hwnd, 34 /*DWMWA_BORDER_COLOR*/, &border, sizeof(border));
    int cornerPref = 2; // DWMWCP_ROUND
    DwmSetWindowAttribute(hwnd, 33 /*DWMWA_WINDOW_CORNER_PREFERENCE*/, &cornerPref, sizeof(cornerPref));
}

UiLang DetectDefaultLang() {
    return (PRIMARYLANGID(GetUserDefaultUILanguage()) == LANG_CHINESE) ? UiLang::Zh : UiLang::En;
}

// ---------------- Process, OpenXR Registry & Native DLL Injector ----------------

std::wstring ReadActiveOpenXrRuntime() {
    HKEY hk = nullptr;
    if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\Khronos\\OpenXR\\1", 0, KEY_READ, &hk) != ERROR_SUCCESS) {
        return L"";
    }
    wchar_t buf[1024]{};
    DWORD sz = sizeof(buf);
    DWORD type = 0;
    std::wstring val;
    if (RegQueryValueExW(hk, L"ActiveRuntime", nullptr, &type, reinterpret_cast<LPBYTE>(buf), &sz) == ERROR_SUCCESS &&
        (type == REG_SZ || type == REG_EXPAND_SZ)) {
        val = buf;
    }
    RegCloseKey(hk);
    return val;
}

bool EqualsNoCaseW(const std::wstring& a, const std::wstring& b) {
    if (a.size() != b.size()) return false;
    for (size_t i = 0; i < a.size(); ++i) {
        if (towlower(a[i]) != towlower(b[i])) return false;
    }
    return true;
}

DWORD FindMainGamePid(const std::wstring& processName) {
    if (processName.empty()) return 0;
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snap == INVALID_HANDLE_VALUE) return 0;

    PROCESSENTRY32W pe{};
    pe.dwSize = sizeof(pe);
    DWORD bestPid = 0;
    SIZE_T bestWs = 0;

    if (Process32FirstW(snap, &pe)) {
        do {
            if (EqualsNoCaseW(pe.szExeFile, processName)) {
                SIZE_T ws = 1;
                HANDLE hp = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, FALSE, pe.th32ProcessID);
                if (hp) {
                    PROCESS_MEMORY_COUNTERS pmc{};
                    if (GetProcessMemoryInfo(hp, &pmc, sizeof(pmc))) ws = pmc.WorkingSetSize;
                    CloseHandle(hp);
                }
                if (ws >= bestWs) {
                    bestWs = ws;
                    bestPid = pe.th32ProcessID;
                }
            }
        } while (Process32NextW(snap, &pe));
    }
    CloseHandle(snap);
    return bestPid;
}

bool IsModuleLoadedInPid(DWORD pid, const std::wstring& moduleFileName) {
    if (pid == 0 || moduleFileName.empty()) return false;
    HANDLE hp = OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, FALSE, pid);
    if (!hp) return false;
    HMODULE mods[1024]{};
    DWORD needed = 0;
    bool found = false;
    if (EnumProcessModulesEx(hp, mods, sizeof(mods), &needed, LIST_MODULES_ALL)) {
        DWORD count = (min)((DWORD)(needed / sizeof(HMODULE)), (DWORD)1024);
        for (DWORD i = 0; i < count; ++i) {
            wchar_t path[MAX_PATH * 2]{};
            if (GetModuleFileNameExW(hp, mods[i], path, MAX_PATH * 2)) {
                std::wstring base = std::filesystem::path(path).filename().wstring();
                if (EqualsNoCaseW(base, moduleFileName)) {
                    found = true;
                    break;
                }
            }
        }
    }
    CloseHandle(hp);
    return found;
}

struct RestoreMinCtx {
    DWORD pid = 0;
    bool restored = false;
};

BOOL CALLBACK RestoreMinimizedGameWinProc(HWND hwnd, LPARAM lp) {
    auto* ctx = reinterpret_cast<RestoreMinCtx*>(lp);
    DWORD wpid = 0;
    GetWindowThreadProcessId(hwnd, &wpid);
    if (wpid == ctx->pid && IsWindowVisible(hwnd) && IsIconic(hwnd)) {
        ShowWindowAsync(hwnd, SW_SHOWNOACTIVATE);
        ctx->restored = true;
    }
    return TRUE;
}

std::vector<DWORD> FindAllPidsByName(const std::wstring& processName) {
    std::vector<DWORD> out;
    if (processName.empty()) return out;
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snap == INVALID_HANDLE_VALUE) return out;
    PROCESSENTRY32W pe{};
    pe.dwSize = sizeof(pe);
    if (Process32FirstW(snap, &pe)) {
        do {
            if (EqualsNoCaseW(pe.szExeFile, processName)) {
                out.push_back(pe.th32ProcessID);
            }
        } while (Process32NextW(snap, &pe));
    }
    CloseHandle(snap);
    return out;
}

struct CloseWinCtx {
    DWORD pid = 0;
    int posted = 0;
};

BOOL CALLBACK PostCloseGameWinProc(HWND hwnd, LPARAM lp) {
    auto* ctx = reinterpret_cast<CloseWinCtx*>(lp);
    DWORD wpid = 0;
    GetWindowThreadProcessId(hwnd, &wpid);
    if (wpid == ctx->pid && GetWindow(hwnd, GW_OWNER) == nullptr) {
        PostMessageW(hwnd, WM_CLOSE, 0, 0);
        ++ctx->posted;
    }
    return TRUE;
}

bool CloseGameProcessesGracefully(const std::wstring& processName, int& closedCount, bool& forced) {
    closedCount = 0;
    forced = false;
    auto pids = FindAllPidsByName(processName);
    if (pids.empty()) return false;

    // 1. Graceful WM_CLOSE first so UE4/games can save settings cleanly
    for (DWORD pid : pids) {
        CloseWinCtx ctx{pid, 0};
        EnumWindows(PostCloseGameWinProc, reinterpret_cast<LPARAM>(&ctx));
    }

    // 2. Wait up to 2.5 seconds for graceful exit
    for (int i = 0; i < 25; ++i) {
        if (FindAllPidsByName(processName).empty()) {
            closedCount = (int)pids.size();
            return true;
        }
        Sleep(100);
    }

    // 3. Force-terminate any remaining matching game PIDs (never touches launchers like EpicGamesLauncher)
    auto remain = FindAllPidsByName(processName);
    for (DWORD pid : remain) {
        HANDLE hp = OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, FALSE, pid);
        if (hp) {
            if (TerminateProcess(hp, 0)) {
                WaitForSingleObject(hp, 2000);
                forced = true;
            }
            CloseHandle(hp);
        }
    }
    closedCount = (int)pids.size();
    return FindAllPidsByName(processName).empty();
}

bool RestoreMinimizedGameWindows(DWORD pid) {
    RestoreMinCtx ctx{pid, false};
    EnumWindows(RestoreMinimizedGameWinProc, reinterpret_cast<LPARAM>(&ctx));
    return ctx.restored;
}

bool InjectDllNative(DWORD pid, const std::wstring& dllPath, std::wstring& errOut) {
    std::error_code ec;
    if (!std::filesystem::exists(dllPath, ec)) {
        errOut = L"找不到 DLL: " + dllPath;
        return false;
    }
    std::wstring absPath = std::filesystem::weakly_canonical(dllPath, ec).wstring();
    if (absPath.empty()) absPath = dllPath;

    HANDLE hProc = OpenProcess(PROCESS_ALL_ACCESS, FALSE, pid);
    if (!hProc) {
        errOut = L"OpenProcess 失败 (err=" + std::to_wstring(GetLastError()) + L")";
        return false;
    }

    const size_t bytes = (absPath.size() + 1) * sizeof(wchar_t);
    void* remoteBuf = VirtualAllocEx(hProc, nullptr, bytes, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (!remoteBuf) {
        errOut = L"VirtualAllocEx 失败 (err=" + std::to_wstring(GetLastError()) + L")";
        CloseHandle(hProc);
        return false;
    }

    SIZE_T written = 0;
    if (!WriteProcessMemory(hProc, remoteBuf, absPath.c_str(), bytes, &written)) {
        errOut = L"WriteProcessMemory 失败 (err=" + std::to_wstring(GetLastError()) + L")";
        VirtualFreeEx(hProc, remoteBuf, 0, MEM_RELEASE);
        CloseHandle(hProc);
        return false;
    }

    auto loadLib = reinterpret_cast<LPTHREAD_START_ROUTINE>(
        GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "LoadLibraryW"));
    HANDLE hThread = CreateRemoteThread(hProc, nullptr, 0, loadLib, remoteBuf, 0, nullptr);
    if (!hThread) {
        errOut = L"CreateRemoteThread 失败 (err=" + std::to_wstring(GetLastError()) + L")";
        VirtualFreeEx(hProc, remoteBuf, 0, MEM_RELEASE);
        CloseHandle(hProc);
        return false;
    }

    WaitForSingleObject(hThread, 15000);
    DWORD exitCode = 0;
    GetExitCodeThread(hThread, &exitCode);
    CloseHandle(hThread);
    VirtualFreeEx(hProc, remoteBuf, 0, MEM_RELEASE);
    CloseHandle(hProc);

    if (exitCode == 0) {
        errOut = L"LoadLibraryW 返回 NULL: " + std::filesystem::path(absPath).filename().wstring();
        return false;
    }
    return true;
}

// ---------------- GDI+ Drawing Helpers ----------------

void AddRoundedRectPath(Gdiplus::GraphicsPath& path, const Gdiplus::RectF& r, float radius) {
    float rad = (min)(radius, (min)(r.Width, r.Height) * 0.5f);
    if (rad <= 0.5f) {
        path.AddRectangle(r);
        return;
    }
    float d = rad * 2.0f;
    path.AddArc(r.X, r.Y, d, d, 180.0f, 90.0f);
    path.AddArc(r.X + r.Width - d, r.Y, d, d, 270.0f, 90.0f);
    path.AddArc(r.X + r.Width - d, r.Y + r.Height - d, d, d, 0.0f, 90.0f);
    path.AddArc(r.X, r.Y + r.Height - d, d, d, 90.0f, 90.0f);
    path.CloseFigure();
}

void FillRoundedRect(Gdiplus::Graphics& g, const Gdiplus::RectF& r, float radius, Gdiplus::Color fill) {
    Gdiplus::GraphicsPath p;
    AddRoundedRectPath(p, r, radius);
    Gdiplus::SolidBrush br(fill);
    g.FillPath(&br, &p);
}

void StrokeRoundedRect(Gdiplus::Graphics& g, const Gdiplus::RectF& r, float radius, Gdiplus::Color stroke, float width = 1.0f) {
    Gdiplus::GraphicsPath p;
    AddRoundedRectPath(p, r, radius);
    Gdiplus::Pen pen(stroke, width);
    g.DrawPath(&pen, &p);
}

void FillRoundedGradient(Gdiplus::Graphics& g, const Gdiplus::RectF& r, float radius,
                         Gdiplus::Color c0, Gdiplus::Color c1, Gdiplus::LinearGradientMode mode = Gdiplus::LinearGradientModeHorizontal) {
    Gdiplus::GraphicsPath p;
    AddRoundedRectPath(p, r, radius);
    Gdiplus::LinearGradientBrush br(r, c0, c1, mode);
    g.FillPath(&br, &p);
}

// ---------------- Application State ----------------

struct LauncherApp {
    HWND hwnd = nullptr;
    HICON appIconLarge = nullptr;
    HICON appIconSmall = nullptr;

    UiLang lang = UiLang::Zh;
    bool darkMode = false;
    std::filesystem::path repoRoot;
    std::wstring defaultUevrDir;
    std::vector<GameEntry> games;
    int selectedIdx = 0;

    bool autoOpenViewer = true;
    int delayIdx = 2; // 0=5s, 1=8s, 2=12s, 3=18s, 4=25s

    std::wstring activeRuntimePath;
    bool runtimeIsSimulator = false;

    std::atomic<bool> workerBusy{false};
    std::atomic<bool> cancelRequested{false};
    std::thread workerThread;

    std::mutex logMutex;
    std::vector<LogEntry> logs;
    int logScrollOffset = 0;
    int gameScrollOffset = 0;

    // Interactive UI state
    std::vector<HitZone> hitZones;
    HitId hoverId = HitId::None;
    int hoverIndex = -1;
    HitId pressedId = HitId::None;
    int pressedIndex = -1;
    bool trackingMouse = false;
    Gdiplus::RectF gameListBounds{};
    Gdiplus::RectF logPanelBounds{};

    bool IsZh() const { return lang == UiLang::Zh; }

    void LoadLauncherPrefs() {
        std::string txt = ReadWholeFile(repoRoot / L"config" / L"xrbench_launcher.json");
        if (txt.empty()) return;
        json::Object root(txt.c_str());
        if (!root.valid()) return;
        if (root.has("dark_mode")) darkMode = root.boolean("dark_mode", darkMode);
        if (root.has("auto_open_viewer")) autoOpenViewer = root.boolean("auto_open_viewer", true);
        if (root.has("delay_idx")) delayIdx = std::clamp((int)std::lround(root.number("delay_idx", 2.0)), 0, 4);
    }

    void SaveLauncherPrefs() {
        std::error_code ec;
        std::filesystem::path dir = repoRoot / L"config";
        std::filesystem::create_directories(dir, ec);
        std::ofstream out(dir / L"xrbench_launcher.json", std::ios::binary | std::ios::trunc);
        if (!out) return;
        out << "{\n"
            << "  \"dark_mode\": " << (darkMode ? "true" : "false") << ",\n"
            << "  \"auto_open_viewer\": " << (autoOpenViewer ? "true" : "false") << ",\n"
            << "  \"delay_idx\": " << delayIdx << "\n"
            << "}\n";
    }

    int GetDelaySec() const {
        static const int delays[5] = {5, 8, 12, 18, 25};
        return (delayIdx >= 0 && delayIdx < 5) ? delays[delayIdx] : 12;
    }

    void PostLog(const std::wstring& msg, int level = 0) {
        SYSTEMTIME st{};
        GetLocalTime(&st);
        wchar_t ts[16]{};
        std::swprintf(ts, 16, L"%02d:%02d:%02d", st.wHour, st.wMinute, st.wSecond);
        {
            std::lock_guard<std::mutex> lk(logMutex);
            logs.push_back(LogEntry{ts, msg, level});
            if (logs.size() > 80) logs.erase(logs.begin(), logs.begin() + 20);
            logScrollOffset = 0;
        }
        if (hwnd) PostMessageW(hwnd, WM_APP_LOG, 0, 0);
    }

    void FreeIcons() {
        for (auto& g : games) {
            if (g.hIcon) {
                DestroyIcon(g.hIcon);
                g.hIcon = nullptr;
            }
        }
    }

    void LoadGames() {
        FreeIcons();
        games.clear();

        std::string localText = ReadWholeFile(repoRoot / L"local_config.json");
        std::unordered_map<std::string, std::string> globalVars;
        globalVars["APPDATA"] = GetEnvUtf8("APPDATA");
        globalVars["LOCALAPPDATA"] = GetEnvUtf8("LOCALAPPDATA");
        globalVars["USERPROFILE"] = GetEnvUtf8("USERPROFILE");

        if (!localText.empty()) {
            if (const char* pathsPtr = FindNamedSubObjectPtr(localText.c_str(), "paths")) {
                for (const auto& [k, v] : EnumJsonStringPairs(pathsPtr)) {
                    std::string up = k;
                    for (char& ch : up) ch = (char)toupper((unsigned char)ch);
                    globalVars[up] = v;
                    if (k == "uevr_easy_injector_dir") {
                        defaultUevrDir = Utf8ToWide(v) + L"\\UEVR\\Praydog";
                    }
                }
            }
        }
        const char* localProfilesPtr = !localText.empty() ? FindNamedSubObjectPtr(localText.c_str(), "profiles") : nullptr;

        std::filesystem::path profDir = repoRoot / L"profiles";
        std::error_code ec;
        if (std::filesystem::exists(profDir, ec)) {
            for (const auto& ent : std::filesystem::directory_iterator(profDir, ec)) {
                if (!ent.is_regular_file() || ent.path().extension() != L".json") continue;
                std::string stem = WideToUtf8(ent.path().stem().wstring());
                if (stem.rfind("generic_", 0) == 0) continue;

                std::string text = ReadWholeFile(ent.path());
                json::Object root(text.c_str());
                if (!root.valid()) continue;

                GameEntry g{};
                g.id = root.string("name", stem.c_str());
                g.displayName = Utf8ToWide(root.string("display_name", g.id.c_str()));
                std::string dzh = root.string("display_name_zh", "");
                if (!dzh.empty()) g.displayNameZh = Utf8ToWide(dzh);
                else if (g.id == "hogwarts_legacy_uevr") g.displayNameZh = L"霍格沃茨之遗 · Hogwarts Legacy";
                else if (g.id == "lone_echo_2") g.displayNameZh = L"孤声 2 · Lone Echo II";
                else g.displayNameZh = g.displayName;

                g.backend = root.string("backend", "openxr_sim");
                g.injector = root.string("injector", "uevr");
                g.processName = Utf8ToWide(root.string("process_name", ""));

                auto vars = globalVars;
                if (const char* vp = FindNamedSubObjectPtr(text.c_str(), "vars")) {
                    for (const auto& [k, v] : EnumJsonStringPairs(vp)) vars[k] = v;
                }
                const char* locProfPtr = localProfilesPtr ? FindNamedSubObjectPtr(localProfilesPtr, g.id.c_str()) : nullptr;
                if (locProfPtr) {
                    if (const char* lvp = FindNamedSubObjectPtr(locProfPtr, "vars")) {
                        for (const auto& [k, v] : EnumJsonStringPairs(lvp)) vars[k] = v;
                    }
                }

                std::string exeRaw = root.string("exe_path", "");
                std::string wdRaw = root.string("working_dir", "");
                if (locProfPtr) {
                    json::Object lpObj(locProfPtr);
                    if (lpObj.has("exe_path")) exeRaw = lpObj.string("exe_path", exeRaw.c_str());
                    if (lpObj.has("working_dir")) wdRaw = lpObj.string("working_dir", wdRaw.c_str());
                }

                json::Object inj = root.object("injector_options");
                std::string backendDllRaw = inj.valid() ? inj.string("uevr_backend_dll", "") : "";
                std::string loaderDllRaw = inj.valid() ? inj.string("openxr_loader_dll", "") : "";
                std::string nullifierRaw = inj.valid() ? inj.string("nullifier_dll", "") : "";
                g.nullifyPlugins = inj.valid() ? inj.boolean("nullify_plugins", true) : true;
                g.injectDelaySec = inj.valid() ? (int)std::lround(inj.number("inject_delay_sec", 12.0)) : 12;
                std::string epicUriRaw = inj.valid() ? inj.string("epic_app_uri", "") : "";

                if (locProfPtr) {
                    if (const char* lip = FindNamedSubObjectPtr(locProfPtr, "injector_options")) {
                        json::Object liObj(lip);
                        if (liObj.has("uevr_backend_dll")) backendDllRaw = liObj.string("uevr_backend_dll", backendDllRaw.c_str());
                        if (liObj.has("openxr_loader_dll")) loaderDllRaw = liObj.string("openxr_loader_dll", loaderDllRaw.c_str());
                        if (liObj.has("nullifier_dll")) nullifierRaw = liObj.string("nullifier_dll", nullifierRaw.c_str());
                        if (liObj.has("epic_app_uri")) epicUriRaw = liObj.string("epic_app_uri", epicUriRaw.c_str());
                    }
                }

                g.exePath = Utf8ToWide(ExpandVars(exeRaw, vars));
                g.workingDir = Utf8ToWide(ExpandVars(wdRaw, vars));
                g.epicAppUri = Utf8ToWide(epicUriRaw);
                g.uevrBackendDll = Utf8ToWide(ExpandVars(backendDllRaw, vars));
                g.openxrLoaderDll = Utf8ToWide(ExpandVars(loaderDllRaw, vars));
                g.nullifierDll = Utf8ToWide(ExpandVars(nullifierRaw, vars));

                if (g.processName.empty() && !g.exePath.empty()) {
                    g.processName = std::filesystem::path(g.exePath).filename().wstring();
                }
                g.exeExists = !g.exePath.empty() && std::filesystem::exists(g.exePath, ec);
                if (g.exeExists) {
                    ExtractIconExW(g.exePath.c_str(), 0, &g.hIcon, nullptr, 1);
                }
                games.push_back(std::move(g));
            }
        }

        std::sort(games.begin(), games.end(), [](const GameEntry& a, const GameEntry& b) {
            if (a.id == "hogwarts_legacy_uevr") return true;
            if (b.id == "hogwarts_legacy_uevr") return false;
            if (a.exeExists != b.exeExists) return a.exeExists;
            return a.id < b.id;
        });
        if (!games.empty()) selectedIdx = std::clamp(selectedIdx, 0, (int)games.size() - 1);
        else selectedIdx = -1;
        RefreshLiveStatuses();
    }

    void RefreshLiveStatuses() {
        activeRuntimePath = ReadActiveOpenXrRuntime();
        std::wstring low = activeRuntimePath;
        for (auto& ch : low) ch = towlower(ch);
        runtimeIsSimulator = (low.find(L"openxr_simulator") != std::wstring::npos);

        for (auto& g : games) {
            g.runningPid = FindMainGamePid(g.processName);
            g.uevrLoaded = (g.runningPid != 0) && IsModuleLoadedInPid(g.runningPid, L"UEVRBackend.dll");
        }
    }

    bool LaunchViewerIfNeeded(bool forceFocus = false) {
        DWORD vpid = FindMainGamePid(L"xrbench_viewer.exe");
        if (vpid != 0) {
            if (forceFocus) {
                HWND vh = FindWindowW(L"XRBenchStandaloneViewer", nullptr);
                if (vh) {
                    ShowWindow(vh, SW_RESTORE);
                    SetForegroundWindow(vh);
                }
            }
            return true;
        }
        std::filesystem::path viewerExe = repoRoot / L"native" / L"openxr_simulator" / L"bin" / L"xrbench_viewer.exe";
        std::error_code ec;
        if (!std::filesystem::exists(viewerExe, ec)) viewerExe = repoRoot / L"xrbench_viewer.exe";
        if (!std::filesystem::exists(viewerExe, ec)) {
            PostLog(IsZh() ? L"找不到 xrbench_viewer.exe" : L"xrbench_viewer.exe not found", 2);
            return false;
        }
        SHELLEXECUTEINFOW sei{};
        sei.cbSize = sizeof(sei);
        sei.lpFile = viewerExe.c_str();
        sei.lpParameters = L"--both";
        sei.lpDirectory = repoRoot.c_str();
        sei.nShow = SW_SHOWNORMAL;
        if (ShellExecuteExW(&sei)) {
            PostLog(IsZh() ? L"已打开 XRBench 独立预览器 (--both)" : L"Launched XRBench Standalone Viewer (--both)", 1);
            return true;
        }
        return false;
    }

    bool LaunchGameProcess(const GameEntry& g) {
        if (!g.epicAppUri.empty()) {
            PostLog((IsZh() ? L"正在通过 Epic 启动器启动: " : L"Launching via Epic Launcher: ") +
                    (IsZh() ? g.displayNameZh : g.displayName), 0);
            HINSTANCE r = ShellExecuteW(nullptr, L"open", g.epicAppUri.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
            if ((INT_PTR)r <= 32) {
                PostLog(IsZh() ? L"调用 Epic 启动协议失败" : L"Failed to launch Epic URI", 3);
                return false;
            }
            return true;
        }

        std::error_code ec;
        if (g.exePath.empty() || !std::filesystem::exists(g.exePath, ec)) {
            PostLog((IsZh() ? L"找不到游戏程序: " : L"Executable not found: ") + g.exePath, 3);
            return false;
        }
        PostLog((IsZh() ? L"正在启动游戏: " : L"Launching: ") + g.exePath, 0);
        STARTUPINFOW si{};
        si.cb = sizeof(si);
        PROCESS_INFORMATION pi{};
        std::wstring cmd = L"\"" + g.exePath + L"\"";
        std::wstring cwd = g.workingDir.empty() ? std::filesystem::path(g.exePath).parent_path().wstring() : g.workingDir;
        BOOL ok = CreateProcessW(g.exePath.c_str(), cmd.data(), nullptr, nullptr, FALSE, 0, nullptr, cwd.c_str(), &si, &pi);
        if (!ok) {
            PostLog(L"CreateProcessW 失败 (err=" + std::to_wstring(GetLastError()) + L")", 3);
            return false;
        }
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        return true;
    }

    bool PerformUevrInject(const GameEntry& g, DWORD pid) {
        if (pid == 0) {
            PostLog(IsZh() ? L"未检测到运行中的游戏进程" : L"No running game process found", 3);
            return false;
        }
        if (IsModuleLoadedInPid(pid, L"UEVRBackend.dll")) {
            PostLog(IsZh() ? L"该游戏已注入 UEVR (PID=" + std::to_wstring(pid) + L")，无需重复注入"
                           : L"UEVR already injected in PID=" + std::to_wstring(pid), 1);
            return true;
        }
        if (RestoreMinimizedGameWindows(pid)) {
            PostLog(IsZh() ? L"检测到游戏窗口已最小化，已自动恢复以防止 UEVR 卡住挂钩..."
                           : L"Restored minimized game window prior to injection...", 2);
            Sleep(500);
        }

        std::vector<std::wstring> dlls;
        std::error_code ec;
        if (g.nullifyPlugins && !g.nullifierDll.empty() && std::filesystem::exists(g.nullifierDll, ec)) {
            dlls.push_back(g.nullifierDll);
        }
        if (!g.openxrLoaderDll.empty() && std::filesystem::exists(g.openxrLoaderDll, ec)) {
            dlls.push_back(g.openxrLoaderDll);
        }
        if (g.uevrBackendDll.empty() || !std::filesystem::exists(g.uevrBackendDll, ec)) {
            PostLog((IsZh() ? L"找不到 UEVRBackend.dll: " : L"UEVRBackend.dll not found: ") + g.uevrBackendDll, 3);
            return false;
        }
        dlls.push_back(g.uevrBackendDll);

        PostLog((IsZh() ? L"开始向 PID=" : L"Injecting UEVR into PID=") + std::to_wstring(pid) + L" ...", 0);
        for (const auto& dll : dlls) {
            std::wstring err;
            std::wstring fname = std::filesystem::path(dll).filename().wstring();
            if (!InjectDllNative(pid, dll, err)) {
                PostLog(L"注入 " + fname + L" 失败: " + err, 3);
                return false;
            }
            PostLog((IsZh() ? L"已注入 " : L"Injected ") + fname, 1);
            Sleep(150);
        }
        PostLog(IsZh() ? L"UEVR 注入成功！可在 XRBench 独立预览器中查看立体画面"
                       : L"UEVR injection succeeded! Check XRBench Viewer for stereo output", 1);
        return true;
    }

    void StartWorker(std::function<void()> fn) {
        if (workerBusy.exchange(true)) {
            PostLog(IsZh() ? L"已有任务正在执行，请等待或点击「取消等待」" : L"Task already running", 2);
            return;
        }
        cancelRequested.store(false);
        if (workerThread.joinable()) workerThread.join();
        InvalidateRect(hwnd, nullptr, FALSE);
        workerThread = std::thread([this, fn = std::move(fn)]() {
            fn();
            workerBusy.store(false);
            if (hwnd) PostMessageW(hwnd, WM_APP_WORKER_DONE, 0, 0);
        });
    }

    void RunLaunchAndAutoInject() {
        if (selectedIdx < 0 || selectedIdx >= (int)games.size()) return;
        GameEntry g = games[selectedIdx];
        int delaySec = GetDelaySec();
        bool openViewer = autoOpenViewer;

        StartWorker([this, g, delaySec, openViewer]() {
            if (openViewer) LaunchViewerIfNeeded(false);
            DWORD pid = FindMainGamePid(g.processName);
            if (pid == 0) {
                if (!LaunchGameProcess(g)) return;
                PostLog((IsZh() ? L"正在等待游戏主进程启动: " : L"Waiting for game process: ") + g.processName + L" ...", 0);
                for (int i = 0; i < 180; ++i) {
                    if (cancelRequested.load()) {
                        PostLog(IsZh() ? L"已取消自动注入等待" : L"Auto-inject wait cancelled", 2);
                        return;
                    }
                    DWORD cand = FindMainGamePid(g.processName);
                    if (cand != 0) {
                        SIZE_T ws = 0;
                        HANDLE hp = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, FALSE, cand);
                        if (hp) {
                            PROCESS_MEMORY_COUNTERS pmc{};
                            if (GetProcessMemoryInfo(hp, &pmc, sizeof(pmc))) ws = pmc.WorkingSetSize;
                            CloseHandle(hp);
                        }
                        if (ws > 80ull * 1024ull * 1024ull || i >= 30) {
                            pid = cand;
                            break;
                        }
                    }
                    Sleep(500);
                }
                if (pid == 0) {
                    PostLog(IsZh() ? L"等待游戏进程超时 (90s)，进主菜单后按 Ctrl+Alt+U 手动注入"
                                   : L"Timed out waiting for game process; press Ctrl+Alt+U at main menu", 3);
                    return;
                }
                PostLog((IsZh() ? L"已检测到游戏主进程 PID=" : L"Detected main game PID=") + std::to_wstring(pid) +
                        (IsZh() ? L"，倒计时 " : L", injecting in ") + std::to_wstring(delaySec) + L"s ...", 0);
                for (int s = delaySec; s > 0; --s) {
                    if (cancelRequested.load()) {
                        PostLog(IsZh() ? L"已取消自动注入（稍后进主菜单按 Ctrl+Alt+U 仍可注入）"
                                       : L"Cancelled auto-inject (Ctrl+Alt+U remains available)", 2);
                        return;
                    }
                    if (s <= 5 || s % 5 == 0) {
                        PostLog((IsZh() ? L"自动注入倒计时: " : L"Injecting in ") + std::to_wstring(s) + L"s ...", 0);
                    }
                    Sleep(1000);
                }
                DWORD refreshed = FindMainGamePid(g.processName);
                if (refreshed != 0) pid = refreshed;
            }
            if (g.injector == "uevr") PerformUevrInject(g, pid);
            else PostLog(IsZh() ? L"游戏已启动完成" : L"Game launched", 1);
        });
    }

    void RunLaunchManualWait() {
        if (selectedIdx < 0 || selectedIdx >= (int)games.size()) return;
        GameEntry g = games[selectedIdx];
        bool openViewer = autoOpenViewer;

        StartWorker([this, g, openViewer]() {
            if (openViewer) LaunchViewerIfNeeded(false);
            DWORD pid = FindMainGamePid(g.processName);
            if (pid == 0) {
                if (!LaunchGameProcess(g)) return;
            } else {
                PostLog((IsZh() ? L"游戏已在运行 (PID=" : L"Game already running (PID=") + std::to_wstring(pid) + L")", 0);
            }
            PostLog(IsZh()
                        ? L"已启动（手动模式）：等进入游戏主菜单后，点击「立即注入 UEVR」或直接按 Ctrl+Alt+U"
                        : L"Manual mode: once at main menu, click 'Inject Now' or press Ctrl+Alt+U", 1);
        });
    }

    void RunInjectNow() {
        if (selectedIdx < 0 || selectedIdx >= (int)games.size()) return;
        GameEntry g = games[selectedIdx];
        bool openViewer = autoOpenViewer;

        StartWorker([this, g, openViewer]() {
            if (openViewer) LaunchViewerIfNeeded(false);
            DWORD pid = FindMainGamePid(g.processName);
            if (pid == 0) {
                PostLog((IsZh() ? L"未检测到运行中的 " : L"Not running: ") + g.processName +
                        (IsZh() ? L"，请先启动游戏" : L" — launch first"), 2);
                return;
            }
            if (g.injector == "uevr") PerformUevrInject(g, pid);
            else PostLog(IsZh() ? L"该游戏配置不是 UEVR 游戏" : L"Not a UEVR profile", 2);
        });
    }

    void RunCloseGame() {
        if (selectedIdx < 0 || selectedIdx >= (int)games.size()) return;
        GameEntry g = games[selectedIdx];
        if (FindMainGamePid(g.processName) == 0) {
            PostLog((IsZh() ? L"当前没有运行中的 " : L"Not running: ") + g.processName, 2);
            return;
        }
        StartWorker([this, g]() {
            PostLog((IsZh() ? L"正在关闭游戏: " : L"Closing game: ") + g.processName + L" ...", 0);
            int cnt = 0;
            bool forced = false;
            bool ok = CloseGameProcessesGracefully(g.processName, cnt, forced);
            if (ok) {
                PostLog((IsZh() ? L"已关闭游戏 (" : L"Closed game (") + std::to_wstring(cnt) +
                        (IsZh() ? (forced ? L" 个进程，已强制结束残余进程)" : L" 个进程，已安全退出)")
                                : (forced ? L" proc(s), force-terminated)" : L" proc(s), graceful)")),
                        1);
            } else {
                PostLog(IsZh() ? L"部分游戏进程未能关闭，请检查是否需要管理员权限"
                               : L"Some game processes could not be terminated (check elevation)",
                        3);
            }
        });
    }

    void RunUninjectUevr() {
        if (selectedIdx < 0 || selectedIdx >= (int)games.size()) return;
        GameEntry g = games[selectedIdx];
        DWORD pid = FindMainGamePid(g.processName);
        if (pid == 0) {
            PostLog(IsZh() ? L"当前游戏未运行，无需取消注入" : L"Game is not running", 2);
            return;
        }
        if (!IsModuleLoadedInPid(pid, L"UEVRBackend.dll")) {
            PostLog(IsZh() ? L"当前游戏尚未注入 UEVR" : L"UEVR is not injected in this game", 0);
            return;
        }

        const bool zh = IsZh();
        const wchar_t* title = zh ? L"取消注入 UEVR" : L"Uninject UEVR";
        const wchar_t* body = zh
            ? L"说明：UEVR 注入后会深度接管 D3D12 与引擎钩子，不支持运行时热卸载 DLL（强行 FreeLibrary 会立即导致游戏崩溃）。\n\n"
              L"• 若只想临时关闭 VR 画面而不退游戏：在游戏内按 Insert → 勾选「Disable VR Entirely」。\n"
              L"• 若要彻底从内存卸载 UEVR，需关闭当前游戏进程。\n\n"
              L"请选择操作：\n"
              L"  [是(Y)]  关闭并重启为纯平游戏（不注入 UEVR）\n"
              L"  [否(N)]  仅关闭游戏（彻底卸载 UEVR）\n"
              L"  [取消]   保持当前状态不变"
            : L"Note: UEVR hooks D3D12/engine internals without DLL_PROCESS_DETACH, so hot-ejecting UEVRBackend.dll via FreeLibrary crashes the game.\n\n"
              L"• To pause VR without exiting: press Insert in-game and check 'Disable VR Entirely'.\n"
              L"• To fully unload UEVR from memory, the game process must exit.\n\n"
              L"Choose an action:\n"
              L"  [Yes]     Close & relaunch game cleanly (no UEVR injection)\n"
              L"  [No]      Close game only (unload UEVR completely)\n"
              L"  [Cancel]  Keep running";

        int ans = MessageBoxW(hwnd, body, title, MB_YESNOCANCEL | MB_ICONINFORMATION);
        if (ans == IDCANCEL) return;
        const bool relaunchClean = (ans == IDYES);

        StartWorker([this, g, relaunchClean]() {
            PostLog(IsZh() ? L"正在关闭已注入的游戏以彻底卸载 UEVR..." : L"Closing injected game to unload UEVR...", 0);
            int cnt = 0;
            bool forced = false;
            bool ok = CloseGameProcessesGracefully(g.processName, cnt, forced);
            if (!ok) {
                PostLog(IsZh() ? L"关闭游戏失败，未能卸载 UEVR" : L"Failed to close game", 3);
                return;
            }
            PostLog(IsZh() ? L"已彻底退出游戏并卸载 UEVRBackend.dll" : L"Game closed; UEVRBackend.dll unloaded", 1);
            if (relaunchClean) {
                Sleep(1500);
                PostLog(IsZh() ? L"正在以纯平无注入模式重新启动游戏..." : L"Relaunching game cleanly without UEVR...", 0);
                if (LaunchGameProcess(g)) {
                    PostLog(IsZh() ? L"已启动纯平游戏（未注入 UEVR）；如需再次进 VR 可随时按 Ctrl+Alt+U"
                                   : L"Clean flat game launched (no UEVR); press Ctrl+Alt+U anytime to re-inject",
                            1);
                }
            }
        });
    }

    void SwitchOpenXrRuntime() {
        std::filesystem::path script;
        if (runtimeIsSimulator) {
            script = repoRoot / L"native" / L"deactivate_xrbench_runtime.ps1";
            std::error_code ec;
            if (!std::filesystem::exists(script, ec)) {
                script = repoRoot / L"native" / L"openxr_simulator" / L"deactivate_simulator.ps1";
            }
        } else {
            script = repoRoot / L"native" / L"activate_xrbench_runtime.ps1";
        }
        std::error_code ec;
        if (!std::filesystem::exists(script, ec)) {
            PostLog((IsZh() ? L"找不到切换脚本: " : L"Script not found: ") + script.wstring(), 3);
            return;
        }
        std::wstring params = L"-ExecutionPolicy Bypass -File \"" + script.wstring() + L"\"";
        PostLog((IsZh() ? L"正在请求管理员权限切换 OpenXR 运行时: " : L"Requesting UAC to switch runtime: ") +
                script.filename().wstring(), 0);
        ShellExecuteW(hwnd, L"runas", L"powershell.exe", params.c_str(), repoRoot.c_str(), SW_SHOWNORMAL);
    }

    void AddCustomGameDialog() {
        wchar_t fileBuf[MAX_PATH * 2]{};
        OPENFILENAMEW ofn{};
        ofn.lStructSize = sizeof(ofn);
        ofn.hwndOwner = hwnd;
        ofn.lpstrFilter = IsZh() ? L"游戏可执行文件 (*.exe)\0*.exe\0所有文件 (*.*)\0*.*\0"
                                 : L"Game Executables (*.exe)\0*.exe\0All Files (*.*)\0*.*\0";
        ofn.lpstrFile = fileBuf;
        ofn.nMaxFile = MAX_PATH * 2;
        ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;
        ofn.lpstrTitle = IsZh() ? L"选择要添加到 XRBench 的 UE / VR 游戏 .exe" : L"Select Game Executable (.exe)";
        if (!GetOpenFileNameW(&ofn)) return;

        std::filesystem::path exe(fileBuf);
        std::string stem = WideToUtf8(exe.stem().wstring());
        std::string id;
        for (char c : stem) {
            if (isalnum((unsigned char)c)) id.push_back((char)tolower((unsigned char)c));
            else if (c == '_' || c == '-' || c == ' ') id.push_back('_');
        }
        if (id.empty()) id = "custom_game";

        std::string uevrDirUtf8 = WideToUtf8(defaultUevrDir);
        if (uevrDirUtf8.empty()) uevrDirUtf8 = "C:/Program Files/Unreal VR Easy Injector/win-x64/UEVR/Praydog";
        for (char& c : uevrDirUtf8) if (c == '\\') c = '/';
        std::string exeUtf8 = WideToUtf8(exe.wstring());
        std::string wdUtf8 = WideToUtf8(exe.parent_path().wstring());
        for (char& c : exeUtf8) if (c == '\\') c = '/';
        for (char& c : wdUtf8) if (c == '\\') c = '/';

        std::ostringstream js;
        js << "{\n"
           << "  \"name\": \"" << JsonEscape(id) << "\",\n"
           << "  \"display_name\": \"" << JsonEscape(stem) << " (UEVR)\",\n"
           << "  \"backend\": \"openxr_sim\",\n"
           << "  \"injector\": \"uevr\",\n"
           << "  \"process_name\": \"" << JsonEscape(WideToUtf8(exe.filename().wstring())) << "\",\n"
           << "  \"exe_path\": \"" << JsonEscape(exeUtf8) << "\",\n"
           << "  \"working_dir\": \"" << JsonEscape(wdUtf8) << "\",\n"
           << "  \"injector_options\": {\n"
           << "    \"uevr_backend_dll\": \"" << JsonEscape(uevrDirUtf8 + "/UEVRBackend.dll") << "\",\n"
           << "    \"openxr_loader_dll\": \"" << JsonEscape(uevrDirUtf8 + "/openxr_loader.dll") << "\",\n"
           << "    \"nullifier_dll\": \"" << JsonEscape(uevrDirUtf8 + "/UEVRPluginNullifier.dll") << "\",\n"
           << "    \"nullify_plugins\": true,\n"
           << "    \"inject_delay_sec\": 12\n"
           << "  }\n"
           << "}\n";

        std::filesystem::path outPath = repoRoot / L"profiles" / (Utf8ToWide(id) + L".json");
        std::ofstream out(outPath, std::ios::binary | std::ios::trunc);
        if (out) {
            out << js.str();
            out.close();
            PostLog((IsZh() ? L"已添加自定义游戏: " : L"Added game profile: ") + outPath.filename().wstring(), 1);
            LoadGames();
            InvalidateRect(hwnd, nullptr, FALSE);
        }
    }

    // ---------------- Modern Cyber-Visor GDI+ Renderer ----------------

    void Render(HDC screenDc, int cw, int ch) {
        if (cw <= 0 || ch <= 0) return;

        HDC memDC = CreateCompatibleDC(screenDc);
        HBITMAP memBmp = CreateCompatibleBitmap(screenDc, cw, ch);
        HGDIOBJ oldBmp = SelectObject(memDC, memBmp);

        const UINT dpi = GetWindowDpiSafe(hwnd);
        const float sc = (float)dpi / 96.0f;
        auto S = [sc](float v) { return v * sc; };
        const bool zh = IsZh();
        const bool busy = workerBusy.load();
        const bool hasSel = (selectedIdx >= 0 && selectedIdx < (int)games.size());
        const bool selIsUevr = hasSel && (games[selectedIdx].injector == "uevr");
        const bool selRunning = hasSel && (games[selectedIdx].runningPid != 0);
        const bool selInjected = hasSel && games[selectedIdx].uevrLoaded;

        hitZones.clear();

        {
            Gdiplus::Graphics g(memDC);
            g.SetSmoothingMode(Gdiplus::SmoothingModeHighQuality);
            g.SetTextRenderingHint(Gdiplus::TextRenderingHintClearTypeGridFit);
            g.SetPixelOffsetMode(Gdiplus::PixelOffsetModeHighQuality);

            // Dual Modern Theme Palette (Light & Dark, anchored to visor emerald/cyan identity)
            const bool dk = darkMode;
            const Gdiplus::Color colBg         = dk ? Gdiplus::Color(255, 11, 15, 23)   : Gdiplus::Color(255, 243, 246, 250);
            const Gdiplus::Color colHeader     = dk ? Gdiplus::Color(255, 14, 19, 29)   : Gdiplus::Color(255, 255, 255, 255);
            const Gdiplus::Color colListBg     = dk ? Gdiplus::Color(255, 14, 20, 30)   : Gdiplus::Color(255, 236, 241, 247);
            const Gdiplus::Color colCard       = dk ? Gdiplus::Color(255, 19, 26, 38)   : Gdiplus::Color(255, 255, 255, 255);
            const Gdiplus::Color colCardHover  = dk ? Gdiplus::Color(255, 25, 35, 52)   : Gdiplus::Color(255, 248, 250, 252);
            const Gdiplus::Color colCardSel    = dk ? Gdiplus::Color(255, 15, 36, 29)   : Gdiplus::Color(255, 236, 253, 245);
            const Gdiplus::Color colBorder     = dk ? Gdiplus::Color(255, 30, 41, 59)   : Gdiplus::Color(255, 226, 232, 240);
            const Gdiplus::Color colBorderHi   = dk ? Gdiplus::Color(255, 51, 65, 85)   : Gdiplus::Color(255, 203, 213, 225);
            const Gdiplus::Color colEmerald    = dk ? Gdiplus::Color(255, 74, 222, 128) : Gdiplus::Color(255, 5, 150, 105);
            const Gdiplus::Color colGreen      = dk ? Gdiplus::Color(255, 34, 197, 94)  : Gdiplus::Color(255, 16, 185, 129);
            const Gdiplus::Color colCyan       = dk ? Gdiplus::Color(255, 34, 211, 238) : Gdiplus::Color(255, 8, 145, 178);
            const Gdiplus::Color colAmber      = dk ? Gdiplus::Color(255, 251, 191, 36) : Gdiplus::Color(255, 217, 119, 6);
            const Gdiplus::Color colPurple     = dk ? Gdiplus::Color(255, 167, 139, 250): Gdiplus::Color(255, 124, 58, 237);
            const Gdiplus::Color colRed        = dk ? Gdiplus::Color(255, 248, 113, 113): Gdiplus::Color(255, 220, 38, 38);
            const Gdiplus::Color colText       = dk ? Gdiplus::Color(255, 241, 245, 249): Gdiplus::Color(255, 15, 23, 42);
            const Gdiplus::Color colTextDim    = dk ? Gdiplus::Color(255, 148, 163, 184): Gdiplus::Color(255, 71, 85, 105);
            const Gdiplus::Color colTextMute   = dk ? Gdiplus::Color(255, 100, 116, 139): Gdiplus::Color(255, 148, 163, 184);

            // Background
            g.Clear(colBg);

            // Subtle ambient top glow
            if (dk) {
                Gdiplus::RectF glowRect(0, 0, (float)cw, S(140));
                Gdiplus::LinearGradientBrush glowBr(
                    glowRect, Gdiplus::Color(28, 34, 197, 94), Gdiplus::Color(0, 11, 15, 23),
                    Gdiplus::LinearGradientModeVertical);
                g.FillRectangle(&glowBr, glowRect);
            }

            Gdiplus::FontFamily ff(L"Microsoft YaHei UI");
            Gdiplus::Font fBrand(&ff, S(16.5f), Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
            Gdiplus::Font fSection(&ff, S(11.5f), Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
            Gdiplus::Font fTitle(&ff, S(14.5f), Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
            Gdiplus::Font fBody(&ff, S(12.5f), Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);
            Gdiplus::Font fBodyBold(&ff, S(13.0f), Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
            Gdiplus::Font fSmall(&ff, S(11.0f), Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);
            Gdiplus::Font fMono(&ff, S(11.2f), Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);

            Gdiplus::StringFormat sfLeft;
            sfLeft.SetAlignment(Gdiplus::StringAlignmentNear);
            sfLeft.SetLineAlignment(Gdiplus::StringAlignmentCenter);
            sfLeft.SetTrimming(Gdiplus::StringTrimmingEllipsisCharacter);
            sfLeft.SetFormatFlags(Gdiplus::StringFormatFlagsNoWrap);

            Gdiplus::StringFormat sfCenter;
            sfCenter.SetAlignment(Gdiplus::StringAlignmentCenter);
            sfCenter.SetLineAlignment(Gdiplus::StringAlignmentCenter);
            sfCenter.SetFormatFlags(Gdiplus::StringFormatFlagsNoWrap);

            Gdiplus::StringFormat sfRight;
            sfRight.SetAlignment(Gdiplus::StringAlignmentFar);
            sfRight.SetLineAlignment(Gdiplus::StringAlignmentCenter);
            sfRight.SetFormatFlags(Gdiplus::StringFormatFlagsNoWrap);

            auto isHover = [&](HitId id, int idx = -1) { return hoverId == id && hoverIndex == idx; };
            auto isPress = [&](HitId id, int idx = -1) { return pressedId == id && pressedIndex == idx; };

            // ================= 1. TOP HEADER BAR =================
            const float hdrH = S(68);
            Gdiplus::SolidBrush hdrBr(colHeader);
            g.FillRectangle(&hdrBr, 0.0f, 0.0f, (float)cw, hdrH);
            Gdiplus::Pen hdrLine(colBorder, 1.0f);
            g.DrawLine(&hdrLine, 0.0f, hdrH, (float)cw, hdrH);

            // Draw visor app icon in header
            if (appIconLarge) {
                HDC gdc = g.GetHDC();
                DrawIconEx(gdc, (int)S(22), (int)S(15), appIconLarge, (int)S(38), (int)S(38), 0, nullptr, DI_NORMAL);
                g.ReleaseHDC(gdc);
            }

            Gdiplus::SolidBrush brText(colText), brDim(colTextDim), brMute(colTextMute);
            Gdiplus::SolidBrush brEmerald(colEmerald), brCyan(colCyan), brAmber(colAmber);

            g.DrawString(L"XRBench", -1, &fBrand, Gdiplus::RectF(S(70), S(11), S(110), S(26)), &sfLeft, &brText);

            // Version pill
            Gdiplus::RectF verPill(S(160), S(15), S(48), S(19));
            FillRoundedRect(g, verPill, S(9), dk ? Gdiplus::Color(255, 13, 40, 30) : Gdiplus::Color(255, 236, 253, 245));
            StrokeRoundedRect(g, verPill, S(9), dk ? Gdiplus::Color(150, 34, 197, 94) : Gdiplus::Color(180, 16, 185, 129), 1.0f);
            g.DrawString(L"v0.3", -1, &fSmall, verPill, &sfCenter, &brEmerald);

            g.DrawString(zh ? L"无头显 VR 调试与 UEVR 一键启动器" : L"Headless VR Debug & UEVR Launcher",
                         -1, &fSmall, Gdiplus::RectF(S(70), S(38), S(280), S(20)), &sfLeft, &brDim);

            // Header right controls: Runtime status pill + Switch button + Theme button + Lang button
            Gdiplus::RectF rcLang((float)cw - S(68), S(19), S(48), S(30));
            Gdiplus::RectF rcTheme(rcLang.X - S(82), S(19), S(74), S(30));
            Gdiplus::RectF rcSwitch(rcTheme.X - S(142), S(19), S(134), S(30));
            Gdiplus::RectF rcRtBadge(rcSwitch.X - S(192), S(19), S(184), S(30));

            // Runtime pill
            FillRoundedRect(g, rcRtBadge, S(15),
                            dk ? Gdiplus::Color(255, 16, 24, 36)
                               : (runtimeIsSimulator ? Gdiplus::Color(255, 236, 253, 245) : Gdiplus::Color(255, 255, 251, 235)));
            StrokeRoundedRect(g, rcRtBadge, S(15),
                              runtimeIsSimulator ? Gdiplus::Color(140, 16, 185, 129) : Gdiplus::Color(160, 217, 119, 6), 1.0f);
            Gdiplus::SolidBrush dotBr(runtimeIsSimulator ? colEmerald : colAmber);
            g.FillEllipse(&dotBr, rcRtBadge.X + S(12), rcRtBadge.Y + S(11), S(8), S(8));
            std::wstring rtLabel = runtimeIsSimulator
                                       ? (zh ? L"运行时: XRBench 模拟头显" : L"Runtime: XRBench Sim")
                                       : (zh ? L"运行时: 实体头显 / VD" : L"Runtime: Real HMD / VD");
            g.DrawString(rtLabel.c_str(), -1, &fSmall,
                         Gdiplus::RectF(rcRtBadge.X + S(25), rcRtBadge.Y, rcRtBadge.Width - S(32), rcRtBadge.Height),
                         &sfLeft, runtimeIsSimulator ? &brEmerald : &brAmber);

            // Switch runtime pill button
            auto drawPillBtn = [&](const Gdiplus::RectF& r, const std::wstring& txt, HitId hid, bool enabled = true) {
                hitZones.push_back({hid, -1, r, enabled});
                bool hv = enabled && isHover(hid);
                bool pr = enabled && isPress(hid);
                Gdiplus::Color fill;
                if (dk) {
                    fill = !enabled ? Gdiplus::Color(255, 16, 22, 32)
                                    : (pr ? Gdiplus::Color(255, 30, 42, 60)
                                          : (hv ? Gdiplus::Color(255, 32, 46, 68) : Gdiplus::Color(255, 22, 31, 46)));
                } else {
                    fill = !enabled ? Gdiplus::Color(255, 241, 245, 249)
                                    : (pr ? Gdiplus::Color(255, 226, 232, 240)
                                          : (hv ? Gdiplus::Color(255, 241, 245, 249) : Gdiplus::Color(255, 255, 255, 255)));
                }
                Gdiplus::Color bd = !enabled ? colBorder
                                             : (hv ? (dk ? Gdiplus::Color(255, 71, 85, 105) : Gdiplus::Color(255, 148, 163, 184))
                                                   : colBorderHi);
                FillRoundedRect(g, r, S(8), fill);
                StrokeRoundedRect(g, r, S(8), bd, 1.0f);
                Gdiplus::SolidBrush tb(enabled ? colText : colTextMute);
                g.DrawString(txt.c_str(), -1, &fSmall, r, &sfCenter, &tb);
            };
            drawPillBtn(rcSwitch,
                        runtimeIsSimulator ? (zh ? L"切回实体头显" : L"Restore Real HMD")
                                           : (zh ? L"启用 XRBench 模拟" : L"Use XRBench Sim"),
                        HitId::BtnSwitchRt, true);
            drawPillBtn(rcTheme,
                        dk ? (zh ? L"☀ 浅色" : L"☀ Light") : (zh ? L"☾ 深色" : L"☾ Dark"),
                        HitId::BtnTheme, true);
            drawPillBtn(rcLang, zh ? L"EN" : L"中文", HitId::BtnLang, true);

            // ================= 2. MAIN TWO-COLUMN LAYOUT =================
            const float pad = S(20);
            const float topY = hdrH + S(18);
            const float logH = S(114);
            const float mainH = (float)ch - topY - logH - S(16);
            const float rightW = S(374);
            const float leftW = (float)cw - pad * 3 - rightW;

            // ---- LEFT PANE: Game Library ----
            g.DrawString(zh ? L"已配置游戏库" : L"GAME LIBRARY", -1, &fSection,
                         Gdiplus::RectF(pad, topY, S(160), S(24)), &sfLeft, &brDim);

            Gdiplus::RectF rcAdd(pad + leftW - S(104), topY - S(2), S(104), S(26));
            Gdiplus::RectF rcRescan(rcAdd.X - S(76), topY - S(2), S(68), S(26));
            drawPillBtn(rcRescan, zh ? L"刷新" : L"Rescan", HitId::BtnRescan, true);
            drawPillBtn(rcAdd, zh ? L"+ 添加游戏" : L"+ Add Game", HitId::BtnAddGame, true);

            gameListBounds = Gdiplus::RectF(pad, topY + S(32), leftW, mainH - S(32));
            FillRoundedRect(g, gameListBounds, S(12), colListBg);
            StrokeRoundedRect(g, gameListBounds, S(12), colBorder, 1.0f);

            // Clip game cards to list bounds
            g.SetClip(Gdiplus::RectF(gameListBounds.X + S(2), gameListBounds.Y + S(2),
                                     gameListBounds.Width - S(4), gameListBounds.Height - S(4)));
            const float cardH = S(76);
            const float cardGap = S(10);
            const float cardPad = S(12);
            float cy = gameListBounds.Y + cardPad - (float)gameScrollOffset * S(24);

            for (int i = 0; i < (int)games.size(); ++i) {
                const auto& gm = games[i];
                Gdiplus::RectF card(gameListBounds.X + cardPad, cy, gameListBounds.Width - cardPad * 2, cardH);
                cy += cardH + cardGap;

                if (card.Y + card.Height < gameListBounds.Y || card.Y > gameListBounds.Y + gameListBounds.Height) {
                    continue;
                }
                hitZones.push_back({HitId::GameCardBase, i, card, true});

                bool sel = (i == selectedIdx);
                bool hv = isHover(HitId::GameCardBase, i);

                Gdiplus::Color cFill = sel ? colCardSel : (hv ? colCardHover : colCard);
                Gdiplus::Color cBorder = sel ? colGreen : (hv ? colBorderHi : colBorder);
                FillRoundedRect(g, card, S(10), cFill);
                StrokeRoundedRect(g, card, S(10), cBorder, sel ? 1.5f : 1.0f);

                if (sel) {
                    Gdiplus::RectF acc(card.X + S(4), card.Y + S(14), S(3.5f), card.Height - S(28));
                    FillRoundedRect(g, acc, S(2), colEmerald);
                }

                // Icon container
                Gdiplus::RectF iconBox(card.X + S(16), card.Y + S(15), S(46), S(46));
                FillRoundedRect(g, iconBox, S(10), dk ? Gdiplus::Color(255, 10, 15, 24) : Gdiplus::Color(255, 241, 245, 249));
                StrokeRoundedRect(g, iconBox, S(10), colBorder, 1.0f);
                if (gm.hIcon) {
                    HDC gdc = g.GetHDC();
                    DrawIconEx(gdc, (int)(iconBox.X + S(5)), (int)(iconBox.Y + S(5)), gm.hIcon,
                               (int)S(36), (int)S(36), 0, nullptr, DI_NORMAL);
                    g.ReleaseHDC(gdc);
                } else {
                    g.DrawString(L"VR", -1, &fBodyBold, iconBox, &sfCenter, &brEmerald);
                }

                // Status badge
                std::wstring bText;
                Gdiplus::Color bFill, bBorder, bTxtCol;
                if (gm.runningPid != 0 && gm.uevrLoaded) {
                    bText = zh ? L"● 已注入 UEVR" : L"● UEVR Active";
                    bFill = dk ? Gdiplus::Color(255, 31, 24, 56) : Gdiplus::Color(255, 245, 243, 255);
                    bBorder = dk ? Gdiplus::Color(160, 167, 139, 250) : Gdiplus::Color(160, 139, 92, 246);
                    bTxtCol = colPurple;
                } else if (gm.runningPid != 0) {
                    bText = zh ? L"● 运行中 · 待注入" : L"● Running";
                    bFill = dk ? Gdiplus::Color(255, 14, 44, 30) : Gdiplus::Color(255, 236, 253, 245);
                    bBorder = dk ? Gdiplus::Color(180, 74, 222, 128) : Gdiplus::Color(180, 16, 185, 129);
                    bTxtCol = colEmerald;
                } else if (!gm.exeExists) {
                    bText = zh ? L"● 路径未找到" : L"● Missing Path";
                    bFill = dk ? Gdiplus::Color(255, 48, 34, 12) : Gdiplus::Color(255, 255, 251, 235);
                    bBorder = dk ? Gdiplus::Color(150, 251, 191, 36) : Gdiplus::Color(180, 245, 158, 11);
                    bTxtCol = colAmber;
                } else {
                    bText = zh ? L"● 已就绪" : L"● Ready";
                    bFill = dk ? Gdiplus::Color(255, 22, 34, 48) : Gdiplus::Color(255, 236, 254, 255);
                    bBorder = dk ? Gdiplus::Color(130, 56, 189, 248) : Gdiplus::Color(150, 6, 182, 212);
                    bTxtCol = colCyan;
                }
                Gdiplus::RectF bRect(card.X + card.Width - S(114), card.Y + S(25), S(100), S(26));
                FillRoundedRect(g, bRect, S(13), bFill);
                StrokeRoundedRect(g, bRect, S(13), bBorder, 1.0f);
                Gdiplus::SolidBrush btb(bTxtCol);
                g.DrawString(bText.c_str(), -1, &fSmall, bRect, &sfCenter, &btb);

                // Title + subtitle
                float tx = iconBox.X + iconBox.Width + S(14);
                float tw = bRect.X - tx - S(10);
                const std::wstring& title = zh ? gm.displayNameZh : gm.displayName;
                g.DrawString(title.c_str(), -1, &fTitle, Gdiplus::RectF(tx, card.Y + S(14), tw, S(24)), &sfLeft, &brText);

                std::wstring sub = Utf8ToWide(gm.backend + " · " + gm.injector) + L"   |   " + gm.processName;
                g.DrawString(sub.c_str(), -1, &fSmall, Gdiplus::RectF(tx, card.Y + S(42), tw, S(20)), &sfLeft, &brDim);
            }
            g.ResetClip();

            // ---- RIGHT PANE: Selected Game Details + Controls ----
            const float rx = pad * 2 + leftW;
            g.DrawString(zh ? L"启动与注入控制" : L"LAUNCH & INJECT", -1, &fSection,
                         Gdiplus::RectF(rx, topY, rightW, S(24)), &sfLeft, &brDim);

            // Detail Card
            Gdiplus::RectF detailCard(rx, topY + S(32), rightW, S(120));
            FillRoundedRect(g, detailCard, S(12), colCard);
            StrokeRoundedRect(g, detailCard, S(12), colBorder, 1.0f);

            if (hasSel) {
                const auto& gm = games[selectedIdx];
                g.DrawString((zh ? gm.displayNameZh : gm.displayName).c_str(), -1, &fTitle,
                             Gdiplus::RectF(detailCard.X + S(16), detailCard.Y + S(12), detailCard.Width - S(32), S(24)),
                             &sfLeft, &brText);

                auto drawKV = [&](float yOff, const wchar_t* k, const std::wstring& v, Gdiplus::Color vCol) {
                    g.DrawString(k, -1, &fSmall,
                                 Gdiplus::RectF(detailCard.X + S(16), detailCard.Y + yOff, S(86), S(20)),
                                 &sfLeft, &brMute);
                    Gdiplus::SolidBrush vb(vCol);
                    g.DrawString(v.c_str(), -1, &fSmall,
                                 Gdiplus::RectF(detailCard.X + S(100), detailCard.Y + yOff, detailCard.Width - S(116), S(20)),
                                 &sfLeft, &vb);
                };

                drawKV(S(44), zh ? L"目标进程" : L"Process", gm.processName, colText);
                drawKV(S(67), zh ? L"启动方式" : L"Launcher",
                       !gm.epicAppUri.empty() ? (zh ? L"Epic 启动器协议（保留官方 Mod）" : L"Epic Launcher URI")
                                              : (zh ? L"直接启动本地 EXE" : L"Direct Local EXE"),
                       colTextDim);
                std::wstring stStr;
                Gdiplus::Color stCol = colCyan;
                if (gm.runningPid != 0) {
                    stStr = (zh ? L"运行中 (PID " : L"Running (PID ") + std::to_wstring(gm.runningPid) + L")" +
                            (gm.uevrLoaded ? (zh ? L" · 已注入 UEVR" : L" · UEVR Active")
                                           : (zh ? L" · 待注入" : L" · Ready"));
                    stCol = gm.uevrLoaded ? colPurple : colEmerald;
                } else {
                    stStr = gm.exeExists ? (zh ? L"未运行（已就绪，点击下方启动）" : L"Ready to launch")
                                         : (zh ? L"未找到路径（检查 local_config.json）" : L"Executable missing");
                    stCol = gm.exeExists ? colCyan : colAmber;
                }
                drawKV(S(90), zh ? L"实时状态" : L"Status", stStr, stCol);
            }

            // Options Card (Toggle Switch + Delay Pills)
            Gdiplus::RectF optCard(rx, detailCard.Y + detailCard.Height + S(12), rightW, S(88));
            FillRoundedRect(g, optCard, S(12), colCard);
            StrokeRoundedRect(g, optCard, S(12), colBorder, 1.0f);

            // Row 1: Toggle switch for auto-open viewer
            Gdiplus::RectF swHit(optCard.X + S(12), optCard.Y + S(10), optCard.Width - S(24), S(28));
            hitZones.push_back({HitId::ToggleViewer, -1, swHit, true});
            Gdiplus::RectF track(optCard.X + optCard.Width - S(52), optCard.Y + S(14), S(38), S(20));
            FillRoundedRect(g, track, S(10),
                            autoOpenViewer ? colGreen : (dk ? Gdiplus::Color(255, 51, 65, 85) : Gdiplus::Color(255, 203, 213, 225)));
            float knobX = autoOpenViewer ? (track.X + track.Width - S(18)) : (track.X + S(2));
            Gdiplus::SolidBrush knobBr(Gdiplus::Color(255, 255, 255, 255));
            g.FillEllipse(&knobBr, knobX, track.Y + S(2), S(16), S(16));
            g.DrawString(zh ? L"启动 / 注入时自动打开独立预览器 (SBS)" : L"Auto-open XRBench Viewer (SBS)",
                         -1, &fBody, Gdiplus::RectF(optCard.X + S(14), optCard.Y + S(12), optCard.Width - S(74), S(24)),
                         &sfLeft, &brText);

            // Row 2: Segmented Delay Pills (5s / 8s / 12s / 18s / 25s)
            g.DrawString(zh ? L"自动注入延迟" : L"Auto Delay", -1, &fSmall,
                         Gdiplus::RectF(optCard.X + S(14), optCard.Y + S(50), S(84), S(24)), &sfLeft, &brDim);
            static const wchar_t* dLbls[5] = {L"5s", L"8s", L"12s", L"18s", L"25s"};
            float px = optCard.X + S(104);
            float pw = S(46);
            for (int d = 0; d < 5; ++d) {
                Gdiplus::RectF prc(px + d * (pw + S(6)), optCard.Y + S(49), pw, S(26));
                HitId hid = (HitId)((int)HitId::DelayPill0 + d);
                hitZones.push_back({hid, -1, prc, true});
                bool active = (delayIdx == d);
                bool hv = isHover(hid);
                Gdiplus::Color pFill = active ? (dk ? Gdiplus::Color(255, 15, 45, 36) : Gdiplus::Color(255, 236, 253, 245))
                                              : (hv ? colCardHover : (dk ? Gdiplus::Color(255, 14, 20, 30) : Gdiplus::Color(255, 248, 250, 252)));
                FillRoundedRect(g, prc, S(7), pFill);
                StrokeRoundedRect(g, prc, S(7), active ? colEmerald : colBorder, active ? 1.2f : 1.0f);
                Gdiplus::SolidBrush dtb(active ? colEmerald : colTextDim);
                g.DrawString(dLbls[d], -1, &fSmall, prc, &sfCenter, &dtb);
            }

            // Primary Action Buttons Stack
            float by = optCard.Y + optCard.Height + S(14);

            // 1) Primary Gradient CTA: Launch & Auto-Inject
            {
                Gdiplus::RectF r(rx, by, rightW, S(44));
                bool en = hasSel && !busy;
                hitZones.push_back({HitId::BtnLaunchAuto, -1, r, en});
                bool hv = en && isHover(HitId::BtnLaunchAuto);
                bool pr = en && isPress(HitId::BtnLaunchAuto);
                if (!en) {
                    FillRoundedRect(g, r, S(10), dk ? Gdiplus::Color(255, 26, 36, 48) : Gdiplus::Color(255, 226, 232, 240));
                    StrokeRoundedRect(g, r, S(10), colBorder, 1.0f);
                } else {
                    Gdiplus::Color c0 = pr ? Gdiplus::Color(255, 4, 120, 87)
                                           : (hv ? Gdiplus::Color(255, 16, 185, 129) : Gdiplus::Color(255, 5, 150, 105));
                    Gdiplus::Color c1 = pr ? Gdiplus::Color(255, 14, 116, 144)
                                           : (hv ? Gdiplus::Color(255, 6, 182, 212) : Gdiplus::Color(255, 8, 145, 178));
                    FillRoundedGradient(g, r, S(10), c0, c1);
                }
                Gdiplus::SolidBrush tb(en ? Gdiplus::Color(255, 255, 255, 255) : colTextMute);
                g.DrawString(zh ? L"▶   启动游戏并自动注入 UEVR" : L"▶   Launch & Auto-Inject UEVR",
                             -1, &fBodyBold, r, &sfCenter, &tb);
                by += S(54);
            }

            // 2) Secondary Card Button: Launch Only (Manual Main Menu)
            {
                Gdiplus::RectF r(rx, by, rightW, S(40));
                bool en = hasSel && !busy;
                hitZones.push_back({HitId::BtnLaunchManual, -1, r, en});
                bool hv = en && isHover(HitId::BtnLaunchManual);
                bool pr = en && isPress(HitId::BtnLaunchManual);
                Gdiplus::Color fill;
                if (dk) {
                    fill = !en ? Gdiplus::Color(255, 18, 24, 34)
                               : (pr ? Gdiplus::Color(255, 28, 40, 58)
                                     : (hv ? Gdiplus::Color(255, 30, 44, 66) : Gdiplus::Color(255, 23, 33, 50)));
                } else {
                    fill = !en ? Gdiplus::Color(255, 241, 245, 249)
                               : (pr ? Gdiplus::Color(255, 226, 232, 240)
                                     : (hv ? Gdiplus::Color(255, 241, 245, 249) : Gdiplus::Color(255, 255, 255, 255)));
                }
                FillRoundedRect(g, r, S(10), fill);
                StrokeRoundedRect(g, r, S(10), hv ? (dk ? colBorderHi : Gdiplus::Color(255, 148, 163, 184)) : colBorderHi, 1.0f);
                Gdiplus::SolidBrush tb(en ? colText : colTextMute);
                g.DrawString(zh ? L"启动游戏（等加载到主菜单后手动注入）" : L"Launch Game Only (Inject at Main Menu)",
                             -1, &fBody, r, &sfCenter, &tb);
                by += S(50);
            }

            // 3) Accent Button: Inject UEVR Now (Ctrl+Alt+U) OR Uninject UEVR when already injected
            {
                Gdiplus::RectF r(rx, by, rightW, S(42));
                bool en = hasSel && selIsUevr && !busy;
                hitZones.push_back({HitId::BtnInjectNow, -1, r, en});
                bool hv = en && isHover(HitId::BtnInjectNow);
                bool pr = en && isPress(HitId::BtnInjectNow);

                Gdiplus::Color fill, bd, txtCol;
                std::wstring lbl;
                if (selInjected) {
                    if (dk) {
                        fill = pr ? Gdiplus::Color(255, 58, 36, 20)
                                  : (hv ? Gdiplus::Color(255, 68, 42, 22) : Gdiplus::Color(255, 48, 32, 18));
                    } else {
                        fill = pr ? Gdiplus::Color(255, 254, 243, 199)
                                  : (hv ? Gdiplus::Color(255, 255, 247, 214) : Gdiplus::Color(255, 255, 251, 235));
                    }
                    bd = colAmber;
                    txtCol = colAmber;
                    lbl = zh ? L"↺   取消注入 UEVR（纯平重启 / 彻底卸载）"
                             : L"↺   Uninject UEVR (Clean Restart / Unload)";
                } else if (selRunning) {
                    if (dk) {
                        fill = pr ? Gdiplus::Color(255, 16, 62, 44) : (hv ? Gdiplus::Color(255, 20, 74, 52) : Gdiplus::Color(255, 14, 54, 38));
                    } else {
                        fill = pr ? Gdiplus::Color(255, 209, 250, 229) : (hv ? Gdiplus::Color(255, 220, 252, 231) : Gdiplus::Color(255, 236, 253, 245));
                    }
                    bd = colEmerald;
                    txtCol = colEmerald;
                    lbl = zh ? L"⚡   立即注入 UEVR（游戏已就绪 · Ctrl+Alt+U）"
                             : L"⚡   Inject UEVR Now (Running · Ctrl+Alt+U)";
                } else {
                    if (dk) {
                        fill = !en ? Gdiplus::Color(255, 16, 22, 32)
                                   : (pr ? Gdiplus::Color(255, 14, 50, 66) : (hv ? Gdiplus::Color(255, 18, 62, 82) : Gdiplus::Color(255, 13, 44, 58)));
                    } else {
                        fill = !en ? Gdiplus::Color(255, 241, 245, 249)
                                   : (pr ? Gdiplus::Color(255, 207, 250, 254) : (hv ? Gdiplus::Color(255, 224, 242, 254) : Gdiplus::Color(255, 236, 254, 255)));
                    }
                    bd = !en ? colBorder : Gdiplus::Color(190, 8, 145, 178);
                    txtCol = !en ? colTextMute : colCyan;
                    lbl = zh ? L"⚡   立即注入 UEVR（手动模式 · Ctrl+Alt+U）"
                             : L"⚡   Inject UEVR Now (Manual · Ctrl+Alt+U)";
                }
                FillRoundedRect(g, r, S(10), fill);
                StrokeRoundedRect(g, r, S(10), bd, (selRunning || selInjected) ? 1.5f : 1.0f);
                Gdiplus::SolidBrush tb(txtCol);
                g.DrawString(lbl.c_str(), -1, &fBodyBold, r, &sfCenter, &tb);
                by += S(52);
            }

            // 4) Bottom 2-column utility buttons: Open Viewer + Close Game (or Cancel Wait when countdown active)
            {
                float halfW = (rightW - S(10)) * 0.5f;
                Gdiplus::RectF rView(rx, by, halfW, S(34));
                Gdiplus::RectF rRight(rx + halfW + S(10), by, halfW, S(34));
                drawPillBtn(rView, zh ? L"打开独立预览器" : L"Open Viewer", HitId::BtnOpenViewer, true);

                if (busy) {
                    hitZones.push_back({HitId::BtnCancel, -1, rRight, true});
                    bool hv = isHover(HitId::BtnCancel);
                    Gdiplus::Color cFill = dk ? (hv ? Gdiplus::Color(255, 88, 28, 34) : Gdiplus::Color(255, 68, 22, 28))
                                              : (hv ? Gdiplus::Color(255, 254, 226, 226) : Gdiplus::Color(255, 254, 242, 242));
                    FillRoundedRect(g, rRight, S(8), cFill);
                    StrokeRoundedRect(g, rRight, S(8), colRed, 1.2f);
                    Gdiplus::SolidBrush ctb(colRed);
                    g.DrawString(zh ? L"✕ 取消自动注入" : L"✕ Cancel Inject", -1, &fSmall, rRight, &sfCenter, &ctb);
                } else {
                    bool canClose = hasSel && selRunning;
                    hitZones.push_back({HitId::BtnCloseGame, -1, rRight, canClose});
                    bool hv = canClose && isHover(HitId::BtnCloseGame);
                    Gdiplus::Color cFill;
                    if (dk) {
                        cFill = canClose ? (hv ? Gdiplus::Color(255, 88, 28, 34) : Gdiplus::Color(255, 62, 20, 26))
                                         : Gdiplus::Color(255, 16, 22, 32);
                    } else {
                        cFill = canClose ? (hv ? Gdiplus::Color(255, 254, 226, 226) : Gdiplus::Color(255, 254, 242, 242))
                                         : Gdiplus::Color(255, 241, 245, 249);
                    }
                    FillRoundedRect(g, rRight, S(8), cFill);
                    StrokeRoundedRect(g, rRight, S(8), canClose ? colRed : colBorder, canClose ? 1.2f : 1.0f);
                    Gdiplus::SolidBrush ctb(canClose ? colRed : colTextMute);
                    g.DrawString(zh ? L"■ 关闭游戏" : L"■ Close Game", -1, &fSmall, rRight, &sfCenter, &ctb);
                }
            }

            // ================= 3. BOTTOM TERMINAL LOG PANEL =================
            logPanelBounds = Gdiplus::RectF(pad, (float)ch - logH - S(10), (float)cw - pad * 2, logH);
            FillRoundedRect(g, logPanelBounds, S(12), dk ? Gdiplus::Color(255, 7, 10, 16) : Gdiplus::Color(255, 255, 255, 255));
            StrokeRoundedRect(g, logPanelBounds, S(12), colBorder, 1.0f);

            // Terminal header strip with 3 visor LEDs
            float th = S(26);
            Gdiplus::SolidBrush led1(colEmerald), led2(colCyan), led3(Gdiplus::Color(255, 71, 85, 105));
            g.FillEllipse(&led1, logPanelBounds.X + S(14), logPanelBounds.Y + S(9), S(7), S(7));
            g.FillEllipse(&led2, logPanelBounds.X + S(27), logPanelBounds.Y + S(9), S(7), S(7));
            g.FillEllipse(&led3, logPanelBounds.X + S(40), logPanelBounds.Y + S(9), S(7), S(7));
            g.DrawString(zh ? L"运行日志" : L"CONSOLE LOG", -1, &fSmall,
                         Gdiplus::RectF(logPanelBounds.X + S(56), logPanelBounds.Y + S(3), S(120), S(20)),
                         &sfLeft, &brDim);
            g.DrawString(zh ? L"游戏中随时按 Ctrl+Alt+U 可直接注入 UEVR" : L"Hit Ctrl+Alt+U in game to inject UEVR directly",
                         -1, &fSmall,
                         Gdiplus::RectF(logPanelBounds.X + S(180), logPanelBounds.Y + S(3), logPanelBounds.Width - S(194), S(20)),
                         &sfRight, &brMute);
            g.DrawLine(&hdrLine, logPanelBounds.X + S(10), logPanelBounds.Y + th,
                       logPanelBounds.X + logPanelBounds.Width - S(10), logPanelBounds.Y + th);

            // Log lines (latest at bottom, scrollable)
            std::vector<LogEntry> snap;
            {
                std::lock_guard<std::mutex> lk(logMutex);
                snap = logs;
            }
            const float lineH = S(19);
            const int maxLines = (max)(1, (int)((logPanelBounds.Height - th - S(8)) / lineH));
            int total = (int)snap.size();
            int maxOff = (max)(0, total - maxLines);
            logScrollOffset = std::clamp(logScrollOffset, 0, maxOff);
            int endIdx = total - logScrollOffset;
            int startIdx = (max)(0, endIdx - maxLines);

            float ly = logPanelBounds.Y + th + S(5);
            for (int i = startIdx; i < endIdx; ++i) {
                const auto& le = snap[i];
                g.DrawString(le.timeStr.c_str(), -1, &fMono,
                             Gdiplus::RectF(logPanelBounds.X + S(14), ly, S(64), lineH), &sfLeft, &brCyan);
                Gdiplus::Color lc = colTextDim;
                const wchar_t* prefix = L"› ";
                if (le.level == 1) { lc = colEmerald; prefix = L"✓ "; }
                else if (le.level == 2) { lc = colAmber; prefix = L"! "; }
                else if (le.level == 3) { lc = colRed; prefix = L"✕ "; }
                Gdiplus::SolidBrush lb(lc);
                std::wstring line = std::wstring(prefix) + le.text;
                g.DrawString(line.c_str(), -1, &fMono,
                             Gdiplus::RectF(logPanelBounds.X + S(80), ly, logPanelBounds.Width - S(94), lineH),
                             &sfLeft, &lb);
                ly += lineH;
            }
        }

        BitBlt(screenDc, 0, 0, cw, ch, memDC, 0, 0, SRCCOPY);
        SelectObject(memDC, oldBmp);
        DeleteObject(memBmp);
        DeleteDC(memDC);
    }

    const HitZone* HitTest(float x, float y) const {
        for (auto it = hitZones.rbegin(); it != hitZones.rend(); ++it) {
            if (it->rect.Contains(x, y)) return &(*it);
        }
        return nullptr;
    }

    void TriggerHit(HitId id, int index) {
        switch (id) {
            case HitId::BtnSwitchRt: SwitchOpenXrRuntime(); break;
            case HitId::BtnTheme:
                darkMode = !darkMode;
                ApplyWin11Chrome(hwnd, darkMode);
                SaveLauncherPrefs();
                InvalidateRect(hwnd, nullptr, FALSE);
                break;
            case HitId::BtnLang:
                lang = (lang == UiLang::Zh) ? UiLang::En : UiLang::Zh;
                SetWindowTextW(hwnd, IsZh() ? L"XRBench — VR 游戏启动与 UEVR 注入器" : L"XRBench — VR Game Launcher");
                InvalidateRect(hwnd, nullptr, FALSE);
                break;
            case HitId::BtnRescan:
                LoadGames();
                PostLog(IsZh() ? L"已重新扫描游戏库与实时进程状态" : L"Rescanned game library & live processes", 0);
                InvalidateRect(hwnd, nullptr, FALSE);
                break;
            case HitId::BtnAddGame: AddCustomGameDialog(); break;
            case HitId::BtnLaunchAuto: RunLaunchAndAutoInject(); break;
            case HitId::BtnLaunchManual: RunLaunchManualWait(); break;
            case HitId::BtnInjectNow:
                if (selectedIdx >= 0 && selectedIdx < (int)games.size() && games[selectedIdx].uevrLoaded) {
                    RunUninjectUevr();
                } else {
                    RunInjectNow();
                }
                break;
            case HitId::BtnOpenViewer: LaunchViewerIfNeeded(true); break;
            case HitId::BtnCloseGame: RunCloseGame(); break;
            case HitId::BtnCancel: cancelRequested.store(true); break;
            case HitId::ToggleViewer:
                autoOpenViewer = !autoOpenViewer;
                SaveLauncherPrefs();
                InvalidateRect(hwnd, nullptr, FALSE);
                break;
            case HitId::DelayPill0: delayIdx = 0; SaveLauncherPrefs(); InvalidateRect(hwnd, nullptr, FALSE); break;
            case HitId::DelayPill1: delayIdx = 1; SaveLauncherPrefs(); InvalidateRect(hwnd, nullptr, FALSE); break;
            case HitId::DelayPill2: delayIdx = 2; SaveLauncherPrefs(); InvalidateRect(hwnd, nullptr, FALSE); break;
            case HitId::DelayPill3: delayIdx = 3; SaveLauncherPrefs(); InvalidateRect(hwnd, nullptr, FALSE); break;
            case HitId::DelayPill4: delayIdx = 4; SaveLauncherPrefs(); InvalidateRect(hwnd, nullptr, FALSE); break;
            case HitId::GameCardBase:
                if (index >= 0 && index < (int)games.size()) {
                    selectedIdx = index;
                    InvalidateRect(hwnd, nullptr, FALSE);
                }
                break;
            default: break;
        }
    }
};

LauncherApp g_app;

LRESULT CALLBACK LauncherWndProc(HWND h, UINT msg, WPARAM wParam, LPARAM lParam) {
    switch (msg) {
        case WM_ERASEBKGND:
            return 1;
        case WM_PAINT: {
            PAINTSTRUCT ps{};
            HDC dc = BeginPaint(h, &ps);
            RECT cr{};
            GetClientRect(h, &cr);
            g_app.Render(dc, cr.right, cr.bottom);
            EndPaint(h, &ps);
            return 0;
        }
        case WM_MOUSEMOVE: {
            if (!g_app.trackingMouse) {
                TRACKMOUSEEVENT tme{sizeof(tme), TME_LEAVE, h, 0};
                TrackMouseEvent(&tme);
                g_app.trackingMouse = true;
            }
            float x = (float)GET_X_LPARAM(lParam);
            float y = (float)GET_Y_LPARAM(lParam);
            const HitZone* hz = g_app.HitTest(x, y);
            HitId nid = (hz && hz->enabled) ? hz->id : HitId::None;
            int nidx = (hz && hz->enabled) ? hz->index : -1;
            if (nid != g_app.hoverId || nidx != g_app.hoverIndex) {
                g_app.hoverId = nid;
                g_app.hoverIndex = nidx;
                InvalidateRect(h, nullptr, FALSE);
            }
            SetCursor(LoadCursor(nullptr, (nid != HitId::None) ? IDC_HAND : IDC_ARROW));
            return 0;
        }
        case WM_MOUSELEAVE:
            g_app.trackingMouse = false;
            g_app.hoverId = HitId::None;
            g_app.hoverIndex = -1;
            InvalidateRect(h, nullptr, FALSE);
            return 0;
        case WM_LBUTTONDOWN: {
            float x = (float)GET_X_LPARAM(lParam);
            float y = (float)GET_Y_LPARAM(lParam);
            const HitZone* hz = g_app.HitTest(x, y);
            if (hz && hz->enabled) {
                g_app.pressedId = hz->id;
                g_app.pressedIndex = hz->index;
                SetCapture(h);
                InvalidateRect(h, nullptr, FALSE);
            }
            return 0;
        }
        case WM_LBUTTONUP: {
            if (GetCapture() == h) ReleaseCapture();
            float x = (float)GET_X_LPARAM(lParam);
            float y = (float)GET_Y_LPARAM(lParam);
            const HitZone* hz = g_app.HitTest(x, y);
            HitId pid = g_app.pressedId;
            int pidx = g_app.pressedIndex;
            g_app.pressedId = HitId::None;
            g_app.pressedIndex = -1;
            InvalidateRect(h, nullptr, FALSE);
            if (hz && hz->enabled && hz->id == pid && hz->index == pidx) {
                g_app.TriggerHit(hz->id, hz->index);
            }
            return 0;
        }
        case WM_LBUTTONDBLCLK: {
            float x = (float)GET_X_LPARAM(lParam);
            float y = (float)GET_Y_LPARAM(lParam);
            const HitZone* hz = g_app.HitTest(x, y);
            if (hz && hz->id == HitId::GameCardBase && hz->index >= 0) {
                g_app.selectedIdx = hz->index;
                g_app.RunLaunchAndAutoInject();
            }
            return 0;
        }
        case WM_MOUSEWHEEL: {
            POINT pt{GET_X_LPARAM(lParam), GET_Y_LPARAM(lParam)};
            ScreenToClient(h, &pt);
            int delta = GET_WHEEL_DELTA_WPARAM(wParam) > 0 ? 1 : -1;
            if (g_app.logPanelBounds.Contains((float)pt.x, (float)pt.y)) {
                g_app.logScrollOffset = (max)(0, g_app.logScrollOffset + delta);
                InvalidateRect(h, nullptr, FALSE);
            } else if (g_app.gameListBounds.Contains((float)pt.x, (float)pt.y)) {
                int maxScroll = (max)(0, (int)g_app.games.size() * 4 - 10);
                g_app.gameScrollOffset = std::clamp(g_app.gameScrollOffset - delta, 0, maxScroll);
                InvalidateRect(h, nullptr, FALSE);
            }
            return 0;
        }
        case WM_SETCURSOR:
            if (LOWORD(lParam) == HTCLIENT) {
                SetCursor(LoadCursor(nullptr, (g_app.hoverId != HitId::None) ? IDC_HAND : IDC_ARROW));
                return TRUE;
            }
            break;
        case WM_HOTKEY:
            if (wParam == HOTKEY_INJECT_ID) {
                g_app.PostLog(g_app.IsZh() ? L"全局热键 Ctrl+Alt+U 触发 -> 立即注入 UEVR..."
                                           : L"Global hotkey Ctrl+Alt+U -> injecting UEVR...", 0);
                g_app.RunInjectNow();
                return 0;
            }
            break;
        case WM_TIMER:
            if (wParam == TIMER_REFRESH_ID) {
                g_app.RefreshLiveStatuses();
                InvalidateRect(h, nullptr, FALSE);
                return 0;
            }
            break;
        case WM_APP_LOG:
            InvalidateRect(h, nullptr, FALSE);
            return 0;
        case WM_APP_WORKER_DONE:
            g_app.RefreshLiveStatuses();
            InvalidateRect(h, nullptr, FALSE);
            return 0;
        case WM_DPICHANGED: {
            const RECT* s = reinterpret_cast<const RECT*>(lParam);
            if (s) {
                SetWindowPos(h, nullptr, s->left, s->top, s->right - s->left, s->bottom - s->top,
                             SWP_NOZORDER | SWP_NOACTIVATE);
            }
            InvalidateRect(h, nullptr, FALSE);
            return 0;
        }
        case WM_CLOSE:
            g_app.cancelRequested.store(true);
            DestroyWindow(h);
            return 0;
        case WM_DESTROY:
            KillTimer(h, TIMER_REFRESH_ID);
            UnregisterHotKey(h, HOTKEY_INJECT_ID);
            if (g_app.workerThread.joinable()) g_app.workerThread.join();
            g_app.FreeIcons();
            if (g_app.appIconLarge) DestroyIcon(g_app.appIconLarge);
            if (g_app.appIconSmall) DestroyIcon(g_app.appIconSmall);
            PostQuitMessage(0);
            return 0;
        default:
            break;
    }
    return DefWindowProcW(h, msg, wParam, lParam);
}

} // namespace

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE, PWSTR, int nCmdShow) {
    EnablePerMonitorDpiV2();

    Gdiplus::GdiplusStartupInput gdipIn{};
    ULONG_PTR gdipToken = 0;
    Gdiplus::GdiplusStartup(&gdipToken, &gdipIn, nullptr);

    g_app.lang = DetectDefaultLang();
    g_app.darkMode = DetectSystemDarkMode();
    g_app.repoRoot = ResolveRepoRoot();
    g_app.LoadLauncherPrefs();
    g_app.appIconLarge = reinterpret_cast<HICON>(
        LoadImageW(hInst, MAKEINTRESOURCEW(IDI_APP_ICON), IMAGE_ICON, 48, 48, LR_DEFAULTCOLOR));
    g_app.appIconSmall = reinterpret_cast<HICON>(
        LoadImageW(hInst, MAKEINTRESOURCEW(IDI_APP_ICON), IMAGE_ICON, 16, 16, LR_DEFAULTCOLOR));
    g_app.LoadGames();

    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.style = CS_DBLCLKS;
    wc.lpfnWndProc = LauncherWndProc;
    wc.hInstance = hInst;
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
    wc.hIcon = g_app.appIconLarge;
    wc.hIconSm = g_app.appIconSmall;
    wc.hbrBackground = nullptr;
    wc.lpszClassName = L"XRBenchLauncherWindow";
    RegisterClassExW(&wc);

    HDC screenDc = GetDC(nullptr);
    UINT dpi = screenDc ? (UINT)GetDeviceCaps(screenDc, LOGPIXELSX) : 96;
    if (screenDc) ReleaseDC(nullptr, screenDc);
    if (dpi < 96) dpi = 96;
    auto sc = [dpi](int px) { return MulDiv(px, (int)dpi, 96); };

    const int winW = sc(960);
    const int winH = sc(632);
    RECT rc{0, 0, winW, winH};
    DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_VISIBLE;
    AdjustWindowRect(&rc, style, FALSE);

    g_app.hwnd = CreateWindowExW(
        0, wc.lpszClassName,
        g_app.IsZh() ? L"XRBench — VR 游戏启动与 UEVR 注入器" : L"XRBench — VR Game Launcher & UEVR Injector",
        style, CW_USEDEFAULT, CW_USEDEFAULT,
        rc.right - rc.left, rc.bottom - rc.top,
        nullptr, nullptr, hInst, nullptr);
    if (!g_app.hwnd) {
        Gdiplus::GdiplusShutdown(gdipToken);
        return 1;
    }

    ApplyWin11Chrome(g_app.hwnd, g_app.darkMode);
    RegisterHotKey(g_app.hwnd, HOTKEY_INJECT_ID, MOD_CONTROL | MOD_ALT, 'U');
    SetTimer(g_app.hwnd, TIMER_REFRESH_ID, 1200, nullptr);

    g_app.PostLog(g_app.IsZh()
                      ? L"XRBench 启动器已就绪：点击游戏后可一键「启动并自动注入」，或先启动再于主菜单按 Ctrl+Alt+U 注入"
                      : L"XRBench ready: pick a game to Launch & Auto-Inject, or Launch Only and hit Ctrl+Alt+U at main menu",
                  1);

    ShowWindow(g_app.hwnd, nCmdShow);
    UpdateWindow(g_app.hwnd);

    MSG msg{};
    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    Gdiplus::GdiplusShutdown(gdipToken);
    return 0;
}
