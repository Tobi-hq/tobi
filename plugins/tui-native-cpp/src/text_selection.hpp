// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Viewport mouse text selection: ANSI-safe plain-text recovery, UTF-8 cell slicing,
// and live SGR reverse-video selection highlighting for Tobi Native C++ TUI.

#pragma once

#include "terminal.hpp"

#include <algorithm>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace tobi::ui {

namespace sel_detail {

inline bool sgr_contains_reset(std::string_view params) noexcept {
    if (params.empty()) return true;
    size_t pos = 0;
    while (pos <= params.size()) {
        size_t semi = params.find(';', pos);
        std::string_view tok =
            (semi == std::string_view::npos) ? params.substr(pos) : params.substr(pos, semi - pos);
        if (tok.empty() || tok == "0" || tok == "00") return true;
        if (semi == std::string_view::npos) break;
        pos = semi + 1;
    }
    return false;
}

inline size_t consume_ansi_seq(std::string_view s, size_t pos, bool& is_sgr_reset) noexcept {
    is_sgr_reset = false;
    if (pos + 1 >= s.size() || s[pos] != '\x1b') return pos;
    if (s[pos + 1] == '[') {
        size_t j = pos + 2;
        while (j < s.size()) {
            unsigned char uc = static_cast<unsigned char>(s[j]);
            ++j;
            if (uc >= 0x40u && uc <= 0x7Eu) {
                if (uc == 'm') {
                    is_sgr_reset = sgr_contains_reset(s.substr(pos + 2, j - pos - 3));
                }
                break;
            }
        }
        return j;
    }
    if (s[pos + 1] == ']') {
        size_t j = pos + 2;
        while (j < s.size()) {
            if (s[j] == '\x07') {
                ++j;
                break;
            }
            if (s[j] == '\x1b' && j + 1 < s.size() && s[j + 1] == '\\') {
                j += 2;
                break;
            }
            ++j;
        }
        return j;
    }
    return pos + 2;
}

}  // namespace sel_detail

inline std::string strip_ansi_utf8(std::string_view styled) {
    std::string out;
    out.reserve(styled.size());
    size_t i = 0;
    while (i < styled.size()) {
        if (styled[i] == '\x1b') {
            bool dummy = false;
            i = sel_detail::consume_ansi_seq(styled, i, dummy);
            continue;
        }
        out.push_back(styled[i++]);
    }
    return out;
}

inline std::string slice_utf8_cells(std::string_view plain, int col_start, int col_end) {
    if (col_end <= col_start || plain.empty()) return "";
    std::string out;
    int cell = 0;
    size_t i = 0;
    while (i < plain.size()) {
        size_t prev = i;
        int cw = tobi::term::decode_utf8_cluster_width(plain, i);
        if (cw == 0) {
            if (cell > col_start && cell <= col_end) {
                out.append(plain.substr(prev, i - prev));
            }
            continue;
        }
        if (cell >= col_end) break;
        if (cell < col_end && (cell + cw) > col_start) {
            out.append(plain.substr(prev, i - prev));
        }
        cell += cw;
    }
    return out;
}

inline std::string apply_selection_highlight(std::string_view styled, int sel_col_start,
                                             int sel_col_end) {
    if (sel_col_end <= sel_col_start) return std::string(styled);
    std::string out;
    out.reserve(styled.size() + 16);
    bool in_sel = false;
    int cell = 0;
    size_t i = 0;
    while (i < styled.size()) {
        if (styled[i] == '\x1b') {
            bool is_reset = false;
            size_t next = sel_detail::consume_ansi_seq(styled, i, is_reset);
            out.append(styled.substr(i, next - i));
            if (in_sel && is_reset) {
                out += "\x1b[7m";
            }
            i = next;
            continue;
        }
        size_t prev = i;
        int cw = tobi::term::decode_utf8_cluster_width(styled, i);
        if (cw == 0) {
            out.append(styled.substr(prev, i - prev));
            continue;
        }
        bool want_sel = (cell < sel_col_end && (cell + cw) > sel_col_start);
        if (want_sel && !in_sel) {
            out += "\x1b[7m";
            in_sel = true;
        } else if (!want_sel && in_sel) {
            out += "\x1b[27m";
            in_sel = false;
        }
        out.append(styled.substr(prev, i - prev));
        cell += cw;
    }
    if (in_sel) {
        out += "\x1b[27m";
    }
    return out;
}

struct TextSelection {
    bool active = false;
    bool has_range = false;
    int anchor_line = -1;
    int anchor_col = 0;
    int focus_line = -1;
    int focus_col = 0;

    void clear() noexcept {
        active = false;
        has_range = false;
        anchor_line = -1;
        anchor_col = 0;
        focus_line = -1;
        focus_col = 0;
    }

    void begin(int line, int col) noexcept {
        active = true;
        has_range = false;
        anchor_line = line;
        anchor_col = std::max(0, col);
        focus_line = line;
        focus_col = std::max(0, col);
    }

    void extend(int line, int col) noexcept {
        focus_line = line;
        focus_col = std::max(0, col);
        has_range = (focus_line != anchor_line || focus_col != anchor_col);
    }

    bool is_nonempty() const noexcept {
        return has_range && anchor_line >= 0 && focus_line >= 0 &&
               (anchor_line != focus_line || anchor_col != focus_col);
    }

    void normalized(int& l0, int& c0, int& l1, int& c1) const noexcept {
        if (anchor_line < focus_line ||
            (anchor_line == focus_line && anchor_col <= focus_col)) {
            l0 = anchor_line;
            c0 = anchor_col;
            l1 = focus_line;
            c1 = focus_col;
        } else {
            l0 = focus_line;
            c0 = focus_col;
            l1 = anchor_line;
            c1 = anchor_col;
        }
    }

    bool line_range(int line_idx, int line_cells, int& out_c0, int& out_c1) const noexcept {
        if (!is_nonempty()) return false;
        int l0 = 0, c0 = 0, l1 = 0, c1 = 0;
        normalized(l0, c0, l1, c1);
        if (line_idx < l0 || line_idx > l1) return false;
        out_c0 = (line_idx == l0) ? std::max(0, c0) : 0;
        out_c1 = (line_idx == l1) ? std::max(0, c1) : std::max(0, line_cells);
        out_c0 = std::min(out_c0, std::max(0, line_cells));
        out_c1 = std::min(out_c1, std::max(0, line_cells));
        return out_c1 > out_c0;
    }

    std::string extract_text(const std::vector<std::string>& plain_lines) const {
        if (!is_nonempty() || plain_lines.empty()) return "";
        int l0 = 0, c0 = 0, l1 = 0, c1 = 0;
        normalized(l0, c0, l1, c1);
        int max_line = static_cast<int>(plain_lines.size()) - 1;
        l0 = std::clamp(l0, 0, max_line);
        l1 = std::clamp(l1, 0, max_line);
        std::string out;
        for (int li = l0; li <= l1; ++li) {
            if (li > l0) out.push_back('\n');
            int start_c = (li == l0) ? c0 : 0;
            int end_c = (li == l1) ? c1 : 1000000;
            std::string piece =
                slice_utf8_cells(plain_lines[static_cast<size_t>(li)], start_c, end_c);
            while (!piece.empty() && piece.back() == ' ') {
                piece.pop_back();
            }
            out += piece;
        }
        return out;
    }
};

}  // namespace tobi::ui
