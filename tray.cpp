// Screen Marker - the Screen Paint tray helper.
//
// Sits in the tray, does nothing until you press the hotkey, and stays tiny
// (a couple of MB, no timer, no polling loop beyond the message queue).
//
// Tray menu: open the drawing layer, enable/disable the hotkey, change the
// shortcut to any combination, exit.
//
// Build: see install_tray.py  (g++ -Os -static -s -mwindows)

#define UNICODE
#define _UNICODE
#include <windows.h>
#include <shlobj.h>
#include <string>

#define HOTKEY_ID        0xB001
#define WM_TRAY_CALLBACK (WM_APP + 1)
#define IDM_OPEN         1001
#define IDM_TOGGLE       1002
#define IDM_CHANGE       1003
#define IDM_RELOAD       1004
#define IDM_EXIT         1005

static const wchar_t* WINDOW_CLASS = L"ScreenMarkerWnd";
static const wchar_t* CAPTURE_CLASS = L"ScreenPaintCaptureWnd";
static const wchar_t* APP_TITLE = L"Screen Marker";
static const wchar_t* PIPE_NAME = L"\\\\.\\pipe\\screen-paint-overlay";

struct Config {
    bool enabled = true;
    UINT mods = MOD_CONTROL | MOD_SHIFT;
    UINT vk = 'P';
    std::wstring pythonw;
    std::wstring appPath;
    std::wstring iconPath;
    std::wstring iniPath;
};

static Config g_cfg;
static HWND g_hwnd = nullptr;
static HICON g_icon = nullptr;
static HICON g_iconSmall = nullptr;
static bool g_hotkeyRegistered = false;
static UINT g_taskbarCreated = 0;
static HWND g_capture = nullptr;

// ---------------------------------------------------------------- utilities
static std::wstring ExeDir() {
    wchar_t buf[MAX_PATH];
    GetModuleFileNameW(nullptr, buf, MAX_PATH);
    std::wstring path(buf);
    size_t slash = path.find_last_of(L"\\/");
    return slash == std::wstring::npos ? L"." : path.substr(0, slash);
}

static std::wstring Join(const std::wstring& a, const wchar_t* b) {
    if (a.empty()) return b;
    wchar_t last = a.back();
    return a + ((last == L'\\' || last == L'/') ? L"" : L"\\") + b;
}

// Action log: a line per tray/hotkey event, nothing while idle. Cheap, and it
// means "the hotkey did nothing" can be diagnosed instead of guessed at.
static void Log(const std::wstring& message) {
    std::wstring path = Join(ExeDir(), L"screen-marker.log");
    HANDLE file = CreateFileW(path.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ, nullptr,
                              OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return;

    SYSTEMTIME st;
    GetLocalTime(&st);
    wchar_t stamp[32];
    wsprintfW(stamp, L"%04u-%02u-%02u %02u:%02u:%02u ",
              st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond);
    std::wstring text = std::wstring(stamp) + message + L"\r\n";

    int needed = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), (int)text.size(),
                                     nullptr, 0, nullptr, nullptr);
    if (needed > 0) {
        std::string utf8(needed, '\0');
        WideCharToMultiByte(CP_UTF8, 0, text.c_str(), (int)text.size(),
                            &utf8[0], needed, nullptr, nullptr);
        DWORD written = 0;
        WriteFile(file, utf8.data(), (DWORD)utf8.size(), &written, nullptr);
    }
    CloseHandle(file);
}

// Keep the action log from growing forever: it only ever holds a few lines,
// so anything large is stale and gets dropped at startup.
static void TrimLog() {
    std::wstring path = Join(ExeDir(), L"screen-marker.log");
    WIN32_FILE_ATTRIBUTE_DATA data;
    if (GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &data)) {
        ULARGE_INTEGER size;
        size.LowPart = data.nFileSizeLow;
        size.HighPart = data.nFileSizeHigh;
        if (size.QuadPart > 64 * 1024) DeleteFileW(path.c_str());
    }
}

static std::wstring ReadStr(const wchar_t* key, const wchar_t* fallback) {
    wchar_t buf[MAX_PATH * 2];
    GetPrivateProfileStringW(L"screenpaint", key, fallback, buf, MAX_PATH * 2,
                             g_cfg.iniPath.c_str());
    return std::wstring(buf);
}

static void WriteStr(const wchar_t* key, const std::wstring& value) {
    WritePrivateProfileStringW(L"screenpaint", key, value.c_str(), g_cfg.iniPath.c_str());
}

