// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Interactive Pure-RPC ops panels for Tasks/Subagents, Plugins, and Automations.

#pragma once

#include "pickers.hpp"
#include "terminal.hpp"
#include "themes.hpp"

#include <algorithm>
#include <cstddef>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>

namespace tobi::ui {

struct BgTaskItem {
    std::string task_id;
    std::string label;
    std::string command;
    std::string status;
    bool is_daemon = false;
    int64_t pid = 0;
    bool has_exit_code = false;
    int64_t exit_code = 0;
    double duration_s = 0.0;
    std::string error;
    std::string tail_preview;
};

struct SubagentItem {
    std::string run_id;
    std::string profile;
    std::string role;
    std::string goal;
    std::string status;
    int64_t tool_calls_count = 0;
    double duration_s = 0.0;
    std::string result_text;
    std::string error;
};

struct PluginItem {
    std::string plugin_id;
    std::string name;
    std::string version;
    std::string description;
    std::string tier;
    std::string plugin_api;
    std::string trust_tier;
    std::string source;
    bool enabled = true;
    bool loaded = false;
    bool requires_new_thread = false;
    std::string capabilities;
    std::string secrets;
};

struct AutomationItem {
    std::string id;
    std::string name;
    std::string source;
    bool enabled = false;
    std::string trust_state;
    std::string sha256;
    std::string trigger_kind;
    std::string trigger_cron;
    std::string next_run_at;
    std::string last_run_at;
    std::string prompt;
};

struct AutomationRunItem {
    std::string run_id;
    std::string automation_id;
    std::string automation_name;
    std::string trigger_kind;
    std::string status;
    std::string branch;
    int64_t diff_add = 0;
    int64_t diff_del = 0;
    std::string diff_files;
    std::string cost_str = "n/a";
    std::string summary;
    std::string error_message;
};

enum class OpsPanelKind {
    None,
    TasksAgents,
    Plugins,
    Automations,
};

struct OpsPanelState {
    OpsPanelKind kind = OpsPanelKind::None;
    int active_tab = 0;
    size_t selected_idx = 0;
    int detail_scroll = 0;

    bool stdin_mode = false;
    std::string stdin_buf;
    std::string status_banner;

    std::vector<BgTaskItem> tasks;
    std::vector<SubagentItem> subagents;
    std::string selected_task_logs;

    std::vector<PluginItem> plugins;
    bool plugins_requires_new_thread = false;

    std::vector<AutomationItem> automations;
    std::vector<AutomationRunItem> automation_runs;

    bool is_open() const noexcept { return kind != OpsPanelKind::None; }

    void reset() {
        kind = OpsPanelKind::None;
        active_tab = 0;
        selected_idx = 0;
        detail_scroll = 0;
        stdin_mode = false;
        stdin_buf.clear();
        status_banner.clear();
        tasks.clear();
        subagents.clear();
        selected_task_logs.clear();
        plugins.clear();
        plugins_requires_new_thread = false;
        automations.clear();
        automation_runs.clear();
    }

    size_t current_item_count() const noexcept {
        switch (kind) {
            case OpsPanelKind::TasksAgents:
                return (active_tab == 0) ? tasks.size() : subagents.size();
            case OpsPanelKind::Plugins:
                return plugins.size();
            case OpsPanelKind::Automations:
                return (active_tab == 0) ? automations.size() : automation_runs.size();
            default:
                return 0;
        }
    }

