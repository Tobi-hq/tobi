// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Interactive picker panels, tabbed status drawer, inspector drawer, and tool-group
// summarization for Tobi Native C++ TUI (matching tui_pickers.py & tui_format.py).

#pragma once

#include "json.hpp"
#include "markdown.hpp"
#include "terminal.hpp"
#include "themes.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <iomanip>
#include <sstream>
#include <string>
#include <string_view>
#include <unordered_set>
#include <vector>

namespace tobi::ui {

inline std::string to_lower_ascii(std::string_view s) {
    std::string out;
    out.reserve(s.size());
    for (char c : s) {
        out.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
    }
    return out;
}

inline std::string repeat_unit(std::string_view unit, size_t count) {
    std::string out;
    out.reserve(unit.size() * count);
    for (size_t i = 0; i < count; ++i) out.append(unit);
    return out;
}

inline std::string fmt_commas(int64_t n) {
    bool neg = n < 0;
    uint64_t u = neg ? static_cast<uint64_t>(-(n + 1)) + 1ULL : static_cast<uint64_t>(n);
    std::string raw = std::to_string(u);
    std::string out;
    int cnt = 0;
    for (size_t i = raw.size(); i > 0; --i) {
        if (cnt > 0 && cnt % 3 == 0) out.push_back(',');
        out.push_back(raw[i - 1]);
        ++cnt;
    }
    if (neg) out.push_back('-');
    std::reverse(out.begin(), out.end());
    return out;
}

inline std::string fmt_window_short(int64_t budget) {
    if (budget <= 0) return "0";
    if (budget >= 1000000) {
        double m = static_cast<double>(budget) / 1000000.0;
        std::ostringstream oss;
        if (std::abs(m - std::round(m)) < 0.05) oss << static_cast<int64_t>(std::round(m)) << "M";
        else oss << std::fixed << std::setprecision(1) << m << "M";
        return oss.str();
    }
    if (budget >= 1000) {
        return std::to_string(budget / 1000) + "K";
    }
    return std::to_string(budget);
}

inline std::string fmt_relative_age(double ts) {
    if (ts <= 0.0) return "";
    double now = std::chrono::duration<double>(
                     std::chrono::system_clock::now().time_since_epoch())
                     .count();
    double delta = std::max(0.0, now - ts);
    if (delta < 60.0) return std::to_string(static_cast<int>(delta)) + "s ago";
    if (delta < 3600.0) return std::to_string(static_cast<int>(delta / 60.0)) + "m ago";
    if (delta < 86400.0) return std::to_string(static_cast<int>(delta / 3600.0)) + "h ago";
    return std::to_string(static_cast<int>(delta / 86400.0)) + "d ago";
}

// ----------------------------------------------------------------------------
// Collapsible tool-call group summarization (parity with tui_format.py)
// ----------------------------------------------------------------------------

struct ToolCallSummary {
    std::string item_id;
    std::string tool_name;
    std::string args_summary;
    std::string status_line;
    bool running = true;
    bool ok = true;
};

inline std::string summarize_tool_args_json(const std::string& tool_name, const tobi::json::Value* args) {
    if (!args || !args->is_object()) return "";
    if (tool_name == "shell") {
        std::string cmd = args->get_string("command", "");
        std::string flat;
        for (char c : cmd) {
            if (c == '\n' || c == '\r' || c == '\t') {
                if (!flat.empty() && flat.back() != ' ') flat.push_back(' ');
            } else {
                flat.push_back(c);
            }
        }
        return tobi::term::utf8_truncate_cells(trim_sv(flat), 88, true);
    }
    if (tool_name == "read_file" || tool_name == "write_file" || tool_name == "edit_file") {
        std::string p = args->get_string("path", args->get_string("file_path", ""));
        if (args->contains("start_line") || args->contains("end_line")) {
            int64_t s = args->get_int("start_line", 1);
            int64_t e = args->get_int("end_line", 0);
            return p + ":" + std::to_string(s) + "-" + (e > 0 ? std::to_string(e) : "");
        }
        return p;
    }
    if (tool_name == "grep") {
        std::string pat = args->get_string("pattern", args->get_string("query", ""));
        std::string p = args->get_string("path", ".");
        return tobi::term::utf8_truncate_cells("'" + pat + "' in " + p, 88, true);
    }
    if (tool_name == "glob") {
        return tobi::term::utf8_truncate_cells(args->get_string("pattern", ""), 88, true);
    }
    if (tool_name == "apply_patch") {
        std::string p = args->get_string("path", "patch");
        return tobi::term::utf8_truncate_cells(p, 88, true);
    }
    return tobi::term::utf8_truncate_cells(args->dump(), 88, true);
}

inline std::string summarize_tool_group(const std::vector<ToolCallSummary>& entries) {
    int commands = 0;
    int running = 0;
    std::unordered_set<std::string> edited_files;
    int anon_edits = 0;
    std::unordered_set<std::string> read_files;
    int anon_reads = 0;
    int searches = 0;
    int others = 0;

    for (const auto& e : entries) {
        if (e.running) ++running;
        if (e.tool_name == "shell") {
            ++commands;
        } else if (e.tool_name == "apply_patch" || e.tool_name == "write_file" ||
                   e.tool_name == "edit_file") {
            if (!e.args_summary.empty()) edited_files.insert(e.args_summary);
            else ++anon_edits;
        } else if (e.tool_name == "read_file") {
            if (!e.args_summary.empty()) read_files.insert(e.args_summary);
            else ++anon_reads;
        } else if (e.tool_name == "grep" || e.tool_name == "glob") {
            ++searches;
        } else {
            ++others;
        }
    }

    int edits = static_cast<int>(edited_files.size()) + anon_edits;
    int reads = static_cast<int>(read_files.size()) + anon_reads;
    auto plural = [](int n, const char* s) -> std::string {
        return n == 1 ? std::string(s) : (std::string(s) + "s");
    };

    if (running > 0) {
        int nz = (commands > 0) + (edits > 0) + (reads > 0) + (searches > 0) + (others > 0);
        if (nz == 0) return "Running...";
        if (nz == 1) {
            if (commands) return "Running " + std::to_string(commands) + " " + plural(commands, "command") + "...";
            if (edits) return "Editing " + std::to_string(edits) + " " + plural(edits, "file") + "...";
            if (reads) return "Reading " + std::to_string(reads) + " " + plural(reads, "file") + "...";
            if (searches) return searches == 1 ? "Searching..." : ("Searching (" + std::to_string(searches) + ")...");
            return "Calling " + std::to_string(others) + " " + plural(others, "tool") + "...";
        }
    }

    std::vector<std::string> clauses;
    if (commands) clauses.push_back("ran " + std::to_string(commands) + " " + plural(commands, "command"));
    if (edits) clauses.push_back("edited " + std::to_string(edits) + " " + plural(edits, "file"));
    if (reads) clauses.push_back("read " + std::to_string(reads) + " " + plural(reads, "file"));
    if (searches) clauses.push_back("searched " + std::to_string(searches) + " " + plural(searches, "time"));
    if (others) clauses.push_back("called " + std::to_string(others) + " " + plural(others, "tool"));

    if (clauses.empty()) return running > 0 ? "Running..." : "Ran 0 commands";
    std::string joined;
    for (size_t i = 0; i < clauses.size(); ++i) {
        if (i > 0) joined += ", ";
        joined += clauses[i];
    }
    joined[0] = static_cast<char>(std::toupper(static_cast<unsigned char>(joined[0])));
    return running > 0 ? (joined + " (running)...") : joined;
}

// ----------------------------------------------------------------------------
// Overlay Models & Panels
// ----------------------------------------------------------------------------

struct ModelOption {
    std::string id;
    std::string lower_id;
    int64_t context_window = 0;
};

struct ThreadOption {
    std::string thread_id;
    std::string title;
    std::string model;
    double updated_at = 0.0;
    std::string lower_search;
};

struct PermissionTier {
    std::string key;
    std::string label;
    std::string sandbox;
    std::string approval;
    std::string description;
};

inline const std::vector<PermissionTier>& permission_tiers() {
    static const std::vector<PermissionTier> kTiers = {
        {"ask", "1. Ask for approval", "workspace-write", "on-request",
         "Read & edit workspace files; ask before network or risky shell commands."},
        {"auto", "2. Approve for me (Sandbox Auto)", "workspace-write", "never",
         "Auto-approve workspace edits and safe commands inside the sandbox."},
        {"full", "3. Full Access (Danger)", "danger-full-access", "never",
         "Unrestricted file/shell access without prompts (use with caution)."},
        {"read_only", "4. Read Only", "read-only", "always-ask",
         "Read workspace files; require approval for edits or shell commands."},
    };
    return kTiers;
}

enum class OverlayKind {
    None,
    ThemePicker,
    ModelPicker,
    ResumePicker,
    PermissionsPicker,
    StatusDrawer,
    InspectorDrawer,
    UndoConfirm,
};

struct ActiveOverlay {
    OverlayKind kind = OverlayKind::None;
    std::string filter;
    size_t selected_idx = 0;
    int scroll_top = 0;

