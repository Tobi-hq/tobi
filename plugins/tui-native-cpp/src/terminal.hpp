// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Cross-platform UTF-8 VT100 terminal helper for fullscreen and inline modes.

#pragma once

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>
#include <string_view>
#include <vector>

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <io.h>
#  include <windows.h>
#else
#  include <errno.h>
#  include <poll.h>
#  include <sys/ioctl.h>
#  include <termios.h>
#  include <unistd.h>
#endif

namespace tobi::term {

struct TermSize {
    int cols = 80;
    int rows = 24;
};

enum class KeyKind {
    None,
    Char,
    Enter,
    Tab,
    Backspace,
    Delete,
    Left,
    Right,
    Up,
    Down,
    Home,
    End,
    PageUp,
    PageDown,
    Escape,
    CtrlC,
    CtrlD,
    CtrlL,
    CtrlO,
    Resize,
    MouseWheelUp,
    MouseWheelDown,
    MouseLeftDown,
    MouseLeftUp,
    MouseMove,
    MouseDrag,
};

struct KeyEvent {
    KeyKind kind = KeyKind::None;
    std::string utf8;
    int mouse_col = 0;  // 1-based viewport column
    int mouse_row = 0;  // 1-based viewport row
};

inline bool is_tty_in() noexcept {
#ifdef _WIN32
    return _isatty(_fileno(stdin)) != 0;
#else
    return isatty(STDIN_FILENO) != 0;
#endif
}

inline bool is_tty_out() noexcept {
#ifdef _WIN32
    return _isatty(_fileno(stdout)) != 0;
#else
    return isatty(STDOUT_FILENO) != 0;
#endif
}

inline bool use_color() noexcept {
    if (!is_tty_out()) return false;
#ifdef _WIN32
    char buf[8]{};
    DWORD n = GetEnvironmentVariableA("NO_COLOR", buf, sizeof(buf));
    if (n > 0) return false;
#else
    const char* no_color = std::getenv("NO_COLOR");
    if (no_color && no_color[0] != '\0') return false;
#endif
    return true;
}

inline TermSize get_size() noexcept {
    TermSize sz{80, 24};
#ifdef _WIN32
    HANDLE hOut = GetStdHandle(STD_OUTPUT_HANDLE);
    if (hOut != INVALID_HANDLE_VALUE && hOut != nullptr) {
        CONSOLE_SCREEN_BUFFER_INFO csbi{};
        if (GetConsoleScreenBufferInfo(hOut, &csbi)) {
            int cols = static_cast<int>(csbi.srWindow.Right - csbi.srWindow.Left + 1);
            int rows = static_cast<int>(csbi.srWindow.Bottom - csbi.srWindow.Top + 1);
            if (cols > 0) sz.cols = cols;
            if (rows > 0) sz.rows = rows;
        }
    }
#else
    struct winsize ws{};
    if (ioctl(STDOUT_FILENO, TIOCGWINSZ, &ws) == 0) {
        if (ws.ws_col > 0) sz.cols = static_cast<int>(ws.ws_col);
        if (ws.ws_row > 0) sz.rows = static_cast<int>(ws.ws_row);
    }
#endif
    return sz;
}

inline void write_out(std::string_view s) {
    if (s.empty()) return;
    std::fwrite(s.data(), 1, s.size(), stdout);
}

inline void flush_out() {
    std::fflush(stdout);
}

inline std::string base64_encode(std::string_view in) {
    static constexpr char kB64[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve(((in.size() + 2) / 3) * 4);
    size_t i = 0;
    while (i + 3 <= in.size()) {
        uint32_t v = (static_cast<uint32_t>(static_cast<unsigned char>(in[i])) << 16) |
                     (static_cast<uint32_t>(static_cast<unsigned char>(in[i + 1])) << 8) |
                     static_cast<uint32_t>(static_cast<unsigned char>(in[i + 2]));
        out.push_back(kB64[(v >> 18) & 0x3F]);
        out.push_back(kB64[(v >> 12) & 0x3F]);
        out.push_back(kB64[(v >> 6) & 0x3F]);
        out.push_back(kB64[v & 0x3F]);
        i += 3;
    }
    size_t rem = in.size() - i;
    if (rem == 1) {
        uint32_t v = static_cast<uint32_t>(static_cast<unsigned char>(in[i])) << 16;
        out.push_back(kB64[(v >> 18) & 0x3F]);
        out.push_back(kB64[(v >> 12) & 0x3F]);
        out.push_back('=');
        out.push_back('=');
    } else if (rem == 2) {
        uint32_t v = (static_cast<uint32_t>(static_cast<unsigned char>(in[i])) << 16) |
                     (static_cast<uint32_t>(static_cast<unsigned char>(in[i + 1])) << 8);
        out.push_back(kB64[(v >> 18) & 0x3F]);
        out.push_back(kB64[(v >> 12) & 0x3F]);
        out.push_back(kB64[(v >> 6) & 0x3F]);
        out.push_back('=');
    }
    return out;
}

inline bool clipboard_copy(std::string_view utf8) {
#ifdef _WIN32
    if (!utf8.empty()) {
        int wlen = MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()),
                                       nullptr, 0);
        if (wlen > 0 && OpenClipboard(nullptr)) {
            EmptyClipboard();
            HGLOBAL hmem = GlobalAlloc(GMEM_MOVEABLE, static_cast<size_t>(wlen + 1) * sizeof(wchar_t));
            if (hmem != nullptr) {
                wchar_t* dst = static_cast<wchar_t*>(GlobalLock(hmem));
                if (dst != nullptr) {
                    MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()),
                                        dst, wlen);
                    dst[wlen] = L'\0';
                    GlobalUnlock(hmem);
                    if (SetClipboardData(CF_UNICODETEXT, hmem) != nullptr) {
                        CloseClipboard();
                        return true;
                    }
                }
                GlobalFree(hmem);
            }
            CloseClipboard();
        }
    } else if (OpenClipboard(nullptr)) {
        EmptyClipboard();
        CloseClipboard();
        return true;
    }
