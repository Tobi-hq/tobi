// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Lightweight TrueColor Markdown + syntax-highlighted fenced code renderer.

#pragma once

#include "terminal.hpp"
#include "themes.hpp"

#include <algorithm>
#include <cctype>
#include <string>
#include <string_view>
#include <unordered_set>
#include <vector>

namespace tobi::ui {

inline std::string trim_sv(std::string_view sv) {
    size_t a = 0;
    while (a < sv.size() && (sv[a] == ' ' || sv[a] == '\t' || sv[a] == '\r' || sv[a] == '\n')) {
        ++a;
    }
    size_t b = sv.size();
    while (b > a &&
           (sv[b - 1] == ' ' || sv[b - 1] == '\t' || sv[b - 1] == '\r' || sv[b - 1] == '\n')) {
        --b;
    }
    return std::string(sv.substr(a, b - a));
}

inline bool is_ident_start(char c) noexcept {
    unsigned char uc = static_cast<unsigned char>(c);
    return std::isalpha(uc) || c == '_';
}

inline bool is_ident_char(char c) noexcept {
    unsigned char uc = static_cast<unsigned char>(c);
    return std::isalnum(uc) || c == '_';
}

inline const std::unordered_set<std::string_view>& keywords_for_lang(std::string_view lang) {
    static const std::unordered_set<std::string_view> kPy = {
        "False", "None", "True", "and", "as", "assert", "async", "await", "break", "class",
        "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
        "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return",
        "try", "while", "with", "yield", "match", "case",
    };
    static const std::unordered_set<std::string_view> kCLike = {
        "auto", "bool", "break", "case", "catch", "char", "class", "const", "constexpr",
        "continue", "default", "delete", "do", "double", "else", "enum", "explicit", "export",
        "extern", "false", "float", "fn", "for", "func", "function", "if", "impl", "import",
        "inline", "int", "let", "long", "mut", "namespace", "new", "noexcept", "null",
        "nullptr", "override", "private", "protected", "pub", "public", "return", "short",
        "signed", "sizeof", "static", "struct", "switch", "template", "this", "throw", "true",
        "try", "typedef", "typename", "uint32_t", "uint64_t", "int64_t", "size_t", "unsigned",
        "using", "var", "virtual", "void", "while", "async", "await",
    };
    static const std::unordered_set<std::string_view> kShell = {
        "if", "then", "else", "elif", "fi", "for", "in", "do", "done", "while", "case", "esac",
        "function", "return", "export", "local", "echo", "exit", "true", "false",
    };
    static const std::unordered_set<std::string_view> kEmpty = {};

    std::string low;
    low.reserve(lang.size());
    for (char c : lang) low.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
    if (low == "py" || low == "python") return kPy;
    if (low == "sh" || low == "bash" || low == "zsh" || low == "ps1" || low == "pwsh") {
        return kShell;
    }
    if (low == "json" || low == "toml" || low == "yaml" || low == "md" || low == "text" ||
        low.empty()) {
        return kEmpty;
    }
    return kCLike;
}

inline std::string highlight_code_line(std::string_view line, std::string_view lang,
                                       const ThemePalette& pal) {
    const auto& kws = keywords_for_lang(lang);
    std::string low_lang;
    for (char c : lang) {
        low_lang.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
    }
    bool hash_comment = (low_lang == "py" || low_lang == "python" || low_lang == "sh" ||
                         low_lang == "bash" || low_lang == "toml" || low_lang == "yaml");
    bool slash_comment = !hash_comment;

    std::string out;
    out.reserve(line.size() + 48);
    out += pal.code_bg;
    out += pal.text_fg;

    size_t i = 0;
    while (i < line.size()) {
        if ((hash_comment && line[i] == '#') ||
            (slash_comment && i + 1 < line.size() && line[i] == '/' && line[i + 1] == '/')) {
            out += pal.comment_fg;
            out.append(line.substr(i));
            break;
        }
        if (line[i] == '"' || line[i] == '\'') {
            char q = line[i];
            size_t j = i + 1;
            while (j < line.size()) {
                if (line[j] == '\\' && j + 1 < line.size()) {
                    j += 2;
                    continue;
                }
                if (line[j] == q) {
                    ++j;
                    break;
                }
                ++j;
            }
            out += pal.str_fg;
            out.append(line.substr(i, j - i));
            out += pal.text_fg;
            i = j;
            continue;
        }
        if (std::isdigit(static_cast<unsigned char>(line[i])) &&
            (i == 0 || !is_ident_char(line[i - 1]))) {
            size_t j = i + 1;
            while (j < line.size() &&
                   (std::isalnum(static_cast<unsigned char>(line[j])) || line[j] == '.' ||
                    line[j] == '_')) {
                ++j;
            }
            out += pal.num_fg;
            out.append(line.substr(i, j - i));
            out += pal.text_fg;
            i = j;
            continue;
        }
        if (is_ident_start(line[i])) {
            size_t j = i + 1;
            while (j < line.size() && is_ident_char(line[j])) ++j;
            std::string_view word = line.substr(i, j - i);
            if (kws.count(word) > 0) {
                out += pal.kw_fg;
                out.append(word);
                out += pal.text_fg;
            } else {
                out.append(word);
            }
            i = j;
            continue;
        }
        out.push_back(line[i]);
        ++i;
    }
    return out;
}

inline void append_repeat_unit(std::string& out, std::string_view unit, size_t count) {
    out.reserve(out.size() + unit.size() * count);
    for (size_t i = 0; i < count; ++i) {
        out.append(unit);
    }
}

template <typename Fn>
inline void scan_inline_md(std::string_view line, Fn&& on_span) {
    // Span kinds: 0=plain, 1=code, 2=bold, 3=italic, 4=bold+italic, 5=strike.
    size_t i = 0;
    size_t plain_start = 0;
    auto flush_plain = [&](size_t end) {
        if (end > plain_start) {
            on_span(0, line.substr(plain_start, end - plain_start));
        }
    };
    while (i < line.size()) {
        if (line[i] == '`') {
            size_t end = line.find('`', i + 1);
            if (end != std::string_view::npos && end > i + 1) {
                flush_plain(i);
                on_span(1, line.substr(i + 1, end - i - 1));
                i = end + 1;
                plain_start = i;
                continue;
            }
        }
        if (i + 3 < line.size() && line[i] == '*' && line[i + 1] == '*' && line[i + 2] == '*' &&
            line[i + 3] != ' ') {
            size_t end = line.find("***", i + 3);
            if (end != std::string_view::npos && end > i + 3 && line[end - 1] != ' ') {
                flush_plain(i);
                on_span(4, line.substr(i + 3, end - i - 3));
                i = end + 3;
                plain_start = i;
                continue;
            }
        }
        if (i + 1 < line.size() && line[i] == '*' && line[i + 1] == '*') {
            size_t end = line.find("**", i + 2);
            if (end != std::string_view::npos && end > i + 2) {
                flush_plain(i);
                on_span(2, line.substr(i + 2, end - i - 2));
                i = end + 2;
                plain_start = i;
                continue;
            }
        }
        if (line[i] == '*' && i + 1 < line.size() && line[i + 1] != ' ' && line[i + 1] != '*') {
            size_t pos = i + 1;
            size_t end = std::string_view::npos;
            while (pos < line.size()) {
                size_t cand = line.find('*', pos);
                if (cand == std::string_view::npos) break;
                if (cand + 1 < line.size() && line[cand + 1] == '*') {
                    pos = cand + 2;
                    continue;
                }
                if (line[cand - 1] != ' ') {
                    end = cand;
                    break;
                }
                pos = cand + 1;
            }
            if (end != std::string_view::npos && end > i + 1) {
                flush_plain(i);
                on_span(3, line.substr(i + 1, end - i - 1));
                i = end + 1;
                plain_start = i;
                continue;
            }
        }
        if (i + 1 < line.size() && line[i] == '~' && line[i + 1] == '~' &&
            i + 2 < line.size() && line[i + 2] != ' ') {
            size_t end = line.find("~~", i + 2);
            if (end != std::string_view::npos && end > i + 2 && line[end - 1] != ' ') {
                flush_plain(i);
                on_span(5, line.substr(i + 2, end - i - 2));
                i = end + 2;
                plain_start = i;
                continue;
            }
        }
        ++i;
    }
    flush_plain(line.size());
}

inline std::string style_inline_md(std::string_view line, const ThemePalette& pal,
                                   const char* active_bg, const char* base_fg,
                                   bool base_bold = false) {
    std::string out;
    out.reserve(line.size() + 32);
    auto emit_base = [&]() {
        out += active_bg;
        out += base_fg;
        if (base_bold) out += "\x1b[1m";
    };
    emit_base();

    scan_inline_md(line, [&](int kind, std::string_view span) {
        if (kind == 0) {
            out.append(span);
        } else if (kind == 1) {
            out += pal.code_bg;
            out += pal.primary_fg;
            out.append(span);
            out += "\x1b[22m";
            emit_base();
        } else if (kind == 2) {
            out += "\x1b[1m";
            out.append(span);
            if (!base_bold) out += "\x1b[22m";
        } else if (kind == 3) {
            out += "\x1b[3m";
            out.append(span);
            out += "\x1b[23m";
        } else if (kind == 4) {
            out += "\x1b[1m\x1b[3m";
            out.append(span);
            out += "\x1b[23m";
            if (!base_bold) out += "\x1b[22m";
        } else if (kind == 5) {
            out += "\x1b[9m";
            out.append(span);
            out += "\x1b[29m";
        }
    });
    return out;
}

inline std::string strip_inline_md_markers(std::string_view line) {
    std::string out;
    out.reserve(line.size());
    scan_inline_md(line, [&](int /*kind*/, std::string_view span) { out.append(span); });
    return out;
}

enum class TableAlign { Left, Center, Right };

inline bool parse_table_cells(std::string_view raw, std::vector<std::string>& cells) {
    cells.clear();
    std::string trimmed = trim_sv(raw);
    if (trimmed.empty() || trimmed.find('|') == std::string::npos) return false;

    std::string_view sv(trimmed);
    if (!sv.empty() && sv.front() == '|') sv.remove_prefix(1);
    if (!sv.empty() && sv.back() == '|') {
        if (sv.size() < 2 || sv[sv.size() - 2] != '\\') {
            sv.remove_suffix(1);
        }
    }

    std::string cur;
    bool in_code = false;
    for (size_t i = 0; i < sv.size(); ++i) {
        char c = sv[i];
        if (c == '\\' && i + 1 < sv.size() && sv[i + 1] == '|') {
            cur.push_back('|');
            ++i;
            continue;
        }
        if (c == '`') in_code = !in_code;
        if (c == '|' && !in_code) {
            cells.push_back(trim_sv(cur));
            cur.clear();
            continue;
        }
        cur.push_back(c);
    }
    cells.push_back(trim_sv(cur));
    return !cells.empty();
}

inline bool parse_table_delimiter(std::string_view raw, std::vector<TableAlign>& aligns) {
    aligns.clear();
    std::vector<std::string> cells;
    if (!parse_table_cells(raw, cells)) return false;

    for (const auto& cell : cells) {
        if (cell.empty()) return false;
        std::string_view sv(cell);
        bool left_colon = (!sv.empty() && sv.front() == ':');
        if (left_colon) sv.remove_prefix(1);
        bool right_colon = (!sv.empty() && sv.back() == ':');
        if (right_colon) sv.remove_suffix(1);
        if (sv.empty()) return false;
        for (char c : sv) {
            if (c != '-') return false;
        }
        if (left_colon && right_colon) {
            aligns.push_back(TableAlign::Center);
        } else if (right_colon) {
            aligns.push_back(TableAlign::Right);
        } else {
            aligns.push_back(TableAlign::Left);
        }
    }
    return !aligns.empty();
}

inline void append_aligned_table_cell(std::string& out, std::string_view cell_raw,
                                      size_t rendered_w, size_t col_w, TableAlign align,
                                      const ThemePalette& pal, const char* cell_bg,
                                      const char* cell_fg, bool is_bold, bool use_inline_md) {
    size_t pad = (col_w > rendered_w) ? (col_w - rendered_w) : 0;
    size_t left_pad = 0;
    if (align == TableAlign::Center) {
        left_pad = pad / 2;
    } else if (align == TableAlign::Right) {
        left_pad = pad;
    }
    size_t right_pad = pad - left_pad;
    if (left_pad > 0) {
        out += cell_bg;
        out.append(left_pad, ' ');
    }
    if (use_inline_md) {
        out += style_inline_md(cell_raw, pal, cell_bg, cell_fg, is_bold);
    } else {
        out += cell_bg;
        out += cell_fg;
        if (is_bold) out += "\x1b[1m";
        out.append(cell_raw);
        if (is_bold) out += "\x1b[22m";
    }
    if (right_pad > 0) {
        out += cell_bg;
        out.append(right_pad, ' ');
    }
}

inline void append_table_border(std::vector<RenderLine>& vlines,
                                const std::vector<size_t>& col_w, const char* left,
                                const char* mid, const char* right, const ThemePalette& pal,
                                const char* base_bg) {
    std::string line = " ";
    line += base_bg;
    line += pal.border_fg;
    line += left;
    size_t total_cells = 2;  // leading space + left corner
    for (size_t c = 0; c < col_w.size(); ++c) {
        if (c > 0) {
            line += mid;
            total_cells += 1;
        }
        append_repeat_unit(line, "\xE2\x94\x80", col_w[c] + 2);
        total_cells += col_w[c] + 2;
    }
    line += right;
    total_cells += 1;
    vlines.push_back(RenderLine{std::move(line), total_cells, base_bg});
}

inline bool render_markdown_table(std::vector<RenderLine>& vlines,
                                  const std::vector<std::vector<std::string>>& rows,
                                  const std::vector<TableAlign>& aligns, int inner_w,
                                  const ThemePalette& pal, const char* base_bg) {
    const size_t ncols = aligns.size();
    const int min_table_w = 2 + 4 * static_cast<int>(ncols);
    if (ncols == 0 || rows.empty() || inner_w < min_table_w) return false;

    std::vector<size_t> col_w(ncols, 1);
    for (const auto& row : rows) {
        for (size_t c = 0; c < ncols; ++c) {
            if (c < row.size()) {
                std::string plain = strip_inline_md_markers(row[c]);
                col_w[c] = std::max(col_w[c], tobi::term::utf8_display_width(plain));
            }
        }
    }

    const size_t avail = static_cast<size_t>(inner_w - (2 + 3 * static_cast<int>(ncols)));
    auto sum_w = [&]() {
        size_t s = 0;
        for (size_t w : col_w) s += w;
        return s;
    };
    const size_t min_col = (avail >= ncols * 2) ? 2 : 1;
    while (sum_w() > avail) {
        size_t widest = 0;
        for (size_t c = 1; c < ncols; ++c) {
            if (col_w[c] > col_w[widest]) widest = c;
        }
        if (col_w[widest] <= min_col) break;
        --col_w[widest];
    }

    append_table_border(vlines, col_w, "\xE2\x94\x8C", "\xE2\x94\xAC", "\xE2\x94\x90", pal,
                        base_bg);

    for (size_t r = 0; r < rows.size(); ++r) {
        const bool is_header = (r == 0);
        const char* cell_bg = is_header ? pal.header_bg : base_bg;
        const char* cell_fg = is_header ? pal.primary_fg : pal.text_fg;

        struct CellLines {
            std::vector<std::string> sub;
            bool fits_single = true;
            size_t single_w = 0;
        };
        std::vector<CellLines> prepared(ncols);
        size_t row_height = 1;
        for (size_t c = 0; c < ncols; ++c) {
            std::string raw_cell = (c < rows[r].size()) ? rows[r][c] : std::string{};
            std::string plain = strip_inline_md_markers(raw_cell);
            size_t pw = tobi::term::utf8_display_width(plain);
            if (pw <= col_w[c]) {
                prepared[c].sub.push_back(std::move(raw_cell));
                prepared[c].fits_single = true;
                prepared[c].single_w = pw;
            } else {
                prepared[c].sub = tobi::term::wrap_lines_cells(plain, static_cast<int>(col_w[c]));
                if (prepared[c].sub.empty()) prepared[c].sub.push_back("");
                prepared[c].fits_single = false;
            }
            row_height = std::max(row_height, prepared[c].sub.size());
        }

        for (size_t sub_idx = 0; sub_idx < row_height; ++sub_idx) {
            std::string line = " ";
            line += base_bg;
            line += pal.border_fg;
            line += "\xE2\x94\x82";
            size_t total_cells = 2;  // leading space + left pipe
            for (size_t c = 0; c < ncols; ++c) {
                line += cell_bg;
                line.push_back(' ');
                total_cells += 1;

                if (sub_idx < prepared[c].sub.size()) {
                    const std::string& cell_text = prepared[c].sub[sub_idx];
                    size_t w = prepared[c].fits_single
                                   ? prepared[c].single_w
                                   : tobi::term::utf8_display_width(cell_text);
                    append_aligned_table_cell(line, cell_text, w, col_w[c], aligns[c], pal,
                                              cell_bg, cell_fg, is_header,
                                              prepared[c].fits_single);
                } else {
                    line += cell_bg;
                    line.append(col_w[c], ' ');
                }
                total_cells += col_w[c];

                line += cell_bg;
                line.push_back(' ');
                line += base_bg;
                line += pal.border_fg;
                line += "\xE2\x94\x82";
                total_cells += 2;
            }
            vlines.push_back(RenderLine{std::move(line), total_cells, base_bg});
        }

        if (is_header && rows.size() > 1) {
            append_table_border(vlines, col_w, "\xE2\x94\x9C", "\xE2\x94\xBC", "\xE2\x94\xA4",
                                pal, base_bg);
        }
    }

    append_table_border(vlines, col_w, "\xE2\x94\x94", "\xE2\x94\xB4", "\xE2\x94\x98", pal,
                        base_bg);
    return true;
}

inline void append_markdown_lines(std::vector<RenderLine>& vlines, const std::string& text,
                                  int inner_w, const ThemePalette& pal,
                                  const char* row_bg = nullptr) {
    const char* base_bg = row_bg ? row_bg : pal.bg;
    std::vector<std::string_view> lines;
    {
        size_t pos = 0;
        std::string_view sv(text);
        while (pos <= sv.size()) {
            size_t nl = sv.find('\n', pos);
            std::string_view raw =
                (nl == std::string_view::npos) ? sv.substr(pos) : sv.substr(pos, nl - pos);
            if (!raw.empty() && raw.back() == '\r') raw.remove_suffix(1);
            lines.push_back(raw);
            if (nl == std::string_view::npos) break;
            pos = nl + 1;
        }
    }

    bool in_code = false;
    std::string code_lang;
    for (size_t li = 0; li < lines.size(); ++li) {
        std::string_view raw = lines[li];
        std::string trimmed = trim_sv(raw);

        if (trimmed.rfind("```", 0) == 0) {
            if (!in_code) {
                in_code = true;
                code_lang = trim_sv(std::string_view(trimmed).substr(3));
                if (!code_lang.empty()) {
                    std::string hdr =
                        " " + tobi::term::utf8_truncate_cells(
                                  code_lang, static_cast<size_t>(std::max(4, inner_w - 2)), true);
                    vlines.push_back(RenderLine{
                        std::string(pal.code_bg) + pal.muted_fg + hdr,
                        tobi::term::utf8_display_width(hdr),
                        pal.code_bg,
                    });
                }
            } else {
                in_code = false;
                code_lang.clear();
            }
            continue;
        }
        if (in_code) {
            auto wrapped = tobi::term::wrap_lines_cells(raw, std::max(8, inner_w - 2));
            for (const auto& w : wrapped) {
                std::string padded = " " + w;
                vlines.push_back(RenderLine{
                    highlight_code_line(padded, code_lang, pal),
                    tobi::term::utf8_display_width(padded),
                    pal.code_bg,
                });
            }
            continue;
        }

        // GFM pipe table: header row + delimiter row + 0..N body rows.
        if (li + 1 < lines.size() && raw.find('|') != std::string_view::npos) {
            std::vector<TableAlign> aligns;
            std::vector<std::string> header_cells;
            if (parse_table_delimiter(lines[li + 1], aligns) &&
                parse_table_cells(raw, header_cells) && header_cells.size() == aligns.size()) {
                std::vector<std::vector<std::string>> rows;
                rows.push_back(std::move(header_cells));
                size_t end_li = li + 1;
                while (end_li + 1 < lines.size()) {
                    std::string next_trim = trim_sv(lines[end_li + 1]);
                    if (next_trim.empty() || next_trim.rfind("```", 0) == 0 ||
                        next_trim.find('|') == std::string::npos) {
                        break;
                    }
                    std::vector<std::string> body_cells;
                    if (!parse_table_cells(lines[end_li + 1], body_cells)) break;
                    rows.push_back(std::move(body_cells));
                    ++end_li;
                }
                if (render_markdown_table(vlines, rows, aligns, inner_w, pal, base_bg)) {
                    li = end_li;
                    continue;
                }
            }
        }

        if (raw.empty()) {
            vlines.push_back(RenderLine{"", 0, base_bg});
            continue;
        }

        size_t hashes = 0;
        while (hashes < raw.size() && raw[hashes] == '#') ++hashes;
        if (hashes >= 1 && hashes <= 6 && hashes < raw.size() && raw[hashes] == ' ') {
            std::string_view heading = raw.substr(hashes + 1);
            auto wrapped = tobi::term::wrap_lines_cells(heading, std::max(8, inner_w - 1));
            for (const auto& w : wrapped) {
                std::string plain = strip_inline_md_markers(w);
                std::string styled = style_inline_md(w, pal, base_bg, pal.primary_fg, true);
                vlines.push_back(
                    RenderLine{" " + styled, 1 + tobi::term::utf8_display_width(plain), base_bg});
            }
        } else if (raw.rfind("> ", 0) == 0) {
            std::string_view rest = raw.substr(2);
            auto wrapped = tobi::term::wrap_lines_cells(rest, std::max(8, inner_w - 3));
            for (const auto& w : wrapped) {
                std::string plain = strip_inline_md_markers(w);
                std::string styled =
                    std::string(" ") + pal.border_fg + "\xE2\x96\x8E " +
                    style_inline_md(w, pal, base_bg, pal.muted_fg);
                vlines.push_back(
                    RenderLine{styled, 3 + tobi::term::utf8_display_width(plain), base_bg});
            }
        } else if (raw.rfind("- ", 0) == 0 || raw.rfind("* ", 0) == 0) {
            std::string_view rest = raw.substr(2);
            auto wrapped = tobi::term::wrap_lines_cells(rest, std::max(8, inner_w - 3));
            for (size_t wi = 0; wi < wrapped.size(); ++wi) {
                std::string plain = strip_inline_md_markers(wrapped[wi]);
                std::string styled = style_inline_md(wrapped[wi], pal, base_bg, pal.text_fg);
                std::string lead =
                    (wi == 0) ? (std::string(" ") + pal.primary_fg + "\xE2\x80\xA2 ") : "   ";
                vlines.push_back(
                    RenderLine{lead + styled, 3 + tobi::term::utf8_display_width(plain), base_bg});
            }
        } else {
            auto wrapped = tobi::term::wrap_lines_cells(raw, std::max(8, inner_w - 1));
            for (const auto& w : wrapped) {
                std::string plain = strip_inline_md_markers(w);
                std::string styled = style_inline_md(w, pal, base_bg, pal.text_fg);
                vlines.push_back(
                    RenderLine{" " + styled, 1 + tobi::term::utf8_display_width(plain), base_bg});
            }
        }
    }
}

}  // namespace tobi::ui
