// XRBench Standalone Out-of-Process VR Viewer & Controller (MIT License)
// Runs in its own independent Windows process so the host game stays completely
// decoupled and can never trap mouse focus or freeze the preview window.
//
// Features:
//   - Per-Monitor V2 HiDPI awareness + aspect-ratio-preserving rendering (no stretching!)
//   - Bilingual Simplified Chinese & English UI (live switchable via Language menu)
//   - Two control modes (F10):
//       1) Game Control mode (WASD -> VR Left Thumbstick character walk, Shift sprint,
//          Right-Drag look, Q/E 360-deg barrel roll, Space/F/Z/X buttons, Esc/Insert forward)
//       2) Free-Camera 6DOF Debug mode (WASD+Space/C roomscale fly, Q/E barrel roll, Numpad hands)
//   - Reliable Game Window control: F8 pops game window to foreground (for Esc/mouse UI),
//     F7 parks game off-screen (keeps UE4/DXGI rendering at full FPS), auto-recalls on taskbar click
//   - Dynamic Per-Game Adapter Menu (`adapters/<ExeStem>.json`, e.g. Hogwarts Legacy time-of-day,
//     lock daytime, glass flicker toggle, FPS toggles) with zero recompilation for new games.

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <Windows.h>
#include <windowsx.h>
#include <imm.h>
#include <Xinput.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <cwchar>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>

#include "json.h"
#include "xrbench_shm.h"

#pragma comment(lib, "user32.lib")
#pragma comment(lib, "gdi32.lib")
#pragma comment(lib, "msimg32.lib")
#pragma comment(lib, "imm32.lib")
#pragma comment(lib, "xinput.lib")

namespace {

constexpr float kPi = 3.14159265358979323846f;
constexpr float kDegToRad = kPi / 180.0f;
constexpr float kRadToDeg = 180.0f / kPi;

enum class ViewMode : int {
    LeftEye = 0,
    BothEyes = 1,
    RightEye = 2,
    StereoDiff = 3,
    Anaglyph = 4,
};

enum class UiLang : int {
    Zh = 0,
    En = 1,
};

enum class ControlMode : int {
    GamePlay = 0, // WASD -> VR Left Thumbstick (character walk) + triggers/buttons + Esc/Insert forward
    FreeCam = 1,  // WASD+T/G -> 6DOF HMD roomscale walk/fly + Numpad controllers
};

enum class HudCorner : int {
    Hidden = 0,
    TopLeft = 1,
    TopRight = 2,
    BottomLeft = 3,
    BottomRight = 4,
};

enum MenuCmd : UINT {
    IDM_VIEW_LEFT = 1001,
    IDM_VIEW_BOTH = 1002,
    IDM_VIEW_RIGHT = 1003,
    IDM_VIEW_DIFF = 1004,
    IDM_VIEW_ANAGLYPH = 1005,
    IDM_TOGGLE_KEEP_ASPECT = 1006,
    IDM_TOGGLE_TOPMOST = 1007,
    IDM_HUD_HIDDEN = 1010,
    IDM_HUD_TL = 1011,
    IDM_HUD_TR = 1012,
    IDM_HUD_BL = 1013,
    IDM_HUD_BR = 1014,
    IDM_HUD_OPACITY_LOW = 1020,
    IDM_HUD_OPACITY_MED = 1021,
    IDM_HUD_OPACITY_HIGH = 1022,

    IDM_MODE_GAMEPLAY = 2000,
    IDM_MODE_FREECAM = 2001,
    IDM_HAND_RIGHT = 2002,
    IDM_HAND_LEFT = 2003,
    IDM_HAND_BOTH = 2004,
    IDM_TOGGLE_GAMEPAD = 2005,
    IDM_TOGGLE_GP_MODE = 2006,
    IDM_RESET_HEAD = 2007,
    IDM_RESET_ROLL = 2008,
    IDM_RESET_CTRLS = 2009,

    IDM_POP_GAME = 3000,
    IDM_TOGGLE_PARK_GAME = 3001,
    IDM_TOGGLE_AUTO_PREVENT_MIN = 3002,
    IDM_RELEASE_MOUSE = 3003,

    IDM_LANG_ZH = 4001,
    IDM_LANG_EN = 4002,

    IDM_OPEN_SETTINGS = 4500,
    IDM_TOGGLE_DISABLE_IME = 4501,

    IDM_GAME_TOOL_BASE = 5000,
    IDM_GAME_TOOL_MAX = 5099,
    IDM_GAME_TOOL_RELOAD = 5100,
};

struct KeyBindings {
    int head_forward = 'W';
    int head_backward = 'S';
    int head_left = 'A';
    int head_right = 'D';
    int head_up = 'T';
    int head_down = 'G';
    int head_yaw_left = VK_LEFT;
    int head_yaw_right = VK_RIGHT;
    int head_pitch_up = VK_UP;
    int head_pitch_down = VK_DOWN;
    int head_roll_left = 'Q';
    int head_roll_right = 'E';
    int head_reset_roll = 'R';
    int head_reset = VK_HOME;
    int speed_boost = VK_SHIFT;
    int speed_fine = VK_MENU;
    int hand_cycle = VK_TAB;
    int ctrl_forward = VK_NUMPAD8;
    int ctrl_backward = VK_NUMPAD5;
    int ctrl_left = VK_NUMPAD4;
    int ctrl_right = VK_NUMPAD6;
    int ctrl_up = VK_NUMPAD9;
    int ctrl_down = VK_NUMPAD7;
    int ctrl_yaw_left = VK_NUMPAD1;
    int ctrl_yaw_right = VK_NUMPAD3;
    int ctrl_pitch_up = VK_NUMPAD2;
    int ctrl_pitch_down = VK_NUMPAD0;
    int ctrl_roll_left = VK_SUBTRACT;
    int ctrl_roll_right = VK_ADD;
    int ctrl_reset = VK_MULTIPLY;
    int ctrl_stick_up = 'I';
    int ctrl_stick_down = 'K';
    int ctrl_stick_left = 'J';
    int ctrl_stick_right = 'L';
    int ctrl_trigger = 'Z';
    int ctrl_grip = 'X';
    int ctrl_button_a = '1';
    int ctrl_button_b = '2';
    int ctrl_button_x = '3';
    int ctrl_button_y = '4';
    int ctrl_thumbstick_click = '5';
    int ctrl_menu = '6';
    // GamePlay mode bindings (rebindable globally or per-game in Settings)
    int game_turn_left = VK_LEFT;
    int game_turn_right = VK_RIGHT;
    int game_attack = VK_LBUTTON;
    int game_alt_trigger = VK_CONTROL;
    int game_grip = 'X';
    int game_sprint = VK_SHIFT;
    int game_btn_a = VK_SPACE;
    int game_btn_b = 'C';
    int game_btn_x = 'F';
    int game_btn_y = 'V';
};

struct BindingDesc {
    const char* key;
    int KeyBindings::* member;
    const wchar_t* labelZh;
    const wchar_t* labelEn;
};

const std::vector<BindingDesc>& GetEditableBindings() {
    static const std::vector<BindingDesc> list = {
        {"head_forward", &KeyBindings::head_forward, L"前进 / 角色向前", L"Move Forward"},
        {"head_backward", &KeyBindings::head_backward, L"后退 / 角色向后", L"Move Backward"},
        {"head_left", &KeyBindings::head_left, L"左移 / 角色向左", L"Move Left"},
        {"head_right", &KeyBindings::head_right, L"右移 / 角色向右", L"Move Right"},
        {"head_up", &KeyBindings::head_up, L"相机上升 (非空格)", L"Camera Up"},
        {"head_down", &KeyBindings::head_down, L"相机下降", L"Camera Down"},
        {"game_turn_left", &KeyBindings::game_turn_left, L"[游戏] 人物左转 (右摇杆←)", L"[Game] Turn Body Left"},
        {"game_turn_right", &KeyBindings::game_turn_right, L"[游戏] 人物右转 (右摇杆→)", L"[Game] Turn Body Right"},
        {"head_roll_left", &KeyBindings::head_roll_left, L"视角左桶滚 (360°)", L"Barrel Roll Left"},
        {"head_roll_right", &KeyBindings::head_roll_right, L"视角右桶滚 (360°)", L"Barrel Roll Right"},
        {"head_reset_roll", &KeyBindings::head_reset_roll, L"桶滚水平回正", L"Level Roll"},
        {"head_reset", &KeyBindings::head_reset, L"重置头部姿态", L"Reset Head Pose"},
        {"game_attack", &KeyBindings::game_attack, L"[游戏] 攻击 / 右扳机", L"[Game] Attack / R-Trigger"},
        {"game_alt_trigger", &KeyBindings::game_alt_trigger, L"[游戏] 瞄准 / 左扳机", L"[Game] Aim / L-Trigger"},
        {"game_grip", &KeyBindings::game_grip, L"[游戏] 握持 / 防御", L"[Game] Grip / RB"},
        {"game_sprint", &KeyBindings::game_sprint, L"[游戏] 冲刺 (左摇杆按)", L"[Game] Sprint (L3)"},
        {"game_btn_a", &KeyBindings::game_btn_a, L"[游戏] A 键 / 跳跃确认", L"[Game] Button A / Jump"},
        {"game_btn_b", &KeyBindings::game_btn_b, L"[游戏] B 键 / 闪避取消", L"[Game] Button B / Dodge"},
        {"game_btn_x", &KeyBindings::game_btn_x, L"[游戏] X 键 / 交互", L"[Game] Button X / Interact"},
        {"game_btn_y", &KeyBindings::game_btn_y, L"[游戏] Y 键 / 特殊技能", L"[Game] Button Y / Special"},
        {"ctrl_trigger", &KeyBindings::ctrl_trigger, L"[手柄] 备用扳机键", L"[Manual] Trigger"},
        {"ctrl_grip", &KeyBindings::ctrl_grip, L"[手柄] 备用握持键", L"[Manual] Grip"},
        {"ctrl_menu", &KeyBindings::ctrl_menu, L"[手柄] VR 菜单键", L"[Manual] VR Menu"},
        {"hand_cycle", &KeyBindings::hand_cycle, L"[手柄] 切换左右手", L"[Manual] Cycle Hand"},
    };
    return list;
}

struct Speeds {
    float headMoveMps = 2.2f;
    float headTurnDps = 75.0f;
    float headRollDps = 90.0f;
    float ctrlMoveMps = 0.85f;
    float ctrlTurnDps = 110.0f;
    float boostMult = 3.0f;
    float fineMult = 0.25f;
};

struct GameToolItem {
    bool separator = false;
    std::wstring labelZh;
    std::wstring labelEn;
    std::string lua;
    std::string cvarName;
    double cvarValue = 0.0;
    bool hasCvar = false;
};

struct GameAdapter {
    bool loaded = false;
    std::wstring sourcePath;
    std::wstring gameNameEn;
    std::wstring gameNameZh;
    std::wstring uevrCmdPath;
    std::vector<GameToolItem> items;
};

std::string WideToUtf8(const std::wstring& w) {
    if (w.empty()) return "";
    int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), nullptr, 0, nullptr, nullptr);
    if (n <= 0) return "";
    std::string out(n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), out.data(), n, nullptr, nullptr);
    return out;
}

std::wstring Utf8ToWide(const std::string& s) {
    if (s.empty()) return L"";
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    if (n <= 0) return L"";
    std::wstring w(n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), w.data(), n);
    return w;
}

std::wstring ExpandEnvPathW(const std::wstring& in) {
    if (in.empty()) return L"";
    DWORD needed = ExpandEnvironmentStringsW(in.c_str(), nullptr, 0);
    if (needed == 0) return in;
    std::wstring out(needed, L'\0');
    DWORD written = ExpandEnvironmentStringsW(in.c_str(), out.data(), needed);
    if (written > 0 && written <= needed) {
        out.resize(written - 1);
    }
    return out;
}

std::string JsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 16);
    for (unsigned char c : s) {
        switch (c) {
            case '"':  out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", (unsigned)c);
                    out += buf;
                } else {
                    out += (char)c;
                }
        }
    }
    return out;
}

// Minimal JSON array-of-objects scanner matching json.h's conventions.
std::vector<const char*> FindArrayObjects(const char* rootText, const char* arrayKey) {
    std::vector<const char*> out;
    if (!rootText) return out;
    const char* p = strchr(rootText, '{');
    if (!p) return out;
    size_t keyLen = strlen(arrayKey);
    p = json::detail::SkipWs(p + 1);
    const char* arrStart = nullptr;
    while (*p && *p != '}') {
        if (*p != '"') break;
        const char* name = p + 1;
        const char* afterName = json::detail::SkipString(p);
        if (!afterName) break;
        size_t nameLen = (size_t)(afterName - 1 - name);
        p = json::detail::SkipWs(afterName);
        if (*p != ':') break;
        const char* val = json::detail::SkipWs(p + 1);
        if (nameLen == keyLen && strncmp(name, arrayKey, keyLen) == 0 && *val == '[') {
            arrStart = val;
            break;
        }
        p = json::detail::SkipValue(val);
        if (!p) break;
        p = json::detail::SkipWs(p);
        if (*p == ',') p = json::detail::SkipWs(p + 1);
    }
    if (!arrStart) return out;
    p = json::detail::SkipWs(arrStart + 1);
    while (*p && *p != ']') {
        if (*p == '{') {
            out.push_back(p);
        }
        p = json::detail::SkipValue(p);
        if (!p) break;
        p = json::detail::SkipWs(p);
        if (*p == ',') p = json::detail::SkipWs(p + 1);
    }
    return out;
}

bool LoadGameAdapterFile(const std::wstring& path, GameAdapter& dst) {
    std::ifstream f(std::filesystem::path(path), std::ios::binary);
    if (!f) return false;
    std::ostringstream ss;
    ss << f.rdbuf();
    const std::string text = ss.str();
    json::Object root(text.c_str());
    if (!root.valid()) return false;

    GameAdapter a{};
    a.loaded = true;
    a.sourcePath = path;
    a.gameNameEn = Utf8ToWide(root.string("game", "Game"));
    std::string gzh = root.string("game_zh", "");
    a.gameNameZh = gzh.empty() ? a.gameNameEn : Utf8ToWide(gzh);
    a.uevrCmdPath = ExpandEnvPathW(Utf8ToWide(root.string("uevr_cmd_file", "")));

    auto elems = FindArrayObjects(text.c_str(), "items");
    for (const char* elemPtr : elems) {
        if (a.items.size() >= (size_t)(IDM_GAME_TOOL_MAX - IDM_GAME_TOOL_BASE)) break;
        json::Object obj(elemPtr);
        if (!obj.valid()) continue;
        GameToolItem item{};
        if (obj.boolean("separator", false)) {
            item.separator = true;
            a.items.push_back(std::move(item));
            continue;
        }
        std::string lEn = obj.string("label_en", "");
        std::string lZh = obj.string("label_zh", "");
        if (lEn.empty() && lZh.empty()) continue;
        if (lEn.empty()) lEn = lZh;
        if (lZh.empty()) lZh = lEn;
        item.labelEn = Utf8ToWide(lEn);
        item.labelZh = Utf8ToWide(lZh);
        item.lua = obj.string("lua", "");
        item.cvarName = obj.string("cvar_name", "");
        if (!item.cvarName.empty()) {
            item.hasCvar = true;
            item.cvarValue = obj.number("cvar_value", 0.0);
        }
        a.items.push_back(std::move(item));
    }
    if (a.items.empty()) return false;
    dst = std::move(a);
    return true;
}

std::wstring GetExeStemFromPid(uint32_t pid) {
    if (pid == 0) return L"";
    HANDLE hProc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!hProc) return L"";
    wchar_t buf[MAX_PATH * 2]{};
    DWORD sz = MAX_PATH * 2;
    std::wstring stem;
    if (QueryFullProcessImageNameW(hProc, 0, buf, &sz)) {
        stem = std::filesystem::path(buf).stem().wstring();
    }
    CloseHandle(hProc);
    return stem;
}

std::wstring FindAdapterPathForStem(const std::wstring& stem) {
    if (stem.empty()) return L"";
    wchar_t selfPath[MAX_PATH * 2]{};
    GetModuleFileNameW(nullptr, selfPath, MAX_PATH * 2);
    std::filesystem::path exeDir = std::filesystem::path(selfPath).parent_path();

    std::vector<std::filesystem::path> dirs = {
        std::filesystem::current_path() / L"adapters",
        exeDir / L"adapters",
        exeDir.parent_path().parent_path().parent_path() / L"adapters",
    };
    for (const auto& d : dirs) {
        std::error_code ec;
        auto candidate = d / (stem + L".json");
        if (std::filesystem::exists(candidate, ec)) {
            return candidate.wstring();
        }
    }
    return L"";
}

int ParseKeyName(const std::string& raw, int fallback) {
    if (raw.empty()) return fallback;
    std::string k;
    k.reserve(raw.size());
    for (char c : raw) k.push_back((char)tolower((unsigned char)c));
    if (k.size() == 1) {
        char c = k[0];
        if (c >= 'a' && c <= 'z') return (int)toupper((unsigned char)c);
        if (c >= '0' && c <= '9') return (int)c;
    }
    static const std::unordered_map<std::string, int> table = {
        {"lmb", VK_LBUTTON}, {"mouse_left", VK_LBUTTON}, {"left_mouse", VK_LBUTTON},
        {"mmb", VK_MBUTTON}, {"mouse_middle", VK_MBUTTON}, {"middle_mouse", VK_MBUTTON},
        {"mouse4", VK_XBUTTON1}, {"xbutton1", VK_XBUTTON1},
        {"mouse5", VK_XBUTTON2}, {"xbutton2", VK_XBUTTON2},
        {"space", VK_SPACE}, {"tab", VK_TAB}, {"enter", VK_RETURN}, {"return", VK_RETURN},
        {"shift", VK_SHIFT}, {"ctrl", VK_CONTROL}, {"control", VK_CONTROL}, {"alt", VK_MENU},
        {"esc", VK_ESCAPE}, {"escape", VK_ESCAPE}, {"home", VK_HOME}, {"end", VK_END},
        {"pgup", VK_PRIOR}, {"pageup", VK_PRIOR}, {"pgdn", VK_NEXT}, {"pagedown", VK_NEXT},
        {"insert", VK_INSERT}, {"delete", VK_DELETE}, {"backspace", VK_BACK},
        {"left", VK_LEFT}, {"right", VK_RIGHT}, {"up", VK_UP}, {"down", VK_DOWN},
        {"numpad0", VK_NUMPAD0}, {"numpad1", VK_NUMPAD1}, {"numpad2", VK_NUMPAD2},
        {"numpad3", VK_NUMPAD3}, {"numpad4", VK_NUMPAD4}, {"numpad5", VK_NUMPAD5},
        {"numpad6", VK_NUMPAD6}, {"numpad7", VK_NUMPAD7}, {"numpad8", VK_NUMPAD8},
        {"numpad9", VK_NUMPAD9}, {"numpad_add", VK_ADD}, {"numpad_sub", VK_SUBTRACT},
        {"numpad_mul", VK_MULTIPLY}, {"numpad_div", VK_DIVIDE},
        {"lbracket", VK_OEM_4}, {"rbracket", VK_OEM_6}, {"minus", VK_OEM_MINUS}, {"plus", VK_OEM_PLUS},
        {"f1", VK_F1}, {"f2", VK_F2}, {"f3", VK_F3}, {"f4", VK_F4}, {"f5", VK_F5},
        {"f6", VK_F6}, {"f7", VK_F7}, {"f8", VK_F8}, {"f9", VK_F9}, {"f10", VK_F10},
        {"f11", VK_F11}, {"f12", VK_F12},
    };
    auto it = table.find(k);
    return (it != table.end()) ? it->second : fallback;
}