    // Theme picker
    std::string initial_theme;
    std::vector<std::string> theme_names;

    // Model picker
    std::vector<ModelOption> models;
    std::string current_model;

    // Resume picker
    std::vector<ThreadOption> threads;
    std::string current_thread_id;

    // Permissions picker
    std::string current_sandbox;
    std::string current_approval;

    // Status drawer
    int status_tab = 0;  // 0=overview, 1=context, 2=cost
    tobi::json::Value inspect_data = tobi::json::Value::object();
    std::string status_version = "0.1.0";
    std::string status_provider;
    std::string status_model;
    std::string status_profile;
    std::string status_sandbox;
    std::string status_approval;
    std::string status_thread_id;

    // Inspector drawer
    std::string drawer_title;
    std::string drawer_subtitle;
    std::string drawer_body;
    std::string drawer_copy_text;
    bool drawer_is_markdown = false;

    // Undo confirmation
    std::vector<std::pair<std::string, std::string>> undo_turns;  // newest first: (turn_id, prompt)
    bool undo_restore_files = true;
    bool undo_has_checkpoint = false;
    bool undo_has_file_changes = false;
    std::vector<std::pair<std::string, std::string>> undo_changed_files;  // (status, path)
    std::string undo_preview_err;

    bool is_open() const noexcept { return kind != OverlayKind::None; }
    bool has_filter_input() const noexcept {
        return kind == OverlayKind::ThemePicker || kind == OverlayKind::ModelPicker ||
               kind == OverlayKind::ResumePicker;
    }

    void reset() {
        *this = ActiveOverlay{};
    }

    std::vector<std::string> filtered_themes() const {
        std::string q = to_lower_ascii(trim_sv(filter));
        std::vector<std::string> out;
        for (const auto& t : theme_names) {
            if (q.empty() || to_lower_ascii(t).find(q) != std::string::npos) {
                out.push_back(t);
            }
        }
        return out;
    }