static std::wstring KeyName(UINT mods, UINT vk) {
    std::wstring name;
    if (mods & MOD_CONTROL) name += L"Ctrl+";
    if (mods & MOD_SHIFT) name += L"Shift+";
    if (mods & MOD_ALT) name += L"Alt+";
    if (mods & MOD_WIN) name += L"Win+";

    UINT scan = MapVirtualKeyW(vk, MAPVK_VK_TO_VSC);
    wchar_t buf[64] = {0};
    LONG lparam = (LONG)(scan << 16);
    if (vk == VK_LEFT || vk == VK_RIGHT || vk == VK_UP || vk == VK_DOWN ||
        vk == VK_HOME || vk == VK_END || vk == VK_PRIOR || vk == VK_NEXT ||
        vk == VK_INSERT || vk == VK_DELETE || vk == VK_DIVIDE || vk == VK_RCONTROL ||
        vk == VK_RMENU || vk == VK_NUMLOCK || vk == VK_SNAPSHOT) {
        lparam |= (1 << 24);
    }
    if (GetKeyNameTextW(lparam, buf, 64) > 0) {
        name += buf;
        return name;
    }

    if ((vk >= 'A' && vk <= 'Z') || (vk >= '0' && vk <= '9')) {
        name += (wchar_t)vk;
        return name;
    }
    wchar_t fallback[32];
    wsprintfW(fallback, L"VK%u", vk);
    name += fallback;
    return name;
}

static std::wstring HotkeyLabel() {
    if (!g_cfg.enabled) return L"Hotkey disabled";
    return KeyName(g_cfg.mods, g_cfg.vk);
}

// ------------------------------------------------------------------- config
static void LoadConfig() {
    g_cfg.iniPath = Join(ExeDir(), L"settings.ini");

    g_cfg.enabled = GetPrivateProfileIntW(L"screenpaint", L"enabled", 1,
                                          g_cfg.iniPath.c_str()) != 0;
    g_cfg.mods = (UINT)GetPrivateProfileIntW(L"screenpaint", L"hotkey_mods",
                                             MOD_CONTROL | MOD_SHIFT,
                                             g_cfg.iniPath.c_str());
    g_cfg.vk = (UINT)GetPrivateProfileIntW(L"screenpaint", L"hotkey_vk", 'P',
                                           g_cfg.iniPath.c_str());

    g_cfg.pythonw = ReadStr(L"pythonw", L"");
    g_cfg.appPath = ReadStr(L"app", L"");
    g_cfg.iconPath = ReadStr(L"icon", L"");

    if (g_cfg.pythonw.empty()) g_cfg.pythonw = L"pythonw.exe";
    if (g_cfg.appPath.empty()) g_cfg.appPath = Join(ExeDir(), L"app.py");
    if (g_cfg.iconPath.empty()) g_cfg.iconPath = Join(ExeDir(), L"screen-paint.ico");
}

static void SaveConfig() {
    WriteStr(L"hotkey_mods", std::to_wstring(g_cfg.mods));
    WriteStr(L"hotkey_vk", std::to_wstring(g_cfg.vk));
    WriteStr(L"enabled", g_cfg.enabled ? L"1" : L"0");
}

// --------------------------------------------------------------------- tray
static void AddTrayIcon() {
    NOTIFYICONDATAW nid = {0};
    nid.cbSize = sizeof(nid);
    nid.hWnd = g_hwnd;
    nid.uID = 1;
    nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP;
    nid.uCallbackMessage = WM_TRAY_CALLBACK;
    nid.hIcon = g_iconSmall ? g_iconSmall : g_icon;
    wsprintfW(nid.szTip, L"Screen Marker - %s", HotkeyLabel().c_str());
    Shell_NotifyIconW(NIM_ADD, &nid);
}

static void UpdateTrayIcon() {
    NOTIFYICONDATAW nid = {0};
    nid.cbSize = sizeof(nid);
    nid.hWnd = g_hwnd;
    nid.uID = 1;
    nid.uFlags = NIF_TIP;
    wsprintfW(nid.szTip, L"Screen Marker - %s", HotkeyLabel().c_str());
    Shell_NotifyIconW(NIM_MODIFY, &nid);
}

// -------------------------------------------------------------- app control
static bool PipeSurface() {
    HANDLE pipe = CreateFileW(PIPE_NAME, GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                              OPEN_EXISTING, 0, nullptr);
    if (pipe == INVALID_HANDLE_VALUE) return false;
    DWORD written = 0;
    WriteFile(pipe, "show", 4, &written, nullptr);
    FlushFileBuffers(pipe);
    CloseHandle(pipe);
    return true;
}

