// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Fullscreen VT100 frame rendering: header, transcript, overlays, composer, footer.

#include "fullscreen_app.hpp"

#include "markdown.hpp"
#include "themes.hpp"

#include <algorithm>
#include <chrono>
#include <iomanip>
#include <mutex>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

namespace tobi::app {

namespace {

constexpr const char* kSpinnerFrames[10] = {
    "\xE2\xA0\x8B", "\xE2\xA0\x99", "\xE2\xA0\xB9", "\xE2\xA0\xB8", "\xE2\xA0\xBC",
    "\xE2\xA0\xB4", "\xE2\xA0\xA6", "\xE2\xA0\xA7", "\xE2\xA0\x87", "\xE2\xA0\x8F"};

void move_to(std::string& dst, int row, int col) {
    dst += "\x1b[";
    dst += std::to_string(row);
    dst.push_back(';');
    dst += std::to_string(col);
    dst.push_back('H');
}

void emit_row_at(std::string& dst, int row, const std::string& styled, const char* row_bg) {
    move_to(dst, row, 1);
    dst += row_bg;
    dst += styled;
    dst += row_bg;
    dst += "\x1b[K\x1b[0m";
}

void render_header(std::string& frame, int cols, int& cur_row, bool provider_cfg,
                   const std::string& ws_short, bool plan_mode, int running_tasks,
                   int running_agents, int pending_reviews, const tobi::ui::ThemePalette& pal) {
    std::string r1_plain = "  >_ Tobi (v" + std::string(kVersion) + ")";
    std::string r1_styled = std::string("  \x1b[1m") + pal.primary_fg + ">_\x1b[22m \x1b[1m" +
                            pal.text_fg + "Tobi\x1b[22m " + pal.muted_fg + "(v" +
                            std::string(kVersion) + ")";
    if (!provider_cfg) {
        std::string warn = "  (no API key \xE2\x80\x94 run /connect)";
        if (tobi::term::utf8_display_width(r1_plain + warn) <= static_cast<size_t>(cols)) {
            r1_plain += warn;
            r1_styled += std::string(pal.accent_fg) + warn;
        }
    }
    if (plan_mode) {
        std::string pb = "  PLAN";
        if (tobi::term::utf8_display_width(r1_plain + pb) <= static_cast<size_t>(cols)) {
            r1_plain += pb;
            r1_styled += std::string("\x1b[1m") + pal.accent_fg + pb + "\x1b[22m";
        }
    }
    if (running_tasks > 0) {
        std::string b = "  tasks:" + std::to_string(running_tasks);
        if (tobi::term::utf8_display_width(r1_plain + b) <= static_cast<size_t>(cols)) {
            r1_plain += b;
            r1_styled += std::string(pal.primary_fg) + b;
        }
    }
    if (running_agents > 0) {
        std::string b = "  agents:" + std::to_string(running_agents);
        if (tobi::term::utf8_display_width(r1_plain + b) <= static_cast<size_t>(cols)) {
            r1_plain += b;
            r1_styled += std::string(pal.accent_fg) + b;
        }
    }
    if (pending_reviews > 0) {
        std::string b = "  review:" + std::to_string(pending_reviews);
        if (tobi::term::utf8_display_width(r1_plain + b) <= static_cast<size_t>(cols)) {
            r1_plain += b;
            r1_styled += std::string(pal.green_fg) + b;
        }
    }
    emit_row_at(frame, cur_row++, r1_styled, pal.header_bg);

    std::string ws_fit = tobi::term::utf8_truncate_cells(
        ws_short, static_cast<size_t>(std::max(10, cols - 4)), true);
    std::string r2_styled = std::string("  ") + pal.muted_fg + ws_fit;
    emit_row_at(frame, cur_row++, r2_styled, pal.header_bg);

    std::string rule = std::string(pal.border_fg) +
                       tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(cols));
    emit_row_at(frame, cur_row++, rule, pal.bg);
}

std::vector<tobi::ui::RenderLine> build_transcript_lines(
    const std::vector<TranscriptEntry>& transcript, int inner_w, size_t spinner_idx,
    const tobi::ui::ThemePalette& pal, std::vector<int>& line_collapsible_idx) {
    std::vector<tobi::ui::RenderLine> vlines;
    line_collapsible_idx.clear();
    auto push_line = [&](tobi::ui::RenderLine rl, int collapsible_entry_idx = -1) {
        vlines.push_back(std::move(rl));
        line_collapsible_idx.push_back(collapsible_entry_idx);
    };

    for (size_t entry_idx = 0; entry_idx < transcript.size(); ++entry_idx) {
        const auto& entry = transcript[entry_idx];
        if (entry.role == "user") {
            push_line(tobi::ui::RenderLine{"", 0, pal.bg});
            auto wrapped = tobi::term::wrap_lines_cells(entry.text, std::max(8, inner_w - 4));
            for (size_t wi = 0; wi < wrapped.size(); ++wi) {
                std::string pfx = (wi == 0) ? (std::string(" ") + pal.primary_fg + "> ") : "   ";
                std::string styled = pfx + pal.text_fg + wrapped[wi];
                size_t wcells = 3 + tobi::term::utf8_display_width(wrapped[wi]);
                push_line(tobi::ui::RenderLine{styled, wcells, pal.surface_bg});
            }
        } else if (entry.role == "assistant") {
            push_line(tobi::ui::RenderLine{"", 0, pal.bg});
            size_t before = vlines.size();
            tobi::ui::append_markdown_lines(vlines, entry.text, inner_w, pal);
            while (line_collapsible_idx.size() < vlines.size()) {
                line_collapsible_idx.push_back(-1);
            }
            (void)before;
        } else if (entry.role == "cmd_output") {
            push_line(tobi::ui::RenderLine{"", 0, pal.bg});
            auto wrapped = tobi::term::wrap_lines_cells(entry.text, std::max(8, inner_w - 3));
            for (const auto& w : wrapped) {
                std::string styled = std::string(" ") + pal.primary_fg + "\xE2\x96\x8E " +
                                     pal.text_fg + w;
                push_line(tobi::ui::RenderLine{
                    styled, 3 + tobi::term::utf8_display_width(w), pal.bg});
            }
        } else if (entry.role == "tool_group") {
            push_line(tobi::ui::RenderLine{"", 0, pal.bg});
            bool any_run = false;
            for (const auto& tc : entry.tool_calls) {
                if (tc.running) {
                    any_run = true;
                    break;
                }
            }
            std::string summary = tobi::ui::summarize_tool_group(entry.tool_calls);
            std::string hint = entry.expanded ? "  (Ctrl+O collapse)" : "  (Ctrl+O expand)";
            std::string arrow = any_run ? kSpinnerFrames[spinner_idx % 10]
                                        : (entry.expanded ? "\xE2\x96\xBC" : "\xE2\x96\xB6");
            std::string hdr_plain = " " + arrow + " " + summary + hint;
            std::string fit = tobi::term::utf8_truncate_cells(
                hdr_plain, static_cast<size_t>(std::max(10, inner_w)), true);
            std::string styled = std::string(" ") + (any_run ? pal.accent_fg : pal.primary_fg) +
                                 arrow + " " + summary + pal.muted_fg + hint;
            if (fit.size() < hdr_plain.size()) {
                styled = std::string(any_run ? pal.accent_fg : pal.primary_fg) + fit;
            }
            push_line(
                tobi::ui::RenderLine{
                    styled, std::min(tobi::term::utf8_display_width(fit), static_cast<size_t>(inner_w)),
                    pal.bg},
                static_cast<int>(entry_idx));
            if (entry.expanded) {
                for (const auto& tc : entry.tool_calls) {
                    std::string detail = tc.running
                                             ? (tc.tool_name +
                                                (tc.args_summary.empty() ? "" : ("(" + tc.args_summary + ")")) +
                                                " [running]")
                                             : (tc.status_line.empty() ? tc.tool_name : tc.status_line);
                    auto wrapped = tobi::term::wrap_lines_cells(detail, std::max(8, inner_w - 4));
                    for (const auto& w : wrapped) {
                        push_line(tobi::ui::RenderLine{
                            std::string("   ") + (tc.ok ? pal.muted_fg : pal.error_fg) + w,
                            3 + tobi::term::utf8_display_width(w), pal.bg});
                    }
                }
            }
        } else if (entry.role == "folded") {
            push_line(tobi::ui::RenderLine{"", 0, pal.bg});
            std::string marker = entry.expanded ? "\xE2\x97\x87" : "\xE2\x97\x86";
            std::string hdr = entry.text + (entry.expanded ? "  (Ctrl+O collapse)" : "  (Ctrl+O inspect)");
            auto wrapped = tobi::term::wrap_lines_cells(hdr, std::max(8, inner_w - 3));
            for (size_t wi = 0; wi < wrapped.size(); ++wi) {
                std::string lead = (wi == 0) ? (std::string(" ") + pal.accent_fg + marker + " ") : "   ";
                push_line(
                    tobi::ui::RenderLine{
                        lead + pal.accent_fg + wrapped[wi],
                        3 + tobi::term::utf8_display_width(wrapped[wi]), pal.header_bg},
                    (wi == 0) ? static_cast<int>(entry_idx) : -1);
            }
            if (entry.expanded && !entry.archive_text.empty()) {
                auto awrap = tobi::term::wrap_lines_cells(entry.archive_text, std::max(8, inner_w - 4));
                for (const auto& w : awrap) {
                    push_line(tobi::ui::RenderLine{
                        std::string("   ") + pal.muted_fg + w,
                        3 + tobi::term::utf8_display_width(w), pal.code_bg});
                }
            }
        } else if (entry.role == "reasoning") {
            push_line(tobi::ui::RenderLine{"", 0, pal.bg});
            std::string marker = entry.expanded ? "\xE2\x96\xBC" : "\xE2\x96\xB6";
            std::string label = "Thought (" + std::to_string(entry.text.size()) + " chars)";
            std::string hint = entry.expanded ? "  (Ctrl+O collapse)" : "  (Ctrl+O expand)";
            std::string hdr = " " + marker + " " + label + hint;
            std::string fit = tobi::term::utf8_truncate_cells(
                hdr, static_cast<size_t>(std::max(10, inner_w)), true);
            std::string styled = std::string(" ") + pal.muted_fg + marker + " " + label + hint;
            if (fit.size() < hdr.size()) styled = std::string(pal.muted_fg) + fit;
            push_line(
                tobi::ui::RenderLine{
                    styled,
                    std::min(tobi::term::utf8_display_width(fit), static_cast<size_t>(inner_w)),
                    pal.bg},
                static_cast<int>(entry_idx));
            if (entry.expanded && !entry.text.empty()) {
                auto wrapped = tobi::term::wrap_lines_cells(entry.text, std::max(8, inner_w - 4));
                for (const auto& w : wrapped) {
                    push_line(tobi::ui::RenderLine{
                        std::string("   ") + pal.muted_fg + w,
                        3 + tobi::term::utf8_display_width(w), pal.bg});
                }
            }
        } else if (entry.role == "error") {
            push_line(tobi::ui::RenderLine{"", 0, pal.bg});
            auto wrapped = tobi::term::wrap_lines_cells(entry.text, std::max(8, inner_w - 3));
            for (const auto& w : wrapped) {
                std::string styled = std::string(" ") + pal.error_fg + "\xE2\x96\x8E " + w;
                push_line(tobi::ui::RenderLine{
                    styled, 3 + tobi::term::utf8_display_width(w), pal.bg});
            }
        } else {
            auto wrapped = tobi::term::wrap_lines_cells(entry.text, std::max(8, inner_w - 2));
            for (const auto& w : wrapped) {
                std::string styled = std::string(" ") + pal.muted_fg + w;
                push_line(tobi::ui::RenderLine{
                    styled, 1 + tobi::term::utf8_display_width(w), pal.bg});
            }
        }
    }
    if (!vlines.empty()) {
        push_line(tobi::ui::RenderLine{"", 0, pal.bg});
    }
    return vlines;
}

void render_viewport(std::string& frame, const std::vector<tobi::ui::RenderLine>& vlines,
                     const std::vector<int>& line_collapsible_idx, int header_rows,
                     int viewport_rows, int cols, int scroll_offset,
                     bool sb_hovered, bool sb_dragging,
                     const tobi::ui::TextSelection& sel,
                     const tobi::ui::ThemePalette& pal,
                     std::vector<std::pair<int, size_t>>& collapsible_row_hits,
                     std::vector<std::string>& out_plain_vlines, int& out_start_idx,
                     int& out_thumb_row_start, int& out_thumb_size) {
    int total_lines = static_cast<int>(vlines.size());
    int max_scroll = std::max(0, total_lines - viewport_rows);
    int start_idx = std::max(0, total_lines - viewport_rows - scroll_offset);
    out_start_idx = start_idx;
    out_plain_vlines.clear();
    out_plain_vlines.reserve(vlines.size());
    for (const auto& vl : vlines) {
        out_plain_vlines.push_back(tobi::ui::strip_ansi_utf8(vl.styled));
    }

    bool show_sb = total_lines > viewport_rows;
    int thumb_size = show_sb ? std::max(1, (viewport_rows * viewport_rows) / total_lines) : 0;
    int thumb_pos = 0;
    if (show_sb && max_scroll > 0) {
        thumb_pos = ((max_scroll - scroll_offset) * std::max(0, viewport_rows - thumb_size)) /
                    max_scroll;
    }
    out_thumb_row_start = show_sb ? (header_rows + 1 + thumb_pos) : -1;
    out_thumb_size = thumb_size;

    collapsible_row_hits.clear();
    for (int r = 0; r < viewport_rows; ++r) {
        int screen_row = header_rows + 1 + r;
        move_to(frame, screen_row, 1);
        frame += pal.bg;
        frame += "  ";
        int idx = start_idx + r;
        if (idx < total_lines) {
            const auto& vl = vlines[static_cast<size_t>(idx)];
            frame += vl.row_bg;
            int sc0 = 0, sc1 = 0;
            if (sel.line_range(idx, static_cast<int>(vl.cells), sc0, sc1)) {
                frame += tobi::ui::apply_selection_highlight(vl.styled, sc0, sc1);
            } else {
                frame += vl.styled;
            }
            frame += vl.row_bg;
            frame += "\x1b[K";
            if (static_cast<size_t>(idx) < line_collapsible_idx.size() &&
                line_collapsible_idx[static_cast<size_t>(idx)] >= 0) {
                collapsible_row_hits.emplace_back(
                    screen_row,
                    static_cast<size_t>(line_collapsible_idx[static_cast<size_t>(idx)]));
            }
        } else {
            frame += "\x1b[K";
        }
        move_to(frame, screen_row, std::max(1, cols - 1));
        bool active_sb = show_sb && (sb_hovered || sb_dragging);
        frame += active_sb ? pal.surface_bg : pal.bg;
        frame += " ";
        if (show_sb) {
            bool on_thumb = (r >= thumb_pos && r < thumb_pos + thumb_size);
            if (sb_dragging) {
                frame += pal.surface_bg;
                if (on_thumb) {
                    frame += std::string("\x1b[1m") + pal.accent_fg + "\xE2\x96\x88\x1b[22m";
                } else {
                    frame += std::string(pal.muted_fg) + "\xE2\x94\x82";
                }
            } else if (sb_hovered) {
                frame += pal.surface_bg;
                if (on_thumb) {
                    frame += std::string("\x1b[1m") + pal.primary_fg + "\xE2\x96\x88\x1b[22m";
                } else {
                    frame += std::string(pal.muted_fg) + "\xE2\x94\x82";
                }
            } else {
                frame += on_thumb ? pal.primary_fg : pal.border_fg;
                frame += on_thumb ? "\xE2\x94\x83" : "\xE2\x94\x82";
            }
        } else {
            frame += " ";
        }
        frame += "\x1b[0m";
    }
}

void render_footer(std::string& frame, int cols, int footer_start_row, const std::string& provider,
                   bool provider_cfg, const std::string& model, const std::string& ws_short,
                   const std::string& thread_id, const TelemetrySnapshot& tel,
                   const std::string& sandbox, const std::string& effort,
                   const tobi::ui::ThemePalette& pal) {
    std::string prov_s = provider.empty() ? (provider_cfg ? "configured" : "offline") : provider;
    std::string tid_short = thread_id.size() > 16 ? thread_id.substr(0, 16) : thread_id;
    if (tid_short.empty()) tid_short = "-";
    std::string f1_plain = "  " + prov_s + "/" + model + "  \xC2\xB7  " + ws_short +
                           "  \xC2\xB7  " + tid_short;
    std::string f1_styled = std::string("  ") + pal.accent_fg + prov_s + "/" + model +
                            pal.muted_fg + "  \xC2\xB7  " + pal.green_fg + ws_short +
                            pal.muted_fg + "  \xC2\xB7  " + tid_short;
    if (tobi::term::utf8_display_width(f1_plain) > static_cast<size_t>(cols)) {
        std::string trunc = tobi::term::utf8_truncate_cells(
            f1_plain, static_cast<size_t>(cols - 1), true);
        f1_styled = std::string(pal.muted_fg) + trunc;
        f1_plain = trunc;
    }
    emit_row_at(frame, footer_start_row, f1_styled, pal.bg);

    double kv_pct = tel.valid ? (tel.kv_hit_rate * 100.0) : 0.0;
    std::string usd_s = tel.valid ? tel.session_cost_str : "n/a";
    std::ostringstream kv_oss;
    kv_oss << std::fixed << std::setprecision(1) << kv_pct << "%";
    std::string f2_left = "  / for commands  \xC2\xB7  ? shortcuts  \xC2\xB7  esc interrupt";
    std::string f2_right = "kv " + kv_oss.str() + "  \xC2\xB7  " + usd_s + "  \xC2\xB7  " +
                           sandbox + (effort.empty() ? "" : ("  \xC2\xB7  effort:" + effort));
    size_t l2w = tobi::term::utf8_display_width(f2_left);
    size_t r2w = tobi::term::utf8_display_width(f2_right);
    std::string f2_plain;
    if (l2w + 2 + r2w <= static_cast<size_t>(cols - 2)) {
        f2_plain = f2_left + std::string(static_cast<size_t>(cols - 2) - l2w - r2w, ' ') +
                   f2_right;
    } else {
        f2_plain = tobi::term::utf8_truncate_cells(
            f2_left + "  " + f2_right, static_cast<size_t>(cols - 1), true);
    }
    emit_row_at(frame, footer_start_row + 1, std::string(pal.muted_fg) + f2_plain, pal.bg);
}

}  // namespace

