#include "host/editor.h"
#include <windows.h>
#include <algorithm>
#include <vector>
#include "host/util.h"

namespace mq::host {
namespace {

class Win;
std::vector<Win*> gWindows;

UINT dpiOf(HWND h) {
    static auto f = reinterpret_cast<UINT(WINAPI*)(HWND)>(reinterpret_cast<void*>(GetProcAddress(GetModuleHandleW(L"user32.dll"), "GetDpiForWindow")));
    UINT d = f && h ? f(h) : 0;
    if (!d) { HDC dc = GetDC(nullptr); d = UINT(GetDeviceCaps(dc, LOGPIXELSX)); ReleaseDC(nullptr, dc); }
    return d ? d : 96;
}

class Win final : public EditorWindow {
public:
    HWND h = nullptr, before = nullptr;
    HWND lastFocus = nullptr;
    bool closing = false, ours = false;

    static LRESULT CALLBACK proc(HWND h, UINT m, WPARAM w, LPARAM l) {
        auto* self = reinterpret_cast<Win*>(GetWindowLongPtrW(h, GWLP_USERDATA));
        if (!self) return DefWindowProcW(h, m, w, l);
        switch (m) {
        case WM_CLOSE: self->requestClose(); return 0;
        case WM_KEYDOWN: if (w == VK_ESCAPE) { self->requestClose(); return 0; } break;
        case WM_SETFOCUS: self->focusView(); return 0;
        case WM_ACTIVATE:
            if (LOWORD(w) == WA_INACTIVE) { HWND f = GetFocus(); if (f && f != h && IsChild(h, f)) self->lastFocus = f; }
            break;
        case WM_SIZING: {
            auto* r = reinterpret_cast<RECT*>(l);
            RECT win, cli;
            GetWindowRect(h, &win);
            GetClientRect(h, &cli);
            int dx = (win.right - win.left) - cli.right, dy = (win.bottom - win.top) - cli.bottom;
            int cw = r->right - r->left - dx, ch = r->bottom - r->top - dy;
            if (self->onSizing) self->onSizing(cw, ch);
            if (w == WMSZ_LEFT || w == WMSZ_TOPLEFT || w == WMSZ_BOTTOMLEFT) r->left = r->right - cw - dx; else r->right = r->left + cw + dx;
            if (w == WMSZ_TOP || w == WMSZ_TOPLEFT || w == WMSZ_TOPRIGHT) r->top = r->bottom - ch - dy; else r->bottom = r->top + ch + dy;
            return TRUE;
        }
        case WM_SIZE:
            if (!self->ours && w != SIZE_MINIMIZED && self->onSized) self->onSized(LOWORD(l), HIWORD(l));
            return 0;
        case WM_ERASEBKGND: return DefWindowProcW(h, m, w, l);
        }
        return DefWindowProcW(h, m, w, l);
    }
    // Acted on after the message is done: closing destroys the plug-in's window,
    // which must not happen inside one of its own messages.
    void requestClose() { closing = true; PostThreadMessageW(GetCurrentThreadId(), WM_NULL, 0, 0); }
    void focusView() {
        HWND c = lastFocus && IsWindow(lastFocus) && IsChild(h, lastFocus) ? lastFocus : GetWindow(h, GW_CHILD);
        if (c && IsWindowVisible(c) && IsWindowEnabled(c)) SetFocus(c);
    }