static void LaunchApp() {
    // Two passes: if the app exits within a moment of starting (for example it
    // handed its "show" request to an instance that was already closing), check
    // the pipe again and start a fresh copy instead of leaving you with nothing.
    for (int attempt = 0; attempt < 2; ++attempt) {
        if (PipeSurface()) {   // already running: it surfaced its palette
            Log(L"open: app already running, palette surfaced");
            return;
        }

        std::wstring cmd = L"\"" + g_cfg.pythonw + L"\" \"" + g_cfg.appPath + L"\"";
        STARTUPINFOW si = {0};
        si.cb = sizeof(si);
        PROCESS_INFORMATION pi = {0};

        if (!CreateProcessW(nullptr, &cmd[0], nullptr, nullptr, FALSE,
                            CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
                            nullptr, ExeDir().c_str(), &si, &pi)) {
            wchar_t buffer[128];
            wsprintfW(buffer, L"open: CreateProcess failed, error %lu", GetLastError());
            Log(buffer);
            MessageBoxW(nullptr, L"Could not start Screen Paint.\n\nCheck pythonw path in settings.ini.",
                        APP_TITLE, MB_ICONWARNING);
            return;
        }

        DWORD waited = WaitForSingleObject(pi.hProcess, 900);
        DWORD code = 0;
        GetExitCodeProcess(pi.hProcess, &code);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);

        if (waited != WAIT_OBJECT_0) {
            Log(L"open: started the drawing layer");
            return;
        }

        wchar_t buffer[160];
        wsprintfW(buffer, L"open: app exited early (code %lu), attempt %d", code, attempt + 1);
        Log(buffer);
    }
    Log(L"open: giving up after two attempts");
}

// ------------------------------------------------------------------ hotkeys
static UINT g_activeMods = 0;   // the combo Windows has actually accepted
static UINT g_activeVk = 0;

static void ApplyHotkey() {
    if (g_hotkeyRegistered) {
        UnregisterHotKey(g_hwnd, HOTKEY_ID);
        g_hotkeyRegistered = false;
    }
    if (!g_cfg.enabled) {
        UpdateTrayIcon();
        return;
    }
    if (RegisterHotKey(g_hwnd, HOTKEY_ID, g_cfg.mods | MOD_NOREPEAT, g_cfg.vk)) {
        g_hotkeyRegistered = true;
        g_activeMods = g_cfg.mods;
        g_activeVk = g_cfg.vk;
        Log(L"hotkey registered: " + KeyName(g_cfg.mods, g_cfg.vk));
    } else {
        DWORD error = GetLastError();
        wchar_t buffer[120];
        wsprintfW(buffer, L"hotkey register failed: %s (error %lu)",
                  KeyName(g_cfg.mods, g_cfg.vk).c_str(), error);
        Log(buffer);

        // Never leave the user without a working shortcut: restore the previous one.
        bool restored = false;
        if (g_activeVk && (g_activeMods != g_cfg.mods || g_activeVk != g_cfg.vk) &&
            RegisterHotKey(g_hwnd, HOTKEY_ID, g_activeMods | MOD_NOREPEAT, g_activeVk)) {
            g_hotkeyRegistered = true;
            restored = true;
            g_cfg.mods = g_activeMods;
            g_cfg.vk = g_activeVk;
            SaveConfig();
            Log(L"hotkey reverted to " + KeyName(g_cfg.mods, g_cfg.vk));
        }

        std::wstring text =
            L"That combination is already used by Windows or another app.\n"
            L"Pick a different shortcut.";
        if (restored) text += L"\n\nKept the previous shortcut: " + KeyName(g_cfg.mods, g_cfg.vk);
        MessageBoxW(nullptr, text.c_str(), APP_TITLE, MB_ICONWARNING);
    }
    UpdateTrayIcon();
}


// ------------------------------------------------------- shortcut capture UI
static void FinishCapture(bool accepted) {
    if (!g_capture) return;
    HWND wnd = g_capture;
    g_capture = nullptr;
    DestroyWindow(wnd);
    if (accepted) ApplyHotkey();
}