    std::vector<size_t> filtered_model_indices() const {
        std::string q = to_lower_ascii(trim_sv(filter));
        std::vector<size_t> out;
        for (size_t i = 0; i < models.size(); ++i) {
            if (q.empty() || models[i].lower_id.find(q) != std::string::npos) {
                out.push_back(i);
            }
        }
        return out;
    }

    std::vector<size_t> filtered_thread_indices() const {
        std::string q = to_lower_ascii(trim_sv(filter));
        std::vector<size_t> out;
        for (size_t i = 0; i < threads.size(); ++i) {
            if (q.empty() || threads[i].lower_search.find(q) != std::string::npos) {
                out.push_back(i);
            }
        }
        return out;
    }

    size_t option_count() const {
        switch (kind) {
            case OverlayKind::ThemePicker: return filtered_themes().size();
            case OverlayKind::ModelPicker:
                return std::min<size_t>(80, filtered_model_indices().size());
            case OverlayKind::ResumePicker:
                return std::min<size_t>(80, filtered_thread_indices().size());
            case OverlayKind::PermissionsPicker: return permission_tiers().size();
            case OverlayKind::UndoConfirm: return undo_turns.size();
            default: return 0;
        }
    }

    std::pair<std::string, std::string> status_tab_text() const {
        const auto* tel = inspect_data.get("telemetry");
        if (!tel || !tel->is_object()) tel = &inspect_data;
        const auto* cost = tel->get("cost");
        const auto* ttl = tel->get("cache_ttl");
        const auto* compact = tel->get("compaction_totals");
        const auto* segs = inspect_data.get("segments");

        std::string model = tel->get_string("model", status_model.empty() ? "-" : status_model);
        std::string prov = status_provider.empty() ? "auto" : status_provider;
        std::string prof = tel->get_string("profile", status_profile.empty() ? "-" : status_profile);
        std::string tid = inspect_data.get_string("thread_id", status_thread_id);
        if (tid.empty()) tid = "-";

        int64_t prompt_t = tel->get_int("prompt_tokens", 0);
        int64_t cached_t = tel->get_int("cached_tokens", 0);
        int64_t uncached_t = tel->get_int("uncached_tokens", 0);
        int64_t write_t = tel->get_int("cache_write_tokens", 0);
        int64_t output_t = tel->get_int("output_tokens", 0);
        double kv_pct = tel->get_double("kv_hit_rate", 0.0) * 100.0;
        int64_t budget = inspect_data.get_int("context_budget", tel->get_int("context_budget", 0));
        int64_t active = tel->get_int("est_active_tokens", 0);
        int64_t horizon = inspect_data.get_int("horizon_step", tel->get_int("horizon_step", 0));

        size_t archived_cnt = 0;
        if (const auto* ar = inspect_data.get("archived_step_ids"); ar && ar->is_array()) {
            archived_cnt = ar->as_array().size();
        }
        size_t pinned_cnt = 0;
        if (const auto* pn = inspect_data.get("pinned_segment_ids"); pn && pn->is_array()) {
            pinned_cnt = pn->as_array().size();
        }
        size_t seg_cnt = (segs && segs->is_array()) ? segs->as_array().size() : 0;

        std::string ttl_str = "0s left";
        if (ttl && ttl->is_object()) {
            if (ttl->get_bool("ttl_expired", false)) {
                ttl_str = "expired";
            } else {
                ttl_str = std::to_string(static_cast<int64_t>(ttl->get_double("seconds_remaining", 0.0))) +
                          "s left";
            }
        }

        auto fmt_usd = [&](const char* key) -> std::string {
            if (!cost || !cost->is_object()) return "n/a";
            std::string src = cost->get_string("pricing_source", "estimated_ratio");
            const auto* v = cost->get(key);
            if (src == "estimated_ratio" || !v || v->is_null() || !v->is_number()) return "n/a";
            std::ostringstream oss;
            oss << "$" << std::fixed << std::setprecision(4) << v->as_double();
            return oss.str();
        };

        std::string billing = (cost && cost->is_object()) ? cost->get_string("billing_mode", "-") : "-";
        std::string psrc = (cost && cost->is_object()) ? cost->get_string("pricing_source", "-") : "-";

        auto make_bar = [](int64_t num, int64_t den) -> std::pair<std::string, double> {
            double used_ratio = (den > 0) ? std::clamp(static_cast<double>(num) / static_cast<double>(den), 0.0, 1.0) : 0.0;
            double left_pct = (den > 0) ? (1.0 - used_ratio) * 100.0 : 100.0;
            int filled = static_cast<int>(std::llround(used_ratio * 10.0));
            return {"[" + repeat_unit("\xE2\x96\x88", static_cast<size_t>(filled)) +
                        repeat_unit("\xE2\x96\x91", static_cast<size_t>(10 - filled)) + "]",
                    left_pct};
        };

        std::ostringstream oss;
        if (status_tab == 0) {
            auto [bar, left_pct] = make_bar(active, budget);
            oss << "Provider/Model:  " << prov << "/" << model << "  (" << prof << ")\n";
            oss << "Token usage:     " << fmt_commas(prompt_t + output_t) << " total  ("
                << fmt_commas(prompt_t) << " input \xC2\xB7 " << fmt_commas(cached_t)
                << " cached \xC2\xB7 " << fmt_commas(output_t) << " output)\n";
            oss << "Context window:  " << bar << "  " << std::fixed << std::setprecision(1)
                << left_pct << "% left  (" << fmt_commas(active) << " used / "
                << fmt_window_short(budget) << " = " << fmt_commas(budget) << ")\n";
            oss << "Session cost:    " << fmt_usd("session_cost_usd") << "  (saved "
                << fmt_usd("cache_saved_usd") << " \xC2\xB7 kv " << std::fixed
                << std::setprecision(1) << kv_pct << "% \xC2\xB7 cache TTL: " << ttl_str << ")\n";
            oss << "Permissions:     sandbox=" << status_sandbox << " \xC2\xB7 approval="
                << status_approval << "\n";
            oss << "Thread:          " << tid << "\n";
        } else if (status_tab == 1) {
            double used_pct = (budget > 0) ? (static_cast<double>(active) * 100.0 / static_cast<double>(budget)) : 0.0;
            int filled = (budget > 0) ? static_cast<int>(std::llround(std::clamp(static_cast<double>(active) / static_cast<double>(budget), 0.0, 1.0) * 20.0)) : 0;
            std::string ubar = "[" + repeat_unit("\xE2\x96\x88", static_cast<size_t>(filled)) +
                               repeat_unit("\xE2\x96\x91", static_cast<size_t>(20 - filled)) + "]";
            oss << "Model:           " << model << "  (" << prof << ")\n";
            oss << "Window:          " << ubar << "  " << fmt_commas(active) << " / "
                << fmt_commas(budget) << " (" << std::fixed << std::setprecision(1) << used_pct
                << "% used)\n";
            if (prompt_t > 0) {
                oss << "KV Cache:        hit=" << std::fixed << std::setprecision(1) << kv_pct
                    << "%  cached=" << fmt_commas(cached_t) << "  prompt=" << fmt_commas(prompt_t) << "\n";
            } else {
                oss << "KV Cache:        not yet measured\n";
            }
            oss << "Compaction:      horizon=" << horizon << "  segments=" << seg_cnt
                << "  pinned=" << pinned_cnt << "  archived=" << archived_cnt << "\n";
            if (segs && segs->is_array() && !segs->as_array().empty()) {
                oss << "\nContext Segments\n";
                const auto& arr = segs->as_array();
                size_t start = arr.size() > 10 ? arr.size() - 10 : 0;
                for (size_t i = start; i < arr.size(); ++i) {
                    const auto& s = arr[i];
                    if (!s.is_object()) continue;
                    std::string sid = s.get_string("segment_id", "?");
                    std::string rng = std::to_string(s.get_int("start_step", 0)) + ".." +
                                      std::to_string(s.get_int("end_step", 0));
                    std::string state = (s.get_bool("folded", false) ? "compacted" : "active") +
                                        std::string(s.get_bool("pinned", false) ? " [pin]" : "");
                    std::string goal = tobi::term::utf8_truncate_cells(
                        trim_sv(s.get_string("goal", "")), 56, true);
                    oss << "  " << std::left << std::setw(7) << sid << " " << std::setw(7) << rng
                        << " " << std::setw(10) << state << " " << goal << "\n";
                }
                if (arr.size() > 10) {
                    oss << "  ... (+" << (arr.size() - 10) << " earlier segments)\n";
                }
            }
        } else {
            oss << "Model / Profile: " << model << "  (" << prof << ", billing=" << billing
                << ", src=" << psrc << ")\n";
            oss << "Main Tokens:     prompt=" << fmt_commas(prompt_t) << "  cached="
                << fmt_commas(cached_t) << " (" << std::fixed << std::setprecision(1) << kv_pct
                << "%)  uncached=" << fmt_commas(uncached_t) << "  write=" << fmt_commas(write_t)
                << "  out=" << fmt_commas(output_t) << "\n";
            if (compact && compact->is_object()) {
                int64_t cc = compact->get_int("compaction_calls", 0);
                int64_t ct = compact->get_int("prompt_tokens", 0) +
                             compact->get_int("completion_tokens", 0);
                if (cc > 0 || ct > 0) {
                    oss << "Compaction:      calls=" << cc
                        << "  tokens=" << fmt_commas(ct) << "\n";
                }
            }
            oss << "Cost / Savings:  turn=" << fmt_usd("turn_cost_usd") << "  session="
                << fmt_usd("session_cost_usd") << "  saved=" << fmt_usd("cache_saved_usd")
                << "  (cache TTL: " << ttl_str << ")\n";
            oss << "Context Window:  active=" << fmt_commas(active) << "/" << fmt_commas(budget)
                << "  horizon=" << horizon << "  segments=" << seg_cnt << "  pinned="
                << pinned_cnt << "  archived=" << archived_cnt << "\n";
            oss << "Thread:          " << tid << "\n";
        }
        std::string txt = oss.str();
        return {txt, txt};
    }