std::string VkToKeyName(int vk) {
    if ((vk >= 'A' && vk <= 'Z') || (vk >= '0' && vk <= '9')) {
        return std::string(1, (char)vk);
    }
    switch (vk) {
        case VK_LBUTTON: return "LMB";
        case VK_MBUTTON: return "MMB";
        case VK_XBUTTON1: return "Mouse4";
        case VK_XBUTTON2: return "Mouse5";
        case VK_SPACE: return "Space";
        case VK_TAB: return "Tab";
        case VK_RETURN: return "Enter";
        case VK_SHIFT: case VK_LSHIFT: case VK_RSHIFT: return "Shift";
        case VK_CONTROL: case VK_LCONTROL: case VK_RCONTROL: return "Ctrl";
        case VK_MENU: case VK_LMENU: case VK_RMENU: return "Alt";
        case VK_ESCAPE: return "Esc";
        case VK_HOME: return "Home";
        case VK_END: return "End";
        case VK_PRIOR: return "PgUp";
        case VK_NEXT: return "PgDn";
        case VK_INSERT: return "Insert";
        case VK_DELETE: return "Delete";
        case VK_BACK: return "Backspace";
        case VK_LEFT: return "Left";
        case VK_RIGHT: return "Right";
        case VK_UP: return "Up";
        case VK_DOWN: return "Down";
        case VK_NUMPAD0: return "Numpad0";
        case VK_NUMPAD1: return "Numpad1";
        case VK_NUMPAD2: return "Numpad2";
        case VK_NUMPAD3: return "Numpad3";
        case VK_NUMPAD4: return "Numpad4";
        case VK_NUMPAD5: return "Numpad5";
        case VK_NUMPAD6: return "Numpad6";
        case VK_NUMPAD7: return "Numpad7";
        case VK_NUMPAD8: return "Numpad8";
        case VK_NUMPAD9: return "Numpad9";
        case VK_ADD: return "Numpad_Add";
        case VK_SUBTRACT: return "Numpad_Sub";
        case VK_MULTIPLY: return "Numpad_Mul";
        case VK_DIVIDE: return "Numpad_Div";
        case VK_OEM_4: return "LBracket";
        case VK_OEM_6: return "RBracket";
        case VK_OEM_MINUS: return "Minus";
        case VK_OEM_PLUS: return "Plus";
        default:
            if (vk >= VK_F1 && vk <= VK_F12) {
                return "F" + std::to_string(vk - VK_F1 + 1);
            }
            return "VK_" + std::to_string(vk);
    }
}

std::wstring VkToDisplayName(int vk, bool zh) {
    if (zh) {
        switch (vk) {
            case VK_LBUTTON: return L"鼠标左键";
            case VK_MBUTTON: return L"鼠标中键";
            case VK_XBUTTON1: return L"鼠标侧键1";
            case VK_XBUTTON2: return L"鼠标侧键2";
            case VK_SPACE: return L"空格";
            case VK_LEFT: return L"←";
            case VK_RIGHT: return L"→";
            case VK_UP: return L"↑";
            case VK_DOWN: return L"↓";
            case VK_PRIOR: return L"PgUp";
            case VK_NEXT: return L"PgDn";
            default: break;
        }
    }
    return Utf8ToWide(VkToKeyName(vk));
}

void ApplyBindingsFromJsonObj(const json::Object& b, KeyBindings& kb) {
    if (!b.valid()) return;
    auto bind = [&](const char* name, int& dst) {
        if (b.has(name)) dst = ParseKeyName(b.string(name), dst);
    };
    bind("head_forward", kb.head_forward);
    bind("head_backward", kb.head_backward);
    bind("head_left", kb.head_left);
    bind("head_right", kb.head_right);
    bind("head_up", kb.head_up);
    bind("head_down", kb.head_down);
    bind("head_yaw_left", kb.head_yaw_left);
    bind("head_yaw_right", kb.head_yaw_right);
    bind("head_pitch_up", kb.head_pitch_up);
    bind("head_pitch_down", kb.head_pitch_down);
    bind("head_roll_left", kb.head_roll_left);
    bind("head_roll_right", kb.head_roll_right);
    bind("head_reset_roll", kb.head_reset_roll);
    bind("head_reset", kb.head_reset);
    bind("speed_boost", kb.speed_boost);
    bind("speed_fine", kb.speed_fine);
    bind("hand_cycle", kb.hand_cycle);
    bind("ctrl_forward", kb.ctrl_forward);
    bind("ctrl_backward", kb.ctrl_backward);
    bind("ctrl_left", kb.ctrl_left);
    bind("ctrl_right", kb.ctrl_right);
    bind("ctrl_up", kb.ctrl_up);
    bind("ctrl_down", kb.ctrl_down);
    bind("ctrl_yaw_left", kb.ctrl_yaw_left);
    bind("ctrl_yaw_right", kb.ctrl_yaw_right);
    bind("ctrl_pitch_up", kb.ctrl_pitch_up);
    bind("ctrl_pitch_down", kb.ctrl_pitch_down);
    bind("ctrl_roll_left", kb.ctrl_roll_left);
    bind("ctrl_roll_right", kb.ctrl_roll_right);
    bind("ctrl_reset", kb.ctrl_reset);
    bind("ctrl_stick_up", kb.ctrl_stick_up);
    bind("ctrl_stick_down", kb.ctrl_stick_down);
    bind("ctrl_stick_left", kb.ctrl_stick_left);
    bind("ctrl_stick_right", kb.ctrl_stick_right);
    bind("ctrl_trigger", kb.ctrl_trigger);
    bind("ctrl_grip", kb.ctrl_grip);
    bind("ctrl_button_a", kb.ctrl_button_a);
    bind("ctrl_button_b", kb.ctrl_button_b);
    bind("ctrl_button_x", kb.ctrl_button_x);
    bind("ctrl_button_y", kb.ctrl_button_y);
    bind("ctrl_thumbstick_click", kb.ctrl_thumbstick_click);
    bind("ctrl_menu", kb.ctrl_menu);
    bind("game_turn_left", kb.game_turn_left);
    bind("game_turn_right", kb.game_turn_right);
    bind("game_attack", kb.game_attack);
    bind("game_alt_trigger", kb.game_alt_trigger);
    bind("game_grip", kb.game_grip);
    bind("game_sprint", kb.game_sprint);
    bind("game_btn_a", kb.game_btn_a);
    bind("game_btn_b", kb.game_btn_b);
    bind("game_btn_x", kb.game_btn_x);
    bind("game_btn_y", kb.game_btn_y);
}

// Enumerate direct key -> object children of a named JSON object (e.g. "games": { "HogwartsLegacy": {...} }).
std::vector<std::pair<std::string, const char*>> FindNamedChildObjects(const char* rootText, const char* objKey) {
    std::vector<std::pair<std::string, const char*>> out;
    if (!rootText) return out;
    const char* p = strchr(rootText, '{');
    if (!p) return out;
    size_t keyLen = strlen(objKey);
    p = json::detail::SkipWs(p + 1);
    const char* targetObj = nullptr;
    while (*p && *p != '}') {
        if (*p != '"') break;
        const char* name = p + 1;
        const char* afterName = json::detail::SkipString(p);
        if (!afterName) break;
        size_t nameLen = (size_t)(afterName - 1 - name);
        p = json::detail::SkipWs(afterName);
        if (*p != ':') break;
        const char* val = json::detail::SkipWs(p + 1);
        if (nameLen == keyLen && strncmp(name, objKey, keyLen) == 0 && *val == '{') {
            targetObj = val;
            break;
        }
        p = json::detail::SkipValue(val);
        if (!p) break;
        p = json::detail::SkipWs(p);
        if (*p == ',') p = json::detail::SkipWs(p + 1);
    }
    if (!targetObj) return out;
    p = json::detail::SkipWs(targetObj + 1);
    while (*p && *p != '}') {
        if (*p != '"') break;
        const char* name = p + 1;
        const char* afterName = json::detail::SkipString(p);
        if (!afterName) break;
        std::string childKey(name, (size_t)(afterName - 1 - name));
        p = json::detail::SkipWs(afterName);
        if (*p != ':') break;
        const char* val = json::detail::SkipWs(p + 1);
        if (*val == '{') {
            out.push_back({childKey, val});
        }
        p = json::detail::SkipValue(val);
        if (!p) break;
        p = json::detail::SkipWs(p);
        if (*p == ',') p = json::detail::SkipWs(p + 1);
    }
    return out;
}

std::wstring ResolveSettingsPath() {
    wchar_t selfPath[MAX_PATH * 2]{};
    GetModuleFileNameW(nullptr, selfPath, MAX_PATH * 2);
    std::filesystem::path exeDir = std::filesystem::path(selfPath).parent_path();
    std::vector<std::filesystem::path> roots = {
        std::filesystem::current_path(),
        exeDir.parent_path().parent_path().parent_path(),
        exeDir,
    };
    for (const auto& r : roots) {
        std::error_code ec;
        if (std::filesystem::exists(r / L"adapters", ec)) {
            return (r / L"config" / L"xrbench_settings.json").wstring();
        }
    }
    return (exeDir / L"xrbench_settings.json").wstring();
}

const char* HudCornerToStr(HudCorner c) {
    switch (c) {
        case HudCorner::Hidden: return "hidden";
        case HudCorner::TopLeft: return "top_left";
        case HudCorner::TopRight: return "top_right";
        case HudCorner::BottomLeft: return "bottom_left";
        case HudCorner::BottomRight: return "bottom_right";
        default: return "top_left";
    }
}

HudCorner StrToHudCorner(const std::string& s) {
    if (s == "hidden" || s == "off" || s == "none") return HudCorner::Hidden;
    if (s == "top_right" || s == "tr") return HudCorner::TopRight;
    if (s == "bottom_left" || s == "bl") return HudCorner::BottomLeft;
    if (s == "bottom_right" || s == "br") return HudCorner::BottomRight;
    return HudCorner::TopLeft;
}

void WriteBindingsJson(std::ostringstream& os, const KeyBindings& kb, const char* indent) {
    os << "{\n";
    const auto& list = GetEditableBindings();
    for (size_t i = 0; i < list.size(); ++i) {
        os << indent << "  \"" << list[i].key << "\": \"" << JsonEscape(VkToKeyName(kb.*(list[i].member))) << "\"";
        os << (i + 1 < list.size() ? ",\n" : "\n");
    }
    os << indent << "}";
}

void LoadKeymapFile(const std::string& path, KeyBindings& kb, Speeds& sp) {
    std::ifstream f(path);
    if (!f) return;
    std::ostringstream ss;
    ss << f.rdbuf();
    const std::string text = ss.str();
    json::Object root(text.c_str());
    if (!root.valid()) return;

    json::Object spd = root.object("speeds");
    if (spd.valid()) {
        sp.headMoveMps = spd.number("head_move_mps", sp.headMoveMps);
        sp.headTurnDps = spd.number("head_turn_dps", sp.headTurnDps);
        sp.headRollDps = spd.number("head_roll_dps", sp.headRollDps);
        sp.ctrlMoveMps = spd.number("ctrl_move_mps", sp.ctrlMoveMps);
        sp.ctrlTurnDps = spd.number("ctrl_turn_dps", sp.ctrlTurnDps);
        sp.boostMult = spd.number("boost_multiplier", sp.boostMult);
        sp.fineMult = spd.number("fine_multiplier", sp.fineMult);
    }

    ApplyBindingsFromJsonObj(root.object("bindings"), kb);
}

float WrapDeg(float a) {
    while (a > 180.0f) a -= 360.0f;
    while (a < -180.0f) a += 360.0f;
    return a;
}

float ApplyDeadzone(SHORT v, float dz = 0.16f) {
    float n = (v < 0) ? ((float)v / 32768.0f) : ((float)v / 32767.0f);
    if (std::fabs(n) < dz) return 0.0f;
    return (n > 0.0f ? (n - dz) : (n + dz)) / (1.0f - dz);
}

UiLang DetectDefaultLang() {
    LANGID lid = GetUserDefaultUILanguage();
    return (PRIMARYLANGID(lid) == LANG_CHINESE) ? UiLang::Zh : UiLang::En;
}

void EnablePerMonitorDpiV2() {
    HMODULE u32 = GetModuleHandleW(L"user32.dll");
    if (u32) {
        using SetDpiCtxFn = BOOL(WINAPI*)(DPI_AWARENESS_CONTEXT);
        auto fn = reinterpret_cast<SetDpiCtxFn>(GetProcAddress(u32, "SetProcessDpiAwarenessContext"));
        if (fn && fn(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)) {
            return;
        }
    }
    SetProcessDPIAware();
}

UINT GetWindowDpiSafe(HWND hwnd) {
    HMODULE u32 = GetModuleHandleW(L"user32.dll");
    if (u32 && hwnd) {
        using GetDpiWinFn = UINT(WINAPI*)(HWND);
        auto fn = reinterpret_cast<GetDpiWinFn>(GetProcAddress(u32, "GetDpiForWindow"));
        if (fn) {
            UINT dpi = fn(hwnd);
            if (dpi >= 96) return dpi;
        }
    }
    return 96;
}

bool IsRectOnAnyMonitor(const RECT& r) {
    return MonitorFromRect(&r, MONITOR_DEFAULTTONULL) != nullptr;
}

bool IsWindowOffscreen(HWND hwnd) {
    if (!hwnd || !IsWindow(hwnd) || IsIconic(hwnd)) return false;
    RECT rc{};
    if (!GetWindowRect(hwnd, &rc)) return false;
    return !IsRectOnAnyMonitor(rc);
}

void SendBackgroundKey(HWND target, int vk) {
    if (!target || !IsWindow(target)) return;
    UINT scan = MapVirtualKeyW((UINT)vk, MAPVK_VK_TO_VSC);
    LPARAM lDown = 1 | ((LPARAM)scan << 16);
    LPARAM lUp = 1 | ((LPARAM)scan << 16) | (1LL << 30) | (1LL << 31);
    PostMessageW(target, WM_KEYDOWN, (WPARAM)vk, lDown);
    PostMessageW(target, WM_KEYUP, (WPARAM)vk, lUp);
}

struct HostWinSearch {
    DWORD targetPid = 0;
    HWND selfHwnd = nullptr;
    HWND bestHwnd = nullptr;
    int64_t bestScore = -1;
};

BOOL CALLBACK EnumHostGameWinProc(HWND hwnd, LPARAM lParam) {
    auto* ctx = reinterpret_cast<HostWinSearch*>(lParam);
    if (!hwnd || hwnd == ctx->selfHwnd) return TRUE;
    if (!IsWindowVisible(hwnd)) return TRUE;
    DWORD wpid = 0;
    GetWindowThreadProcessId(hwnd, &wpid);
    if (wpid != ctx->targetPid) return TRUE;
    if (GetWindow(hwnd, GW_OWNER) != nullptr) return TRUE;
    LONG_PTR exStyle = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
    if (exStyle & WS_EX_TOOLWINDOW) return TRUE;

    wchar_t title[256]{};
    GetWindowTextW(hwnd, title, 255);
    std::wstring tw(title);
    if (tw.find(L"OpenXR Simulator") != std::wstring::npos) return TRUE;
    if (tw.find(L"XRBench") != std::wstring::npos) return TRUE;

    int64_t score = 0;
    if (IsIconic(hwnd)) {
        WINDOWPLACEMENT wp{};
        wp.length = sizeof(wp);
        if (GetWindowPlacement(hwnd, &wp)) {
            int64_t w = wp.rcNormalPosition.right - wp.rcNormalPosition.left;
            int64_t h = wp.rcNormalPosition.bottom - wp.rcNormalPosition.top;
            score = std::max<int64_t>(1, w * h);
        } else {
            score = 1;
        }
    } else {
        RECT cr{};
        GetClientRect(hwnd, &cr);
        int64_t w = cr.right - cr.left;
        int64_t h = cr.bottom - cr.top;
        if (w <= 0 || h <= 0) return TRUE;
        score = w * h;
    }
    if (!tw.empty()) score += 100000000LL;
    if (score > ctx->bestScore) {
        ctx->bestScore = score;
        ctx->bestHwnd = hwnd;
    }
    return TRUE;
}

HWND FindHostGameWindow(uint32_t pid, HWND selfHwnd) {
    if (pid == 0) return nullptr;
    HostWinSearch ctx{};
    ctx.targetPid = pid;
    ctx.selfHwnd = selfHwnd;
    EnumWindows(EnumHostGameWinProc, reinterpret_cast<LPARAM>(&ctx));
    return ctx.bestHwnd;
}

struct ViewerApp {
    HWND hwnd = nullptr;
    HANDLE inputMap = nullptr;
    xrbench_shm::InputShm* inputShm = nullptr;
    HANDLE frameMap = nullptr;
    xrbench_shm::FrameShm* frameShm = nullptr;

    KeyBindings kb{};
    KeyBindings globalKb{};
    std::unordered_map<std::string, KeyBindings> gameKbs;
    std::string activeGameStem;
    bool usingGameKeymap = false;
    std::wstring settingsPath;