static LRESULT CALLBACK CaptureProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    switch (msg) {
        case WM_PAINT: {
            PAINTSTRUCT ps;
            HDC dc = BeginPaint(hwnd, &ps);
            RECT rc;
            GetClientRect(hwnd, &rc);
            HBRUSH bg = CreateSolidBrush(RGB(24, 24, 27));
            FillRect(dc, &rc, bg);
            DeleteObject(bg);
            SetBkMode(dc, TRANSPARENT);
            SetTextColor(dc, RGB(236, 236, 240));
            HFONT font = CreateFontW(-19, 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE,
                                     DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                     CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
            HGDIOBJ old = SelectObject(dc, font);
            const wchar_t* key = (const wchar_t*)GetWindowLongPtrW(hwnd, GWLP_USERDATA);
            std::wstring text = key && *key ? std::wstring(key) : L"Press the new shortcut";
            RECT line = rc;
            line.top += 26;
            DrawTextW(dc, text.c_str(), -1, &line, DT_CENTER | DT_SINGLELINE);
            SelectObject(dc, old);
            DeleteObject(font);

            SetTextColor(dc, RGB(140, 140, 148));
            HFONT small = CreateFontW(-12, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
                                      DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                      CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
            old = SelectObject(dc, small);
            RECT hint = rc;
            hint.top += 62;
            DrawTextW(dc, L"Hold Ctrl, Alt, Shift or Win and press a key    |    Esc cancels",
                      -1, &hint, DT_CENTER | DT_SINGLELINE);
            SelectObject(dc, old);
            DeleteObject(small);
            EndPaint(hwnd, &ps);
            return 0;
        }
        case WM_KEYDOWN:
        case WM_SYSKEYDOWN: {
            UINT vk = (UINT)wParam;
            if (vk == VK_ESCAPE) {
                FinishCapture(false);
                return 0;
            }
            bool modifierOnly = vk == VK_CONTROL || vk == VK_SHIFT || vk == VK_MENU ||
                                vk == VK_LWIN || vk == VK_RWIN || vk == VK_APPS;
            // Ask for the global key state: it is right even when the modifier
            // is pressed and released quickly, and for keys sent by other tools.
            UINT mods = 0;
            if (GetAsyncKeyState(VK_CONTROL) & 0x8000) mods |= MOD_CONTROL;
            if (GetAsyncKeyState(VK_SHIFT) & 0x8000) mods |= MOD_SHIFT;
            if (GetAsyncKeyState(VK_MENU) & 0x8000) mods |= MOD_ALT;
            if ((GetAsyncKeyState(VK_LWIN) | GetAsyncKeyState(VK_RWIN)) & 0x8000) mods |= MOD_WIN;

            if (modifierOnly) {
                std::wstring preview = KeyName(mods, 0);
                SetWindowTextW(hwnd, preview.c_str());
                return 0;
            }
            bool functionKey = vk >= VK_F1 && vk <= VK_F24;
            if (mods == 0 && !functionKey) {
                SetWindowTextW(hwnd, L"Add Ctrl, Alt or Shift to that key");
                InvalidateRect(hwnd, nullptr, TRUE);
                UpdateWindow(hwnd);
                return 0;
            }
            // these are the app's own shortcuts; taking one would break drawing
            bool usedInsideApp = mods == (MOD_CONTROL | MOD_ALT) &&
                                 (vk == 'D' || vk == 'Z' || vk == 'C' || vk == 'P' || vk == 'X');
            if (usedInsideApp) {
                SetWindowTextW(hwnd, L"Used inside Screen Paint - pick another");
                InvalidateRect(hwnd, nullptr, TRUE);
                UpdateWindow(hwnd);
                return 0;
            }
            g_cfg.mods = mods;
            g_cfg.vk = vk;
            g_cfg.enabled = true;
            SaveConfig();
            Log(L"hotkey changed to " + KeyName(mods, vk));
            FinishCapture(true);
            return 0;
        }
        case WM_CLOSE:
            FinishCapture(false);
            return 0;
        default:
            return DefWindowProcW(hwnd, msg, wParam, lParam);
    }
}

static void OpenCaptureWindow() {
    if (g_capture) {
        SetForegroundWindow(g_capture);
        return;
    }
    RECT work;
    SystemParametersInfoW(SPI_GETWORKAREA, 0, &work, 0);
    const int w = 460, h = 140;
    int x = work.left + ((work.right - work.left) - w) / 2;
    int y = work.top + ((work.bottom - work.top) - h) / 2;

    g_capture = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW, CAPTURE_CLASS,
                                L"Press the new shortcut",
                                WS_POPUP | WS_BORDER | WS_CAPTION | WS_SYSMENU,
                                x, y, w, h, nullptr, nullptr, nullptr, nullptr);
    if (!g_capture) return;
    ShowWindow(g_capture, SW_SHOW);
    SetForegroundWindow(g_capture);
    SetFocus(g_capture);
}