#endif
    if (is_tty_out()) {
        write_out("\x1b]52;c;");
        write_out(base64_encode(utf8));
        write_out("\x07");
        flush_out();
        return true;
    }
    return false;
}

inline bool read_line_plain(std::string& line) {
    line.clear();
    if (!std::getline(std::cin, line)) {
        return false;
    }
    if (!line.empty() && line.back() == '\r') {
        line.pop_back();
    }
    return true;
}

inline void append_utf8_cp(uint32_t cp, std::string& out) {
    if (cp <= 0x7Fu) {
        out.push_back(static_cast<char>(cp));
    } else if (cp <= 0x7FFu) {
        out.push_back(static_cast<char>(0xC0u | ((cp >> 6) & 0x1Fu)));
        out.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    } else if (cp <= 0xFFFFu) {
        out.push_back(static_cast<char>(0xE0u | ((cp >> 12) & 0x0Fu)));
        out.push_back(static_cast<char>(0x80u | ((cp >> 6) & 0x3Fu)));
        out.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    } else if (cp <= 0x10FFFFu) {
        out.push_back(static_cast<char>(0xF0u | ((cp >> 18) & 0x07u)));
        out.push_back(static_cast<char>(0x80u | ((cp >> 12) & 0x3Fu)));
        out.push_back(static_cast<char>(0x80u | ((cp >> 6) & 0x3Fu)));
        out.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    }
}

// Decode one UTF-8 codepoint starting at idx and advance idx.
inline uint32_t decode_utf8_cp(std::string_view s, size_t& idx) noexcept {
    if (idx >= s.size()) return 0;
    unsigned char b0 = static_cast<unsigned char>(s[idx]);
    if (b0 < 0x80u) {
        ++idx;
        return b0;
    }
    size_t extra = 0;
    uint32_t cp = 0;
    if ((b0 & 0xE0u) == 0xC0u) {
        extra = 1;
        cp = b0 & 0x1Fu;
    } else if ((b0 & 0xF0u) == 0xE0u) {
        extra = 2;
        cp = b0 & 0x0Fu;
    } else if ((b0 & 0xF8u) == 0xF0u) {
        extra = 3;
        cp = b0 & 0x07u;
    } else {
        ++idx;
        return 0xFFFDu;
    }
    if (idx + extra >= s.size()) {
        idx = s.size();
        return 0xFFFDu;
    }
    for (size_t k = 1; k <= extra; ++k) {
        unsigned char bk = static_cast<unsigned char>(s[idx + k]);
        if ((bk & 0xC0u) != 0x80u) {
            ++idx;
            return 0xFFFDu;
        }
        cp = (cp << 6) | (bk & 0x3Fu);
    }
    idx += 1 + extra;
    return cp;
}

