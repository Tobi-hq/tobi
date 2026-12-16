// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// 24-bit TrueColor theme registry and live syntax diff preview for Tobi Native C++ TUI.

#pragma once

#include "terminal.hpp"

#include <algorithm>
#include <string>
#include <string_view>
#include <vector>

namespace tobi::ui {

struct ThemePalette {
    const char* name;
    bool is_dark;
    const char* bg;
    const char* header_bg;
    const char* surface_bg;
    const char* code_bg;
    const char* border_fg;
    const char* primary_fg;
    const char* primary_bg;
    const char* accent_fg;
    const char* green_fg;
    const char* text_fg;
    const char* muted_fg;
    const char* error_fg;
    const char* diff_add_bg;
    const char* diff_del_bg;
    const char* kw_fg;
    const char* str_fg;
    const char* num_fg;
    const char* comment_fg;
};

struct RenderLine {
    std::string styled;
    size_t cells = 0;
    const char* row_bg = "";
};

inline const std::vector<ThemePalette>& theme_catalog() {
    static const std::vector<ThemePalette> kThemes = {
        {"default", true,
         "\x1b[48;2;18;19;24m", "\x1b[48;2;27;29;38m", "\x1b[48;2;35;38;51m",
         "\x1b[48;2;24;26;34m", "\x1b[38;2;58;63;84m", "\x1b[38;2;56;189;248m",
         "\x1b[48;2;2;132;199m", "\x1b[38;2;251;191;36m", "\x1b[38;2;74;222;128m",
         "\x1b[38;2;230;233;242m", "\x1b[38;2;139;147;167m", "\x1b[38;2;248;113;113m",
         "\x1b[48;2;25;53;36m", "\x1b[48;2;59;29;36m",
         "\x1b[38;2;192;132;252m", "\x1b[38;2;134;239;172m", "\x1b[38;2;251;191;36m",
         "\x1b[38;2;107;114;128m"},
        {"textual-dark", true,
         "\x1b[48;2;18;18;18m", "\x1b[48;2;30;30;30m", "\x1b[48;2;38;38;42m",
         "\x1b[48;2;24;24;28m", "\x1b[38;2;68;71;90m", "\x1b[38;2;1;120;212m",
         "\x1b[48;2;1;120;212m", "\x1b[38;2;255;166;43m", "\x1b[38;2;78;191;113m",
         "\x1b[38;2;224;224;224m", "\x1b[38;2;136;136;148m", "\x1b[38;2;186;60;91m",
         "\x1b[48;2;25;53;36m", "\x1b[48;2;59;29;36m",
         "\x1b[38;2;86;156;214m", "\x1b[38;2;206;145;120m", "\x1b[38;2;181;206;168m",
         "\x1b[38;2;106;153;85m"},
        {"textual-light", false,
         "\x1b[48;2;248;250;252m", "\x1b[48;2;238;242;247m", "\x1b[48;2;226;232;240m",
         "\x1b[48;2;241;245;249m", "\x1b[38;2;148;163;184m", "\x1b[38;2;2;132;199m",
         "\x1b[48;2;2;132;199m", "\x1b[38;2;217;119;6m", "\x1b[38;2;22;163;74m",
         "\x1b[38;2;15;23;42m", "\x1b[38;2;100;116;139m", "\x1b[38;2;220;38;38m",
         "\x1b[48;2;212;248;219m", "\x1b[48;2;255;220;224m",
         "\x1b[38;2;124;58;237m", "\x1b[38;2;22;163;74m", "\x1b[38;2;217;119;6m",
         "\x1b[38;2;148;163;184m"},
        {"nord", true,
         "\x1b[48;2;46;52;64m", "\x1b[48;2;59;66;82m", "\x1b[48;2;67;76;94m",
         "\x1b[48;2;40;46;57m", "\x1b[38;2;76;86;106m", "\x1b[38;2;136;192;208m",
         "\x1b[48;2;94;129;172m", "\x1b[38;2;235;203;139m", "\x1b[38;2;163;190;140m",
         "\x1b[38;2;236;239;244m", "\x1b[38;2;154;165;186m", "\x1b[38;2;191;97;106m",
         "\x1b[48;2;48;68;58m", "\x1b[48;2;74;45;52m",
         "\x1b[38;2;129;161;193m", "\x1b[38;2;163;190;140m", "\x1b[38;2;180;142;173m",
         "\x1b[38;2;97;110;136m"},
        {"gruvbox", true,
         "\x1b[48;2;40;40;40m", "\x1b[48;2;50;48;47m", "\x1b[48;2;60;56;54m",
         "\x1b[48;2;29;32;33m", "\x1b[38;2;102;92;84m", "\x1b[38;2;131;165;152m",
         "\x1b[48;2;69;133;136m", "\x1b[38;2;250;189;47m", "\x1b[38;2;184;187;38m",
         "\x1b[38;2;235;219;178m", "\x1b[38;2;168;153;132m", "\x1b[38;2;251;73;52m",
         "\x1b[48;2;50;64;36m", "\x1b[48;2;76;36;32m",
         "\x1b[38;2;251;73;52m", "\x1b[38;2;184;187;38m", "\x1b[38;2;211;134;155m",
         "\x1b[38;2;146;131;116m"},
        {"catppuccin-mocha", true,
         "\x1b[48;2;30;30;46m", "\x1b[48;2;24;24;37m", "\x1b[48;2;49;50;68m",
         "\x1b[48;2;17;17;27m", "\x1b[38;2;88;91;112m", "\x1b[38;2;137;180;250m",
         "\x1b[48;2;116;199;236m", "\x1b[38;2;249;226;175m", "\x1b[38;2;166;227;161m",
         "\x1b[38;2;205;214;244m", "\x1b[38;2;147;153;178m", "\x1b[38;2;243;139;168m",
         "\x1b[48;2;34;58;46m", "\x1b[48;2;68;34;46m",
         "\x1b[38;2;203;166;247m", "\x1b[38;2;166;227;161m", "\x1b[38;2;250;179;135m",
         "\x1b[38;2;108;112;134m"},
        {"dracula", true,
         "\x1b[48;2;40;42;54m", "\x1b[48;2;33;34;44m", "\x1b[48;2;68;71;90m",
         "\x1b[48;2;30;31;41m", "\x1b[38;2;98;114;164m", "\x1b[38;2;189;147;249m",
         "\x1b[48;2;98;114;164m", "\x1b[38;2;241;250;140m", "\x1b[38;2;80;250;123m",
         "\x1b[38;2;248;248;242m", "\x1b[38;2;139;150;190m", "\x1b[38;2;255;85;85m",
         "\x1b[48;2;32;62;48m", "\x1b[48;2;72;32;42m",
         "\x1b[38;2;255;121;198m", "\x1b[38;2;241;250;140m", "\x1b[38;2;189;147;249m",
         "\x1b[38;2;98;114;164m"},
        {"tokyo-night", true,
         "\x1b[48;2;26;27;38m", "\x1b[48;2;22;22;30m", "\x1b[48;2;36;40;59m",
         "\x1b[48;2;20;21;30m", "\x1b[38;2;65;72;104m", "\x1b[38;2;122;162;247m",
         "\x1b[48;2;61;89;161m", "\x1b[38;2;224;175;104m", "\x1b[38;2;158;206;106m",
         "\x1b[38;2;192;202;245m", "\x1b[38;2;120;128;164m", "\x1b[38;2;247;118;142m",
         "\x1b[48;2;30;58;46m", "\x1b[48;2;66;32;44m",
         "\x1b[38;2;187;154;247m", "\x1b[38;2;158;206;106m", "\x1b[38;2;255;158;100m",
         "\x1b[38;2;86;95;137m"},
        {"monokai", true,
         "\x1b[48;2;39;40;34m", "\x1b[48;2;30;31;26m", "\x1b[48;2;62;61;50m",
         "\x1b[48;2;29;30;25m", "\x1b[38;2;117;113;94m", "\x1b[38;2;102;217;239m",
         "\x1b[48;2;166;226;46m", "\x1b[38;2;253;151;31m", "\x1b[38;2;166;226;46m",
         "\x1b[38;2;248;248;242m", "\x1b[38;2;144;142;128m", "\x1b[38;2;249;38;114m",
         "\x1b[48;2;42;60;32m", "\x1b[48;2;72;28;44m",
         "\x1b[38;2;249;38;114m", "\x1b[38;2;230;219;116m", "\x1b[38;2;174;129;255m",
         "\x1b[38;2;117;113;94m"},
        {"ocean", true,
         "\x1b[48;2;13;18;28m", "\x1b[48;2;20;28;44m", "\x1b[48;2;27;38;59m",
         "\x1b[48;2;17;24;38m", "\x1b[38;2;52;73;109m", "\x1b[38;2;96;165;250m",
         "\x1b[48;2;37;99;235m", "\x1b[38;2;56;189;248m", "\x1b[38;2;52;211;153m",
         "\x1b[38;2;226;232;240m", "\x1b[38;2;148;163;184m", "\x1b[38;2;248;113;113m",
         "\x1b[48;2;22;54;44m", "\x1b[48;2;64;28;38m",
         "\x1b[38;2;147;197;253m", "\x1b[38;2;110;231;183m", "\x1b[38;2;253;186;116m",
         "\x1b[38;2;100;116;139m"},
        {"amber", true,
         "\x1b[48;2;22;18;14m", "\x1b[48;2;34;27;20m", "\x1b[48;2;46;36;27m",
         "\x1b[48;2;28;22;17m", "\x1b[38;2;92;70;48m", "\x1b[38;2;251;191;36m",
         "\x1b[48;2;180;83;9m", "\x1b[38;2;245;158;11m", "\x1b[38;2;163;230;53m",
         "\x1b[38;2;245;239;230m", "\x1b[38;2;168;154;138m", "\x1b[38;2;248;113;113m",
         "\x1b[48;2;44;56;24m", "\x1b[48;2;68;30;26m",
         "\x1b[38;2;251;191;36m", "\x1b[38;2;190;242;100m", "\x1b[38;2;253;186;116m",
         "\x1b[38;2;140;124;108m"},
        {"mono", true,
         "\x1b[48;2;16;16;16m", "\x1b[48;2;26;26;26m", "\x1b[48;2;38;38;38m",
         "\x1b[48;2;22;22;22m", "\x1b[38;2;74;74;74m", "\x1b[38;2;229;229;229m",
         "\x1b[48;2;82;82;82m", "\x1b[38;2;212;212;212m", "\x1b[38;2;180;180;180m",
         "\x1b[38;2;240;240;240m", "\x1b[38;2;140;140;140m", "\x1b[38;2;235;120;120m",
         "\x1b[48;2;36;48;36m", "\x1b[48;2;56;32;32m",
         "\x1b[38;2;255;255;255m", "\x1b[38;2;200;200;200m", "\x1b[38;2;180;180;180m",
         "\x1b[38;2;115;115;115m"},
    };
    return kThemes;
}

inline std::vector<std::string> all_theme_names() {
    std::vector<std::string> names;
    names.reserve(theme_catalog().size());
    for (const auto& t : theme_catalog()) names.emplace_back(t.name);
    return names;
}

inline bool has_theme(std::string_view name) {
    for (const auto& t : theme_catalog()) {
        if (name == t.name) return true;
    }
    return false;
}

inline const ThemePalette& get_theme_palette(std::string_view name) {
    for (const auto& t : theme_catalog()) {
        if (name == t.name) return t;
    }
    return theme_catalog()[0];
}

inline std::vector<RenderLine> render_theme_diff_preview(const ThemePalette& pal, int width) {
    struct DiffRow {
        const char* ln;
        const char* marker;
        const char* code;
        int kind;  // 0=normal, 1=add, -1=del
    };
    static constexpr DiffRow kRows[] = {
        {"31 ", " ", "fn summarize(users: &[User]) -> String {", 0},
        {"32 ", "-", "  let n = users.iter().filter(|u| u.ok);", -1},
        {"32 ", "+", "  let n = users.iter().filter(|u| u.ok).count();", 1},
        {"33 ", " ", "  let names: Vec<_> = users.map(User::name);", 0},
        {"34 ", "-", "  format!(\"{} active: {:?}\", n, names)", -1},
        {"34 ", "+", "  format!(\"{n} active: {}\", names.join(\", \"))", 1},
        {"35 ", "+", "    .trim().to_string()", 1},
        {"36 ", " ", "}", 0},
    };

    int w = std::max(18, width);
    std::vector<RenderLine> out;
    std::string hdr = tobi::term::utf8_truncate_cells(
        std::string("Theme: ") + pal.name, static_cast<size_t>(w), true);
    out.push_back(RenderLine{
        std::string("\x1b[1m") + pal.primary_fg + hdr + "\x1b[22m",
        tobi::term::utf8_display_width(hdr),
        pal.surface_bg,
    });
    out.push_back(RenderLine{"", 0, pal.surface_bg});

    for (const auto& r : kRows) {
        std::string raw = std::string(r.ln) + r.marker + " " + r.code;
        std::string fit = tobi::term::utf8_truncate_cells(raw, static_cast<size_t>(w), true);
        size_t fit_w = tobi::term::utf8_display_width(fit);
        std::string ln_part = fit.substr(0, std::min<size_t>(3, fit.size()));
        std::string mk_part = fit.size() > 3 ? fit.substr(3, std::min<size_t>(2, fit.size() - 3)) : "";
        std::string cd_part = fit.size() > 5 ? fit.substr(5) : "";

        const char* bg = pal.surface_bg;
        const char* mk_fg = pal.muted_fg;
        const char* cd_fg = pal.text_fg;
        if (r.kind > 0) {
            bg = pal.diff_add_bg;
            mk_fg = pal.green_fg;
            cd_fg = pal.green_fg;
        } else if (r.kind < 0) {
            bg = pal.diff_del_bg;
            mk_fg = pal.error_fg;
            cd_fg = pal.error_fg;
        }
        std::string styled = std::string(bg) + pal.muted_fg + ln_part + mk_fg + mk_part +
                             cd_fg + cd_part;
        out.push_back(RenderLine{std::move(styled), fit_w, bg});
    }
    return out;
}

}  // namespace tobi::ui