    ActiveOverlay::BoxLayout render_box_rows(int box_inner, int max_interior_rows,
                                             const ThemePalette& pal) const {
        ActiveOverlay::BoxLayout lay;
        int avail = std::max(8, max_interior_rows);

        auto push_row = [&](const std::string& styled, size_t vis_w, const char* bg) {
            std::string s = bg;
            s += styled;
            if (vis_w < static_cast<size_t>(box_inner)) {
                s += bg;
                s.append(static_cast<size_t>(box_inner) - vis_w, ' ');
            }
            lay.rows.push_back(RenderLine{std::move(s), static_cast<size_t>(box_inner), bg});
        };

        auto fmt_dur = [](double sec) -> std::string {
            std::ostringstream oss;
            oss << std::fixed << std::setprecision(1) << sec << "s";
            return oss.str();
        };

        // 1. Header / Tab bar
        if (kind == OpsPanelKind::TasksAgents) {
            std::string t0 = " [1] Tasks (" + std::to_string(tasks.size()) + ") ";
            std::string t1 = " [2] Subagents (" + std::to_string(subagents.size()) + ") ";
            std::string s0 = (active_tab == 0)
                                 ? (std::string(pal.primary_bg) + "\x1b[1m\x1b[38;2;255;255;255m" + t0 + "\x1b[22m")
                                 : (std::string(pal.surface_bg) + pal.muted_fg + t0);
            std::string s1 = (active_tab == 1)
                                 ? (std::string(pal.primary_bg) + "\x1b[1m\x1b[38;2;255;255;255m" + t1 + "\x1b[22m")
                                 : (std::string(pal.surface_bg) + pal.muted_fg + t1);
            std::string title_s = "  " + s0 + pal.surface_bg + "  " + s1;
            size_t tw = 4 + tobi::term::utf8_display_width(t0) + tobi::term::utf8_display_width(t1);
            push_row(title_s, std::min(tw, static_cast<size_t>(box_inner)), pal.surface_bg);
        } else if (kind == OpsPanelKind::Plugins) {
            std::string hdr = " Plugins & Extensions (" + std::to_string(plugins.size()) + ")";
            if (plugins_requires_new_thread) {
                hdr += "  [new thread needed]";
            }
            std::string fit = tobi::term::utf8_truncate_cells(hdr, static_cast<size_t>(box_inner), true);
            push_row(std::string("\x1b[1m") + pal.text_fg + fit + "\x1b[22m",
                     tobi::term::utf8_display_width(fit), pal.surface_bg);
        } else if (kind == OpsPanelKind::Automations) {
            std::string t0 = " [1] Automations (" + std::to_string(automations.size()) + ") ";
            std::string t1 = " [2] Review Inbox (" + std::to_string(automation_runs.size()) + ") ";
            std::string s0 = (active_tab == 0)
                                 ? (std::string(pal.primary_bg) + "\x1b[1m\x1b[38;2;255;255;255m" + t0 + "\x1b[22m")
                                 : (std::string(pal.surface_bg) + pal.muted_fg + t0);
            std::string s1 = (active_tab == 1)
                                 ? (std::string(pal.primary_bg) + "\x1b[1m\x1b[38;2;255;255;255m" + t1 + "\x1b[22m")
                                 : (std::string(pal.surface_bg) + pal.muted_fg + t1);
            std::string title_s = "  " + s0 + pal.surface_bg + "  " + s1;
            size_t tw = 4 + tobi::term::utf8_display_width(t0) + tobi::term::utf8_display_width(t1);
            push_row(title_s, std::min(tw, static_cast<size_t>(box_inner)), pal.surface_bg);
        }

        // 2. Selectable list rows
        size_t count = current_item_count();
        size_t max_list = static_cast<size_t>(std::max(2, std::min(5, (avail - 4) / 2)));
        size_t hl = (count > 0) ? std::min(selected_idx, count - 1) : 0;
        size_t win = (hl >= max_list) ? (hl - max_list + 1) : 0;

        auto item_label = [&](size_t idx) -> std::string {
            if (kind == OpsPanelKind::TasksAgents) {
                if (active_tab == 0) {
                    const auto& t = tasks[idx];
                    std::string s = " [" + t.status + "]";
                    if (t.is_daemon) s += "[daemon]";
                    s += " " + (t.label.empty() ? t.command : t.label);
                    if (t.has_exit_code) s += "  rc=" + std::to_string(t.exit_code);
                    s += "  (" + fmt_dur(t.duration_s) + ")";
                    return s;
                }
                const auto& r = subagents[idx];
                return " [" + r.status + "] " + r.profile + ": " + r.goal + "  (" +
                       std::to_string(r.tool_calls_count) + " tools, " + fmt_dur(r.duration_s) + ")";
            }
            if (kind == OpsPanelKind::Plugins) {
                const auto& p = plugins[idx];
                return std::string(" [") + (p.enabled ? "on " : "off") + "] " + p.plugin_id +
                       "  v" + p.version + " (" + p.tier + ", " +
                       (p.loaded ? "loaded" : "idle") + ")";
            }
            if (active_tab == 0) {
                const auto& a = automations[idx];
                std::string trig = a.trigger_cron.empty() ? a.trigger_kind : a.trigger_cron;
                return std::string(" [") + (a.enabled ? "on " : "off") + "] " +
                       (a.name.empty() ? a.id : a.name) + "  (" + a.source + ", " +
                       a.trust_state + ", " + trig + ")";
            }
            const auto& ar = automation_runs[idx];
            return " [" + ar.status + "] " +
                   (ar.automation_name.empty() ? ar.automation_id : ar.automation_name) +
                   "  +" + std::to_string(ar.diff_add) + "/-" + std::to_string(ar.diff_del) +
                   "  " + ar.cost_str;
        };

        if (count == 0) {
            std::string empty_s = " (empty)";
            if (kind == OpsPanelKind::TasksAgents) {
                empty_s = (active_tab == 0) ? " (no background tasks in this thread)"
                                            : " (no subagent runs in this thread)";
            } else if (kind == OpsPanelKind::Plugins) {
                empty_s = " (no plugins installed)";
            } else if (kind == OpsPanelKind::Automations) {
                empty_s = (active_tab == 0) ? " (no automations configured)"
                                            : " (no automation runs recorded)";
            }
            std::string fit = tobi::term::utf8_truncate_cells(empty_s, static_cast<size_t>(box_inner), true);
            push_row(std::string(pal.muted_fg) + fit, tobi::term::utf8_display_width(fit), pal.surface_bg);
        } else {
            size_t shown = std::min(count - win, max_list);
            for (size_t i = 0; i < shown; ++i) {
                size_t idx = win + i;
                bool is_hl = (idx == hl);
                std::string fit = tobi::term::utf8_truncate_cells(
                    item_label(idx), static_cast<size_t>(box_inner), true);
                const char* bg = is_hl ? pal.primary_bg : pal.surface_bg;
                std::string st = is_hl
                                     ? (std::string("\x1b[1m\x1b[38;2;255;255;255m") + fit + "\x1b[22m")
                                     : (std::string(pal.text_fg) + fit);
                push_row(st, tobi::term::utf8_display_width(fit), bg);
            }
        }

        // 3. Divider
        push_row(std::string(pal.border_fg) +
                     repeat_unit("\xE2\x94\x80", static_cast<size_t>(box_inner)),
                 static_cast<size_t>(box_inner), pal.surface_bg);

        // 4. Detail / log pane
        std::string detail_raw;
        if (count > 0) {
            if (kind == OpsPanelKind::TasksAgents) {
                if (active_tab == 0) {
                    const auto& t = tasks[hl];
                    detail_raw = "$ " + t.command + "\nstatus=" + t.status +
                                 "  pid=" + (t.pid > 0 ? std::to_string(t.pid) : "-") +
                                 "  daemon=" + (t.is_daemon ? "true" : "false");
                    if (!t.error.empty()) detail_raw += "\nerror: " + t.error;
                    std::string logs = selected_task_logs.empty() ? t.tail_preview : selected_task_logs;
                    if (!logs.empty()) detail_raw += "\n" + logs;
                } else {
                    const auto& r = subagents[hl];
                    detail_raw = r.profile + " (" + r.role + ")  status=" + r.status + "\nGoal: " +
                                 r.goal;
                    if (!r.error.empty()) detail_raw += "\nError: " + r.error;
                    if (!r.result_text.empty()) detail_raw += "\n" + r.result_text;
                }
            } else if (kind == OpsPanelKind::Plugins) {
                const auto& p = plugins[hl];
                detail_raw = (p.name.empty() ? p.plugin_id : p.name) + "  tier=" + p.tier +
                             "  trust=" + p.trust_tier + "\n" +
                             (p.description.empty() ? "(no description)" : p.description) +
                             "\nCaps: " + p.capabilities + "  Secrets: " + p.secrets;
                if (!p.source.empty()) detail_raw += "\nSource: " + p.source;
                if (plugins_requires_new_thread || p.requires_new_thread) {
                    detail_raw += "\nNote: Active thread toolset is frozen; start new thread or /reload --apply.";
                }
            } else if (active_tab == 0) {
                const auto& a = automations[hl];
                detail_raw = (a.name.empty() ? a.id : a.name) + "  source=" + a.source +
                             "  trust=" + a.trust_state + "\nTrigger: " + a.trigger_kind +
                             (a.trigger_cron.empty() ? "" : (" " + a.trigger_cron)) +
                             "  next=" + (a.next_run_at.empty() ? "-" : a.next_run_at);
                if (!a.sha256.empty()) detail_raw += "\nSHA-256: " + a.sha256.substr(0, std::min<size_t>(16, a.sha256.size()));
                if (!a.prompt.empty()) detail_raw += "\nPrompt: " + a.prompt;
            } else {
                const auto& ar = automation_runs[hl];
                detail_raw = (ar.automation_name.empty() ? ar.automation_id : ar.automation_name) +
                             "  run=" + ar.run_id + "  status=" + ar.status + "\nTrigger=" +
                             ar.trigger_kind + "  Branch=" + ar.branch + "  Cost=" + ar.cost_str +
                             "\nFiles (+" + std::to_string(ar.diff_add) + "/-" +
                             std::to_string(ar.diff_del) + "): " + ar.diff_files;
                if (!ar.error_message.empty()) detail_raw += "\nError: " + ar.error_message;
                if (!ar.summary.empty()) detail_raw += "\n" + ar.summary;
            }
        }

        int reserved_tail = 1 + (stdin_mode ? 1 : 0) + (!status_banner.empty() ? 1 : 0);
        int detail_rows = std::max(2, avail - static_cast<int>(lay.rows.size()) - reserved_tail);
        if (!detail_raw.empty()) {
            auto wrapped = tobi::term::wrap_lines_cells(detail_raw, std::max(10, box_inner - 2));
            int max_off = std::max(0, static_cast<int>(wrapped.size()) - detail_rows);
            int off = std::clamp(detail_scroll, 0, max_off);
            for (int dr = 0; dr < detail_rows && (off + dr) < static_cast<int>(wrapped.size()); ++dr) {
                const auto& w = wrapped[static_cast<size_t>(off + dr)];
                push_row(std::string(" ") + pal.text_fg + w, 1 + tobi::term::utf8_display_width(w),
                         pal.code_bg);
            }
        }

        // 5. Optional stdin input row (blank when empty for OS IME safety)
        if (stdin_mode) {
            int max_q = std::max(8, box_inner - 10);
            std::string fit = tobi::term::utf8_truncate_cells(stdin_buf, static_cast<size_t>(max_q), false);
            size_t fw = tobi::term::utf8_display_width(fit);
            lay.cursor_row_in_box = static_cast<int>(lay.rows.size());
            lay.cursor_col_in_box = 9 + static_cast<int>(fw);
            std::string line = std::string(" ") + pal.accent_fg + "stdin > " + pal.text_fg + fit;
            push_row(line, 9 + fw, pal.code_bg);
        }

        // 6. Optional status banner
        if (!status_banner.empty()) {
            std::string fit = tobi::term::utf8_truncate_cells(
                " " + status_banner, static_cast<size_t>(box_inner), true);
            push_row(std::string(pal.green_fg) + fit, tobi::term::utf8_display_width(fit),
                     pal.surface_bg);
        }

        // 7. Bottom hotkey legend
        std::string legend = " esc close";
        if (kind == OpsPanelKind::TasksAgents) {
            legend = (active_tab == 0)
                         ? " 1/2 tab · r refresh · k kill · i stdin · PgUp/Dn logs · esc close"
                         : " 1/2 tab · r refresh · k cancel · PgUp/Dn scroll · esc close";
        } else if (kind == OpsPanelKind::Plugins) {
            legend = " space/e toggle · R reload all · r refresh · install: /plugins install <url> · esc close";
        } else if (kind == OpsPanelKind::Automations) {
            legend = (active_tab == 0)
                         ? " 1/2 tab · space/e toggle · t trust · x run · r refresh · esc close"
                         : " 1/2 tab · a apply · d discard · c cancel · r refresh · esc close";
        }
        std::string lfit = tobi::term::utf8_truncate_cells(legend, static_cast<size_t>(box_inner), true);
        push_row(std::string(pal.muted_fg) + lfit, tobi::term::utf8_display_width(lfit),
                 pal.surface_bg);
        return lay;
    }
};

}  // namespace tobi::ui