// Terminal cell width of a Unicode codepoint (0 for combining, 2 for CJK/Emoji/wide).
inline int cp_display_width(uint32_t cp) noexcept {
    if (cp < 0x20u || cp == 0x7Fu) return 0;
    if ((cp >= 0x0300u && cp <= 0x036Fu) || (cp >= 0x1AB0u && cp <= 0x1AFFu) ||
        (cp >= 0x1DC0u && cp <= 0x1DFFu) || (cp >= 0x20D0u && cp <= 0x20FFu) ||
        (cp >= 0xFE00u && cp <= 0xFE0Fu) || (cp >= 0xFE20u && cp <= 0xFE2Fu) ||
        (cp >= 0xE0100u && cp <= 0xE01EFu) || cp == 0x200Du) {
        return 0;
    }
    // Unicode Emoji_Presentation characters (including checkmark ✅ U+2705, watch, hourglass, etc.)
    if ((cp >= 0x231Au && cp <= 0x231Bu) || (cp >= 0x23E9u && cp <= 0x23F3u) ||
        (cp >= 0x23F8u && cp <= 0x23FAu) || (cp >= 0x25FDu && cp <= 0x25FEu) ||
        (cp >= 0x2614u && cp <= 0x2615u) || (cp >= 0x2648u && cp <= 0x2653u) ||
        cp == 0x267Fu || cp == 0x2693u || cp == 0x26A1u ||
        (cp >= 0x26AAu && cp <= 0x26ABu) || (cp >= 0x26BDu && cp <= 0x26BEu) ||
        (cp >= 0x26C4u && cp <= 0x26C5u) || cp == 0x26CEu || cp == 0x26D4u ||
        cp == 0x26EAu || (cp >= 0x26F2u && cp <= 0x26F3u) || cp == 0x26F5u ||
        cp == 0x26FAu || cp == 0x26FDu || cp == 0x2705u ||
        (cp >= 0x270Au && cp <= 0x270Bu) || cp == 0x2728u || cp == 0x274Cu ||
        cp == 0x274Eu || (cp >= 0x2753u && cp <= 0x2755u) || cp == 0x2757u ||
        (cp >= 0x2795u && cp <= 0x2797u) || cp == 0x27B0u || cp == 0x27BFu ||
        (cp >= 0x2B1Bu && cp <= 0x2B1Cu) || cp == 0x2B50u || cp == 0x2B55u) {
        return 2;
    }
    if (cp >= 0x1100u &&
        (cp <= 0x115Fu || cp == 0x2329u || cp == 0x232Au ||
         (cp >= 0x2E80u && cp <= 0x303Eu) || (cp >= 0x3040u && cp <= 0x33FFu) ||
         (cp >= 0x3400u && cp <= 0x4DBFu) || (cp >= 0x4E00u && cp <= 0x9FFFu) ||
         (cp >= 0xA000u && cp <= 0xA4CFu) || (cp >= 0xAC00u && cp <= 0xD7A3u) ||
         (cp >= 0xF900u && cp <= 0xFAFFu) || (cp >= 0xFE10u && cp <= 0xFE19u) ||
         (cp >= 0xFE30u && cp <= 0xFE6Fu) || (cp >= 0xFF00u && cp <= 0xFF60u) ||
         (cp >= 0xFFE0u && cp <= 0xFFE6u) || (cp >= 0x1F000u && cp <= 0x1FAFFu) ||
         (cp >= 0x20000u && cp <= 0x3FFFFu))) {
        return 2;
    }
    return 1;
}