// --------------------------------------------------------------------- menu
static void ShowTrayMenu() {
    HMENU menu = CreatePopupMenu();
    std::wstring open = L"Open drawing   (" + HotkeyLabel() + L")";
    AppendMenuW(menu, MF_STRING, IDM_OPEN, open.c_str());
    AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(menu, MF_STRING | (g_cfg.enabled ? MF_CHECKED : MF_UNCHECKED), IDM_TOGGLE,
                L"Hotkey enabled");
    AppendMenuW(menu, MF_STRING, IDM_CHANGE, L"Change shortcut...");
    AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(menu, MF_STRING, IDM_EXIT, L"Exit");

    POINT pt;
    GetCursorPos(&pt);
    SetForegroundWindow(g_hwnd);
    TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN, pt.x, pt.y, 0, g_hwnd, nullptr);
    DestroyMenu(menu);
}

// ------------------------------------------------------------------ handlers
static LRESULT CALLBACK TrayProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    if (msg == g_taskbarCreated && g_taskbarCreated != 0) {
        AddTrayIcon();
        return 0;
    }
    switch (msg) {
        case WM_TRAY_CALLBACK:
            if (LOWORD(lParam) == WM_RBUTTONUP || LOWORD(lParam) == WM_CONTEXTMENU) {
                ShowTrayMenu();
            } else if (LOWORD(lParam) == WM_LBUTTONDBLCLK) {
                LaunchApp();
            }
            return 0;
        case WM_HOTKEY:
            if ((int)wParam == HOTKEY_ID) LaunchApp();
            return 0;
        case WM_COMMAND:
            switch (LOWORD(wParam)) {
                case IDM_OPEN: LaunchApp(); break;
                case IDM_TOGGLE:
                    g_cfg.enabled = !g_cfg.enabled;
                    SaveConfig();
                    ApplyHotkey();
                    UpdateTrayIcon();
                    Log(g_cfg.enabled ? L"hotkey enabled" : L"hotkey disabled");
                    break;
                case IDM_CHANGE: OpenCaptureWindow(); break;
                case IDM_EXIT: DestroyWindow(hwnd); break;
                default: break;
            }
            return 0;
        case WM_DESTROY: {
            if (g_hotkeyRegistered) UnregisterHotKey(hwnd, HOTKEY_ID);
            NOTIFYICONDATAW nid = {0};
            nid.cbSize = sizeof(nid);
            nid.hWnd = hwnd;
            nid.uID = 1;
            Shell_NotifyIconW(NIM_DELETE, &nid);
            Log(L"tray helper exiting");
            PostQuitMessage(0);
            return 0;
        }
        default:
            return DefWindowProcW(hwnd, msg, wParam, lParam);
    }
}

// --------------------------------------------------------------------- main
int WINAPI wWinMain(HINSTANCE inst, HINSTANCE, PWSTR, int) {
    // one tray helper only
    HANDLE mutex = CreateMutexW(nullptr, TRUE, L"ScreenMarkerMutex");
    if (mutex && GetLastError() == ERROR_ALREADY_EXISTS) {
        // bring the existing instance's menu forward is not possible; just exit
        return 0;
    }

    LoadConfig();
    TrimLog();

    CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);

    WNDCLASSEXW wc = {0};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = TrayProc;
    wc.hInstance = inst;
    wc.lpszClassName = WINDOW_CLASS;
    RegisterClassExW(&wc);

    WNDCLASSEXW cc = {0};
    cc.cbSize = sizeof(cc);
    cc.lpfnWndProc = CaptureProc;
    cc.hInstance = inst;
    cc.lpszClassName = CAPTURE_CLASS;
    cc.hCursor = LoadCursor(nullptr, IDC_ARROW);
    cc.hbrBackground = CreateSolidBrush(RGB(24, 24, 27));
    RegisterClassExW(&cc);

    g_hwnd = CreateWindowExW(0, WINDOW_CLASS, L"Screen Marker", 0,
                             0, 0, 0, 0, HWND_MESSAGE, nullptr, inst, nullptr);
    if (!g_hwnd) return 1;

    g_taskbarCreated = RegisterWindowMessageW(L"TaskbarCreated");

    g_icon = (HICON)LoadImageW(nullptr, g_cfg.iconPath.c_str(), IMAGE_ICON, 32, 32,
                               LR_LOADFROMFILE);
    g_iconSmall = (HICON)LoadImageW(nullptr, g_cfg.iconPath.c_str(), IMAGE_ICON, 16, 16,
                                    LR_LOADFROMFILE);
    if (!g_icon) g_icon = LoadIcon(nullptr, IDI_APPLICATION);
    if (!g_iconSmall) g_iconSmall = g_icon;

    AddTrayIcon();
    ApplyHotkey();
    Log(L"tray helper started - hotkey " + HotkeyLabel() +
        (g_cfg.enabled ? L" (enabled)" : L" (disabled)"));

    MSG msg;
    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    if (mutex) CloseHandle(mutex);
    return 0;
}