    // Build interior rows (each exactly box_inner cells wide) for #picker-slot.
    // Returns rows plus optional cursor (row_idx_inside_box, col_offset_inside_box).
    struct BoxLayout {
        std::vector<RenderLine> rows;
        int cursor_row_in_box = -1;
        int cursor_col_in_box = -1;
    };

    BoxLayout render_box_rows(int box_inner, int max_interior_rows, const ThemePalette& pal) {
        BoxLayout lay;
        int avail = std::max(6, max_interior_rows);

        auto push_plain_row = [&](const std::string& styled, size_t vis_w, const char* bg) {
            std::string s = bg;
            s += styled;
            if (vis_w < static_cast<size_t>(box_inner)) {
                s += bg;
                s.append(static_cast<size_t>(box_inner) - vis_w, ' ');
            }
            lay.rows.push_back(RenderLine{std::move(s), static_cast<size_t>(box_inner), bg});
        };

        auto render_filter = [&]() {
            std::string shown;
            size_t shown_w = 0;
            int max_q = std::max(8, box_inner - 5);
            if (filter.empty()) {
                // Keep focused filter input clear so OS IME preedit text never collides with placeholder.
                lay.cursor_col_in_box = 3;
            } else {
                std::string fit = tobi::term::utf8_truncate_cells(filter, static_cast<size_t>(max_q), false);
                shown_w = tobi::term::utf8_display_width(fit);
                shown = std::string(pal.text_fg) + fit;
                lay.cursor_col_in_box = 3 + static_cast<int>(shown_w);
            }
            lay.cursor_row_in_box = static_cast<int>(lay.rows.size());
            std::string line = std::string(pal.code_bg) + " " + pal.primary_fg + "\x1b[1m>\x1b[22m " + shown;
            push_plain_row(line, 3 + shown_w, pal.code_bg);
        };

        if (kind == OverlayKind::ThemePicker) {
            auto matched = filtered_themes();
            int left_w = std::max(16, (box_inner - 3) / 2);
            int right_w = std::max(16, box_inner - 3 - left_w);
            std::string active_t = matched.empty()
                                       ? initial_theme
                                       : matched[std::min(selected_idx, matched.size() - 1)];
            auto preview = render_theme_diff_preview(get_theme_palette(active_t), right_w);

            std::vector<RenderLine> left_rows;
            auto push_left = [&](const std::string& st, size_t w, const char* bg) {
                std::string s = bg + st;
                if (w < static_cast<size_t>(left_w)) s.append(static_cast<size_t>(left_w) - w, ' ');
                left_rows.push_back(RenderLine{std::move(s), static_cast<size_t>(left_w), bg});
            };

            std::string hdr = tobi::term::utf8_truncate_cells(" Select Syntax Theme  (type to filter)", static_cast<size_t>(left_w), true);
            push_left(std::string("\x1b[1m") + pal.text_fg + hdr + "\x1b[22m", tobi::term::utf8_display_width(hdr), pal.surface_bg);

            // Filter row in left pane (blank when empty to avoid OS IME preedit collision)
            int max_q = std::max(6, left_w - 4);
            std::string f_shown;
            size_t fw = 0;
            if (filter.empty()) {
                lay.cursor_col_in_box = 3;
            } else {
                std::string fit = tobi::term::utf8_truncate_cells(filter, static_cast<size_t>(max_q), false);
                fw = tobi::term::utf8_display_width(fit);
                f_shown = std::string(pal.text_fg) + fit;
                lay.cursor_col_in_box = 3 + static_cast<int>(fw);
            }
            lay.cursor_row_in_box = 1;
            push_left(std::string(" ") + pal.primary_fg + "\x1b[1m>\x1b[22m " + f_shown, 3 + fw, pal.code_bg);

            int max_opts = std::max(3, std::min(8, avail - 3));
            size_t hl = matched.empty() ? 0 : std::min(selected_idx, matched.size() - 1);
            size_t win = (hl >= static_cast<size_t>(max_opts)) ? (hl - static_cast<size_t>(max_opts) + 1) : 0;
            for (int r = 0; r < max_opts; ++r) {
                size_t idx = win + static_cast<size_t>(r);
                if (idx >= matched.size()) {
                    push_left("", 0, pal.surface_bg);
                    continue;
                }
                bool is_hl = (idx == hl);
                std::string lbl = " " + matched[idx] + (matched[idx] == initial_theme ? " (current)" : "");
                std::string fit = tobi::term::utf8_truncate_cells(lbl, static_cast<size_t>(left_w), true);
                const char* obg = is_hl ? pal.primary_bg : pal.surface_bg;
                std::string ost = is_hl ? (std::string("\x1b[1m\x1b[38;2;255;255;255m") + fit + "\x1b[22m")
                                        : (std::string(pal.text_fg) + fit);
                push_left(ost, tobi::term::utf8_display_width(fit), obg);
            }
            std::string hint = tobi::term::utf8_truncate_cells(" enter select · esc revert", static_cast<size_t>(left_w), true);
            push_left(std::string(pal.muted_fg) + hint, tobi::term::utf8_display_width(hint), pal.surface_bg);

            size_t total_rows = std::max(left_rows.size(), preview.size());
            for (size_t i = 0; i < total_rows && static_cast<int>(lay.rows.size()) < avail; ++i) {
                std::string lpart = (i < left_rows.size())
                                        ? left_rows[i].styled
                                        : (std::string(pal.surface_bg) + std::string(static_cast<size_t>(left_w), ' '));
                std::string rpart;
                if (i < preview.size()) {
                    rpart = preview[i].styled;
                    if (preview[i].cells < static_cast<size_t>(right_w)) {
                        rpart += preview[i].row_bg;
                        rpart.append(static_cast<size_t>(right_w) - preview[i].cells, ' ');
                    }
                } else {
                    rpart = std::string(pal.surface_bg) + std::string(static_cast<size_t>(right_w), ' ');
                }
                std::string combined = lpart + pal.surface_bg + " " + pal.border_fg + "\xE2\x94\x82" +
                                       " " + rpart;
                lay.rows.push_back(RenderLine{std::move(combined), static_cast<size_t>(box_inner), pal.surface_bg});
            }
            return lay;
        }

        if (kind == OverlayKind::ModelPicker) {
            auto matched = filtered_model_indices();
            size_t shown_cap = std::min<size_t>(80, matched.size());
            std::string hdr = tobi::term::utf8_truncate_cells(
                " Select Model  (type to filter or enter custom ID)", static_cast<size_t>(box_inner), true);
            push_plain_row(std::string("\x1b[1m") + pal.text_fg + hdr + "\x1b[22m",
                           tobi::term::utf8_display_width(hdr), pal.surface_bg);
            render_filter();

            int max_opts = std::max(2, std::min(8, avail - 3));
            size_t hl = shown_cap > 0 ? std::min(selected_idx, shown_cap - 1) : 0;
            size_t win = (hl >= static_cast<size_t>(max_opts)) ? (hl - static_cast<size_t>(max_opts) + 1) : 0;
            if (shown_cap == 0) {
                std::string empty_msg = tobi::term::utf8_truncate_cells(
                    filter.empty() ? " (no models available)" : (" Press Enter to use custom model: " + trim_sv(filter)),
                    static_cast<size_t>(box_inner), true);
                push_plain_row(std::string(pal.muted_fg) + empty_msg,
                               tobi::term::utf8_display_width(empty_msg), pal.surface_bg);
            } else {
                for (int r = 0; r < max_opts && (win + static_cast<size_t>(r)) < shown_cap; ++r) {
                    size_t idx = win + static_cast<size_t>(r);
                    const auto& m = models[matched[idx]];
                    bool is_hl = (idx == hl);
                    std::string lbl = " " + std::to_string(idx + 1) + ". " + m.id +
                                      (m.id == current_model ? " (current)" : "");
                    if (m.context_window > 0) {
                        lbl += "  [" + std::to_string(m.context_window / 1000) + "k]";
                    }
                    std::string fit = tobi::term::utf8_truncate_cells(lbl, static_cast<size_t>(box_inner), true);
                    const char* obg = is_hl ? pal.primary_bg : pal.surface_bg;
                    std::string ost = is_hl ? (std::string("\x1b[1m\x1b[38;2;255;255;255m") + fit + "\x1b[22m")
                                            : (std::string(pal.text_fg) + fit);
                    push_plain_row(ost, tobi::term::utf8_display_width(fit), obg);
                }
            }
            std::string hint = matched.size() > 80
                                   ? (" showing top 80 of " + fmt_commas(static_cast<int64_t>(matched.size())) +
                                      " · type to narrow · enter select · esc back")
                                   : " enter select · esc back";
            std::string hfit = tobi::term::utf8_truncate_cells(hint, static_cast<size_t>(box_inner), true);
            push_plain_row(std::string(pal.muted_fg) + hfit, tobi::term::utf8_display_width(hfit), pal.surface_bg);
            return lay;
        }

        if (kind == OverlayKind::ResumePicker) {
            auto matched = filtered_thread_indices();
            size_t shown_cap = std::min<size_t>(80, matched.size());
            std::string hdr = tobi::term::utf8_truncate_cells(
                " Resume Conversation  (type to filter)", static_cast<size_t>(box_inner), true);
            push_plain_row(std::string("\x1b[1m") + pal.text_fg + hdr + "\x1b[22m",
                           tobi::term::utf8_display_width(hdr), pal.surface_bg);
            render_filter();

            int max_opts = std::max(2, std::min(8, avail - 3));
            size_t hl = shown_cap > 0 ? std::min(selected_idx, shown_cap - 1) : 0;
            size_t win = (hl >= static_cast<size_t>(max_opts)) ? (hl - static_cast<size_t>(max_opts) + 1) : 0;
            for (int r = 0; r < max_opts && (win + static_cast<size_t>(r)) < shown_cap; ++r) {
                size_t idx = win + static_cast<size_t>(r);
                const auto& t = threads[matched[idx]];
                bool is_hl = (idx == hl);
                std::string disp = t.title.empty() ? t.thread_id.substr(0, std::min<size_t>(20, t.thread_id.size())) : t.title;
                std::string age = fmt_relative_age(t.updated_at);
                std::string lbl = " " + std::to_string(idx + 1) + ". " + disp;
                if (!t.model.empty()) lbl += " · " + t.model;
                if (!age.empty()) lbl += " · " + age;
                if (t.thread_id == current_thread_id) lbl += " (current)";
                std::string fit = tobi::term::utf8_truncate_cells(lbl, static_cast<size_t>(box_inner), true);
                const char* obg = is_hl ? pal.primary_bg : pal.surface_bg;
                std::string ost = is_hl ? (std::string("\x1b[1m\x1b[38;2;255;255;255m") + fit + "\x1b[22m")
                                        : (std::string(pal.text_fg) + fit);
                push_plain_row(ost, tobi::term::utf8_display_width(fit), obg);
            }
            std::string hfit = tobi::term::utf8_truncate_cells(
                " enter resume · esc back", static_cast<size_t>(box_inner), true);
            push_plain_row(std::string(pal.muted_fg) + hfit, tobi::term::utf8_display_width(hfit), pal.surface_bg);
            return lay;
        }

        if (kind == OverlayKind::PermissionsPicker) {
            const auto& tiers = permission_tiers();
            std::string hdr = tobi::term::utf8_truncate_cells(
                " Select Permissions Tier", static_cast<size_t>(box_inner), true);
            push_plain_row(std::string("\x1b[1m") + pal.text_fg + hdr + "\x1b[22m",
                           tobi::term::utf8_display_width(hdr), pal.surface_bg);
            size_t hl = std::min(selected_idx, tiers.size() - 1);
            for (size_t i = 0; i < tiers.size(); ++i) {
                const auto& t = tiers[i];
                bool is_cur = (t.sandbox == current_sandbox && t.approval == current_approval);
                bool is_hl = (i == hl);
                std::string lbl = std::string(is_cur ? " * " : "   ") + t.label +
                                  (is_cur ? " (active)" : "");
                std::string fit = tobi::term::utf8_truncate_cells(lbl, static_cast<size_t>(box_inner), true);
                const char* obg = is_hl ? pal.primary_bg : pal.surface_bg;
                std::string ost = is_hl ? (std::string("\x1b[1m\x1b[38;2;255;255;255m") + fit + "\x1b[22m")
                                        : (std::string(pal.text_fg) + fit);
                push_plain_row(ost, tobi::term::utf8_display_width(fit), obg);
            }
            std::string desc = tobi::term::utf8_truncate_cells(
                " " + tiers[hl].description, static_cast<size_t>(box_inner), true);
            push_plain_row(std::string(pal.muted_fg) + desc,
                           tobi::term::utf8_display_width(desc), pal.surface_bg);
            std::string hint = tobi::term::utf8_truncate_cells(
                " enter apply · esc back", static_cast<size_t>(box_inner), true);
            push_plain_row(std::string(pal.muted_fg) + hint,
                           tobi::term::utf8_display_width(hint), pal.surface_bg);
            return lay;
        }

        if (kind == OverlayKind::StatusDrawer) {
            std::string hdr_plain = " >_ Session status   v" + status_version;
            std::string hdr_fit = tobi::term::utf8_truncate_cells(hdr_plain, static_cast<size_t>(box_inner), true);
            push_plain_row(std::string("\x1b[1m") + pal.primary_fg + " >_\x1b[22m \x1b[1m" +
                               pal.text_fg + "Session status\x1b[22m   " + pal.muted_fg + "v" + status_version,
                           std::min(tobi::term::utf8_display_width(hdr_fit), static_cast<size_t>(box_inner)),
                           pal.surface_bg);

            static constexpr const char* kTabLabels[3] = {"Overview", "Context", "Cost"};
            std::string tabs_styled = " ";
            size_t tabs_w = 1;
            for (int ti = 0; ti < 3; ++ti) {
                std::string tstr = std::string(" ") + kTabLabels[ti] + " ";
                if (ti == status_tab) {
                    tabs_styled += std::string(pal.primary_bg) + "\x1b[1m\x1b[38;2;255;255;255m" +
                                   tstr + "\x1b[22m" + pal.surface_bg + " ";
                } else {
                    tabs_styled += std::string(pal.muted_fg) + tstr + " ";
                }
                tabs_w += tstr.size() + 1;
            }
            push_plain_row(tabs_styled, std::min(tabs_w, static_cast<size_t>(box_inner)), pal.surface_bg);

            auto [body, _] = status_tab_text();
            auto wrapped = tobi::term::wrap_lines_cells(body, std::max(12, box_inner - 2));
            int body_rows = std::max(2, std::min(12, avail - 3));
            int max_sc = std::max(0, static_cast<int>(wrapped.size()) - body_rows);
            scroll_top = std::clamp(scroll_top, 0, max_sc);
            for (int r = 0; r < body_rows; ++r) {
                int idx = scroll_top + r;
                if (idx < static_cast<int>(wrapped.size())) {
                    std::string line = " " + wrapped[static_cast<size_t>(idx)];
                    push_plain_row(std::string(pal.text_fg) + line,
                                   tobi::term::utf8_display_width(line), pal.surface_bg);
                } else {
                    push_plain_row("", 0, pal.surface_bg);
                }
            }
            std::string hint = tobi::term::utf8_truncate_cells(
                " \xE2\x86\x90/\xE2\x86\x92 tabs \xC2\xB7 \xE2\x86\x91/\xE2\x86\x93 scroll \xC2\xB7 c copy all \xC2\xB7 esc close",
                static_cast<size_t>(box_inner), true);
            push_plain_row(std::string(pal.muted_fg) + hint, tobi::term::utf8_display_width(hint), pal.surface_bg);
            return lay;
        }

        if (kind == OverlayKind::InspectorDrawer) {
            std::string title_line = " " + drawer_title + (drawer_subtitle.empty() ? "" : ("  " + drawer_subtitle));
            std::string tfit = tobi::term::utf8_truncate_cells(title_line, static_cast<size_t>(box_inner), true);
            push_plain_row(std::string("\x1b[1m") + pal.primary_fg + tfit + "\x1b[22m",
                           tobi::term::utf8_display_width(tfit), pal.surface_bg);

            std::vector<RenderLine> body_lines;
            if (drawer_is_markdown) {
                append_markdown_lines(body_lines, drawer_body, std::max(12, box_inner - 1), pal, pal.surface_bg);
            } else {
                auto wrapped = tobi::term::wrap_lines_cells(drawer_body, std::max(12, box_inner - 2));
                for (const auto& w : wrapped) {
                    std::string l = " " + w;
                    body_lines.push_back(RenderLine{
                        std::string(pal.text_fg) + l,
                        tobi::term::utf8_display_width(l),
                        pal.surface_bg,
                    });
                }
            }
            int body_rows = std::max(2, std::min(14, avail - 2));
            int max_sc = std::max(0, static_cast<int>(body_lines.size()) - body_rows);
            scroll_top = std::clamp(scroll_top, 0, max_sc);
            for (int r = 0; r < body_rows; ++r) {
                int idx = scroll_top + r;
                if (idx < static_cast<int>(body_lines.size())) {
                    const auto& bl = body_lines[static_cast<size_t>(idx)];
                    push_plain_row(bl.styled, bl.cells, bl.row_bg);
                } else {
                    push_plain_row("", 0, pal.surface_bg);
                }
            }
            std::string hint = tobi::term::utf8_truncate_cells(
                " \xE2\x86\x91/\xE2\x86\x93 scroll \xC2\xB7 c copy \xC2\xB7 esc close",
                static_cast<size_t>(box_inner), true);
            push_plain_row(std::string(pal.muted_fg) + hint, tobi::term::utf8_display_width(hint), pal.surface_bg);
            return lay;
        }

        if (kind == OverlayKind::UndoConfirm) {
            std::string hdr = tobi::term::utf8_truncate_cells(
                " Confirm Undo (Revert to Turn)", static_cast<size_t>(box_inner), true);
            push_plain_row(std::string("\x1b[1m") + pal.error_fg + hdr + "\x1b[22m",
                           tobi::term::utf8_display_width(hdr), pal.surface_bg);

            size_t hl = undo_turns.empty() ? 0 : std::min(selected_idx, undo_turns.size() - 1);
            size_t max_show = std::min<size_t>(5, undo_turns.size());
            size_t win = (hl >= max_show) ? (hl - max_show + 1) : 0;
            for (size_t r = 0; r < max_show; ++r) {
                size_t idx = win + r;
                const auto& ut = undo_turns[idx];
                bool is_hl = (idx == hl);
                std::string lbl = " " + std::to_string(idx + 1) + ". " + ut.second;
                std::string fit = tobi::term::utf8_truncate_cells(lbl, static_cast<size_t>(box_inner), true);
                const char* obg = is_hl ? pal.primary_bg : pal.surface_bg;
                std::string ost = is_hl ? (std::string("\x1b[1m\x1b[38;2;255;255;255m") + fit + "\x1b[22m")
                                        : (std::string(pal.text_fg) + fit);
                push_plain_row(ost, tobi::term::utf8_display_width(fit), obg);
            }

            if (!undo_preview_err.empty()) {
                std::string ef = tobi::term::utf8_truncate_cells(
                    " Preview error: " + undo_preview_err, static_cast<size_t>(box_inner), true);
                push_plain_row(std::string(pal.accent_fg) + ef,
                               tobi::term::utf8_display_width(ef), pal.surface_bg);
            } else if (!undo_has_checkpoint) {
                std::string m = tobi::term::utf8_truncate_cells(
                    " No Git checkpoint (conversation rewind only).", static_cast<size_t>(box_inner), true);
                push_plain_row(std::string(pal.muted_fg) + m,
                               tobi::term::utf8_display_width(m), pal.surface_bg);
            } else if (!undo_has_file_changes) {
                std::string m = tobi::term::utf8_truncate_cells(
                    " This undo action will not make any code changes.", static_cast<size_t>(box_inner), true);
                push_plain_row(std::string(pal.muted_fg) + m,
                               tobi::term::utf8_display_width(m), pal.surface_bg);
            } else {
                std::string hdr2 = tobi::term::utf8_truncate_cells(
                    " Affected files (" + std::to_string(undo_changed_files.size()) + "):",
                    static_cast<size_t>(box_inner), true);
                push_plain_row(std::string(pal.accent_fg) + hdr2,
                               tobi::term::utf8_display_width(hdr2), pal.surface_bg);
                size_t show_f = std::min<size_t>(4, undo_changed_files.size());
                for (size_t fi = 0; fi < show_f; ++fi) {
                    std::string fl = "   [" + undo_changed_files[fi].first + "] " + undo_changed_files[fi].second;
                    std::string ffit = tobi::term::utf8_truncate_cells(fl, static_cast<size_t>(box_inner), true);
                    push_plain_row(std::string(pal.text_fg) + ffit,
                                   tobi::term::utf8_display_width(ffit), pal.surface_bg);
                }
                if (undo_changed_files.size() > show_f) {
                    std::string more = "   ...and " + std::to_string(undo_changed_files.size() - show_f) + " more";
                    push_plain_row(std::string(pal.muted_fg) + more,
                                   tobi::term::utf8_display_width(more), pal.surface_bg);
                }
            }

            std::string cb_line = undo_has_checkpoint
                                      ? (std::string(undo_restore_files ? " [x] " : " [ ] ") +
                                         "Restore file changes (Space to toggle)")
                                      : " [ ] Restore file changes (unavailable)";
            std::string cbfit = tobi::term::utf8_truncate_cells(cb_line, static_cast<size_t>(box_inner), true);
            push_plain_row(std::string(undo_has_checkpoint ? pal.text_fg : pal.muted_fg) + cbfit,
                           tobi::term::utf8_display_width(cbfit), pal.surface_bg);

            std::string hint = tobi::term::utf8_truncate_cells(
                " \xE2\x86\x91/\xE2\x86\x93 turn \xC2\xB7 Space toggle files \xC2\xB7 Enter confirm undo \xC2\xB7 Esc cancel",
                static_cast<size_t>(box_inner), true);
            push_plain_row(std::string(pal.muted_fg) + hint,
                           tobi::term::utf8_display_width(hint), pal.surface_bg);
            return lay;
        }

        return lay;
    }
};

}  // namespace tobi::ui