// Decode a UTF-8 codepoint plus any trailing VS15/VS16 selector (U+FE0E/U+FE0F)
// and return its effective terminal display width (promoting e.g. ⚠️ U+26A0+U+FE0F to 2).
inline int decode_utf8_cluster_width(std::string_view s, size_t& idx) noexcept {
    if (idx >= s.size()) return 0;
    uint32_t cp = decode_utf8_cp(s, idx);
    int w = cp_display_width(cp);
    while (idx < s.size()) {
        size_t peek = idx;
        uint32_t next_cp = decode_utf8_cp(s, peek);
        if (next_cp == 0xFE0Fu) {
            idx = peek;
            if (w == 1 && cp >= 0x2000u && cp <= 0x32FFu) {
                w = 2;
            }
            continue;
        }
        if (next_cp == 0xFE0Eu) {
            idx = peek;
            continue;
        }
        break;
    }
    return w;
}

inline size_t utf8_display_width(std::string_view s) noexcept {
    size_t w = 0;
    size_t i = 0;
    while (i < s.size()) {
        w += static_cast<size_t>(decode_utf8_cluster_width(s, i));
    }
    return w;
}

// Count UTF-8 codepoints in string_view.
inline size_t utf8_codepoints(std::string_view s) noexcept {
    size_t n = 0;
    for (unsigned char c : s) {
        if ((c & 0xC0u) != 0x80u) ++n;
    }
    return n;
}

// Truncate UTF-8 string cleanly at codepoint boundary to at most max_cells display columns.
inline std::string utf8_truncate_cells(std::string_view s, size_t max_cells, bool ellipsis = false) {
    if (max_cells == 0) return "";
    size_t total = utf8_display_width(s);
    if (total <= max_cells) return std::string(s);

    size_t target = (ellipsis && max_cells > 1) ? (max_cells - 1) : max_cells;
    size_t cells = 0;
    size_t byte_end = 0;
    size_t i = 0;
    while (i < s.size()) {
        size_t prev = i;
        int cw = decode_utf8_cluster_width(s, i);
        if (cells + static_cast<size_t>(cw) > target) {
            byte_end = prev;
            break;
        }
        cells += static_cast<size_t>(cw);
        byte_end = i;
    }
    std::string out(s.substr(0, byte_end));
    if (ellipsis && max_cells > 1) {
        out += "\xE2\x80\xA6";  // UTF-8 ellipsis (1 cell)
    }
    return out;
}

// Truncate UTF-8 string cleanly at codepoint boundary to at most max_cp codepoints.
inline std::string utf8_truncate(std::string_view s, size_t max_cp, bool ellipsis = false) {
    return utf8_truncate_cells(s, max_cp, ellipsis);
}

// Wrap UTF-8 text cleanly into lines of at most `max_cells` display columns.
inline std::vector<std::string> wrap_lines_cells(std::string_view text, int max_cells) {
    int max_w = std::max(8, max_cells);
    std::vector<std::string> out;
    size_t pos = 0;
    while (pos <= text.size()) {
        size_t nl = text.find('\n', pos);
        std::string_view raw_line =
            (nl == std::string_view::npos) ? text.substr(pos) : text.substr(pos, nl - pos);
        if (!raw_line.empty() && raw_line.back() == '\r') {
            raw_line.remove_suffix(1);
        }
        if (raw_line.empty()) {
            out.emplace_back("");
        } else {
            size_t start = 0;
            while (start < raw_line.size()) {
                int cells = 0;
                size_t last_space_byte = std::string_view::npos;
                size_t cur = start;
                while (cur < raw_line.size()) {
                    size_t before = cur;
                    char b0 = raw_line[before];
                    int cw = decode_utf8_cluster_width(raw_line, cur);
                    if (cells + cw > max_w && before > start) {
                        cur = before;
                        break;
                    }
                    if (b0 == ' ' || b0 == '\t') {
                        last_space_byte = before;
                    }
                    cells += cw;
                    if (cells >= max_w) {
                        break;
                    }
                }
                if (cur < raw_line.size() && last_space_byte != std::string_view::npos &&
                    last_space_byte > start) {
                    out.emplace_back(raw_line.substr(start, last_space_byte - start));
                    start = last_space_byte + 1;
                } else {
                    if (cur == start) {
                        decode_utf8_cluster_width(raw_line, cur);
                    }
                    out.emplace_back(raw_line.substr(start, cur - start));
                    start = cur;
                }
            }
        }
        if (nl == std::string_view::npos) break;
        pos = nl + 1;
    }
    if (out.empty()) out.emplace_back("");
    return out;
}