void FullscreenApp::render() {
    tobi::term::TermSize sz = tobi::term::get_size();
    int cols = std::max(40, sz.cols);
    int rows = std::max(10, sz.rows);

    std::string workspace, thread_id, provider, model, sandbox, effort, theme, plan_goal;
    bool running = false;
    bool provider_cfg = false;
    bool plan_mode = false;
    TelemetrySnapshot tel;
    std::vector<TranscriptEntry> transcript;
    std::vector<PlanStep> plan_steps;
    ApprovalPrompt ap;
    bool has_ap = false;
    PlanApprovalPrompt plan_ap;
    bool has_plan_ap = false;
    int running_tasks = 0;
    int running_agents = 0;
    int pending_reviews = 0;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        workspace = state_.workspace;
        thread_id = state_.thread_id;
        provider = state_.provider;
        model = state_.model;
        sandbox = state_.sandbox_policy;
        effort = state_.reasoning_effort;
        theme = state_.theme;
        plan_mode = state_.plan_mode;
        plan_goal = state_.plan_goal;
        plan_steps = state_.plan_steps;
        running = state_.turn_running;
        provider_cfg = state_.provider_configured;
        tel = state_.telemetry;
        transcript = state_.transcript;
        running_tasks = state_.running_task_count();
        running_agents = state_.running_subagent_count();
        pending_reviews = state_.pending_review_runs;
        if (!state_.pending_approvals.empty()) {
            ap = state_.pending_approvals.front();
            has_ap = true;
        }
        if (state_.has_pending_plan_approval) {
            plan_ap = state_.pending_plan_approval;
            has_plan_ap = true;
        }
        state_.dirty = false;
    }

    const auto& pal = tobi::ui::get_theme_palette(theme);
    std::string ws_short = short_ws_path(workspace);

    std::string frame;
    frame.reserve(8192);
    // Begin DEC 2026 synchronized update, hide cursor, disable auto-wrap so glyph
    // width differences never wrap physical lines or tear the header/scrollbar.
    frame += "\x1b[?2026h\x1b[?25l\x1b[?7l";

    int cur_row = 1;
    // 1. Header bar (2 lines on header_bg + 1px hairline rule)
    render_header(frame, cols, cur_row, provider_cfg, ws_short, plan_mode, running_tasks,
                  running_agents, pending_reviews, pal);

    // 2. Build transcript visual lines
    const int inner_w = std::max(16, cols - 4);
    std::vector<int> line_collapsible_idx;
    std::vector<tobi::ui::RenderLine> vlines =
        build_transcript_lines(transcript, inner_w, spinner_idx_, pal, line_collapsible_idx);

    // 3. Calculate bottom chrome heights and clamp scroll_offset_ before deciding #bottom-strip
    bool has_toast = !toast_text_.empty();
    int box_w = std::max(20, cols - 4);
    int box_inner = std::max(10, box_w - 2);

    tobi::ui::ActiveOverlay::BoxLayout overlay_layout;
    int overlay_rows = 0;
    if (!has_ap && !has_plan_ap && ops_panel_.is_open()) {
        int max_ov_interior = std::max(8, rows - 9);
        overlay_layout = ops_panel_.render_box_rows(box_inner, max_ov_interior, pal);
        if (!overlay_layout.rows.empty()) {
            overlay_rows = static_cast<int>(overlay_layout.rows.size()) + 2;
        }
    } else if (!has_ap && !has_plan_ap && overlay_.is_open()) {
        int max_ov_interior = std::max(6, rows - 9);
        overlay_layout = overlay_.render_box_rows(box_inner, max_ov_interior, pal);
        if (!overlay_layout.rows.empty()) {
            overlay_rows = static_cast<int>(overlay_layout.rows.size()) + 2;
        }
    }

    std::vector<CompletionItem> comp_matches;
    bool theme_arg_split = false;
    if (!has_ap && !has_plan_ap && !ops_panel_.is_open() && !overlay_.is_open() &&
        is_completions_open()) {
        comp_matches = completion_candidates();
        if (!comp_matches.empty() && comp_matches[0].is_arg &&
            comp_matches[0].parent_cmd == "theme") {
            theme_arg_split = (box_inner >= 42);
        }
    }
    const size_t max_comp_items = 8;
    size_t comp_show = std::min(comp_matches.size(), max_comp_items);
    size_t comp_interior_rows = comp_show;
    if (theme_arg_split && comp_show > 0) {
        comp_interior_rows = std::max<size_t>(comp_show, 10);
    }
    int comp_rows = (comp_show > 0) ? static_cast<int>(comp_interior_rows) + 2 : 0;

    int composer_or_ap_rows = 3;
    std::vector<tobi::ui::RenderLine> ap_rows;
    int ap_btn_rel_col_start[4] = {-1, -1, -1, -1};
    int ap_btn_rel_col_end[4] = {-1, -1, -1, -1};
    if (has_ap) {
        int ap_inner_w = std::max(10, box_inner - 2);
        auto push_ap_row = [&](const std::string& content_styled, size_t content_cells,
                               const char* row_bg) {
            std::string row_s = std::string(pal.surface_bg) + " " + row_bg + content_styled;
            size_t used = 1 + content_cells;
            if (used < static_cast<size_t>(box_inner)) {
                row_s += row_bg;
                row_s.append(static_cast<size_t>(box_inner) - used, ' ');
            }
            ap_rows.push_back(
                tobi::ui::RenderLine{std::move(row_s), static_cast<size_t>(box_inner), row_bg});
        };

        std::string hdr_txt = tobi::term::utf8_truncate_cells(
            "Approval Required: " + ap.tool_name, static_cast<size_t>(ap_inner_w), true);
        std::string prefix = "Approval Required: ";
        std::string hdr_styled;
        if (hdr_txt.size() > prefix.size() && hdr_txt.rfind(prefix, 0) == 0) {
            hdr_styled = std::string("\x1b[1m") + pal.accent_fg + prefix + pal.text_fg +
                         hdr_txt.substr(prefix.size()) + "\x1b[22m";
        } else {
            hdr_styled = std::string("\x1b[1m") + pal.accent_fg + hdr_txt + "\x1b[22m";
        }
        push_ap_row(hdr_styled, tobi::term::utf8_display_width(hdr_txt), pal.surface_bg);

        std::string reason_clean = clean_approval_reason(ap.reason, ap.command_preview);
        std::string cmd_clean = format_approval_preview(ap.tool_name, ap.command_preview);
        int max_extra = std::max(0, rows - 10);
        if (max_extra >= 2 && !reason_clean.empty()) {
            auto r_wrap = tobi::term::wrap_lines_cells(reason_clean, ap_inner_w);
            size_t take_r = std::min<size_t>(r_wrap.size(), max_extra >= 5 ? 2 : 1);
            for (size_t i = 0; i < take_r; ++i) {
                std::string line = (i + 1 == take_r && r_wrap.size() > take_r)
                                       ? tobi::term::utf8_truncate_cells(
                                             r_wrap[i] + "…", static_cast<size_t>(ap_inner_w), true)
                                       : r_wrap[i];
                push_ap_row(std::string(pal.muted_fg) + line,
                            tobi::term::utf8_display_width(line), pal.surface_bg);
            }
        }
        if (max_extra >= 3 && !cmd_clean.empty()) {
            int code_w = std::max(8, ap_inner_w - 2);
            auto c_wrap = tobi::term::wrap_lines_cells(cmd_clean, code_w);
            size_t take_c = std::min<size_t>(c_wrap.size(), max_extra >= 6 ? 3 : 1);
            for (size_t i = 0; i < take_c; ++i) {
                std::string line = (i + 1 == take_c && c_wrap.size() > take_c)
                                       ? tobi::term::utf8_truncate_cells(
                                             c_wrap[i] + "…", static_cast<size_t>(code_w), true)
                                       : c_wrap[i];
                size_t cw = tobi::term::utf8_display_width(line);
                size_t pad_right = (static_cast<size_t>(ap_inner_w) > 1 + cw)
                                       ? (static_cast<size_t>(ap_inner_w) - 1 - cw)
                                       : 0;
                std::string code_styled = std::string(pal.code_bg) + " " + pal.primary_fg + line +
                                          std::string(pad_right, ' ');
                push_ap_row(code_styled, 1 + cw + pad_right, pal.code_bg);
            }
        }
        if (max_extra >= 4) {
            push_ap_row("", 0, pal.surface_bg);
        }

        // Action button bar (never truncated behind command preview)
        const bool has_prefix = !ap.suggested_prefix.empty();
        const int btn_count = has_prefix ? 4 : 3;
        bool compact_btns = (ap_inner_w < (has_prefix ? 66 : 50));
        std::string prefix_btn_label;
        if (has_prefix) {
            if (compact_btns) {
                prefix_btn_label = " [p] Always ";
            } else {
                std::string pfx = ap.suggested_prefix;
                if (pfx.size() > 16) pfx = pfx.substr(0, 15) + "\xE2\x80\xA6";
                prefix_btn_label = " Always '" + pfx + "' (p) ";
            }
        }
        std::string labels[4];
        labels[0] = compact_btns ? " [y] Once " : " Allow once (y) ";
        labels[1] = compact_btns ? " [a] Thread " : " Allow thread (a) ";
        if (has_prefix) {
            labels[2] = prefix_btn_label;
            labels[3] = compact_btns ? " [n] Deny " : " Deny (n) ";
        } else {
            labels[2] = compact_btns ? " [n] Deny " : " Deny (n) ";
        }
        std::string btn_line;
        size_t btn_cells = 0;
        int cur_col_in_content = 1;  // after 1-cell left inner pad inside box_inner
        int sel_btn = std::clamp(approval_selected_btn_, 0, btn_count - 1);
        for (int bi = 0; bi < btn_count; ++bi) {
            if (bi > 0) {
                btn_line += std::string(pal.surface_bg) + " ";
                btn_cells += 1;
                cur_col_in_content += 1;
            }
            size_t bw = tobi::term::utf8_display_width(labels[bi]);
            ap_btn_rel_col_start[bi] = 4 + cur_col_in_content;
            ap_btn_rel_col_end[bi] = ap_btn_rel_col_start[bi] + static_cast<int>(bw) - 1;
            if (bi == sel_btn) {
                btn_line += std::string(pal.primary_bg) + "\x1b[1m\x1b[38;2;255;255;255m" +
                            labels[bi] + "\x1b[22m" + pal.surface_bg;
            } else {
                const bool is_deny = (bi == btn_count - 1);
                const char* fg = (bi == 0) ? pal.green_fg
                                           : (is_deny ? pal.error_fg : pal.primary_fg);
                btn_line += std::string(pal.code_bg) + fg + labels[bi] + pal.surface_bg;
            }
            btn_cells += bw;
            cur_col_in_content += static_cast<int>(bw);
        }
        std::string nav_hint = "  \xE2\x86\x90/\xE2\x86\x92 \xC2\xB7 Enter";
        size_t hw = tobi::term::utf8_display_width(nav_hint);
        if (btn_cells + hw <= static_cast<size_t>(ap_inner_w)) {
            btn_line += std::string(pal.muted_fg) + nav_hint;
            btn_cells += hw;
        }
        push_ap_row(btn_line, btn_cells, pal.surface_bg);
        composer_or_ap_rows = static_cast<int>(ap_rows.size()) + 2;
    }

    std::vector<tobi::ui::RenderLine> plan_card_rows;
    int plan_btn_rel_col_start[3] = {-1, -1, -1};
    int plan_btn_rel_col_end[3] = {-1, -1, -1};
    int plan_cursor_row_rel = -1;
    int plan_cursor_col_rel = -1;
    if (!has_ap && has_plan_ap) {
        int pa_inner_w = std::max(10, box_inner - 2);
        auto push_pa_row = [&](const std::string& content_styled, size_t content_cells,
                               const char* row_bg) {
            std::string row_s = std::string(pal.surface_bg) + " " + row_bg + content_styled;
            size_t used = 1 + content_cells;
            if (used < static_cast<size_t>(box_inner)) {
                row_s += row_bg;
                row_s.append(static_cast<size_t>(box_inner) - used, ' ');
            }
            plan_card_rows.push_back(
                tobi::ui::RenderLine{std::move(row_s), static_cast<size_t>(box_inner), row_bg});
        };

        std::string pfx = "Plan Ready for Review: ";
        std::string hdr_txt = tobi::term::utf8_truncate_cells(
            pfx + plan_ap.title, static_cast<size_t>(pa_inner_w), true);
        std::string hdr_styled = std::string("\x1b[1m") + pal.accent_fg + hdr_txt + "\x1b[22m";
        push_pa_row(hdr_styled, tobi::term::utf8_display_width(hdr_txt), pal.surface_bg);

        std::vector<tobi::ui::RenderLine> md_lines;
        tobi::ui::append_markdown_lines(md_lines, plan_ap.plan, pa_inner_w, pal, pal.code_bg);
        int max_md_rows = std::clamp(rows - 12, 3, 10);
        int max_sc = std::max(0, static_cast<int>(md_lines.size()) - max_md_rows);
        plan_scroll_ = std::clamp(plan_scroll_, 0, max_sc);
        int show_cnt = std::min<int>(max_md_rows, static_cast<int>(md_lines.size()));
        for (int mi = 0; mi < show_cnt; ++mi) {
            const auto& ml = md_lines[static_cast<size_t>(plan_scroll_ + mi)];
            push_pa_row(ml.styled, ml.cells, ml.row_bg);
        }

        if (plan_revise_mode_) {
            std::string fb_pfx = "Revise feedback: ";
            std::string fb_vis = tobi::term::utf8_truncate_cells(
                plan_feedback_, static_cast<size_t>(std::max(8, pa_inner_w - 20)), false);
            std::string fb_line = std::string(pal.primary_fg) + fb_pfx + pal.text_fg + fb_vis;
            size_t fb_cells = fb_pfx.size() + tobi::term::utf8_display_width(fb_vis);
            plan_cursor_row_rel = static_cast<int>(plan_card_rows.size());
            plan_cursor_col_rel = 4 + static_cast<int>(fb_cells);
            push_pa_row(fb_line, fb_cells, pal.code_bg);
        } else {
            push_pa_row("", 0, pal.surface_bg);
        }

        const char* p_labels[3] = {" Approve (y) ", " Revise (r) ", " Reject (n) "};
        std::string btn_line;
        size_t btn_cells = 0;
        int cur_c = 1;
        int sel = std::clamp(plan_selected_btn_, 0, 2);
        for (int bi = 0; bi < 3; ++bi) {
            if (bi > 0) {
                btn_line += std::string(pal.surface_bg) + " ";
                btn_cells += 1;
                cur_c += 1;
            }
            std::string lbl = p_labels[bi];
            size_t bw = tobi::term::utf8_display_width(lbl);
            plan_btn_rel_col_start[bi] = 4 + cur_c;
            plan_btn_rel_col_end[bi] = plan_btn_rel_col_start[bi] + static_cast<int>(bw) - 1;
            if (bi == sel) {
                btn_line += std::string(pal.primary_bg) + "\x1b[1m\x1b[38;2;255;255;255m" +
                            lbl + "\x1b[22m" + pal.surface_bg;
            } else {
                const char* fg = (bi == 0) ? pal.green_fg : ((bi == 2) ? pal.error_fg : pal.primary_fg);
                btn_line += std::string(pal.code_bg) + fg + lbl + pal.surface_bg;
            }
            btn_cells += bw;
            cur_c += static_cast<int>(bw);
        }
        std::string nav_hint = plan_revise_mode_ ? "  Enter send · Esc back" : "  \xE2\x86\x91/\xE2\x86\x93 scroll · Enter";
        size_t hw = tobi::term::utf8_display_width(nav_hint);
        if (btn_cells + hw <= static_cast<size_t>(pa_inner_w)) {
            btn_line += std::string(pal.muted_fg) + nav_hint;
            btn_cells += hw;
        }
        push_pa_row(btn_line, btn_cells, pal.surface_bg);
        composer_or_ap_rows = static_cast<int>(plan_card_rows.size()) + 2;
    }
    int footer_rows = 2;
    int header_rows = 3;
    bool show_plan_bar = !plan_steps.empty();
    int plan_bar_rows = show_plan_bar ? 1 : 0;

    int total_lines = static_cast<int>(vlines.size());
    int reserved_no_strip =
        header_rows + plan_bar_rows + overlay_rows + comp_rows + composer_or_ap_rows + footer_rows;
    if (reserved_no_strip >= rows) {
        comp_show = 0;
        comp_rows = 0;
        reserved_no_strip =
            header_rows + plan_bar_rows + overlay_rows + composer_or_ap_rows + footer_rows;
    }
    int vp_no_strip = std::max(1, rows - reserved_no_strip);
    scroll_offset_ = std::clamp(scroll_offset_, 0, std::max(0, total_lines - vp_no_strip));

    bool show_bottom_strip =
        running || (scroll_offset_ > 0) || has_toast || !pending_attachments_.empty();
    int bottom_strip_rows = show_bottom_strip ? 1 : 0;

    int reserved = header_rows + plan_bar_rows + bottom_strip_rows + overlay_rows + comp_rows +
                   composer_or_ap_rows + footer_rows;
    if (reserved >= rows) {
        comp_show = 0;
        comp_rows = 0;
        reserved = header_rows + plan_bar_rows + bottom_strip_rows + overlay_rows +
                   composer_or_ap_rows + footer_rows;
    }
    int viewport_rows = std::max(1, rows - reserved);

    // 4. Render Transcript Viewport + Scrollbar
    int max_scroll = std::max(0, total_lines - viewport_rows);
    scroll_offset_ = std::clamp(scroll_offset_, 0, max_scroll);

    last_cols_ = cols;
    last_inner_w_ = inner_w;
    viewport_row_start_ = header_rows + 1;
    viewport_row_end_ = header_rows + viewport_rows;
    scrollbar_col_ = (total_lines > viewport_rows) ? cols : -1;
    last_max_scroll_ = max_scroll;
    back_to_bottom_rect_ = {};
    if (scrollbar_col_ <= 0) {
        scrollbar_hovered_ = false;
        scrollbar_dragging_ = false;
    }

    render_viewport(frame, vlines, line_collapsible_idx, header_rows, viewport_rows, cols,
                    scroll_offset_, scrollbar_hovered_, scrollbar_dragging_, text_sel_, pal,
                    collapsible_row_hits_, last_plain_vlines_, last_viewport_start_idx_,
                    last_thumb_row_start_, last_thumb_size_);
    cur_row = header_rows + viewport_rows + 1;

    // 4b. Plan Checklist Progress Bar (when update_plan steps exist)
    if (show_plan_bar) {
        size_t done_cnt = 0;
        std::string active_title;
        for (const auto& s : plan_steps) {
            if (s.status == "done") ++done_cnt;
            else if (s.status == "in_progress" && active_title.empty()) active_title = s.title;
        }
        std::string pg_line = "  Plan: " + (plan_goal.empty() ? std::string("Steps") : plan_goal) +
                              "  " + std::to_string(done_cnt) + "/" +
                              std::to_string(plan_steps.size());
        if (!active_title.empty()) pg_line += "  \xE2\x96\xB8 " + active_title;
        std::string pfit = tobi::term::utf8_truncate_cells(
            pg_line, static_cast<size_t>(std::max(12, cols - 2)), true);
        emit_row_at(frame, cur_row++, std::string(pal.accent_fg) + pfit, pal.header_bg);
    }

    // 5. #bottom-strip (working spinner / toast + clickable Back to bottom)
    if (show_bottom_strip) {
        std::string left_plain, left_styled;
        if (running) {
            double elapsed = std::chrono::duration<double>(
                                 std::chrono::steady_clock::now() - turn_start_tp_)
                                 .count();
            std::ostringstream oss;
            oss << std::fixed << std::setprecision(1) << elapsed << "s";
            left_plain = "  ? Working... " + oss.str() + "  (esc to interrupt)";
            left_styled = std::string("  ") + pal.accent_fg + kSpinnerFrames[spinner_idx_ % 10] +
                          " Working... " + oss.str() + "  " + pal.muted_fg + "(esc to interrupt)";
        } else if (has_toast) {
            left_plain = "  " + toast_text_;
            left_styled = std::string("  ") + pal.green_fg + toast_text_;
        } else if (!pending_attachments_.empty()) {
            std::string names;
            size_t shown_cnt = std::min<size_t>(pending_attachments_.size(), 3);
            for (size_t ai = 0; ai < shown_cnt; ++ai) {
                if (ai > 0) names += " ";
                const auto& a = pending_attachments_[ai];
                names += "[@" + (a.label.empty() ? a.ref : a.label) + "]";
            }
            if (pending_attachments_.size() > 3) {
                names += " +" + std::to_string(pending_attachments_.size() - 3);
            }
            left_plain = "  Attached: " + names + "  (Esc to clear)";
            left_styled = std::string("  ") + pal.primary_fg + "Attached: " + names + "  " +
                          pal.muted_fg + "(Esc to clear)";
        } else {
            left_plain = "  ";
            left_styled = "  ";
        }
        std::string right_plain, right_styled;
        if (scroll_offset_ > 0) {
            right_plain = "  \xE2\x86\x93 Back to bottom  ";
            if (back_to_bottom_hovered_) {
                right_styled = std::string(pal.primary_bg) + "\x1b[1m\x1b[38;2;255;255;255m" +
                               right_plain + "\x1b[22m";
            } else {
                right_styled = std::string(pal.surface_bg) + "\x1b[1m" + pal.primary_fg +
                               right_plain + "\x1b[22m";
            }
        } else {
            back_to_bottom_hovered_ = false;
        }
        size_t lw = tobi::term::utf8_display_width(left_plain);
        size_t rw = tobi::term::utf8_display_width(right_plain);
        int gap = std::max(1, cols - 2 - static_cast<int>(lw + rw));
        if (scroll_offset_ > 0 && rw > 0) {
            int bottom_strip_row = header_rows + viewport_rows + 1;
            int btn_col_start = static_cast<int>(lw) + gap + 1;
            int btn_col_end = std::min(cols, btn_col_start + static_cast<int>(rw) - 1);
            back_to_bottom_rect_ = {bottom_strip_row, btn_col_start, btn_col_end};
        }
        std::string row_s = left_styled + pal.bg + std::string(static_cast<size_t>(gap), ' ') +
                            right_styled;
        emit_row_at(frame, cur_row++, row_s, pal.bg);
    }

    // 6. #picker-slot OR #completions-box
    int overlay_cursor_row = -1;
    int overlay_cursor_col = -1;
    if (overlay_rows > 0) {
        std::string top_b = std::string("  ") + pal.primary_fg + "\xE2\x95\xAD" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAE";
        emit_row_at(frame, cur_row++, top_b, pal.bg);

        int ov_start_row = cur_row;
        for (size_t ri = 0; ri < overlay_layout.rows.size(); ++ri) {
            const auto& r = overlay_layout.rows[ri];
            std::string row_s = std::string("  ") + pal.bg + pal.primary_fg + "\xE2\x94\x82" +
                                r.styled + pal.bg + pal.primary_fg + "\xE2\x94\x82";
            emit_row_at(frame, cur_row++, row_s, pal.bg);
            if (static_cast<int>(ri) == overlay_layout.cursor_row_in_box &&
                overlay_layout.cursor_col_in_box >= 0) {
                overlay_cursor_row = ov_start_row + static_cast<int>(ri);
                overlay_cursor_col = 4 + overlay_layout.cursor_col_in_box;
            }
        }

        std::string bot_b = std::string("  ") + pal.primary_fg + "\xE2\x95\xB0" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAF";
        emit_row_at(frame, cur_row++, bot_b, pal.bg);
    } else if (comp_show > 0) {
        size_t hl = std::min(completion_idx_, comp_matches.size() - 1);
        size_t win_start = (hl >= comp_show) ? (hl - comp_show + 1) : 0;

        int left_w = theme_arg_split ? std::max(18, (box_inner - 3) / 2) : box_inner;
        int right_w = theme_arg_split ? std::max(18, box_inner - 3 - left_w) : 0;
        std::vector<tobi::ui::RenderLine> preview_rows;
        if (theme_arg_split) {
            preview_rows = tobi::ui::render_theme_diff_preview(
                tobi::ui::get_theme_palette(comp_matches[hl].value), right_w);
        }

        std::string top_b = std::string("  ") + pal.primary_fg + "\xE2\x95\xAD" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAE";
        emit_row_at(frame, cur_row++, top_b, pal.bg);

        for (size_t ci = 0; ci < comp_interior_rows; ++ci) {
            std::string left_styled;
            if (ci < comp_show) {
                size_t midx = win_start + ci;
                const auto& cm = comp_matches[midx];
                bool is_hl = (midx == hl);
                std::string name_col = cm.is_mention
                                           ? (cm.badge + " " + cm.value)
                                           : ((cm.is_arg ? "" : "/") + cm.value);
                size_t pad_w = cm.is_mention ? 24 : 18;
                if (name_col.size() < pad_w) name_col.append(pad_w - name_col.size(), ' ');
                std::string raw_txt = " " + name_col + " " + cm.description;
                std::string fit = tobi::term::utf8_truncate_cells(
                    raw_txt, static_cast<size_t>(left_w), true);
                size_t fit_w = tobi::term::utf8_display_width(fit);

                const char* item_bg = is_hl ? pal.primary_bg : pal.surface_bg;
                if (is_hl) {
                    left_styled = std::string(item_bg) + "\x1b[1m\x1b[38;2;255;255;255m" +
                                  fit + "\x1b[22m";
                } else {
                    std::string nfit = tobi::term::utf8_truncate_cells(
                        " " + name_col, static_cast<size_t>(left_w), false);
                    size_t nw = tobi::term::utf8_display_width(nfit);
                    std::string dfit = (fit_w > nw) ? fit.substr(nfit.size()) : std::string();
                    left_styled = std::string(item_bg) + pal.primary_fg + nfit +
                                  pal.muted_fg + dfit;
                }
                if (fit_w < static_cast<size_t>(left_w)) {
                    left_styled += std::string(static_cast<size_t>(left_w) - fit_w, ' ');
                }
            } else {
                left_styled = std::string(pal.surface_bg) + std::string(static_cast<size_t>(left_w), ' ');
            }

            std::string interior = left_styled;
            if (theme_arg_split) {
                std::string rpart;
                if (ci < preview_rows.size()) {
                    rpart = preview_rows[ci].styled;
                    if (preview_rows[ci].cells < static_cast<size_t>(right_w)) {
                        rpart += preview_rows[ci].row_bg;
                        rpart.append(static_cast<size_t>(right_w) - preview_rows[ci].cells, ' ');
                    }
                } else {
                    rpart = std::string(pal.surface_bg) + std::string(static_cast<size_t>(right_w), ' ');
                }
                interior += std::string(pal.surface_bg) + " " + pal.border_fg + "\xE2\x94\x82" +
                            " " + rpart;
            }

            std::string row_s = std::string("  ") + pal.bg + pal.primary_fg + "\xE2\x94\x82" +
                                interior + pal.bg + pal.primary_fg + "\xE2\x94\x82";
            emit_row_at(frame, cur_row++, row_s, pal.bg);
        }

        std::string bot_b = std::string("  ") + pal.primary_fg + "\xE2\x95\xB0" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAF";
        emit_row_at(frame, cur_row++, bot_b, pal.bg);
    }

    // 7. Approval Card OR Plan Review Card OR Bordered Composer Box
    for (int bi = 0; bi < 4; ++bi) approval_btn_rects_[bi] = {};
    for (int bi = 0; bi < 3; ++bi) plan_btn_rects_[bi] = {};
    int cursor_row = rows - footer_rows - 1;
    int cursor_col = 7;
    if (has_ap) {
        int ap_top_row = cur_row;
        int btn_row = ap_top_row + static_cast<int>(ap_rows.size());
        for (int bi = 0; bi < 4; ++bi) {
            if (ap_btn_rel_col_start[bi] > 0 && ap_btn_rel_col_end[bi] >= ap_btn_rel_col_start[bi]) {
                approval_btn_rects_[bi] = {btn_row, ap_btn_rel_col_start[bi], ap_btn_rel_col_end[bi]};
            }
        }

        std::string top_b = std::string("  ") + pal.accent_fg + "\xE2\x95\xAD" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAE";
        emit_row_at(frame, cur_row++, top_b, pal.bg);

        for (const auto& ar : ap_rows) {
            std::string row_s = std::string("  ") + pal.bg + pal.accent_fg + "\xE2\x94\x82" +
                                ar.styled + pal.bg + pal.accent_fg + "\xE2\x94\x82";
            emit_row_at(frame, cur_row++, row_s, pal.bg);
        }

        std::string bot_b = std::string("  ") + pal.accent_fg + "\xE2\x95\xB0" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAF";
        emit_row_at(frame, cur_row++, bot_b, pal.bg);
    } else if (has_plan_ap) {
        int pa_top_row = cur_row;
        int btn_row = pa_top_row + static_cast<int>(plan_card_rows.size());
        for (int bi = 0; bi < 3; ++bi) {
            if (plan_btn_rel_col_start[bi] > 0 &&
                plan_btn_rel_col_end[bi] >= plan_btn_rel_col_start[bi]) {
                plan_btn_rects_[bi] = {btn_row, plan_btn_rel_col_start[bi], plan_btn_rel_col_end[bi]};
            }
        }
        if (plan_cursor_row_rel >= 0 && plan_cursor_col_rel > 0) {
            cursor_row = pa_top_row + 1 + plan_cursor_row_rel;
            cursor_col = plan_cursor_col_rel;
        }

        std::string top_b = std::string("  ") + pal.accent_fg + "\xE2\x95\xAD" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAE";
        emit_row_at(frame, cur_row++, top_b, pal.bg);

        for (const auto& pr : plan_card_rows) {
            std::string row_s = std::string("  ") + pal.bg + pal.accent_fg + "\xE2\x94\x82" +
                                pr.styled + pal.bg + pal.accent_fg + "\xE2\x94\x82";
            emit_row_at(frame, cur_row++, row_s, pal.bg);
        }

        std::string bot_b = std::string("  ") + pal.accent_fg + "\xE2\x95\xB0" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAF";
        emit_row_at(frame, cur_row++, bot_b, pal.bg);
    } else {
        std::string top_b = std::string("  ") + pal.border_fg + "\xE2\x95\xAD" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAE";
        emit_row_at(frame, cur_row++, top_b, pal.bg);

        int input_avail = std::max(8, box_inner - 4);
        bool composer_focused = !has_ap && !has_plan_ap && !ops_panel_.is_open() && !overlay_.is_open();
        std::string shown_styled;
        size_t shown_w = 0;
        size_t cursor_cell_off = 0;
        if (composer_.empty()) {
            if (!composer_focused) {
                std::string ph = tobi::term::utf8_truncate_cells(
                    "Ask Tobi to do anything", static_cast<size_t>(input_avail), true);
                shown_w = tobi::term::utf8_display_width(ph);
                shown_styled = std::string(pal.muted_fg) + ph;
            }
            cursor_cell_off = 0;
        } else {
            std::string before = composer_.substr(0, cursor_bytes_);
            size_t before_w = tobi::term::utf8_display_width(before);
            size_t scroll_cells = (before_w >= static_cast<size_t>(input_avail))
                                      ? (before_w - static_cast<size_t>(input_avail) + 1)
                                      : 0;
            size_t skipped = 0;
            size_t start_b = 0;
            while (start_b < composer_.size() && skipped < scroll_cells) {
                skipped += static_cast<size_t>(
                    tobi::term::cp_display_width(tobi::term::decode_utf8_cp(composer_, start_b)));
            }
            std::string vis = tobi::term::utf8_truncate_cells(
                std::string_view(composer_).substr(start_b), static_cast<size_t>(input_avail),
                false);
            shown_w = tobi::term::utf8_display_width(vis);
            shown_styled = std::string(pal.text_fg) + vis;
            cursor_cell_off = (before_w >= skipped) ? (before_w - skipped) : 0;
            cursor_cell_off = std::min(cursor_cell_off, static_cast<size_t>(input_avail));
        }
        size_t right_spaces = (static_cast<size_t>(box_inner) > 3 + shown_w)
                                  ? (static_cast<size_t>(box_inner) - 3 - shown_w)
                                  : 0;
        std::string mid = std::string("  ") + pal.border_fg + "\xE2\x94\x82" +
                          pal.surface_bg + " \x1b[1m" + pal.primary_fg + ">\x1b[22m " +
                          shown_styled + std::string(right_spaces, ' ') + pal.bg +
                          pal.border_fg + "\xE2\x94\x82";
        cursor_row = cur_row;
        cursor_col = 7 + static_cast<int>(cursor_cell_off);
        emit_row_at(frame, cur_row++, mid, pal.bg);

        std::string bot_b = std::string("  ") + pal.border_fg + "\xE2\x95\xB0" +
                            tobi::ui::repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)) +
                            "\xE2\x95\xAF";
        emit_row_at(frame, cur_row++, bot_b, pal.bg);
    }

    int footer_start_row = std::max(cur_row, rows - footer_rows + 1);
    while (cur_row < footer_start_row) {
        emit_row_at(frame, cur_row++, "", pal.bg);
    }

    // 8. Persistent 2-line #status-footer
    render_footer(frame, cols, footer_start_row, provider, provider_cfg, model, ws_short, thread_id,
                  tel, sandbox, effort, pal);

    if (!has_ap) {
        if (has_plan_ap) {
            if (plan_revise_mode_ && plan_cursor_row_rel >= 0 && plan_cursor_col_rel > 0) {
                move_to(frame, cursor_row, cursor_col);
                frame += "\x1b[?25h";
            }
        } else if (overlay_cursor_row > 0 && overlay_cursor_col > 0) {
            move_to(frame, overlay_cursor_row, overlay_cursor_col);
            frame += "\x1b[?25h";
        } else if (!ops_panel_.is_open() && !overlay_.is_open()) {
            move_to(frame, cursor_row, cursor_col);
            frame += "\x1b[?25h";
        }
    }

    // Re-enable auto-wrap and end DEC 2026 synchronized update atomically.
    frame += "\x1b[?7h\x1b[?2026l";

    tobi::term::write_out(frame);
    tobi::term::flush_out();
}

}  // namespace tobi::app