    bool open(const std::string& title, int w, int ht, bool resizable) {
        static ATOM cls = [] {
            WNDCLASSEXW c{};
            c.cbSize = sizeof c;
            c.lpfnWndProc = proc;
            c.hInstance = GetModuleHandleW(nullptr);
            c.hCursor = LoadCursorW(nullptr, IDC_ARROW);
            c.hIcon = LoadIconW(nullptr, IDI_APPLICATION);
            c.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
            c.lpszClassName = L"MaqamusicPluginWindow";
            return RegisterClassExW(&c);
        }();
        if (!cls) return false;
        before = GetForegroundWindow();
        DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_CLIPCHILDREN | (resizable ? WS_THICKFRAME | WS_MAXIMIZEBOX : 0);
        auto t = toUtf16(title);
        h = CreateWindowExW(0, L"MaqamusicPluginWindow", reinterpret_cast<const wchar_t*>(t.c_str()), style, CW_USEDEFAULT, CW_USEDEFAULT, 640, 480, nullptr, nullptr, GetModuleHandleW(nullptr), nullptr);
        if (!h) return false;
        SetWindowLongPtrW(h, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(this));
        gWindows.push_back(this);
        setClientSize(w, ht);
        return true;
    }
    ~Win() override {
        gWindows.erase(std::remove(gWindows.begin(), gWindows.end(), this), gWindows.end());
        if (!h) return;
        bool front = GetForegroundWindow() == h || GetAncestor(GetForegroundWindow(), GA_ROOTOWNER) == h;
        // Give the focus back first: once our window is gone, Windows picks one itself.
        if (front && before && IsWindow(before)) SetForegroundWindow(before);
        SetWindowLongPtrW(h, GWLP_USERDATA, 0);
        DestroyWindow(h);
    }
    void* handle() override { return h; }
    double scale() const override { return dpiOf(h) / 96.0; }
    void setClientSize(int w, int ht) override {
        w = std::max(80, std::min(16000, w));
        ht = std::max(40, std::min(16000, ht));
        ours = true;
        for (int i = 0; i < 2; ++i) {  // the second pass corrects for a caption that wrapped or a new dpi
            RECT win, cli;
            GetWindowRect(h, &win);
            GetClientRect(h, &cli);
            if (cli.right == w && cli.bottom == ht) break;
            SetWindowPos(h, nullptr, 0, 0, win.right - win.left - cli.right + w, win.bottom - win.top - cli.bottom + ht, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
        }
        ours = false;
    }
    void show() override {
        ShowWindow(h, IsIconic(h) ? SW_RESTORE : SW_SHOW);
        if (!SetForegroundWindow(h)) {
            // Windows only lets the foreground process hand the focus over;
            // sharing its input queue for a moment is the accepted way round.
            DWORD other = GetWindowThreadProcessId(GetForegroundWindow(), nullptr), me = GetCurrentThreadId();
            if (other && other != me && AttachThreadInput(me, other, TRUE)) {
                BringWindowToTop(h);
                SetForegroundWindow(h);
                AttachThreadInput(me, other, FALSE);
            }
        }
        focusView();
    }
};

bool plainText(HWND f) {
    wchar_t n[64] = {};
    GetClassNameW(f, n, 63);
    return !lstrcmpiW(n, L"Edit") || !_wcsnicmp(n, L"RichEdit", 8);
}

}  // namespace

std::unique_ptr<EditorWindow> EditorWindow::create(const std::string& title, int w, int h, bool resizable) {
    auto p = std::make_unique<Win>();
    if (!p->open(title, w, h, resizable)) return nullptr;
    return p;
}

void pumpMessages() {
    MSG m;
    // Bounded: a plug-in that repaints without end must not starve the engine.
    int64_t end = nowMs() + 15;
    while (nowMs() <= end && PeekMessageW(&m, nullptr, 0, 0, PM_REMOVE)) {
        if ((m.message == WM_KEYDOWN || m.message == WM_SYSKEYDOWN) && m.hwnd) {
            HWND root = GetAncestor(m.hwnd, GA_ROOT);
            Win* w = nullptr;
            for (auto* x : gWindows) if (x->h == root) w = x;
            // Before the plug-in sees them: many swallow every key.
            bool esc = m.message == WM_KEYDOWN && m.wParam == VK_ESCAPE && GetKeyState(VK_CONTROL) >= 0 && GetKeyState(VK_SHIFT) >= 0 && !plainText(m.hwnd);
            bool f4 = m.message == WM_SYSKEYDOWN && m.wParam == VK_F4;
            if (w && (esc || f4)) { w->closing = true; continue; }
        }
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    for (size_t i = 0; i < gWindows.size();) {
        auto* w = gWindows[i];
        if (!w->closing) { ++i; continue; }
        w->closing = false;
        auto f = w->onClose;  // copied: the call destroys the window and its callbacks
        if (f) f();
        i = 0;
    }
}

}  // namespace mq::host