inline std::vector<std::string> wrap_lines(std::string_view text, int width) {
    return wrap_lines_cells(text, width);
}

class TerminalGuard {
public:
    explicit TerminalGuard(bool fullscreen) : fullscreen_(fullscreen) {
        enable_utf8();
        if (fullscreen_ && is_tty_in() && is_tty_out()) {
            enter_raw_and_alt();
        }
    }

    ~TerminalGuard() {
        restore();
    }

    TerminalGuard(const TerminalGuard&) = delete;
    TerminalGuard& operator=(const TerminalGuard&) = delete;

    bool in_fullscreen() const noexcept { return alt_active_; }

    void restore() noexcept {
        if (restored_) return;
        restored_ = true;
        if (alt_active_) {
#ifdef _WIN32
            write_out("\x1b[?7h\x1b[?2026l\x1b[0m\x1b[?25h\x1b[?1049l");
#else
            write_out("\x1b[?7h\x1b[?2026l\x1b[?1006l\x1b[?1003l\x1b[?1000l\x1b[0m\x1b[?25h\x1b[?1049l");
#endif
            flush_out();
            alt_active_ = false;
        }
#ifdef _WIN32
        if (has_orig_in_mode_) {
            SetConsoleMode(
                GetStdHandle(STD_INPUT_HANDLE),
                orig_in_mode_ | ((orig_in_mode_ & ENABLE_QUICK_EDIT_MODE) ? ENABLE_EXTENDED_FLAGS : 0));
        }
        if (has_orig_out_mode_) {
            SetConsoleMode(GetStdHandle(STD_OUTPUT_HANDLE), orig_out_mode_);
        }
        if (has_orig_cp_) {
            SetConsoleOutputCP(orig_out_cp_);
            SetConsoleCP(orig_in_cp_);
        }
#else
        if (has_orig_termios_) {
            tcsetattr(STDIN_FILENO, TCSANOW, &orig_termios_);
        }
#endif
    }