    Speeds sp{};
    UiLang lang = UiLang::Zh;
    ViewMode viewMode = ViewMode::LeftEye;
    ControlMode controlMode = ControlMode::FreeCam;
    HudCorner hudCorner = HudCorner::TopLeft;
    uint8_t hudOpacity = 185; // 0..255 (140=55%, 185=72%, 220=86%)
    bool keepAspectRatio = true;
    int handMode = 0; // 0=right, 1=left, 2=both
    bool gamepadEnabled = true;
    bool gamepadControllerMode = false; // false=HMD nav+triggers, true=Dual-VR-Controller mode
    bool gamepadConnected = false;
    bool topmost = false;
    bool disableImeOnViewer = true;
    HIMC savedImc = nullptr;
    bool prevFocused = false;
    bool hudDirty = true;

    // Persistent double-buffered backbuffer (eliminates side-margin stale pixels & HUD flicker)
    HDC backDC = nullptr;
    HBITMAP backBmp = nullptr;
    HGDIOBJ backOldBmp = nullptr;
    int backW = 0, backH = 0;
    bool backValid = false;

    // Host game window management (F7 offscreen park, F8 pop to foreground, auto-recall on taskbar click)
    bool autoPreventMinimize = true;
    bool gameParked = false;
    bool hostGameMinimized = false;
    bool prevHostGameMinimized = false;
    HWND parkedHwnd = nullptr;
    RECT origGameRect{80, 60, 1360, 780};
    uint64_t parkTimestampMs = 0;
    uint64_t lastHostCheckMs = 0;

    // Dynamic per-game adapter
    GameAdapter adapter{};
    uint32_t adapterCheckedPid = 0;
    bool adapterExplicit = false;
    std::wstring statusToast;
    uint64_t statusToastUntilMs = 0;

    float headX = 0.0f, headY = 1.65f, headZ = 0.0f;
    float headYawDeg = 0.0f, headPitchDeg = 0.0f, headRollDeg = 0.0f;
    bool syncedHeadFromRuntime = false;

    xrbench_shm::HandInput hands[2]{};

    bool rmbDragging = false;
    bool lmbHeld = false;
    bool mmbHeld = false;
    bool xb1Held = false;
    bool xb2Held = false;
    POINT lastMouse{};
    bool prevKeys[256]{};
    WORD prevGpButtons = 0;

    LONG lastFrameSeq = -1;
    LONG lastRenderedSeq = -1;
    ViewMode lastRenderedMode = ViewMode::LeftEye;
    bool lastRenderedKeepAspect = true;
    int lastClientW = 0, lastClientH = 0;
    bool wasLive = false;
    bool needSplashRepaint = true;
    uint32_t frameW = 0, frameH = 0;
    uint32_t hostPid = 0;
    std::vector<uint8_t> displayBuf;
    uint32_t dispW = 0, dispH = 0;

    uint64_t fpsWindowStartMs = 0;
    uint32_t fpsFrameCounter = 0;
    float measuredFps = 0.0f;

    bool IsZh() const { return lang == UiLang::Zh; }

    void ApplyImePolicy() {
        if (!hwnd) return;
        if (disableImeOnViewer) {
            HIMC cur = ImmAssociateContext(hwnd, nullptr);
            if (cur && !savedImc) savedImc = cur;
        } else if (savedImc) {
            ImmAssociateContext(hwnd, savedImc);
            savedImc = nullptr;
        }
    }

    void ApplyActiveKeyBindings() {
        if (!activeGameStem.empty()) {
            auto it = gameKbs.find(activeGameStem);
            if (it != gameKbs.end()) {
                kb = it->second;
                usingGameKeymap = true;
                hudDirty = true;
                return;
            }
        }
        kb = globalKb;
        usingGameKeymap = false;
        hudDirty = true;
    }

    void LoadSettingsFile() {
        if (settingsPath.empty()) settingsPath = ResolveSettingsPath();
        std::ifstream f(std::filesystem::path(settingsPath), std::ios::binary);
        if (!f) {
            ApplyActiveKeyBindings();
            return;
        }
        std::ostringstream ss;
        ss << f.rdbuf();
        const std::string text = ss.str();
        json::Object root(text.c_str());
        if (!root.valid()) {
            ApplyActiveKeyBindings();
            return;
        }
        if (root.has("hud_corner")) {
            hudCorner = StrToHudCorner(root.string("hud_corner", "top_left"));
        }
        if (root.has("hud_opacity")) {
            int op = (int)std::lround(root.number("hud_opacity", 185.0));
            hudOpacity = (uint8_t)std::clamp(op, 60, 245);
        }
        if (root.has("keep_aspect_ratio")) {
            keepAspectRatio = root.boolean("keep_aspect_ratio", true);
        }
        if (root.has("disable_ime")) {
            disableImeOnViewer = root.boolean("disable_ime", true);
        }
        globalKb = KeyBindings{};
        ApplyBindingsFromJsonObj(root.object("global"), globalKb);

        gameKbs.clear();
        auto games = FindNamedChildObjects(text.c_str(), "games");
        for (const auto& [gstem, ptr] : games) {
            KeyBindings gkb = globalKb;
            ApplyBindingsFromJsonObj(json::Object(ptr), gkb);
            gameKbs[gstem] = gkb;
        }
        ApplyActiveKeyBindings();
    }

    bool SaveSettingsFile() {
        if (settingsPath.empty()) settingsPath = ResolveSettingsPath();
        std::error_code ec;
        std::filesystem::path p(settingsPath);
        if (p.has_parent_path()) {
            std::filesystem::create_directories(p.parent_path(), ec);
        }
        std::ostringstream os;
        os << "{\n";
        os << "  \"hud_corner\": \"" << HudCornerToStr(hudCorner) << "\",\n";
        os << "  \"hud_opacity\": " << (int)hudOpacity << ",\n";
        os << "  \"keep_aspect_ratio\": " << (keepAspectRatio ? "true" : "false") << ",\n";
        os << "  \"disable_ime\": " << (disableImeOnViewer ? "true" : "false") << ",\n";
        os << "  \"global\": ";
        WriteBindingsJson(os, globalKb, "  ");
        os << ",\n  \"games\": {\n";
        size_t idx = 0;
        for (const auto& [gstem, gkb] : gameKbs) {
            os << "    \"" << JsonEscape(gstem) << "\": ";
            WriteBindingsJson(os, gkb, "    ");
            os << (++idx < gameKbs.size() ? ",\n" : "\n");
        }
        os << "  }\n}\n";

        std::ofstream out(p, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        out << os.str();
        return true;
    }

    void CycleHudCorner() {
        switch (hudCorner) {
            case HudCorner::TopLeft: hudCorner = HudCorner::TopRight; break;
            case HudCorner::TopRight: hudCorner = HudCorner::BottomRight; break;
            case HudCorner::BottomRight: hudCorner = HudCorner::BottomLeft; break;
            case HudCorner::BottomLeft: hudCorner = HudCorner::Hidden; break;
            case HudCorner::Hidden: hudCorner = HudCorner::TopLeft; break;
        }
        hudDirty = true;
        SaveSettingsFile();
        const wchar_t* nameZh = L"左上角";
        const wchar_t* nameEn = L"Top-Left";
        switch (hudCorner) {
            case HudCorner::Hidden: nameZh = L"已隐藏"; nameEn = L"Hidden"; break;
            case HudCorner::TopRight: nameZh = L"右上角"; nameEn = L"Top-Right"; break;
            case HudCorner::BottomLeft: nameZh = L"左下角"; nameEn = L"Bottom-Left"; break;
            case HudCorner::BottomRight: nameZh = L"右下角"; nameEn = L"Bottom-Right"; break;
            default: break;
        }
        SetToast((IsZh() ? L"快捷键浮窗: " : L"Shortcut HUD: ") + std::wstring(IsZh() ? nameZh : nameEn));
    }

    void ReleaseBackbuffer() {
        if (backDC) {
            if (backOldBmp) SelectObject(backDC, backOldBmp);
            DeleteDC(backDC);
            backDC = nullptr;
            backOldBmp = nullptr;
        }
        if (backBmp) {
            DeleteObject(backBmp);
            backBmp = nullptr;
        }
        backW = backH = 0;
        backValid = false;
    }

    bool EnsureBackbuffer(HDC refDc, int w, int h) {
        if (w <= 0 || h <= 0) return false;
        if (backDC && backBmp && backW == w && backH == h) return true;
        ReleaseBackbuffer();
        backDC = CreateCompatibleDC(refDc);
        if (!backDC) return false;
        backBmp = CreateCompatibleBitmap(refDc, w, h);
        if (!backBmp) {
            DeleteDC(backDC);
            backDC = nullptr;
            return false;
        }
        backOldBmp = SelectObject(backDC, backBmp);
        backW = w;
        backH = h;
        backValid = false;
        return true;
    }

    void DrawShortcutHudOverlay(HDC dc, int clientW, int clientH) {
        if (hudCorner == HudCorner::Hidden || clientW < 240 || clientH < 140) return;

        const bool zh = IsZh();
        const UINT dpi = GetWindowDpiSafe(hwnd);
        auto sc = [dpi](int px) { return MulDiv(px, (int)dpi, 96); };

        auto kstr = [zh](int vk) { return VkToDisplayName(vk, zh); };

        std::wstring profileTag;
        if (usingGameKeymap && !activeGameStem.empty()) {
            profileTag = Utf8ToWide(activeGameStem);
        } else {
            profileTag = zh ? L"全局" : L"Global";
        }

        std::vector<std::wstring> lines;
        const bool isFocused = (GetForegroundWindow() == hwnd);
        if (zh) {
            std::wstring hdr = std::wstring(L"XRBench 快捷键 · ") +
                               (controlMode == ControlMode::GamePlay ? L"游戏操控" : L"自由相机") +
                               L" [" + profileTag + L"]";
            if (!isFocused) hdr += L" ⚠未激活(点此窗)";
            lines.push_back(hdr);
            if (controlMode == ControlMode::GamePlay) {
                lines.push_back(L"走路: " + kstr(kb.head_forward) + L"/" + kstr(kb.head_left) + L"/" +
                                kstr(kb.head_backward) + L"/" + kstr(kb.head_right) +
                                L"  转身: " + kstr(kb.game_turn_left) + L"/" + kstr(kb.game_turn_right) +
                                L"  冲刺: " + kstr(kb.game_sprint));
                lines.push_back(L"相机上下: " + kstr(kb.head_up) + L"/" + kstr(kb.head_down) +
                                L"  攻击: " + kstr(kb.game_attack) + L"  瞄准: " + kstr(kb.game_alt_trigger) +
                                L"  握持: " + kstr(kb.game_grip));
                lines.push_back(L"按键: A=" + kstr(kb.game_btn_a) + L"  B=" + kstr(kb.game_btn_b) +
                                L"  X=" + kstr(kb.game_btn_x) + L"  Y=" + kstr(kb.game_btn_y));
                lines.push_back(L"扭头: 右键拖拽  桶滚: " + kstr(kb.head_roll_left) + L"/" +
                                kstr(kb.head_roll_right) + L"  回正: " + kstr(kb.head_reset_roll));
            } else {
                lines.push_back(L"移动: " + kstr(kb.head_forward) + L"/" + kstr(kb.head_left) + L"/" +
                                kstr(kb.head_backward) + L"/" + kstr(kb.head_right) +
                                L"  相机上下: " + kstr(kb.head_up) + L"/" + kstr(kb.head_down));
                lines.push_back(L"视角: 右键拖拽/方向键  桶滚: " + kstr(kb.head_roll_left) + L"/" +
                                kstr(kb.head_roll_right) + L"  回正: " + kstr(kb.head_reset_roll));
                lines.push_back(L"手柄: Tab换手  小键盘移动  IJKL摇杆  " +
                                kstr(kb.ctrl_trigger) + L"/" + kstr(kb.ctrl_grip) + L"扳机握持");
            }
            lines.push_back(L"模式: F10切换操控  F8弹出游戏  F7后台驻留");
            lines.push_back(L"浮窗: F11切换四角  F12键位设置  F1-F5画面");
        } else {
            std::wstring hdr = std::wstring(L"XRBench Keys · ") +
                               (controlMode == ControlMode::GamePlay ? L"GamePlay" : L"FreeCam") +
                               L" [" + profileTag + L"]";
            if (!isFocused) hdr += L" [Unfocused - Click]";
            lines.push_back(hdr);
            if (controlMode == ControlMode::GamePlay) {
                lines.push_back(L"Walk: " + kstr(kb.head_forward) + kstr(kb.head_left) +
                                kstr(kb.head_backward) + kstr(kb.head_right) +
                                L"  Turn Body: " + kstr(kb.game_turn_left) + L"/" + kstr(kb.game_turn_right) +
                                L"  Sprint: " + kstr(kb.game_sprint));
                lines.push_back(L"Cam Up/Dn: " + kstr(kb.head_up) + L"/" + kstr(kb.head_down) +
                                L"  Attack: " + kstr(kb.game_attack) + L"  Aim: " + kstr(kb.game_alt_trigger) +
                                L"  Grip: " + kstr(kb.game_grip));
                lines.push_back(L"Btns: A=" + kstr(kb.game_btn_a) + L"  B=" + kstr(kb.game_btn_b) +
                                L"  X=" + kstr(kb.game_btn_x) + L"  Y=" + kstr(kb.game_btn_y));
                lines.push_back(L"Look: R-Drag  Roll: " + kstr(kb.head_roll_left) + L"/" +
                                kstr(kb.head_roll_right) + L"  Reset: " + kstr(kb.head_reset));
            } else {
                lines.push_back(L"Move: " + kstr(kb.head_forward) + kstr(kb.head_left) +
                                kstr(kb.head_backward) + kstr(kb.head_right) +
                                L"  Cam Up/Dn: " + kstr(kb.head_up) + L"/" + kstr(kb.head_down));
                lines.push_back(L"Look: R-Drag / Arrows  Roll: " + kstr(kb.head_roll_left) + L"/" +
                                kstr(kb.head_roll_right) + L"  Level: " + kstr(kb.head_reset_roll));
                lines.push_back(L"Hands: Tab  Numpad  IJKL  Trig/Grip: " +
                                kstr(kb.ctrl_trigger) + L"/" + kstr(kb.ctrl_grip));
            }
            lines.push_back(L"Mode: F10 Switch  F8 Pop Game  F7 Park Offscreen");
            lines.push_back(L"HUD: F11 Corner  F12 Key Settings  F1-F5 View");
        }

        HFONT hFontBold = CreateFontW(-MulDiv(10, (int)dpi, 72), 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE,
                                      DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                      CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei UI");
        HFONT hFont = CreateFontW(-MulDiv(9, (int)dpi, 72), 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
                                  DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                  CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei UI");

        int maxW = 0;
        int lineH = sc(18);
        int headerH = sc(21);
        HGDIOBJ oldF = SelectObject(dc, hFontBold);
        SIZE sz{};
        if (!lines.empty() && GetTextExtentPoint32W(dc, lines[0].c_str(), (int)lines[0].size(), &sz)) {
            maxW = std::max(maxW, (int)sz.cx);
            headerH = std::max(headerH, (int)sz.cy + sc(4));
        }
        SelectObject(dc, hFont);
        for (size_t i = 1; i < lines.size(); ++i) {
            if (GetTextExtentPoint32W(dc, lines[i].c_str(), (int)lines[i].size(), &sz)) {
                maxW = std::max(maxW, (int)sz.cx);
                lineH = std::max(lineH, (int)sz.cy + sc(3));
            }
        }

        const int padX = sc(10);
        const int padY = sc(8);
        const int margin = sc(12);
        const int boxW = std::min(clientW - margin * 2, maxW + padX * 2);
        const int boxH = padY * 2 + headerH + sc(4) + (int)(lines.size() > 1 ? (lines.size() - 1) * lineH : 0);

        int bx = margin;
        int by = margin;
        if (hudCorner == HudCorner::TopRight || hudCorner == HudCorner::BottomRight) {
            bx = std::max(margin, clientW - boxW - margin);
        }
        if (hudCorner == HudCorner::BottomLeft || hudCorner == HudCorner::BottomRight) {
            by = std::max(margin, clientH - boxH - margin);
        }

        // Translucent dark backdrop via AlphaBlend (1x1 stretched source)
        HDC solidDC = CreateCompatibleDC(dc);
        if (solidDC) {
            HBITMAP solidBmp = CreateCompatibleBitmap(dc, 1, 1);
            if (solidBmp) {
                HGDIOBJ oldS = SelectObject(solidDC, solidBmp);
                SetPixel(solidDC, 0, 0, RGB(12, 18, 28));
                BLENDFUNCTION bf{};
                bf.BlendOp = AC_SRC_OVER;
                bf.BlendFlags = 0;
                bf.SourceConstantAlpha = hudOpacity;
                bf.AlphaFormat = 0;
                AlphaBlend(dc, bx, by, boxW, boxH, solidDC, 0, 0, 1, 1, bf);
                SelectObject(solidDC, oldS);
                DeleteObject(solidBmp);
            }
            DeleteDC(solidDC);
        }

        // Subtle crisp border + top divider
        HPEN pen = CreatePen(PS_SOLID, 1, RGB(78, 128, 182));
        HGDIOBJ oldPen = SelectObject(dc, pen);
        HGDIOBJ oldBr = SelectObject(dc, GetStockObject(NULL_BRUSH));
        Rectangle(dc, bx, by, bx + boxW, by + boxH);
        MoveToEx(dc, bx + padX, by + padY + headerH, nullptr);
        LineTo(dc, bx + boxW - padX, by + padY + headerH);
        SelectObject(dc, oldBr);
        SelectObject(dc, oldPen);
        DeleteObject(pen);

        SetBkMode(dc, TRANSPARENT);
        int curY = by + padY;
        if (!lines.empty()) {
            SelectObject(dc, hFontBold);
            SetTextColor(dc, isFocused ? RGB(118, 206, 255) : RGB(255, 204, 92));
            RECT hr{bx + padX, curY, bx + boxW - padX, curY + headerH};
            DrawTextW(dc, lines[0].c_str(), -1, &hr, DT_LEFT | DT_SINGLELINE | DT_END_ELLIPSIS);
            curY += headerH + sc(4);
        }
        SelectObject(dc, hFont);
        SetTextColor(dc, RGB(234, 240, 248));
        for (size_t i = 1; i < lines.size(); ++i) {
            RECT lr{bx + padX, curY, bx + boxW - padX, curY + lineH};
            DrawTextW(dc, lines[i].c_str(), -1, &lr, DT_LEFT | DT_SINGLELINE | DT_END_ELLIPSIS);
            curY += lineH;
        }

        SelectObject(dc, oldF);
        DeleteObject(hFontBold);
        DeleteObject(hFont);
    }

    void SetToast(const std::wstring& msg, uint64_t durationMs = 2800ull) {
        statusToast = msg;
        statusToastUntilMs = GetTickCount64() + durationMs;
    }

    void ResetHands() {
        hands[0] = {};
        hands[0].posX = -0.22f; hands[0].posY = -0.28f; hands[0].posZ = -0.42f;
        hands[0].pitch = -0.25f; hands[0].active = 1;
        hands[1] = {};
        hands[1].posX = 0.22f; hands[1].posY = -0.28f; hands[1].posZ = -0.42f;
        hands[1].pitch = -0.25f; hands[1].active = 1;
    }

    void InitShm() {
        ResetHands();
        inputMap = CreateFileMappingW(
            INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0,
            (DWORD)sizeof(xrbench_shm::InputShm), xrbench_shm::kInputShmName);
        if (inputMap) {
            inputShm = reinterpret_cast<xrbench_shm::InputShm*>(
                MapViewOfFile(inputMap, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(xrbench_shm::InputShm)));
            if (inputShm) {
                std::memset(inputShm, 0, sizeof(*inputShm));
                inputShm->version = xrbench_shm::kProtocolVersion;
                inputShm->structSize = (uint32_t)sizeof(xrbench_shm::InputShm);
                MemoryBarrier();
                inputShm->magic = xrbench_shm::kInputMagic;
            }
        }
        TryOpenFrameShm();
    }

    void TryOpenFrameShm() {
        if (frameShm) return;
        frameMap = OpenFileMappingW(FILE_MAP_READ, FALSE, xrbench_shm::kFrameShmName);
        if (frameMap) {
            frameShm = reinterpret_cast<xrbench_shm::FrameShm*>(
                MapViewOfFile(frameMap, FILE_MAP_READ, 0, 0, sizeof(xrbench_shm::FrameShm)));
        }
    }

    RECT SafeRestoreRect() const {
        if (IsRectOnAnyMonitor(origGameRect) &&
            (origGameRect.right - origGameRect.left) >= 240 &&
            (origGameRect.bottom - origGameRect.top) >= 180) {
            return origGameRect;
        }
        return RECT{80, 60, 1360, 780};
    }

    void ParkHostGameOffscreen(HWND gameHwnd) {
        if (!gameHwnd || !IsWindow(gameHwnd)) return;
        if (!gameParked || parkedHwnd != gameHwnd) {
            WINDOWPLACEMENT wp{};
            wp.length = sizeof(wp);
            RECT cur{};
            if (GetWindowPlacement(gameHwnd, &wp) && IsRectOnAnyMonitor(wp.rcNormalPosition)) {
                origGameRect = wp.rcNormalPosition;
            } else if (GetWindowRect(gameHwnd, &cur) && IsRectOnAnyMonitor(cur)) {
                origGameRect = cur;
            }
        }
        if (IsIconic(gameHwnd)) {
            ShowWindowAsync(gameHwnd, SW_SHOWNOACTIVATE);
        }
        const int vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
        const int vw = GetSystemMetrics(SM_CXVIRTUALSCREEN);
        const int parkX = vx + vw + 400;
        const int parkY = 80;
        const RECT sr = SafeRestoreRect();
        const int w = std::max<int>(320, sr.right - sr.left);
        const int h = std::max<int>(240, sr.bottom - sr.top);
        SetWindowPos(
            gameHwnd, HWND_BOTTOM, parkX, parkY, w, h,
            SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_ASYNCWINDOWPOS);
        ClipCursor(nullptr);
        gameParked = true;
        parkedHwnd = gameHwnd;
        parkTimestampMs = GetTickCount64();
        hostGameMinimized = false;
        needSplashRepaint = true;
    }

    void RestoreHostGame(bool activate = false) {
        HWND gh = (parkedHwnd && IsWindow(parkedHwnd)) ? parkedHwnd : FindHostGameWindow(hostPid, hwnd);
        if (gh && IsWindow(gh)) {
            if (IsIconic(gh)) {
                ShowWindowAsync(gh, activate ? SW_RESTORE : SW_SHOWNOACTIVATE);
            }
            if (gameParked || IsWindowOffscreen(gh)) {
                const RECT sr = SafeRestoreRect();
                const int w = std::max<int>(320, sr.right - sr.left);
                const int h = std::max<int>(240, sr.bottom - sr.top);
                SetWindowPos(
                    gh, activate ? HWND_TOP : HWND_NOTOPMOST,
                    sr.left, sr.top, w, h,
                    (activate ? 0u : SWP_NOACTIVATE) | SWP_SHOWWINDOW | SWP_ASYNCWINDOWPOS);
            }
            if (activate) {
                SetForegroundWindow(gh);
            }
        }
        gameParked = false;
        parkedHwnd = nullptr;
        needSplashRepaint = true;
    }

    void ToggleParkHostGame() {
        HWND gh = (parkedHwnd && IsWindow(parkedHwnd)) ? parkedHwnd : FindHostGameWindow(hostPid, hwnd);
        if (!gh) return;
        if (gameParked || IsWindowOffscreen(gh)) {
            RestoreHostGame(false);
        } else {
            ParkHostGameOffscreen(gh);
        }
    }

    void ExecuteGameTool(size_t index) {
        if (!adapter.loaded || index >= adapter.items.size()) return;
        const auto& item = adapter.items[index];
        if (item.separator || adapter.uevrCmdPath.empty()) return;

        std::error_code ec;
        std::filesystem::path cmdPath(adapter.uevrCmdPath);
        std::filesystem::create_directories(cmdPath.parent_path(), ec);
        std::filesystem::path tmpPath = cmdPath.parent_path() / L".xrbench_cmd.json.tmp";

        uint64_t ticks = GetTickCount64();
        std::ostringstream js;
        js << "{\n  \"id\": \"xrbench_gui_" << ticks << "_" << index << "\"";
        if (item.hasCvar) {
            js << ",\n  \"cvars\": { \"" << JsonEscape(item.cvarName) << "\": ";
            if (std::floor(item.cvarValue) == item.cvarValue) {
                js << (long long)item.cvarValue;
            } else {
                js << item.cvarValue;
            }
            js << " }";
        }
        if (!item.lua.empty()) {
            js << ",\n  \"lua\": \"" << JsonEscape(item.lua) << "\"";
        }
        js << "\n}\n";

        {
            std::ofstream out(tmpPath, std::ios::binary | std::ios::trunc);
            if (!out) {
                SetToast(IsZh() ? L"写入指令失败" : L"Failed to write command");
                return;
            }
            out << js.str();
        }
        MoveFileExW(tmpPath.c_str(), cmdPath.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
        SetToast((IsZh() ? L"已执行: " : L"Sent: ") + (IsZh() ? item.labelZh : item.labelEn));
    }

    void PublishInput(bool shutdown = false) {
        if (!inputShm) return;
        xrbench_shm::InputPayload p{};
        p.heartbeatMs = shutdown ? 0ull : GetTickCount64();
        p.flags = shutdown
            ? 0u
            : (xrbench_shm::kFlagViewerAlive | xrbench_shm::kFlagHeadOverride | xrbench_shm::kFlagForceBothEyes);
        p.viewerPid = GetCurrentProcessId();
        p.headX = headX;
        p.headY = headY;
        p.headZ = headZ;
        p.headYaw = headYawDeg * kDegToRad;
        p.headPitch = headPitchDeg * kDegToRad;
        p.headRoll = headRollDeg * kDegToRad;
        p.hands[0] = hands[0];
        p.hands[1] = hands[1];

        InterlockedIncrement(&inputShm->seq);
        MemoryBarrier();
        inputShm->payload = p;
        MemoryBarrier();
        InterlockedIncrement(&inputShm->seq);
    }

    bool KeyDown(int vk) const {
        return vk > 0 && vk < 256 && ((GetAsyncKeyState(vk) & 0x8000) != 0);
    }

    bool ActionDown(int vk) const {
        if (vk == VK_LBUTTON) return lmbHeld;
        if (vk == VK_MBUTTON) return mmbHeld;
        if (vk == VK_XBUTTON1) return xb1Held;
        if (vk == VK_XBUTTON2) return xb2Held;
        return KeyDown(vk);
    }

    bool KeyRising(int vk) {
        if (vk <= 0 || vk >= 256) return false;
        bool now = (GetAsyncKeyState(vk) & 0x8000) != 0;
        bool was = prevKeys[vk];
        prevKeys[vk] = now;
        return now && !was;
    }

    void UpdateInput(float dt) {
        const bool focused = (GetForegroundWindow() == hwnd);
        if (focused != prevFocused) {
            prevFocused = focused;
            hudDirty = true;
        }

        for (int h = 0; h < 2; ++h) {
            hands[h].trigger = 0.0f;
            hands[h].grip = 0.0f;
            hands[h].thumbstickX = 0.0f;
            hands[h].thumbstickY = 0.0f;
            hands[h].buttons = 0u;
        }

        if (focused) {
            if (KeyRising(VK_F1)) viewMode = ViewMode::LeftEye;
            if (KeyRising(VK_F2)) viewMode = ViewMode::BothEyes;
            if (KeyRising(VK_F3)) viewMode = ViewMode::RightEye;
            if (KeyRising(VK_F4)) viewMode = ViewMode::StereoDiff;
            if (KeyRising(VK_F5)) viewMode = ViewMode::Anaglyph;
            if (KeyRising(VK_F6)) gamepadEnabled = !gamepadEnabled;
            if (KeyRising(VK_F7)) ToggleParkHostGame();
            if (KeyRising(VK_F8)) RestoreHostGame(true);
            if (KeyRising(VK_F9)) ClipCursor(nullptr);
            if (KeyRising(VK_F10)) {
                controlMode = (controlMode == ControlMode::GamePlay) ? ControlMode::FreeCam : ControlMode::GamePlay;
                hudDirty = true;
                SetToast(controlMode == ControlMode::GamePlay
                             ? (IsZh() ? L"已切到: 游戏操控模式 (WASD摇杆走路, 左键攻击)" : L"Mode: Game Control (WASD Walk, LMB Attack)")
                             : (IsZh() ? L"已切到: 自由相机 6DOF 调试模式" : L"Mode: Free-Camera 6DOF Debug"));
            }
            if (KeyRising(VK_F11)) {
                CycleHudCorner();
            }
            if (KeyRising(VK_F12)) {
                PostMessageW(hwnd, WM_COMMAND, IDM_OPEN_SETTINGS, 0);
            }
            if (KeyRising(kb.hand_cycle)) handMode = (handMode + 1) % 3;
            if (KeyRising(kb.head_reset)) {
                headX = 0.0f; headY = 1.65f; headZ = 0.0f;
                headYawDeg = headPitchDeg = headRollDeg = 0.0f;
            }
            if (KeyRising(kb.head_reset_roll)) headRollDeg = 0.0f;
            if (KeyRising(kb.ctrl_reset)) ResetHands();

            // Forward Esc and Insert cleanly to host game window (opens game Esc menu / UEVR ImGui)
            if (KeyRising(VK_ESCAPE)) {
                SendBackgroundKey(FindHostGameWindow(hostPid, hwnd), VK_ESCAPE);
            }
            if (KeyRising(VK_INSERT)) {
                SendBackgroundKey(FindHostGameWindow(hostPid, hwnd), VK_INSERT);
            }

            float mult = 1.0f;
            if (KeyDown(kb.speed_boost)) mult *= sp.boostMult;
            if (KeyDown(kb.speed_fine)) mult *= sp.fineMult;

            // Head rotation (yaw, pitch, continuous 360-deg barrel roll)
            // In GamePlay mode, game_turn_left/right turn the CHARACTER BODY (Right VR Stick X)
            // cleanly without twisting HMD neck; Right-Mouse Drag turns HMD head!
            float bodyTurn = (float)(ActionDown(kb.game_turn_right) - ActionDown(kb.game_turn_left));
            float yawInput = 0.0f;
            if (controlMode == ControlMode::FreeCam) {
                yawInput = (float)(ActionDown(kb.head_yaw_left) - ActionDown(kb.head_yaw_right));
            } else {
                // Only rotate HMD yaw with head_yaw keys if they don't collide with body turn keys
                if (kb.head_yaw_left != kb.game_turn_left && ActionDown(kb.head_yaw_left)) yawInput += 1.0f;
                if (kb.head_yaw_right != kb.game_turn_right && ActionDown(kb.head_yaw_right)) yawInput -= 1.0f;
            }
            float pitchInput = (float)(ActionDown(kb.head_pitch_up) - ActionDown(kb.head_pitch_down));
            float rollInput = (float)(ActionDown(kb.head_roll_left) - ActionDown(kb.head_roll_right));
            headYawDeg = WrapDeg(headYawDeg + yawInput * sp.headTurnDps * mult * dt);
            headPitchDeg = std::clamp(headPitchDeg + pitchInput * sp.headTurnDps * mult * dt, -89.0f, 89.0f);
            headRollDeg = WrapDeg(headRollDeg + rollInput * sp.headRollDps * mult * dt);

            float fwd = (float)(ActionDown(kb.head_forward) - ActionDown(kb.head_backward));
            float strafe = (float)(ActionDown(kb.head_right) - ActionDown(kb.head_left));
            float vert = (float)(ActionDown(kb.head_up) - ActionDown(kb.head_down));

            // Camera height up/down (default T/G, NOT Space!) works in BOTH FreeCam and GamePlay modes
            if (vert != 0.0f) {
                headY += vert * sp.headMoveMps * mult * dt;
            }

            if (controlMode == ControlMode::GamePlay) {
                // Game Control mode: WASD drives Left VR Controller Thumbstick -> native in-game character walking!
                hands[0].thumbstickX = strafe;
                hands[0].thumbstickY = fwd;
                if (ActionDown(kb.game_sprint) && (fwd != 0.0f || strafe != 0.0f)) {
                    hands[0].buttons |= xrbench_shm::kBtnThumbstickClick; // Sprint (L3)
                }
                if (bodyTurn != 0.0f) {
                    hands[1].thumbstickX = bodyTurn; // Turn character body (+ HUD!) via Right VR Stick X
                }
                if (ActionDown(kb.game_attack)) {
                    hands[1].trigger = 1.0f;
                    hands[1].buttons |= xrbench_shm::kBtnTrigger; // Attack / Basic Cast (Right Trigger)
                }
                if (ActionDown(kb.game_alt_trigger)) {
                    hands[0].trigger = 1.0f;
                    hands[0].buttons |= xrbench_shm::kBtnTrigger; // Aim / Left Trigger
                }
                if (ActionDown(kb.game_grip)) {
                    hands[1].grip = 1.0f;
                    hands[1].buttons |= xrbench_shm::kBtnGrip; // Grip / Defense
                }
                if (ActionDown(kb.game_btn_a)) {
                    hands[1].buttons |= xrbench_shm::kBtnPrimary; // A = Jump / Confirm
                }
                if (ActionDown(kb.game_btn_b)) {
                    hands[1].buttons |= xrbench_shm::kBtnSecondary; // B = Dodge / Cancel
                }
                if (ActionDown(kb.game_btn_x)) {
                    hands[0].buttons |= xrbench_shm::kBtnPrimary; // X = Interact
                }
                if (ActionDown(kb.game_btn_y)) {
                    hands[0].buttons |= xrbench_shm::kBtnSecondary; // Y = Revelio / Special
                }
            } else {
                // Free-Camera 6DOF Debug mode: WASD + T/G flies HMD freely in 3D space
                if (fwd != 0.0f || strafe != 0.0f) {
                    float yr = headYawDeg * kDegToRad;
                    float fx = -std::sin(yr), fz = -std::cos(yr);
                    float rx = std::cos(yr), rz = -std::sin(yr);
                    float step = sp.headMoveMps * mult * dt;
                    headX += (fx * fwd + rx * strafe) * step;
                    headZ += (fz * fwd + rz * strafe) * step;
                }
            }

            // Explicit VR Controller keys (Numpad pose, IJKL stick, Z/X/1-6 buttons) always work in both modes
            float cfwd = (float)(KeyDown(kb.ctrl_forward) - KeyDown(kb.ctrl_backward));
            float cright = (float)(KeyDown(kb.ctrl_right) - KeyDown(kb.ctrl_left));
            float cup = (float)(KeyDown(kb.ctrl_up) - KeyDown(kb.ctrl_down));
            float cyaw = (float)(KeyDown(kb.ctrl_yaw_left) - KeyDown(kb.ctrl_yaw_right)) * sp.ctrlTurnDps * kDegToRad * mult * dt;
            float cpitch = (float)(KeyDown(kb.ctrl_pitch_up) - KeyDown(kb.ctrl_pitch_down)) * sp.ctrlTurnDps * kDegToRad * mult * dt;
            float croll = (float)(KeyDown(kb.ctrl_roll_left) - KeyDown(kb.ctrl_roll_right)) * sp.ctrlTurnDps * kDegToRad * mult * dt;

            float sx = (float)(KeyDown(kb.ctrl_stick_right) - KeyDown(kb.ctrl_stick_left));
            float sy = (float)(KeyDown(kb.ctrl_stick_up) - KeyDown(kb.ctrl_stick_down));
            float trig = KeyDown(kb.ctrl_trigger) ? 1.0f : 0.0f;
            float grip = KeyDown(kb.ctrl_grip) ? 1.0f : 0.0f;

            uint32_t btns = 0;
            if (trig >= 0.5f) btns |= xrbench_shm::kBtnTrigger;
            if (grip >= 0.5f) btns |= xrbench_shm::kBtnGrip;
            if (KeyDown(kb.ctrl_menu)) btns |= xrbench_shm::kBtnMenu;
            if (KeyDown(kb.ctrl_thumbstick_click)) btns |= xrbench_shm::kBtnThumbstickClick;

            auto applyToHand = [&](int h) {
                auto& dst = hands[h];
                dst.posZ -= cfwd * sp.ctrlMoveMps * mult * dt;
                dst.posX += cright * sp.ctrlMoveMps * mult * dt;
                dst.posY += cup * sp.ctrlMoveMps * mult * dt;
                dst.yaw += cyaw;
                dst.pitch = std::clamp(dst.pitch + cpitch, -1.55f, 1.55f);
                dst.roll += croll;
                dst.trigger = std::max(dst.trigger, trig);
                dst.grip = std::max(dst.grip, grip);
                if (sx != 0.0f) dst.thumbstickX = sx;
                if (sy != 0.0f) dst.thumbstickY = sy;
                dst.buttons |= btns;
                if (h == 1) {
                    if (KeyDown(kb.ctrl_button_a)) dst.buttons |= xrbench_shm::kBtnPrimary;
                    if (KeyDown(kb.ctrl_button_b)) dst.buttons |= xrbench_shm::kBtnSecondary;
                } else {
                    if (KeyDown(kb.ctrl_button_x) || KeyDown(kb.ctrl_button_a)) dst.buttons |= xrbench_shm::kBtnPrimary;
                    if (KeyDown(kb.ctrl_button_y) || KeyDown(kb.ctrl_button_b)) dst.buttons |= xrbench_shm::kBtnSecondary;
                }
            };

            if (handMode == 0) applyToHand(1);
            else if (handMode == 1) applyToHand(0);
            else { applyToHand(0); applyToHand(1); }
        }

        // DeskEarth-style Xbox Gamepad (XInput)
        gamepadConnected = false;
        if (gamepadEnabled) {
            XINPUT_STATE xst{};
            if (XInputGetState(0, &xst) == ERROR_SUCCESS) {
                gamepadConnected = true;
                const auto& g = xst.Gamepad;
                const WORD rising = (WORD)(g.wButtons & ~prevGpButtons);
                prevGpButtons = g.wButtons;

                if (rising & XINPUT_GAMEPAD_BACK) {
                    gamepadControllerMode = !gamepadControllerMode;
                }
                if (rising & XINPUT_GAMEPAD_DPAD_RIGHT) {
                    viewMode = (ViewMode)(((int)viewMode + 1) % 5);
                }
                if (rising & XINPUT_GAMEPAD_DPAD_LEFT) {
                    viewMode = (ViewMode)(((int)viewMode + 4) % 5);
                }

                float lx = ApplyDeadzone(g.sThumbLX);
                float ly = ApplyDeadzone(g.sThumbLY);
                float rx = ApplyDeadzone(g.sThumbRX);
                float ry = ApplyDeadzone(g.sThumbRY);
                float lt = (float)g.bLeftTrigger / 255.0f;
                float rt = (float)g.bRightTrigger / 255.0f;

                if (!gamepadControllerMode) {
                    headYawDeg = WrapDeg(headYawDeg - rx * sp.headTurnDps * 1.4f * dt);
                    headPitchDeg = std::clamp(headPitchDeg + ry * sp.headTurnDps * 1.2f * dt, -89.0f, 89.0f);
                    float rollDir = (float)(((g.wButtons & XINPUT_GAMEPAD_LEFT_SHOULDER) != 0) -
                                            ((g.wButtons & XINPUT_GAMEPAD_RIGHT_SHOULDER) != 0));
                    headRollDeg = WrapDeg(headRollDeg + rollDir * sp.headRollDps * dt);

                    float yr = headYawDeg * kDegToRad;
                    float fx = -std::sin(yr), fz = -std::cos(yr);
                    float rvx = std::cos(yr), rvz = -std::sin(yr);
                    headX += (fx * ly + rvx * lx) * sp.headMoveMps * dt;
                    headZ += (fz * ly + rvz * lx) * sp.headMoveMps * dt;
                    if (g.wButtons & XINPUT_GAMEPAD_DPAD_UP) headY += sp.headMoveMps * 0.7f * dt;
                    if (g.wButtons & XINPUT_GAMEPAD_DPAD_DOWN) headY -= sp.headMoveMps * 0.7f * dt;
                } else {
                    if (lx != 0.0f) hands[0].thumbstickX = lx;
                    if (ly != 0.0f) hands[0].thumbstickY = ly;
                    if (rx != 0.0f) hands[1].thumbstickX = rx;
                    if (ry != 0.0f) hands[1].thumbstickY = ry;
                    if (g.wButtons & XINPUT_GAMEPAD_LEFT_SHOULDER) {
                        hands[0].grip = 1.0f;
                        hands[0].buttons |= xrbench_shm::kBtnGrip;
                    }
                    if (g.wButtons & XINPUT_GAMEPAD_RIGHT_SHOULDER) {
                        hands[1].grip = 1.0f;
                        hands[1].buttons |= xrbench_shm::kBtnGrip;
                    }
                }

                if (lt > 0.05f) {
                    hands[0].trigger = std::max(hands[0].trigger, lt);
                    if (lt >= 0.5f) hands[0].buttons |= xrbench_shm::kBtnTrigger;
                }
                if (rt > 0.05f) {
                    hands[1].trigger = std::max(hands[1].trigger, rt);
                    if (rt >= 0.5f) hands[1].buttons |= xrbench_shm::kBtnTrigger;
                }
                if (g.wButtons & XINPUT_GAMEPAD_A) hands[1].buttons |= xrbench_shm::kBtnPrimary;
                if (g.wButtons & XINPUT_GAMEPAD_B) hands[1].buttons |= xrbench_shm::kBtnSecondary;
                if (g.wButtons & XINPUT_GAMEPAD_X) hands[0].buttons |= xrbench_shm::kBtnPrimary;
                if (g.wButtons & XINPUT_GAMEPAD_Y) hands[0].buttons |= xrbench_shm::kBtnSecondary;
                if (g.wButtons & XINPUT_GAMEPAD_LEFT_THUMB) hands[0].buttons |= xrbench_shm::kBtnThumbstickClick;
                if (g.wButtons & XINPUT_GAMEPAD_RIGHT_THUMB) hands[1].buttons |= xrbench_shm::kBtnThumbstickClick;
                if (g.wButtons & XINPUT_GAMEPAD_START) hands[0].buttons |= xrbench_shm::kBtnMenu;
            }
        }

        PublishInput(false);
    }

    void PullAndRender(HDC hdc, int clientW, int clientH) {
        TryOpenFrameShm();
        const uint64_t nowMs = GetTickCount64();
        bool hasLiveFrame = false;

        if (frameShm && frameShm->magic == xrbench_shm::kFrameMagic) {
            MemoryBarrier();
            const LONG seq = frameShm->frameSeq;
            const LONG slot = frameShm->writeIndex & 1;
            MemoryBarrier();
            const uint32_t w = frameShm->width[slot];
            const uint32_t h = frameShm->height[slot];
            const uint64_t ts = frameShm->timestampMs[slot];
            if (frameShm->hostPid != 0) {
                hostPid = frameShm->hostPid;
            }
            if (w >= 4 && h >= 4 && w <= xrbench_shm::kMaxFrameWidth && h <= xrbench_shm::kMaxFrameHeight &&
                ts != 0 && nowMs >= ts && (nowMs - ts) < 3000ull) {
                hasLiveFrame = true;
                if (!syncedHeadFromRuntime) {
                    syncedHeadFromRuntime = true;
                    headX = frameShm->headPose[slot][0];
                    headY = frameShm->headPose[slot][1];
                    headZ = frameShm->headPose[slot][2];
                    headYawDeg = frameShm->headPose[slot][3] * kRadToDeg;
                    headPitchDeg = frameShm->headPose[slot][4] * kRadToDeg;
                    headRollDeg = frameShm->headPose[slot][5] * kRadToDeg;
                }
                if (seq != lastFrameSeq) {
                    const LONG delta = (lastFrameSeq >= 0 && seq > lastFrameSeq)
                                           ? std::min<LONG>(seq - lastFrameSeq, 10)
                                           : 1;
                    lastFrameSeq = seq;
                    fpsFrameCounter += (uint32_t)delta;
                    if (fpsWindowStartMs == 0) fpsWindowStartMs = nowMs;
                    else if (nowMs - fpsWindowStartMs >= 500ull) {
                        measuredFps = (float)fpsFrameCounter * 1000.0f / (float)(nowMs - fpsWindowStartMs);
                        fpsFrameCounter = 0;
                        fpsWindowStartMs = nowMs;
                    }
                }

                const uint8_t* src = frameShm->pixels[slot];
                const uint32_t halfW = w / 2;

                if (viewMode == ViewMode::BothEyes) {
                    dispW = w; dispH = h;
                    displayBuf.resize((size_t)w * h * 4);
                    std::memcpy(displayBuf.data(), src, (size_t)w * h * 4);
                } else if (viewMode == ViewMode::LeftEye || viewMode == ViewMode::RightEye) {
                    dispW = halfW; dispH = h;
                    displayBuf.resize((size_t)halfW * h * 4);
                    const uint32_t xOff = (viewMode == ViewMode::RightEye) ? halfW : 0;
                    for (uint32_t y = 0; y < h; ++y) {
                        std::memcpy(displayBuf.data() + (size_t)y * halfW * 4,
                                    src + ((size_t)y * w + xOff) * 4, (size_t)halfW * 4);
                    }
                } else if (viewMode == ViewMode::StereoDiff) {
                    dispW = halfW; dispH = h;
                    displayBuf.resize((size_t)halfW * h * 4);
                    for (uint32_t y = 0; y < h; ++y) {
                        const uint8_t* lrow = src + (size_t)y * w * 4;
                        const uint8_t* rrow = lrow + (size_t)halfW * 4;
                        uint8_t* drow = displayBuf.data() + (size_t)y * halfW * 4;
                        for (uint32_t x = 0; x < halfW; ++x) {
                            int db = std::abs((int)lrow[x * 4 + 0] - (int)rrow[x * 4 + 0]);
                            int dg = std::abs((int)lrow[x * 4 + 1] - (int)rrow[x * 4 + 1]);
                            int dr = std::abs((int)lrow[x * 4 + 2] - (int)rrow[x * 4 + 2]);
                            int diff = std::min(255, (db + dg + dr));
                            int gray = ((int)lrow[x * 4 + 0] + lrow[x * 4 + 1] + lrow[x * 4 + 2]) / 6;
                            drow[x * 4 + 0] = (uint8_t)std::max(0, gray - diff / 3);
                            drow[x * 4 + 1] = (uint8_t)std::min(255, gray + (diff > 90 ? (diff - 90) : 0));
                            drow[x * 4 + 2] = (uint8_t)std::min(255, gray + diff);
                            drow[x * 4 + 3] = 255;
                        }
                    }
                } else {
                    dispW = halfW; dispH = h;
                    displayBuf.resize((size_t)halfW * h * 4);
                    for (uint32_t y = 0; y < h; ++y) {
                        const uint8_t* lrow = src + (size_t)y * w * 4;
                        const uint8_t* rrow = lrow + (size_t)halfW * 4;
                        uint8_t* drow = displayBuf.data() + (size_t)y * halfW * 4;
                        for (uint32_t x = 0; x < halfW; ++x) {
                            drow[x * 4 + 0] = rrow[x * 4 + 0];
                            drow[x * 4 + 1] = rrow[x * 4 + 1];
                            drow[x * 4 + 2] = lrow[x * 4 + 2];
                            drow[x * 4 + 3] = 255;
                        }
                    }
                }
            }
        }

        if (!hasLiveFrame) {
            measuredFps = 0.0f;
            fpsFrameCounter = 0;
            fpsWindowStartMs = 0;
        }

        const bool sizeChanged = (clientW != lastClientW || clientH != lastClientH);
        const bool modeChanged = (viewMode != lastRenderedMode || keepAspectRatio != lastRenderedKeepAspect);
        if (hasLiveFrame && dispW > 0 && dispH > 0 && !displayBuf.empty()) {
            if (lastFrameSeq != lastRenderedSeq || sizeChanged || modeChanged || !wasLive || hudDirty) {
                int dstX = 0, dstY = 0, dstW = clientW, dstH = clientH;
                if (keepAspectRatio) {
                    const double srcAspect = (double)dispW / (double)dispH;
                    const double dstAspect = (double)clientW / (double)clientH;
                    if (dstAspect > srcAspect) {
                        dstH = clientH;
                        dstW = std::max(1, (int)std::lround((double)clientH * srcAspect));
                        dstX = (clientW - dstW) / 2;
                    } else {
                        dstW = clientW;
                        dstH = std::max(1, (int)std::lround((double)clientW / srcAspect));
                        dstY = (clientH - dstH) / 2;
                    }
                }

                HDC targetDC = EnsureBackbuffer(hdc, clientW, clientH) ? backDC : hdc;

                // Always clear letterbox/pillarbox margins on offscreen backbuffer -> zero stale strips, zero flicker!
                if (dstX > 0 || dstY > 0 || dstX + dstW < clientW || dstY + dstH < clientH) {
                    HBRUSH bg = CreateSolidBrush(RGB(14, 18, 24));
                    if (dstX > 0) {
                        RECT leftBar{0, 0, dstX, clientH};
                        FillRect(targetDC, &leftBar, bg);
                    }
                    if (dstX + dstW < clientW) {
                        RECT rightBar{dstX + dstW, 0, clientW, clientH};
                        FillRect(targetDC, &rightBar, bg);
                    }
                    if (dstY > 0) {
                        RECT topBar{0, 0, clientW, dstY};
                        FillRect(targetDC, &topBar, bg);
                    }
                    if (dstY + dstH < clientH) {
                        RECT botBar{0, dstY + dstH, clientW, clientH};
                        FillRect(targetDC, &botBar, bg);
                    }
                    DeleteObject(bg);
                }

                BITMAPINFO bmi{};
                bmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
                bmi.bmiHeader.biWidth = (LONG)dispW;
                bmi.bmiHeader.biHeight = -(LONG)dispH;
                bmi.bmiHeader.biPlanes = 1;
                bmi.bmiHeader.biBitCount = 32;
                bmi.bmiHeader.biCompression = BI_RGB;
                SetStretchBltMode(targetDC, HALFTONE);
                SetBrushOrgEx(targetDC, 0, 0, nullptr);
                StretchDIBits(targetDC, dstX, dstY, dstW, dstH,
                              0, 0, (int)dispW, (int)dispH,
                              displayBuf.data(), &bmi, DIB_RGB_COLORS, SRCCOPY);

                // Composite semi-transparent corner shortcut HUD directly onto backbuffer (zero flicker)
                DrawShortcutHudOverlay(targetDC, clientW, clientH);

                if (targetDC == backDC) {
                    BitBlt(hdc, 0, 0, clientW, clientH, backDC, 0, 0, SRCCOPY);
                    backValid = true;
                }

                lastRenderedSeq = lastFrameSeq;
                lastRenderedMode = viewMode;
                lastRenderedKeepAspect = keepAspectRatio;
                lastClientW = clientW;
                lastClientH = clientH;
                wasLive = true;
                hudDirty = false;
                needSplashRepaint = true;
            }
        } else if (needSplashRepaint || sizeChanged || wasLive || hudDirty) {
            HDC memDC = CreateCompatibleDC(hdc);
            HBITMAP memBmp = CreateCompatibleBitmap(hdc, clientW, clientH);
            HGDIOBJ oldBmp = SelectObject(memDC, memBmp);

            RECT rc{0, 0, clientW, clientH};
            HBRUSH bg = CreateSolidBrush(RGB(20, 24, 32));
            FillRect(memDC, &rc, bg);
            DeleteObject(bg);

            const UINT dpi = GetWindowDpiSafe(hwnd);
            auto sc = [dpi](int px) { return MulDiv(px, (int)dpi, 96); };
            HFONT font = CreateFontW(-MulDiv(12, (int)dpi, 72), 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
                                     DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                     CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei UI");
            HGDIOBJ oldFont = SelectObject(memDC, font);
            SetBkMode(memDC, TRANSPARENT);

            int textTop = sc(28);
            if (hostGameMinimized) {
                RECT warnBox{sc(24), sc(20), clientW - sc(24), sc(98)};
                HBRUSH wb = CreateSolidBrush(RGB(68, 42, 16));
                FillRect(memDC, &warnBox, wb);
                DeleteObject(wb);
                SetTextColor(memDC, RGB(255, 214, 102));
                const wchar_t* warnMsg = IsZh()
                    ? L"⚠ 检测到宿主游戏窗口已最小化！UE4 / DXGI 在窗口最小化时会停止渲染导致画面断帧。\n"
                      L"   请按 F7 将游戏切到「后台移出屏幕（保持渲染）」模式，或按 F8 弹出原游戏窗口。"
                    : L"Warning: Host game window is minimized! UE4/DXGI pauses rendering when minimized.\n"
                      L"Press F7 to park off-screen (keeps rendering!) or F8 to pop the game window to front.";
                RECT wtr{sc(36), sc(28), clientW - sc(36), sc(94)};
                DrawTextW(memDC, warnMsg, -1, &wtr, DT_LEFT | DT_WORDBREAK);
                textTop = sc(116);
            }

            SetTextColor(memDC, RGB(220, 232, 248));
            const wchar_t* msg = IsZh()
                ? L"XRBench 独立预览器（跨进程模式 · 高 DPI 自适应）\n\n"
                  L"正在等待 OpenXR 游戏画面（Local\\XRBenchFrameShmV1）...\n\n"
                  L"快捷键说明（均可在顶部「设置(S) -> 快捷键与浮窗设置」或按 F12 按不同游戏自定义）：\n"
                  L"  F10 切换操控模式 ：【自由相机模式】(默认，WASD + T/G 相机上下 6DOF 漫游)\n"
                  L"                    【游戏操控模式】(WASD=左摇杆走路, 鼠标左键=攻击/扳机, T/G=相机上下, 空格=A, F=交互)\n"
                  L"  鼠标右键拖拽       ：转动视角（偏航 / 俯仰） | Q / E：360° 桶滚 | R：水平回正 | Home：重置头部\n"
                  L"  F1: 仅左眼 | F2: 双眼并排(SBS) | F3: 仅右眼 | F4: 实时双眼差异热力图 | F5: 红青 3D\n"
                  L"  F11: 切换四角半透明快捷键面板位置（左上/右上/右下/左下/隐藏） | F12: 打开设置与分游戏快捷键\n"
                  L"  F8: 弹出原游戏窗口到前台（用于 Esc 菜单鼠标点选） | F7: 移出屏幕后台驻留（不断帧） | F9: 释放鼠标锁定\n"
                  L"  顶部「游戏工具(G)」菜单：自动识别当前游戏（如霍格沃茨切时间 / 锁定白天 / UI跟随视角开关）"
                : L"XRBench Standalone Viewer (Out-of-Process · Per-Monitor V2 HiDPI)\n\n"
                  L"Waiting for OpenXR game frames (Local\\XRBenchFrameShmV1)...\n\n"
                  L"Controls (all customizable globally or per-game via Settings / F12):\n"
                  L"  F10 Switch Mode  : [Free-Cam 6DOF] (default, WASD + T/G Camera Up/Down)\n"
                  L"                     [Game Control] (WASD=VR Left Stick Walk, LMB=Attack/Trigger, T/G=Cam Up/Down, Space=A, F=Interact)\n"
                  L"  Right-Drag Mouse : Look around (Yaw / Pitch) | Q / E: 360 Barrel Roll | R: Level Roll | Home: Reset\n"
                  L"  F1: Left Eye | F2: Both Eyes (SBS) | F3: Right Eye | F4: Stereo Diff | F5: Anaglyph\n"
                  L"  F11: Cycle Semi-Transparent Shortcut HUD Corner | F12: Settings & Per-Game Keybindings\n"
                  L"  F8: Pop Game Window to Front | F7: Park Off-Screen (Keep Rendering) | F9: Unclip Mouse\n"
                  L"  Top [Game Tools] Menu: Auto-loads per-game tools (e.g. Hogwarts Legacy Time-of-Day & UI Follow View)";
            RECT tr{sc(28), textTop, clientW - sc(28), clientH - sc(20)};
            DrawTextW(memDC, msg, -1, &tr, DT_LEFT | DT_WORDBREAK);

            BitBlt(hdc, 0, 0, clientW, clientH, memDC, 0, 0, SRCCOPY);

            SelectObject(memDC, oldFont);
            DeleteObject(font);
            SelectObject(memDC, oldBmp);
            DeleteObject(memBmp);
            DeleteDC(memDC);

            lastClientW = clientW;
            lastClientH = clientH;
            wasLive = false;
            hudDirty = false;
            backValid = false;
            needSplashRepaint = false;
        }
    }

    void SyncMenuChecks() {
        HMENU bar = GetMenu(hwnd);
        if (!bar) return;
        auto chk = [&](UINT id, bool on) {
            CheckMenuItem(bar, id, MF_BYCOMMAND | (on ? MF_CHECKED : MF_UNCHECKED));
        };
        chk(IDM_VIEW_LEFT, viewMode == ViewMode::LeftEye);
        chk(IDM_VIEW_BOTH, viewMode == ViewMode::BothEyes);
        chk(IDM_VIEW_RIGHT, viewMode == ViewMode::RightEye);
        chk(IDM_VIEW_DIFF, viewMode == ViewMode::StereoDiff);
        chk(IDM_VIEW_ANAGLYPH, viewMode == ViewMode::Anaglyph);
        chk(IDM_TOGGLE_KEEP_ASPECT, keepAspectRatio);
        chk(IDM_TOGGLE_TOPMOST, topmost);
        chk(IDM_HUD_HIDDEN, hudCorner == HudCorner::Hidden);
        chk(IDM_HUD_TL, hudCorner == HudCorner::TopLeft);
        chk(IDM_HUD_TR, hudCorner == HudCorner::TopRight);
        chk(IDM_HUD_BL, hudCorner == HudCorner::BottomLeft);
        chk(IDM_HUD_BR, hudCorner == HudCorner::BottomRight);
        chk(IDM_HUD_OPACITY_LOW, hudOpacity <= 155);
        chk(IDM_HUD_OPACITY_MED, hudOpacity > 155 && hudOpacity <= 200);
        chk(IDM_HUD_OPACITY_HIGH, hudOpacity > 200);
        chk(IDM_MODE_GAMEPLAY, controlMode == ControlMode::GamePlay);
        chk(IDM_MODE_FREECAM, controlMode == ControlMode::FreeCam);
        chk(IDM_HAND_RIGHT, handMode == 0);
        chk(IDM_HAND_LEFT, handMode == 1);
        chk(IDM_HAND_BOTH, handMode == 2);
        chk(IDM_TOGGLE_GAMEPAD, gamepadEnabled);
        chk(IDM_TOGGLE_PARK_GAME, gameParked);
        chk(IDM_TOGGLE_AUTO_PREVENT_MIN, autoPreventMinimize);
        chk(IDM_TOGGLE_DISABLE_IME, disableImeOnViewer);
        chk(IDM_LANG_ZH, lang == UiLang::Zh);
        chk(IDM_LANG_EN, lang == UiLang::En);
    }

    void UpdateTitle() {
        const uint64_t nowMs = GetTickCount64();
        std::wstring toastPart;
        if (!statusToast.empty() && nowMs < statusToastUntilMs) {
            toastPart = L" | " + statusToast;
        }

        wchar_t title[384]{};
        if (IsZh()) {
            const wchar_t* vmStr = L"仅左眼";
            switch (viewMode) {
                case ViewMode::BothEyes: vmStr = L"双眼并排(SBS)"; break;
                case ViewMode::RightEye: vmStr = L"仅右眼"; break;
                case ViewMode::StereoDiff: vmStr = L"双眼差异热力图"; break;
                case ViewMode::Anaglyph: vmStr = L"红青3D"; break;
                default: break;
            }
            const wchar_t* modeStr = (controlMode == ControlMode::GamePlay) ? L"游戏操控" : L"自由相机";
            const wchar_t* parkStr = gameParked ? L" | 游戏:后台驻留(F8弹出)" : (hostGameMinimized ? L" | 游戏:已最小化" : L"");
            std::swprintf(
                title, 384,
                L"XRBench | %.1f FPS | %ls | %ls | 姿态(%+.0f,%+.0f,%+.0f)%ls%ls",
                measuredFps, vmStr, modeStr, headYawDeg, headPitchDeg, headRollDeg, parkStr, toastPart.c_str());
        } else {
            const wchar_t* vmStr = L"Left Eye";
            switch (viewMode) {
                case ViewMode::BothEyes: vmStr = L"Both Eyes (SBS)"; break;
                case ViewMode::RightEye: vmStr = L"Right Eye"; break;
                case ViewMode::StereoDiff: vmStr = L"Stereo Diff"; break;
                case ViewMode::Anaglyph: vmStr = L"Anaglyph"; break;
                default: break;
            }
            const wchar_t* modeStr = (controlMode == ControlMode::GamePlay) ? L"GamePlay" : L"FreeCam";
            const wchar_t* parkStr = gameParked ? L" | Game:Parked(F8 Pop)" : (hostGameMinimized ? L" | Game:Minimized" : L"");
            std::swprintf(
                title, 384,
                L"XRBench | %.1f FPS | %ls | %ls | YPR(%+.0f,%+.0f,%+.0f)%ls%ls",
                measuredFps, vmStr, modeStr, headYawDeg, headPitchDeg, headRollDeg, parkStr, toastPart.c_str());
        }
        SetWindowTextW(hwnd, title);
        SyncMenuChecks();
    }
};

ViewerApp g_app;

HMENU BuildMenuBar(UiLang lang) {
    const bool zh = (lang == UiLang::Zh);
    HMENU bar = CreateMenu();

    HMENU mView = CreatePopupMenu();
    AppendMenuW(mView, MF_STRING, IDM_VIEW_LEFT, zh ? L"仅左眼\tF1" : L"Left Eye Only\tF1");
    AppendMenuW(mView, MF_STRING, IDM_VIEW_BOTH, zh ? L"双眼并排 (SBS)\tF2" : L"Both Eyes (Side-by-Side)\tF2");
    AppendMenuW(mView, MF_STRING, IDM_VIEW_RIGHT, zh ? L"仅右眼\tF3" : L"Right Eye Only\tF3");
    AppendMenuW(mView, MF_STRING, IDM_VIEW_DIFF, zh ? L"实时双眼差异热力图\tF4" : L"Live Stereo Diff Heatmap\tF4");
    AppendMenuW(mView, MF_STRING, IDM_VIEW_ANAGLYPH, zh ? L"红青立体 3D\tF5" : L"Red/Cyan Anaglyph\tF5");
    AppendMenuW(mView, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(mView, MF_STRING, IDM_TOGGLE_KEEP_ASPECT, zh ? L"保持原始画面比例（不拉伸）" : L"Keep Original Aspect Ratio (No Stretch)");
    AppendMenuW(mView, MF_STRING, IDM_TOGGLE_TOPMOST, zh ? L"窗口始终置顶" : L"Pin Always On Top");
    AppendMenuW(mView, MF_SEPARATOR, 0, nullptr);
    HMENU mHud = CreatePopupMenu();
    AppendMenuW(mHud, MF_STRING, IDM_HUD_HIDDEN, zh ? L"隐藏面板" : L"Hidden");
    AppendMenuW(mHud, MF_STRING, IDM_HUD_TL, zh ? L"左上角" : L"Top-Left");
    AppendMenuW(mHud, MF_STRING, IDM_HUD_TR, zh ? L"右上角" : L"Top-Right");
    AppendMenuW(mHud, MF_STRING, IDM_HUD_BL, zh ? L"左下角" : L"Bottom-Left");
    AppendMenuW(mHud, MF_STRING, IDM_HUD_BR, zh ? L"右下角" : L"Bottom-Right");
    AppendMenuW(mHud, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(mHud, MF_STRING, IDM_HUD_OPACITY_LOW, zh ? L"透明度：浅半透 (55%)" : L"Opacity: Light (55%)");
    AppendMenuW(mHud, MF_STRING, IDM_HUD_OPACITY_MED, zh ? L"透明度：标准半透 (72%)" : L"Opacity: Medium (72%)");
    AppendMenuW(mHud, MF_STRING, IDM_HUD_OPACITY_HIGH, zh ? L"透明度：深半透 (86%)" : L"Opacity: Strong (86%)");
    AppendMenuW(mView, MF_POPUP, (UINT_PTR)mHud, zh ? L"半透明快捷键面板 (F11切换)" : L"Shortcut HUD Overlay (F11)");
    AppendMenuW(bar, MF_POPUP, (UINT_PTR)mView, zh ? L"画面(&V)" : L"&View");

    HMENU mIn = CreatePopupMenu();
    AppendMenuW(mIn, MF_STRING, IDM_MODE_GAMEPLAY,
                zh ? L"游戏操控模式（WASD 摇杆走路 + 鼠标/按键）\tF10" : L"Game Control Mode (WASD VR Stick Walk)\tF10");
    AppendMenuW(mIn, MF_STRING, IDM_MODE_FREECAM,
                zh ? L"自由相机调试模式（6DOF 穿墙漫游）\tF10" : L"Free-Camera 6DOF Debug Mode\tF10");
    AppendMenuW(mIn, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(mIn, MF_STRING, IDM_HAND_RIGHT, zh ? L"小键盘控制右手柄" : L"Numpad Controls Right Hand");
    AppendMenuW(mIn, MF_STRING, IDM_HAND_LEFT, zh ? L"小键盘控制左手柄" : L"Numpad Controls Left Hand");
    AppendMenuW(mIn, MF_STRING, IDM_HAND_BOTH, zh ? L"小键盘同时控制双手柄" : L"Numpad Controls Both Hands");
    AppendMenuW(mIn, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(mIn, MF_STRING, IDM_TOGGLE_GAMEPAD, zh ? L"启用 Xbox 手柄 (DeskEarth 模式)\tF6" : L"Toggle Xbox Gamepad (DeskEarth Mode)\tF6");
    AppendMenuW(mIn, MF_STRING, IDM_TOGGLE_GP_MODE, zh ? L"切换手柄模式 (头部漫游 / 双VR手柄)\tBack" : L"Switch Gamepad Mode (HMD vs Controllers)\tBack");
    AppendMenuW(mIn, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(mIn, MF_STRING, IDM_RESET_ROLL, zh ? L"桶滚角度水平回正 (0°)\tR" : L"Level Barrel Roll (0 deg)\tR");
    AppendMenuW(mIn, MF_STRING, IDM_RESET_HEAD, zh ? L"重置头部姿态\tHome" : L"Reset Head Pose\tHome");
    AppendMenuW(mIn, MF_STRING, IDM_RESET_CTRLS, zh ? L"重置 VR 手柄姿态\t小键盘 *" : L"Reset Controllers\tNumpad *");
    AppendMenuW(bar, MF_POPUP, (UINT_PTR)mIn, zh ? L"控制(&C)" : L"&Controls");

    HMENU mWin = CreatePopupMenu();
    AppendMenuW(mWin, MF_STRING, IDM_POP_GAME,
                zh ? L"弹出 / 切换到原游戏窗口（Esc 菜单与鼠标操作）\tF8" : L"Pop / Switch to Game Window (for Esc/Mouse UI)\tF8");
    AppendMenuW(mWin, MF_STRING, IDM_TOGGLE_PARK_GAME,
                zh ? L"隐藏游戏到屏幕外（后台满帧驻留）/ 恢复\tF7" : L"Park Game Off-Screen (Keep Rendering) / Restore\tF7");
    AppendMenuW(mWin, MF_STRING, IDM_TOGGLE_AUTO_PREVENT_MIN,
                zh ? L"自动防止游戏最小化断帧" : L"Auto-Prevent Game Minimize Freeze");
    AppendMenuW(mWin, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(mWin, MF_STRING, IDM_RELEASE_MOUSE,
                zh ? L"强制释放鼠标锁定\tF9" : L"Force Release Mouse Clip\tF9");
    AppendMenuW(bar, MF_POPUP, (UINT_PTR)mWin, zh ? L"窗口(&W)" : L"&Window");

    // Dynamic Per-Game Adapter Menu
    HMENU mGame = CreatePopupMenu();
    if (g_app.adapter.loaded && !g_app.adapter.items.empty()) {
        std::wstring hdr = (zh ? L"当前已适配: " : L"Active Adapter: ") +
                           (zh ? g_app.adapter.gameNameZh : g_app.adapter.gameNameEn);
        AppendMenuW(mGame, MF_STRING | MF_DISABLED | MF_GRAYED, 0, hdr.c_str());
        AppendMenuW(mGame, MF_SEPARATOR, 0, nullptr);
        for (size_t i = 0; i < g_app.adapter.items.size(); ++i) {
            const auto& it = g_app.adapter.items[i];
            if (it.separator) {
                AppendMenuW(mGame, MF_SEPARATOR, 0, nullptr);
            } else {
                AppendMenuW(mGame, MF_STRING, (UINT)(IDM_GAME_TOOL_BASE + i),
                            (zh ? it.labelZh : it.labelEn).c_str());
            }
        }
        AppendMenuW(mGame, MF_SEPARATOR, 0, nullptr);
    } else {
        AppendMenuW(mGame, MF_STRING | MF_DISABLED | MF_GRAYED, 0,
                    zh ? L"（等待检测游戏，或将 JSON 放入 adapters/ 目录）"
                       : L"(Waiting for game, or drop JSON in adapters/)");
    }
    AppendMenuW(mGame, MF_STRING, IDM_GAME_TOOL_RELOAD,
                zh ? L"重新检测并加载游戏工具" : L"Reload Game Adapter Tools");
    AppendMenuW(bar, MF_POPUP, (UINT_PTR)mGame, zh ? L"游戏工具(&G)" : L"&Game Tools");

    HMENU mSet = CreatePopupMenu();
    AppendMenuW(mSet, MF_STRING, IDM_OPEN_SETTINGS,
                zh ? L"快捷键与浮窗设置（支持按游戏独立自定义）...\tF12"
                   : L"Keybindings & HUD Settings (Per-Game Profiles)...\tF12");
    AppendMenuW(mSet, MF_STRING, IDM_TOGGLE_DISABLE_IME,
                zh ? L"防止卡中文输入法（预览窗自动禁用 IME）"
                   : L"Anti-IME Lock (Disable Chinese IME on Viewer)");
    AppendMenuW(mSet, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(mSet, MF_STRING, IDM_HUD_TL, zh ? L"浮窗显示在左上角" : L"HUD: Top-Left");
    AppendMenuW(mSet, MF_STRING, IDM_HUD_TR, zh ? L"浮窗显示在右上角" : L"HUD: Top-Right");
    AppendMenuW(mSet, MF_STRING, IDM_HUD_BL, zh ? L"浮窗显示在左下角" : L"HUD: Bottom-Left");
    AppendMenuW(mSet, MF_STRING, IDM_HUD_BR, zh ? L"浮窗显示在右下角" : L"HUD: Bottom-Right");
    AppendMenuW(mSet, MF_STRING, IDM_HUD_HIDDEN, zh ? L"隐藏快捷键浮窗" : L"HUD: Hidden");
    AppendMenuW(bar, MF_POPUP, (UINT_PTR)mSet, zh ? L"设置(&S)" : L"&Settings");

    HMENU mLang = CreatePopupMenu();
    AppendMenuW(mLang, MF_STRING, IDM_LANG_ZH, L"简体中文");
    AppendMenuW(mLang, MF_STRING, IDM_LANG_EN, L"English");
    AppendMenuW(bar, MF_POPUP, (UINT_PTR)mLang, zh ? L"语言(&L)" : L"&Language");

    return bar;
}

// ---------------- Native DPI-Aware Settings Dialog (HUD + Per-Game Keybindings) ----------------

enum SettingsCtrlId : int {
    IDC_SET_HUD_CORNER = 6001,
    IDC_SET_HUD_OPACITY = 6002,
    IDC_SET_PROFILE = 6003,
    IDC_SET_CREATE_GAME = 6004,
    IDC_SET_DELETE_GAME = 6005,
    IDC_SET_LIST = 6006,
    IDC_SET_REBIND = 6007,
    IDC_SET_BIND_LMB = 6008,
    IDC_SET_RESET = 6009,
    IDC_SET_STATUS = 6010,
    IDC_SET_SAVE_CLOSE = 6011,
};

struct SettingsDlgState {
    HWND hwnd = nullptr;
    HWND cbCorner = nullptr;
    HWND cbOpacity = nullptr;
    HWND cbProfile = nullptr;
    HWND btnCreateGame = nullptr;
    HWND btnDeleteGame = nullptr;
    HWND lbKeys = nullptr;
    HWND btnRebind = nullptr;
    HWND btnBindLmb = nullptr;
    HWND btnReset = nullptr;
    HWND lblStatus = nullptr;
    HWND btnSave = nullptr;
    HFONT hFont = nullptr;
    std::vector<std::string> profileKeys; // "" = global, else game exe stem
    int selectedProfileIdx = 0;
    bool capturingKey = false;
    int captureRow = -1;
};

SettingsDlgState g_setDlg;

KeyBindings& GetEditingBindings() {
    if (g_setDlg.selectedProfileIdx > 0 &&
        g_setDlg.selectedProfileIdx < (int)g_setDlg.profileKeys.size()) {
        const std::string& stem = g_setDlg.profileKeys[g_setDlg.selectedProfileIdx];
        auto it = g_app.gameKbs.find(stem);
        if (it != g_app.gameKbs.end()) return it->second;
    }
    return g_app.globalKb;
}

void RefreshSettingsList() {
    if (!g_setDlg.lbKeys) return;
    int prevSel = (int)SendMessageW(g_setDlg.lbKeys, LB_GETCURSEL, 0, 0);
    SendMessageW(g_setDlg.lbKeys, LB_RESETCONTENT, 0, 0);
    const bool zh = g_app.IsZh();
    const KeyBindings& ekb = GetEditingBindings();
    const auto& list = GetEditableBindings();
    for (size_t i = 0; i < list.size(); ++i) {
        std::wstring label = zh ? list[i].labelZh : list[i].labelEn;
        std::wstring keyStr = VkToDisplayName(ekb.*(list[i].member), zh);
        if (g_setDlg.capturingKey && (int)i == g_setDlg.captureRow) {
            keyStr = zh ? L"<请按下新按键...>" : L"<Press a key...>";
        }
        std::wstring row = label + L"   -->   [" + keyStr + L"]";
        SendMessageW(g_setDlg.lbKeys, LB_ADDSTRING, 0, reinterpret_cast<LPARAM>(row.c_str()));
    }
    if (prevSel >= 0 && prevSel < (int)list.size()) {
        SendMessageW(g_setDlg.lbKeys, LB_SETCURSEL, prevSel, 0);
    } else if (!list.empty()) {
        SendMessageW(g_setDlg.lbKeys, LB_SETCURSEL, 0, 0);
    }
}

void RefreshSettingsProfiles(const std::string& preferKey = "") {
    if (!g_setDlg.cbProfile) return;
    const bool zh = g_app.IsZh();
    std::string targetKey = preferKey;
    if (targetKey.empty() && g_setDlg.selectedProfileIdx >= 0 &&
        g_setDlg.selectedProfileIdx < (int)g_setDlg.profileKeys.size()) {
        targetKey = g_setDlg.profileKeys[g_setDlg.selectedProfileIdx];
    }

    SendMessageW(g_setDlg.cbProfile, CB_RESETCONTENT, 0, 0);
    g_setDlg.profileKeys.clear();
    g_setDlg.profileKeys.push_back("");
    SendMessageW(g_setDlg.cbProfile, CB_ADDSTRING, 0,
                 reinterpret_cast<LPARAM>(zh ? L"全局默认配置 (Global)" : L"Global Default"));

    std::vector<std::string> sortedGames;
    for (const auto& kv : g_app.gameKbs) sortedGames.push_back(kv.first);
    std::sort(sortedGames.begin(), sortedGames.end());
    for (const auto& stem : sortedGames) {
        g_setDlg.profileKeys.push_back(stem);
        std::wstring lbl = (zh ? L"游戏专属: " : L"Game: ") + Utf8ToWide(stem);
        if (stem == g_app.activeGameStem) {
            lbl += zh ? L" (当前运行)" : L" (Active)";
        }
        SendMessageW(g_setDlg.cbProfile, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(lbl.c_str()));
    }

    g_setDlg.selectedProfileIdx = 0;
    for (size_t i = 0; i < g_setDlg.profileKeys.size(); ++i) {
        if (g_setDlg.profileKeys[i] == targetKey) {
            g_setDlg.selectedProfileIdx = (int)i;
            break;
        }
    }
    SendMessageW(g_setDlg.cbProfile, CB_SETCURSEL, g_setDlg.selectedProfileIdx, 0);

    bool hasRunningGame = !g_app.activeGameStem.empty();
    bool runningGameExists = hasRunningGame && g_app.gameKbs.count(g_app.activeGameStem) > 0;
    EnableWindow(g_setDlg.btnCreateGame, hasRunningGame && !runningGameExists);
    EnableWindow(g_setDlg.btnDeleteGame, g_setDlg.selectedProfileIdx > 0);
    RefreshSettingsList();
}

void ApplyCapturedVk(int vk) {
    if (!g_setDlg.capturingKey || g_setDlg.captureRow < 0) return;
    const auto& list = GetEditableBindings();
    if (g_setDlg.captureRow < (int)list.size()) {
        KeyBindings& ekb = GetEditingBindings();
        ekb.*(list[g_setDlg.captureRow].member) = vk;
        g_app.ApplyActiveKeyBindings();
        g_app.SaveSettingsFile();
        const bool zh = g_app.IsZh();
        std::wstring msg = (zh ? L"已绑定: " : L"Bound: ") +
                           std::wstring(zh ? list[g_setDlg.captureRow].labelZh : list[g_setDlg.captureRow].labelEn) +
                           L" -> " + VkToDisplayName(vk, zh);
        SetWindowTextW(g_setDlg.lblStatus, msg.c_str());
    }
    g_setDlg.capturingKey = false;
    g_setDlg.captureRow = -1;
    RefreshSettingsList();
}

LRESULT CALLBACK SettingsWndProc(HWND h, UINT msg, WPARAM wParam, LPARAM lParam) {
    switch (msg) {
        case WM_KEYDOWN:
        case WM_SYSKEYDOWN: {
            if (g_setDlg.capturingKey) {
                int vk = (int)wParam;
                if (vk == VK_ESCAPE) {
                    g_setDlg.capturingKey = false;
                    g_setDlg.captureRow = -1;
                    SetWindowTextW(g_setDlg.lblStatus,
                                   g_app.IsZh() ? L"已取消改键。" : L"Rebind cancelled.");
                    RefreshSettingsList();
                    return 0;
                }
                if (vk == VK_LSHIFT || vk == VK_RSHIFT) vk = VK_SHIFT;
                if (vk == VK_LCONTROL || vk == VK_RCONTROL) vk = VK_CONTROL;
                if (vk == VK_LMENU || vk == VK_RMENU) vk = VK_MENU;
                ApplyCapturedVk(vk);
                return 0;
            }
            break;
        }
        case WM_MBUTTONDOWN:
            if (g_setDlg.capturingKey) { ApplyCapturedVk(VK_MBUTTON); return 0; }
            break;
        case WM_XBUTTONDOWN:
            if (g_setDlg.capturingKey) {
                WORD xb = GET_XBUTTON_WPARAM(wParam);
                ApplyCapturedVk(xb == XBUTTON1 ? VK_XBUTTON1 : VK_XBUTTON2);
                return 0;
            }
            break;
        case WM_COMMAND: {
            const int id = LOWORD(wParam);
            const int code = HIWORD(wParam);
            if (id == IDC_SET_HUD_CORNER && code == CBN_SELCHANGE) {
                int sel = (int)SendMessageW(g_setDlg.cbCorner, CB_GETCURSEL, 0, 0);
                if (sel >= 0 && sel <= 4) {
                    g_app.hudCorner = (HudCorner)sel;
                    g_app.hudDirty = true;
                    g_app.SaveSettingsFile();
                    g_app.SyncMenuChecks();
                }
                return 0;
            }
            if (id == IDC_SET_HUD_OPACITY && code == CBN_SELCHANGE) {
                int sel = (int)SendMessageW(g_setDlg.cbOpacity, CB_GETCURSEL, 0, 0);
                g_app.hudOpacity = (sel == 0) ? 140 : (sel == 2 ? 220 : 185);
                g_app.hudDirty = true;
                g_app.SaveSettingsFile();
                g_app.SyncMenuChecks();
                return 0;
            }
            if (id == IDC_SET_PROFILE && code == CBN_SELCHANGE) {
                g_setDlg.capturingKey = false;
                g_setDlg.captureRow = -1;
                g_setDlg.selectedProfileIdx = (int)SendMessageW(g_setDlg.cbProfile, CB_GETCURSEL, 0, 0);
                EnableWindow(g_setDlg.btnDeleteGame, g_setDlg.selectedProfileIdx > 0);
                RefreshSettingsList();
                return 0;
            }
            if (id == IDC_SET_CREATE_GAME) {
                if (!g_app.activeGameStem.empty()) {
                    g_app.gameKbs[g_app.activeGameStem] = g_app.globalKb;
                    g_app.ApplyActiveKeyBindings();
                    g_app.SaveSettingsFile();
                    RefreshSettingsProfiles(g_app.activeGameStem);
                    SetWindowTextW(g_setDlg.lblStatus,
                                   g_app.IsZh() ? L"已为当前游戏创建独立快捷键配置！"
                                                : L"Created dedicated keymap for current game!");
                }
                return 0;
            }
            if (id == IDC_SET_DELETE_GAME) {
                if (g_setDlg.selectedProfileIdx > 0 &&
                    g_setDlg.selectedProfileIdx < (int)g_setDlg.profileKeys.size()) {
                    std::string stem = g_setDlg.profileKeys[g_setDlg.selectedProfileIdx];
                    g_app.gameKbs.erase(stem);
                    g_app.ApplyActiveKeyBindings();
                    g_app.SaveSettingsFile();
                    RefreshSettingsProfiles("");
                    SetWindowTextW(g_setDlg.lblStatus,
                                   g_app.IsZh() ? L"已删除该游戏专属配置，回退至全局默认。"
                                                : L"Deleted per-game profile; reverted to Global.");
                }
                return 0;
            }
            if ((id == IDC_SET_REBIND) || (id == IDC_SET_LIST && code == LBN_DBLCLK)) {
                int sel = (int)SendMessageW(g_setDlg.lbKeys, LB_GETCURSEL, 0, 0);
                if (sel >= 0) {
                    g_setDlg.capturingKey = true;
                    g_setDlg.captureRow = sel;
                    SetWindowTextW(
                        g_setDlg.lblStatus,
                        g_app.IsZh()
                            ? L"正在等待按键：请按键盘任意键（或鼠标中键/侧键），点「绑定鼠标左键」可设为左键，按 Esc 取消"
                            : L"Listening: press any keyboard key or middle/side mouse button (or click Bind LMB), Esc to cancel");
                    RefreshSettingsList();
                    SetFocus(h);
                }
                return 0;
            }
            if (id == IDC_SET_BIND_LMB) {
                int sel = (int)SendMessageW(g_setDlg.lbKeys, LB_GETCURSEL, 0, 0);
                if (sel >= 0) {
                    g_setDlg.capturingKey = true;
                    g_setDlg.captureRow = sel;
                    ApplyCapturedVk(VK_LBUTTON);
                }
                return 0;
            }
            if (id == IDC_SET_RESET) {
                g_setDlg.capturingKey = false;
                g_setDlg.captureRow = -1;
                GetEditingBindings() = KeyBindings{};
                g_app.ApplyActiveKeyBindings();
                g_app.SaveSettingsFile();
                RefreshSettingsList();
                SetWindowTextW(g_setDlg.lblStatus,
                               g_app.IsZh() ? L"已恢复当前配置的默认快捷键。"
                                            : L"Reset current profile to default keybindings.");
                return 0;
            }
            if (id == IDC_SET_SAVE_CLOSE) {
                g_app.ApplyActiveKeyBindings();
                g_app.SaveSettingsFile();
                DestroyWindow(h);
                return 0;
            }
            break;
        }
        case WM_CLOSE:
            g_app.SaveSettingsFile();
            DestroyWindow(h);
            return 0;
        case WM_DESTROY:
            if (g_setDlg.hFont) {
                DeleteObject(g_setDlg.hFont);
                g_setDlg.hFont = nullptr;
            }
            g_setDlg.hwnd = nullptr;
            g_setDlg.capturingKey = false;
            g_setDlg.captureRow = -1;
            return 0;
        default:
            break;
    }
    return DefWindowProcW(h, msg, wParam, lParam);
}

void OpenSettingsDialog(HWND parent) {
    if (g_setDlg.hwnd && IsWindow(g_setDlg.hwnd)) {
        SetForegroundWindow(g_setDlg.hwnd);
        return;
    }

    static bool registered = false;
    HINSTANCE hInst = GetModuleHandleW(nullptr);
    if (!registered) {
        WNDCLASSW wc{};
        wc.lpfnWndProc = SettingsWndProc;
        wc.hInstance = hInst;
        wc.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
        wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
        wc.lpszClassName = L"XRBenchSettingsWindow";
        RegisterClassW(&wc);
        registered = true;
    }

    const bool zh = g_app.IsZh();
    const UINT dpi = GetWindowDpiSafe(parent);
    auto sc = [dpi](int px) { return MulDiv(px, (int)dpi, 96); };

    const int winW = sc(580);
    const int winH = sc(540);
    RECT pr{};
    GetWindowRect(parent, &pr);
    int wx = pr.left + ((pr.right - pr.left) - winW) / 2;
    int wy = pr.top + ((pr.bottom - pr.top) - winH) / 2;

    HWND dlg = CreateWindowExW(
        WS_EX_DLGMODALFRAME,
        L"XRBenchSettingsWindow",
        zh ? L"XRBench 设置 — 快捷键浮窗与分游戏键位" : L"XRBench Settings — HUD & Per-Game Keybindings",
        WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_VISIBLE,
        wx, wy, winW, winH,
        parent, nullptr, hInst, nullptr);
    if (!dlg) return;
    g_setDlg.hwnd = dlg;

    g_setDlg.hFont = CreateFontW(-MulDiv(10, (int)dpi, 72), 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
                                 DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                 CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei UI");
    auto setF = [](HWND c) { SendMessageW(c, WM_SETFONT, (WPARAM)g_setDlg.hFont, TRUE); };

    int y = sc(14);
    HWND l1 = CreateWindowW(L"STATIC", zh ? L"浮窗位置:" : L"HUD Corner:", WS_CHILD | WS_VISIBLE,
                            sc(14), y + sc(4), sc(74), sc(22), dlg, nullptr, hInst, nullptr);
    setF(l1);
    g_setDlg.cbCorner = CreateWindowW(L"COMBOBOX", nullptr, WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST,
                                      sc(92), y, sc(150), sc(180), dlg, (HMENU)IDC_SET_HUD_CORNER, hInst, nullptr);
    setF(g_setDlg.cbCorner);
    const wchar_t* cornersZh[5] = {L"隐藏", L"左上角", L"右上角", L"左下角", L"右下角"};
    const wchar_t* cornersEn[5] = {L"Hidden", L"Top-Left", L"Top-Right", L"Bottom-Left", L"Bottom-Right"};
    for (int i = 0; i < 5; ++i) {
        SendMessageW(g_setDlg.cbCorner, CB_ADDSTRING, 0, (LPARAM)(zh ? cornersZh[i] : cornersEn[i]));
    }
    SendMessageW(g_setDlg.cbCorner, CB_SETCURSEL, (int)g_app.hudCorner, 0);

    HWND l2 = CreateWindowW(L"STATIC", zh ? L"透明度:" : L"Opacity:", WS_CHILD | WS_VISIBLE,
                            sc(260), y + sc(4), sc(60), sc(22), dlg, nullptr, hInst, nullptr);
    setF(l2);
    g_setDlg.cbOpacity = CreateWindowW(L"COMBOBOX", nullptr, WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST,
                                       sc(324), y, sc(160), sc(140), dlg, (HMENU)IDC_SET_HUD_OPACITY, hInst, nullptr);
    setF(g_setDlg.cbOpacity);
    SendMessageW(g_setDlg.cbOpacity, CB_ADDSTRING, 0, (LPARAM)(zh ? L"浅半透 (55%)" : L"Light (55%)"));
    SendMessageW(g_setDlg.cbOpacity, CB_ADDSTRING, 0, (LPARAM)(zh ? L"标准半透 (72%)" : L"Medium (72%)"));
    SendMessageW(g_setDlg.cbOpacity, CB_ADDSTRING, 0, (LPARAM)(zh ? L"深半透 (86%)" : L"Strong (86%)"));
    int opIdx = (g_app.hudOpacity <= 155) ? 0 : (g_app.hudOpacity > 200 ? 2 : 1);
    SendMessageW(g_setDlg.cbOpacity, CB_SETCURSEL, opIdx, 0);

    y += sc(38);
    HWND l3 = CreateWindowW(L"STATIC", zh ? L"键位配置:" : L"Profile:", WS_CHILD | WS_VISIBLE,
                            sc(14), y + sc(4), sc(74), sc(22), dlg, nullptr, hInst, nullptr);
    setF(l3);
    g_setDlg.cbProfile = CreateWindowW(L"COMBOBOX", nullptr, WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST,
                                       sc(92), y, sc(230), sc(200), dlg, (HMENU)IDC_SET_PROFILE, hInst, nullptr);
    setF(g_setDlg.cbProfile);
    g_setDlg.btnCreateGame = CreateWindowW(L"BUTTON", zh ? L"新建当前游戏配置" : L"New For Game",
                                           WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                           sc(330), y, sc(124), sc(26), dlg, (HMENU)IDC_SET_CREATE_GAME, hInst, nullptr);
    setF(g_setDlg.btnCreateGame);
    g_setDlg.btnDeleteGame = CreateWindowW(L"BUTTON", zh ? L"删除专属" : L"Delete",
                                           WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                           sc(462), y, sc(88), sc(26), dlg, (HMENU)IDC_SET_DELETE_GAME, hInst, nullptr);
    setF(g_setDlg.btnDeleteGame);

    y += sc(36);
    g_setDlg.lbKeys = CreateWindowExW(WS_EX_CLIENTEDGE, L"LISTBOX", nullptr,
                                      WS_CHILD | WS_VISIBLE | WS_VSCROLL | LBS_NOTIFY | LBS_NOINTEGRALHEIGHT,
                                      sc(14), y, sc(536), sc(290), dlg, (HMENU)IDC_SET_LIST, hInst, nullptr);
    setF(g_setDlg.lbKeys);

    y += sc(300);
    g_setDlg.btnRebind = CreateWindowW(L"BUTTON", zh ? L"修改选中按键 (或双击)" : L"Rebind Selected",
                                       WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                       sc(14), y, sc(168), sc(30), dlg, (HMENU)IDC_SET_REBIND, hInst, nullptr);
    setF(g_setDlg.btnRebind);
    g_setDlg.btnBindLmb = CreateWindowW(L"BUTTON", zh ? L"绑定鼠标左键 (LMB)" : L"Bind Left Mouse",
                                        WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                        sc(190), y, sc(145), sc(30), dlg, (HMENU)IDC_SET_BIND_LMB, hInst, nullptr);
    setF(g_setDlg.btnBindLmb);
    g_setDlg.btnReset = CreateWindowW(L"BUTTON", zh ? L"恢复默认键位" : L"Reset Defaults",
                                      WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                      sc(343), y, sc(106), sc(30), dlg, (HMENU)IDC_SET_RESET, hInst, nullptr);
    setF(g_setDlg.btnReset);
    g_setDlg.btnSave = CreateWindowW(L"BUTTON", zh ? L"保存并关闭" : L"Save & Close",
                                     WS_CHILD | WS_VISIBLE | BS_DEFPUSHBUTTON,
                                     sc(457), y, sc(93), sc(30), dlg, (HMENU)IDC_SET_SAVE_CLOSE, hInst, nullptr);
    setF(g_setDlg.btnSave);

    y += sc(38);
    g_setDlg.lblStatus = CreateWindowW(
        L"STATIC",
        zh ? L"提示：双击列表项即可改键；不同游戏可建专属配置，检测到游戏时自动切换。"
           : L"Tip: Double-click any action to rebind. Per-game profiles auto-activate on game launch.",
        WS_CHILD | WS_VISIBLE, sc(14), y, sc(536), sc(42), dlg, (HMENU)IDC_SET_STATUS, hInst, nullptr);
    setF(g_setDlg.lblStatus);

    std::string initProf = (!g_app.activeGameStem.empty() && g_app.gameKbs.count(g_app.activeGameStem))
                               ? g_app.activeGameStem
                               : "";
    RefreshSettingsProfiles(initProf);
}

void RebuildMenuBar(HWND h) {
    HMENU oldMenu = GetMenu(h);
    HMENU newMenu = BuildMenuBar(g_app.lang);
    SetMenu(h, newMenu);
    if (oldMenu) DestroyMenu(oldMenu);
    DrawMenuBar(h);
    g_app.SyncMenuChecks();
}

void TryAutoLoadGameAdapter(bool forceReload = false) {
    if (!forceReload && g_app.adapterExplicit && g_app.adapter.loaded) return;
    if (!forceReload && g_app.hostPid != 0 && g_app.hostPid == g_app.adapterCheckedPid) return;
    if (g_app.hostPid == 0 && !forceReload) return;

    g_app.adapterCheckedPid = g_app.hostPid;
    std::wstring stemW = GetExeStemFromPid(g_app.hostPid);
    if (!stemW.empty()) {
        std::string stemUtf8 = WideToUtf8(stemW);
        if (stemUtf8 != g_app.activeGameStem) {
            g_app.activeGameStem = stemUtf8;
            g_app.ApplyActiveKeyBindings();
        }
    }
    std::wstring path;
    if (g_app.adapterExplicit && !g_app.adapter.sourcePath.empty()) {
        path = g_app.adapter.sourcePath;
    } else {
        path = FindAdapterPathForStem(stemW);
    }
    if (!path.empty() && LoadGameAdapterFile(path, g_app.adapter)) {
        RebuildMenuBar(g_app.hwnd);
        g_app.SetToast((g_app.IsZh() ? L"已加载游戏工具: " : L"Loaded adapter: ") +
                       (g_app.IsZh() ? g_app.adapter.gameNameZh : g_app.adapter.gameNameEn));
    }
}

void CheckHostGameAndAdapter(uint64_t nowMs) {
    if (nowMs - g_app.lastHostCheckMs < 250ull) return;
    g_app.lastHostCheckMs = nowMs;

    TryAutoLoadGameAdapter(false);

    if (g_app.gameParked && (!g_app.parkedHwnd || !IsWindow(g_app.parkedHwnd))) {
        g_app.gameParked = false;
        g_app.parkedHwnd = nullptr;
    }
    if (g_app.hostPid == 0) {
        g_app.hostGameMinimized = false;
        return;
    }

    HWND gh = (g_app.gameParked && g_app.parkedHwnd && IsWindow(g_app.parkedHwnd))
                  ? g_app.parkedHwnd
                  : FindHostGameWindow(g_app.hostPid, g_app.hwnd);
    if (!gh) {
        g_app.hostGameMinimized = false;
        return;
    }

    if (IsIconic(gh)) {
        if (g_app.autoPreventMinimize) {
            g_app.ParkHostGameOffscreen(gh);
        } else {
            g_app.hostGameMinimized = true;
        }
    } else {
        g_app.hostGameMinimized = false;
        const bool offscreen = IsWindowOffscreen(gh);
        if (offscreen && !g_app.gameParked) {
            // Detect externally parked window so F7/F8 can cleanly restore it on demand.
            g_app.gameParked = true;
            g_app.parkedHwnd = gh;
        }
    }

    if (g_app.hostGameMinimized != g_app.prevHostGameMinimized) {
        g_app.prevHostGameMinimized = g_app.hostGameMinimized;
        g_app.needSplashRepaint = true;
    }
}

LRESULT CALLBACK ViewerWndProc(HWND h, UINT msg, WPARAM wParam, LPARAM lParam) {
    switch (msg) {
        case WM_COMMAND: {
            const UINT cmd = LOWORD(wParam);
            if (cmd >= IDM_GAME_TOOL_BASE && cmd <= IDM_GAME_TOOL_MAX) {
                g_app.ExecuteGameTool((size_t)(cmd - IDM_GAME_TOOL_BASE));
                return 0;
            }
            switch (cmd) {
                case IDM_VIEW_LEFT: g_app.viewMode = ViewMode::LeftEye; break;
                case IDM_VIEW_BOTH: g_app.viewMode = ViewMode::BothEyes; break;
                case IDM_VIEW_RIGHT: g_app.viewMode = ViewMode::RightEye; break;
                case IDM_VIEW_DIFF: g_app.viewMode = ViewMode::StereoDiff; break;
                case IDM_VIEW_ANAGLYPH: g_app.viewMode = ViewMode::Anaglyph; break;
                case IDM_TOGGLE_KEEP_ASPECT:
                    g_app.keepAspectRatio = !g_app.keepAspectRatio;
                    g_app.hudDirty = true;
                    g_app.SaveSettingsFile();
                    break;
                case IDM_HUD_HIDDEN: g_app.hudCorner = HudCorner::Hidden; g_app.hudDirty = true; g_app.SaveSettingsFile(); break;
                case IDM_HUD_TL: g_app.hudCorner = HudCorner::TopLeft; g_app.hudDirty = true; g_app.SaveSettingsFile(); break;
                case IDM_HUD_TR: g_app.hudCorner = HudCorner::TopRight; g_app.hudDirty = true; g_app.SaveSettingsFile(); break;
                case IDM_HUD_BL: g_app.hudCorner = HudCorner::BottomLeft; g_app.hudDirty = true; g_app.SaveSettingsFile(); break;
                case IDM_HUD_BR: g_app.hudCorner = HudCorner::BottomRight; g_app.hudDirty = true; g_app.SaveSettingsFile(); break;
                case IDM_HUD_OPACITY_LOW: g_app.hudOpacity = 140; g_app.hudDirty = true; g_app.SaveSettingsFile(); break;
                case IDM_HUD_OPACITY_MED: g_app.hudOpacity = 185; g_app.hudDirty = true; g_app.SaveSettingsFile(); break;
                case IDM_HUD_OPACITY_HIGH: g_app.hudOpacity = 220; g_app.hudDirty = true; g_app.SaveSettingsFile(); break;
                case IDM_OPEN_SETTINGS: OpenSettingsDialog(h); break;
                case IDM_TOGGLE_DISABLE_IME:
                    g_app.disableImeOnViewer = !g_app.disableImeOnViewer;
                    g_app.ApplyImePolicy();
                    g_app.SaveSettingsFile();
                    break;
                case IDM_TOGGLE_TOPMOST:
                    g_app.topmost = !g_app.topmost;
                    SetWindowPos(h, g_app.topmost ? HWND_TOPMOST : HWND_NOTOPMOST,
                                 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE);
                    break;
                case IDM_MODE_GAMEPLAY: g_app.controlMode = ControlMode::GamePlay; g_app.hudDirty = true; break;
                case IDM_MODE_FREECAM: g_app.controlMode = ControlMode::FreeCam; g_app.hudDirty = true; break;
                case IDM_HAND_RIGHT: g_app.handMode = 0; break;
                case IDM_HAND_LEFT: g_app.handMode = 1; break;
                case IDM_HAND_BOTH: g_app.handMode = 2; break;
                case IDM_TOGGLE_GAMEPAD: g_app.gamepadEnabled = !g_app.gamepadEnabled; break;
                case IDM_TOGGLE_GP_MODE: g_app.gamepadControllerMode = !g_app.gamepadControllerMode; break;
                case IDM_RESET_ROLL: g_app.headRollDeg = 0.0f; break;
                case IDM_RESET_HEAD:
                    g_app.headX = 0.0f; g_app.headY = 1.65f; g_app.headZ = 0.0f;
                    g_app.headYawDeg = g_app.headPitchDeg = g_app.headRollDeg = 0.0f;
                    break;
                case IDM_RESET_CTRLS: g_app.ResetHands(); break;
                case IDM_POP_GAME: g_app.RestoreHostGame(true); break;
                case IDM_TOGGLE_PARK_GAME: g_app.ToggleParkHostGame(); break;
                case IDM_TOGGLE_AUTO_PREVENT_MIN:
                    g_app.autoPreventMinimize = !g_app.autoPreventMinimize;
                    break;
                case IDM_RELEASE_MOUSE: ClipCursor(nullptr); break;
                case IDM_GAME_TOOL_RELOAD: TryAutoLoadGameAdapter(true); break;
                case IDM_LANG_ZH:
                    g_app.lang = UiLang::Zh;
                    g_app.hudDirty = true;
                    RebuildMenuBar(h);
                    g_app.needSplashRepaint = true;
                    g_app.UpdateTitle();
                    break;
                case IDM_LANG_EN:
                    g_app.lang = UiLang::En;
                    g_app.hudDirty = true;
                    RebuildMenuBar(h);
                    g_app.needSplashRepaint = true;
                    g_app.UpdateTitle();
                    break;
            }
            g_app.SyncMenuChecks();
            return 0;
        }
        case WM_LBUTTONDOWN:
            if (g_app.controlMode == ControlMode::GamePlay) {
                g_app.lmbHeld = true;
            }
            return 0;
        case WM_LBUTTONUP:
            g_app.lmbHeld = false;
            return 0;
        case WM_MBUTTONDOWN:
            g_app.mmbHeld = true;
            return 0;
        case WM_MBUTTONUP:
            g_app.mmbHeld = false;
            return 0;
        case WM_XBUTTONDOWN: {
            WORD xb = GET_XBUTTON_WPARAM(wParam);
            if (xb == XBUTTON1) g_app.xb1Held = true;
            if (xb == XBUTTON2) g_app.xb2Held = true;
            return TRUE;
        }
        case WM_XBUTTONUP: {
            WORD xb = GET_XBUTTON_WPARAM(wParam);
            if (xb == XBUTTON1) g_app.xb1Held = false;
            if (xb == XBUTTON2) g_app.xb2Held = false;
            return TRUE;
        }
        case WM_SETFOCUS:
            g_app.ApplyImePolicy();
            g_app.hudDirty = true;
            return 0;
        case WM_INPUTLANGCHANGE:
            g_app.ApplyImePolicy();
            return 0;
        case WM_IME_SETCONTEXT:
            if (g_app.disableImeOnViewer) {
                lParam &= ~ISC_SHOWUIALL;
            }
            return DefWindowProcW(h, msg, wParam, lParam);
        case WM_IME_STARTCOMPOSITION:
            if (g_app.disableImeOnViewer) {
                return 0;
            }
            return DefWindowProcW(h, msg, wParam, lParam);
        case WM_KILLFOCUS:
            g_app.lmbHeld = false;
            g_app.mmbHeld = false;
            g_app.xb1Held = false;
            g_app.xb2Held = false;
            g_app.hudDirty = true;
            return 0;
        case WM_RBUTTONDOWN:
            g_app.rmbDragging = true;
            g_app.lastMouse.x = GET_X_LPARAM(lParam);
            g_app.lastMouse.y = GET_Y_LPARAM(lParam);
            SetCapture(h);
            return 0;
        case WM_RBUTTONUP:
            g_app.rmbDragging = false;
            ReleaseCapture();
            return 0;
        case WM_MOUSEMOVE:
            if (g_app.rmbDragging) {
                int x = GET_X_LPARAM(lParam);
                int y = GET_Y_LPARAM(lParam);
                int dx = x - g_app.lastMouse.x;
                int dy = y - g_app.lastMouse.y;
                g_app.lastMouse.x = x;
                g_app.lastMouse.y = y;
                g_app.headYawDeg = WrapDeg(g_app.headYawDeg - dx * 0.22f);
                g_app.headPitchDeg = std::clamp(g_app.headPitchDeg - dy * 0.22f, -89.0f, 89.0f);
            }
            return 0;
        case WM_PAINT: {
            PAINTSTRUCT ps{};
            HDC phdc = BeginPaint(h, &ps);
            RECT cr{};
            if (phdc && g_app.backValid && g_app.backDC && GetClientRect(h, &cr) &&
                cr.right == g_app.backW && cr.bottom == g_app.backH) {
                BitBlt(phdc, 0, 0, cr.right, cr.bottom, g_app.backDC, 0, 0, SRCCOPY);
            } else {
                g_app.needSplashRepaint = true;
                g_app.lastRenderedSeq = -1;
            }
            EndPaint(h, &ps);
            return 0;
        }
        case WM_DPICHANGED: {
            const RECT* suggested = reinterpret_cast<const RECT*>(lParam);
            if (suggested) {
                SetWindowPos(
                    h, nullptr,
                    suggested->left, suggested->top,
                    suggested->right - suggested->left, suggested->bottom - suggested->top,
                    SWP_NOZORDER | SWP_NOACTIVATE);
            }
            g_app.needSplashRepaint = true;
            g_app.lastRenderedSeq = -1;
            return 0;
        }
        case WM_ERASEBKGND:
            return 1;
        case WM_DESTROY:
            g_app.ReleaseBackbuffer();
            g_app.RestoreHostGame(false);
            PostQuitMessage(0);
            return 0;
        default:
            return DefWindowProcW(h, msg, wParam, lParam);
    }
}

} // namespace

int main(int argc, char** argv) {
    EnablePerMonitorDpiV2();
    g_app.lang = DetectDefaultLang();
    std::string keymapPath;
    std::string adapterPath;
    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if ((arg == "--keymap" || arg == "-k") && i + 1 < argc) {
            keymapPath = argv[++i];
        } else if (arg == "--adapter" && i + 1 < argc) {
            adapterPath = argv[++i];
        } else if (arg == "--lang" && i + 1 < argc) {
            std::string l = argv[++i];
            for (char& c : l) c = (char)tolower((unsigned char)c);
            if (l.rfind("zh", 0) == 0 || l == "cn") g_app.lang = UiLang::Zh;
            else if (l.rfind("en", 0) == 0) g_app.lang = UiLang::En;
        } else if (arg == "--both" || arg == "--sbs") {
            g_app.viewMode = ViewMode::BothEyes;
        } else if (arg == "--left") {
            g_app.viewMode = ViewMode::LeftEye;
        } else if (arg == "--diff") {
            g_app.viewMode = ViewMode::StereoDiff;
        } else if (arg == "--freecam") {
            g_app.controlMode = ControlMode::FreeCam;
        } else if (arg == "--no-gamepad") {
            g_app.gamepadEnabled = false;
        } else if (arg == "--no-auto-unminimize") {
            g_app.autoPreventMinimize = false;
        } else if (arg == "--topmost") {
            g_app.topmost = true;
        }
    }
    g_app.LoadSettingsFile();
    if (!keymapPath.empty()) {
        LoadKeymapFile(keymapPath, g_app.globalKb, g_app.sp);
        g_app.ApplyActiveKeyBindings();
    }
    if (!adapterPath.empty()) {
        if (LoadGameAdapterFile(Utf8ToWide(adapterPath), g_app.adapter)) {
            g_app.adapterExplicit = true;
        }
    }

    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = ViewerWndProc;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = L"XRBenchStandaloneViewer";
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
    wc.hIcon = reinterpret_cast<HICON>(LoadImageW(wc.hInstance, MAKEINTRESOURCEW(101), IMAGE_ICON, 48, 48, LR_DEFAULTCOLOR));
    wc.hIconSm = reinterpret_cast<HICON>(LoadImageW(wc.hInstance, MAKEINTRESOURCEW(101), IMAGE_ICON, 16, 16, LR_DEFAULTCOLOR));
    RegisterClassExW(&wc);

    RECT rc{0, 0, 1280, 720};
    AdjustWindowRect(&rc, WS_OVERLAPPEDWINDOW, TRUE);
    g_app.hwnd = CreateWindowExW(
        g_app.topmost ? WS_EX_TOPMOST : 0,
        wc.lpszClassName,
        g_app.IsZh() ? L"XRBench 独立预览器" : L"XRBench Standalone Viewer",
        WS_OVERLAPPEDWINDOW | WS_VISIBLE,
        CW_USEDEFAULT, CW_USEDEFAULT,
        rc.right - rc.left, rc.bottom - rc.top,
        nullptr, BuildMenuBar(g_app.lang), wc.hInstance, nullptr);
    if (!g_app.hwnd) return 1;

    g_app.ApplyImePolicy();
    g_app.InitShm();
    g_app.UpdateTitle();

    LARGE_INTEGER freq{}, lastTick{};
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&lastTick);
    uint64_t lastTitleMs = 0;

    MSG msg{};
    bool running = true;
    while (running) {
        while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
            if (msg.message == WM_QUIT) {
                running = false;
                break;
            }
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        if (!running) break;

        LARGE_INTEGER now{};
        QueryPerformanceCounter(&now);
        float dt = (float)((double)(now.QuadPart - lastTick.QuadPart) / (double)freq.QuadPart);
        lastTick = now;
        dt = std::clamp(dt, 0.001f, 0.1f);

        uint64_t nowMs = GetTickCount64();
        CheckHostGameAndAdapter(nowMs);
        g_app.UpdateInput(dt);

        RECT cr{};
        if (GetClientRect(g_app.hwnd, &cr) && cr.right > 0 && cr.bottom > 0) {
            HDC hdc = GetDC(g_app.hwnd);
            if (hdc) {
                g_app.PullAndRender(hdc, cr.right, cr.bottom);
                ReleaseDC(g_app.hwnd, hdc);
            }
        }

        if (nowMs - lastTitleMs >= 200ull) {
            lastTitleMs = nowMs;
            g_app.UpdateTitle();
        }
        Sleep(10);
    }

    g_app.RestoreHostGame(false);
    g_app.PublishInput(true);
    return 0;
}