    KeyEvent poll_key(int timeout_ms) {
#ifdef _WIN32
        HANDLE hIn = GetStdHandle(STD_INPUT_HANDLE);
        if (hIn == INVALID_HANDLE_VALUE || hIn == nullptr) {
            return {KeyKind::None, ""};
        }
        DWORD wait_res = WaitForSingleObject(hIn, static_cast<DWORD>(std::max(0, timeout_ms)));
        if (wait_res != WAIT_OBJECT_0) {
            return {KeyKind::None, ""};
        }
        DWORD count = 0;
        INPUT_RECORD rec{};
        while (PeekConsoleInputW(hIn, &rec, 1, &count) && count > 0) {
            if (!ReadConsoleInputW(hIn, &rec, 1, &count) || count == 0) break;
            if (rec.EventType == WINDOW_BUFFER_SIZE_EVENT) {
                return {KeyKind::Resize, ""};
            }
            if (rec.EventType == MOUSE_EVENT) {
                MOUSE_EVENT_RECORD me = rec.Event.MouseEvent;
                bool is_move = (me.dwEventFlags & MOUSE_MOVED) != 0;
                bool left_now = (me.dwButtonState & FROM_LEFT_1ST_BUTTON_PRESSED) != 0;
                if (is_move) {
                    // Coalesce consecutive queued MOUSE_MOVED events with matching button state
                    // so rapid pointer motion or scrollbar drags track smoothly without lag.
                    INPUT_RECORD next_rec{};
                    DWORD peek_n = 0;
                    while (PeekConsoleInputW(hIn, &next_rec, 1, &peek_n) && peek_n > 0 &&
                           next_rec.EventType == MOUSE_EVENT &&
                           (next_rec.Event.MouseEvent.dwEventFlags & MOUSE_MOVED) != 0 &&
                           ((next_rec.Event.MouseEvent.dwButtonState &
                             FROM_LEFT_1ST_BUTTON_PRESSED) != 0) == left_now) {
                        if (!ReadConsoleInputW(hIn, &next_rec, 1, &peek_n) || peek_n == 0) break;
                        me = next_rec.Event.MouseEvent;
                    }
                }
                int win_left = 0;
                int win_top = 0;
                HANDLE hOut = GetStdHandle(STD_OUTPUT_HANDLE);
                if (hOut != INVALID_HANDLE_VALUE && hOut != nullptr) {
                    CONSOLE_SCREEN_BUFFER_INFO csbi{};
                    if (GetConsoleScreenBufferInfo(hOut, &csbi)) {
                        win_left = csbi.srWindow.Left;
                        win_top = csbi.srWindow.Top;
                    }
                }
                int col = static_cast<int>(me.dwMousePosition.X) - win_left + 1;
                int row = static_cast<int>(me.dwMousePosition.Y) - win_top + 1;
                if ((me.dwEventFlags & MOUSE_WHEELED) != 0) {
                    SHORT delta = static_cast<SHORT>(HIWORD(me.dwButtonState));
                    return {delta > 0 ? KeyKind::MouseWheelUp : KeyKind::MouseWheelDown,
                            "", col, row};
                }
                if (is_move) {
                    mouse_left_down_ = left_now;
                    return {left_now ? KeyKind::MouseDrag : KeyKind::MouseMove, "", col, row};
                }
                if (me.dwEventFlags == 0) {
                    bool pressed = left_now && !mouse_left_down_;
                    bool released = !left_now && mouse_left_down_;
                    mouse_left_down_ = left_now;
                    if (pressed) {
                        return {KeyKind::MouseLeftDown, "", col, row};
                    }
                    if (released) {
                        return {KeyKind::MouseLeftUp, "", col, row};
                    }
                } else if ((me.dwEventFlags & DOUBLE_CLICK) != 0) {
                    if (left_now) {
                        mouse_left_down_ = true;
                        return {KeyKind::MouseLeftDown, "", col, row};
                    }
                }
                continue;
            }
            if (rec.EventType != KEY_EVENT || !rec.Event.KeyEvent.bKeyDown) {
                continue;
            }
            const KEY_EVENT_RECORD& ke = rec.Event.KeyEvent;
            wchar_t wch = ke.uChar.UnicodeChar;
            WORD vk = ke.wVirtualKeyCode;
            bool ctrl = (ke.dwControlKeyState & (LEFT_CTRL_PRESSED | RIGHT_CTRL_PRESSED)) != 0;

            if (ctrl && (vk == 'C' || wch == 3)) return {KeyKind::CtrlC, ""};
            if (ctrl && (vk == 'D' || wch == 4)) return {KeyKind::CtrlD, ""};
            if (ctrl && (vk == 'L' || wch == 12)) return {KeyKind::CtrlL, ""};
            if (ctrl && (vk == 'O' || wch == 15)) return {KeyKind::CtrlO, ""};
            switch (vk) {
                case VK_RETURN: return {KeyKind::Enter, ""};
                case VK_TAB: return {KeyKind::Tab, ""};
                case VK_BACK: return {KeyKind::Backspace, ""};
                case VK_DELETE: return {KeyKind::Delete, ""};
                case VK_LEFT: return {KeyKind::Left, ""};
                case VK_RIGHT: return {KeyKind::Right, ""};
                case VK_UP: return {KeyKind::Up, ""};
                case VK_DOWN: return {KeyKind::Down, ""};
                case VK_HOME: return {KeyKind::Home, ""};
                case VK_END: return {KeyKind::End, ""};
                case VK_PRIOR: return {KeyKind::PageUp, ""};
                case VK_NEXT: return {KeyKind::PageDown, ""};
                case VK_ESCAPE: return {KeyKind::Escape, ""};
                default: break;
            }
            if (wch >= 0x20) {
                uint32_t cp = static_cast<uint32_t>(wch);
                if (wch >= 0xD800 && wch <= 0xDBFF) {
                    pending_high_surrogate_ = wch;
                    continue;
                }
                if (wch >= 0xDC00 && wch <= 0xDFFF && pending_high_surrogate_ != 0) {
                    uint32_t hi = static_cast<uint32_t>(pending_high_surrogate_);
                    uint32_t lo = static_cast<uint32_t>(wch);
                    pending_high_surrogate_ = 0;
                    cp = 0x10000u + (((hi - 0xD800u) << 10) | (lo - 0xDC00u));
                } else {
                    pending_high_surrogate_ = 0;
                }
                std::string u8;
                append_utf8_cp(cp, u8);
                return {KeyKind::Char, std::move(u8)};
            }
        }
        return {KeyKind::None, ""};
#else
        struct pollfd pfd{};
        pfd.fd = STDIN_FILENO;
        pfd.events = POLLIN;
        int rc = ::poll(&pfd, 1, timeout_ms);
        if (rc <= 0 || !(pfd.revents & POLLIN)) {
            return {KeyKind::None, ""};
        }
        unsigned char c = 0;
        if (::read(STDIN_FILENO, &c, 1) != 1) {
            return {KeyKind::CtrlD, ""};
        }
        if (c == 3) return {KeyKind::CtrlC, ""};
        if (c == 4) return {KeyKind::CtrlD, ""};
        if (c == 12) return {KeyKind::CtrlL, ""};
        if (c == 15) return {KeyKind::CtrlO, ""};
        if (c == '\r' || c == '\n') return {KeyKind::Enter, ""};
        if (c == '\t') return {KeyKind::Tab, ""};
        if (c == 127 || c == 8) return {KeyKind::Backspace, ""};
        if (c == 0x1B) {
            struct pollfd epfd{STDIN_FILENO, POLLIN, 0};
            if (::poll(&epfd, 1, 25) <= 0) {
                return {KeyKind::Escape, ""};
            }
            char seq[32]{};
            ssize_t n = 0;
            if (::read(STDIN_FILENO, &seq[0], 1) != 1) {
                return {KeyKind::Escape, ""};
            }
            n = 1;
            if (seq[0] == '[') {
                while (n < static_cast<ssize_t>(sizeof(seq)) - 1) {
                    char ch = 0;
                    ssize_t r = ::read(STDIN_FILENO, &ch, 1);
                    if (r != 1) {
                        if (::poll(&epfd, 1, 10) <= 0 || ::read(STDIN_FILENO, &ch, 1) != 1) {
                            break;
                        }
                    }
                    seq[n++] = ch;
                    unsigned char uc = static_cast<unsigned char>(ch);
                    if (uc >= 0x40u && uc <= 0x7Eu && n >= 2) {
                        break;
                    }
                }
                seq[n] = '\0';
                if (n >= 4 && seq[1] == '<') {
                    // SGR mouse: \x1b[<Cb;Cx;CyM (or m)
                    char* p = seq + 2;
                    char* endp = nullptr;
                    long cb = std::strtol(p, &endp, 10);
                    if (endp && *endp == ';') {
                        long cx = std::strtol(endp + 1, &endp, 10);
                        if (endp && *endp == ';') {
                            long cy = std::strtol(endp + 1, &endp, 10);
                            char fin = endp ? *endp : '\0';
                            if (cb == 64) {
                                return {KeyKind::MouseWheelUp, "",
                                        static_cast<int>(cx), static_cast<int>(cy)};
                            }
                            if (cb == 65) {
                                return {KeyKind::MouseWheelDown, "",
                                        static_cast<int>(cx), static_cast<int>(cy)};
                            }
                            if (fin == 'm' && (cb & 3) == 0) {
                                return {KeyKind::MouseLeftUp, "",
                                        static_cast<int>(cx), static_cast<int>(cy)};
                            }
                            if ((cb & 32) != 0) {
                                KeyKind mk = ((cb & 3) == 0 && fin == 'M')
                                                 ? KeyKind::MouseDrag
                                                 : KeyKind::MouseMove;
                                return {mk, "", static_cast<int>(cx), static_cast<int>(cy)};
                            }
                            if (cb == 0 && fin == 'M') {
                                return {KeyKind::MouseLeftDown, "",
                                        static_cast<int>(cx), static_cast<int>(cy)};
                            }
                        }
                    }
                    return {KeyKind::None, ""};
                }
                if (n >= 2) {
                    switch (seq[1]) {
                        case 'A': return {KeyKind::Up, ""};
                        case 'B': return {KeyKind::Down, ""};
                        case 'C': return {KeyKind::Right, ""};
                        case 'D': return {KeyKind::Left, ""};
                        case 'H': return {KeyKind::Home, ""};
                        case 'F': return {KeyKind::End, ""};
                        case '3':
                            if (n >= 3 && seq[2] == '~') return {KeyKind::Delete, ""};
                            break;
                        case '5':
                            if (n >= 3 && seq[2] == '~') return {KeyKind::PageUp, ""};
                            break;
                        case '6':
                            if (n >= 3 && seq[2] == '~') return {KeyKind::PageDown, ""};
                            break;
                        default: break;
                    }
                }
                return {KeyKind::None, ""};
            }
            return {KeyKind::Escape, ""};
        }
        if (c >= 0x20) {
            std::string u8(1, static_cast<char>(c));
            size_t extra = 0;
            if ((c & 0xE0u) == 0xC0u) extra = 1;
            else if ((c & 0xF0u) == 0xE0u) extra = 2;
            else if ((c & 0xF8u) == 0xF0u) extra = 3;
            for (size_t i = 0; i < extra; ++i) {
                unsigned char nb = 0;
                if (::read(STDIN_FILENO, &nb, 1) == 1) {
                    u8.push_back(static_cast<char>(nb));
                }
            }
            return {KeyKind::Char, std::move(u8)};
        }
        return {KeyKind::None, ""};
#endif
    }

private:
    bool fullscreen_ = false;
    bool alt_active_ = false;
    bool restored_ = false;

#ifdef _WIN32
    UINT orig_out_cp_ = 0;
    UINT orig_in_cp_ = 0;
    bool has_orig_cp_ = false;
    DWORD orig_out_mode_ = 0;
    bool has_orig_out_mode_ = false;
    DWORD orig_in_mode_ = 0;
    bool has_orig_in_mode_ = false;
    wchar_t pending_high_surrogate_ = 0;
    bool mouse_left_down_ = false;
#else
    struct termios orig_termios_{};
    bool has_orig_termios_ = false;
#endif

    void enable_utf8() noexcept {
#ifdef _WIN32
        orig_out_cp_ = GetConsoleOutputCP();
        orig_in_cp_ = GetConsoleCP();
        has_orig_cp_ = true;
        SetConsoleOutputCP(CP_UTF8);
        SetConsoleCP(CP_UTF8);

        if (is_tty_out()) {
            HANDLE hOut = GetStdHandle(STD_OUTPUT_HANDLE);
            if (hOut != INVALID_HANDLE_VALUE && hOut != nullptr) {
                DWORD mode = 0;
                if (GetConsoleMode(hOut, &mode)) {
                    orig_out_mode_ = mode;
                    has_orig_out_mode_ = true;
                    SetConsoleMode(hOut, mode | ENABLE_VIRTUAL_TERMINAL_PROCESSING |
                                             ENABLE_PROCESSED_OUTPUT);
                }
            }
        }
#endif
    }

    void enter_raw_and_alt() noexcept {
#ifdef _WIN32
        HANDLE hIn = GetStdHandle(STD_INPUT_HANDLE);
        if (hIn != INVALID_HANDLE_VALUE && hIn != nullptr) {
            DWORD mode = 0;
            if (GetConsoleMode(hIn, &mode)) {
                orig_in_mode_ = mode;
                has_orig_in_mode_ = true;
                DWORD raw = (mode | ENABLE_WINDOW_INPUT | ENABLE_MOUSE_INPUT | ENABLE_EXTENDED_FLAGS) &
                            ~(ENABLE_LINE_INPUT | ENABLE_ECHO_INPUT | ENABLE_PROCESSED_INPUT |
                              ENABLE_QUICK_EDIT_MODE);
                SetConsoleMode(hIn, raw);
            }
        }
#else
        if (tcgetattr(STDIN_FILENO, &orig_termios_) == 0) {
            has_orig_termios_ = true;
            struct termios raw = orig_termios_;
            raw.c_lflag &= ~static_cast<tcflag_t>(ICANON | ECHO | IEXTEN);
            raw.c_iflag &= ~static_cast<tcflag_t>(IXON | ICRNL);
            raw.c_cc[VMIN] = 0;
            raw.c_cc[VTIME] = 0;
            tcsetattr(STDIN_FILENO, TCSANOW, &raw);
        }
#endif
#ifdef _WIN32
        write_out("\x1b[?1049h\x1b[2J\x1b[H");
#else
        write_out("\x1b[?1049h\x1b[2J\x1b[H\x1b[?1000h\x1b[?1003h\x1b[?1006h");
#endif
        flush_out();
        alt_active_ = true;
    }
};

}  // namespace tobi::term
