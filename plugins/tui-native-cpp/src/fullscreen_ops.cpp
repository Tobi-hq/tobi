// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Fullscreen ops panel RPC controllers (Tasks, Subagents, Plugins, Automations).

#include "fullscreen_app.hpp"

#include <algorithm>
#include <chrono>
#include <mutex>
#include <string>
#include <utility>
#include <vector>

namespace tobi::app {

void FullscreenApp::refresh_ops_badges() {
    std::string tid, ws;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
        ws = state_.workspace;
    }
    std::unordered_map<std::string, std::string> next_tasks;
    std::unordered_map<std::string, std::string> next_runs;
    int pending_reviews = 0;

    if (!tid.empty()) {
        try {
            tobi::json::Value tp = tobi::json::Value::object();
            tp["thread_id"] = tid;
            tp["include_finished"] = false;
            tobi::json::Value tres = rpc_.call("task.list", tp, 3000);
            if (const auto* arr = tres.get("tasks"); arr && arr->is_array()) {
                for (const auto& t : arr->as_array()) {
                    if (!t.is_object()) continue;
                    std::string id = t.get_string("task_id", "");
                    if (!id.empty()) next_tasks[id] = t.get_string("status", "running");
                }
            }
        } catch (...) {
        }
        try {
            tobi::json::Value sp = tobi::json::Value::object();
            sp["thread_id"] = tid;
            sp["include_finished"] = false;
            tobi::json::Value sres = rpc_.call("subagent.list", sp, 3000);
            if (const auto* arr = sres.get("runs"); arr && arr->is_array()) {
                for (const auto& r : arr->as_array()) {
                    if (!r.is_object()) continue;
                    std::string id = r.get_string("run_id", "");
                    if (!id.empty()) next_runs[id] = r.get_string("status", "running");
                }
            }
        } catch (...) {
        }
    }
    try {
        tobi::json::Value ap = tobi::json::Value::object();
        if (!ws.empty()) ap["workspace_root"] = ws;
        ap["status"] = "needs_review";
        ap["limit"] = 50;
        tobi::json::Value ares = rpc_.call("automation.run.list", ap, 3000);
        if (const auto* arr = ares.get("runs"); arr && arr->is_array()) {
            pending_reviews = static_cast<int>(arr->as_array().size());
        }
    } catch (...) {
    }

    std::lock_guard<std::mutex> lk(state_.mu);
    state_.task_statuses = std::move(next_tasks);
    state_.subagent_statuses = std::move(next_runs);
    state_.pending_review_runs = pending_reviews;
    state_.dirty = true;
}

void FullscreenApp::open_tasks_agents_panel(int initial_tab) {
    overlay_.reset();
    ops_panel_.reset();
    ops_panel_.kind = tobi::ui::OpsPanelKind::TasksAgents;
    ops_panel_.active_tab = (initial_tab == 1) ? 1 : 0;
    refresh_tasks_agents_panel();
}

void FullscreenApp::refresh_tasks_agents_panel() {
    std::string tid;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    tobi::json::Value params = tobi::json::Value::object();
    if (!tid.empty()) params["thread_id"] = tid;
    params["include_finished"] = true;

    std::vector<tobi::ui::BgTaskItem> tasks;
    std::unordered_map<std::string, std::string> task_map;
    try {
        tobi::json::Value tres = rpc_.call("task.list", params, 5000);
        if (const auto* arr = tres.get("tasks"); arr && arr->is_array()) {
            for (const auto& item : arr->as_array()) {
                if (!item.is_object()) continue;
                tobi::ui::BgTaskItem tk;
                tk.task_id = item.get_string("task_id", "");
                tk.label = item.get_string("label", tk.task_id);
                tk.command = item.get_string("command", "");
                tk.status = item.get_string("status", "?");
                tk.is_daemon = item.get_bool("is_daemon", false);
                tk.pid = item.get_int("pid", 0);
                if (const auto* ec = item.get("exit_code"); ec && ec->is_number()) {
                    tk.has_exit_code = true;
                    tk.exit_code = ec->as_int();
                }
                tk.duration_s = item.get_double("duration_s", 0.0);
                tk.error = item.get_string("error", "");
                tk.tail_preview = item.get_string("tail_preview", "");
                if (!tk.task_id.empty()) task_map[tk.task_id] = tk.status;
                tasks.push_back(std::move(tk));
            }
        }
    } catch (const std::exception& ex) {
        ops_panel_.status_banner = std::string("task.list error: ") + ex.what();
    }

    std::vector<tobi::ui::SubagentItem> runs;
    std::unordered_map<std::string, std::string> run_map;
    try {
        tobi::json::Value sres = rpc_.call("subagent.list", params, 5000);
        if (const auto* arr = sres.get("runs"); arr && arr->is_array()) {
            for (const auto& item : arr->as_array()) {
                if (!item.is_object()) continue;
                tobi::ui::SubagentItem sr;
                sr.run_id = item.get_string("run_id", "");
                sr.profile = item.get_string("profile", "default");
                sr.role = item.get_string("role", "-");
                sr.goal = item.get_string("goal", "");
                sr.status = item.get_string("status", "?");
                sr.tool_calls_count = item.get_int("tool_calls_count", 0);
                sr.duration_s = item.get_double("duration_s", 0.0);
                sr.result_text = item.get_string("result_text", "");
                sr.error = item.get_string("error", "");
                if (!sr.run_id.empty()) run_map[sr.run_id] = sr.status;
                runs.push_back(std::move(sr));
            }
        }
    } catch (const std::exception& ex) {
        ops_panel_.status_banner = std::string("subagent.list error: ") + ex.what();
    }

    ops_panel_.tasks = std::move(tasks);
    ops_panel_.subagents = std::move(runs);
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.task_statuses = std::move(task_map);
        state_.subagent_statuses = std::move(run_map);
        state_.dirty = true;
    }

    size_t cnt = ops_panel_.current_item_count();
    if (cnt == 0) ops_panel_.selected_idx = 0;
    else if (ops_panel_.selected_idx >= cnt) ops_panel_.selected_idx = cnt - 1;

    fetch_selected_task_logs();
    last_ops_poll_tp_ = std::chrono::steady_clock::now();
    ops_needs_refresh_ = false;
}

void FullscreenApp::fetch_selected_task_logs() {
    if (ops_panel_.kind != tobi::ui::OpsPanelKind::TasksAgents || ops_panel_.active_tab != 0 ||
        ops_panel_.tasks.empty()) {
        ops_panel_.selected_task_logs.clear();
        return;
    }
    size_t idx = std::min(ops_panel_.selected_idx, ops_panel_.tasks.size() - 1);
    const std::string& task_id = ops_panel_.tasks[idx].task_id;
    if (task_id.empty()) {
        ops_panel_.selected_task_logs.clear();
        return;
    }
    try {
        tobi::json::Value p = tobi::json::Value::object();
        p["task_id"] = task_id;
        p["tail_lines"] = 80;
        tobi::json::Value res = rpc_.call("task.logs", p, 5000);
        ops_panel_.selected_task_logs = res.get_string("output", "");
    } catch (const std::exception& ex) {
        ops_panel_.selected_task_logs = std::string("[error] ") + ex.what();
    }
}

void FullscreenApp::open_plugins_panel() {
    overlay_.reset();
    ops_panel_.reset();
    ops_panel_.kind = tobi::ui::OpsPanelKind::Plugins;
    refresh_plugins_panel();
}

void FullscreenApp::refresh_plugins_panel() {
    std::string tid;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    tobi::json::Value p = tobi::json::Value::object();
    if (!tid.empty()) p["thread_id"] = tid;
    std::vector<tobi::ui::PluginItem> items;
    bool req_new = false;
    try {
        tobi::json::Value res = rpc_.call("plugin.list", p, 10000);
        req_new = res.get_bool("requires_new_thread", false);
        if (const auto* arr = res.get("plugins"); arr && arr->is_array()) {
            for (const auto& obj : arr->as_array()) {
                if (!obj.is_object()) continue;
                tobi::ui::PluginItem pl;
                pl.plugin_id = obj.get_string("plugin_id", "");
                pl.name = obj.get_string("name", pl.plugin_id);
                pl.version = obj.get_string("version", "0.0.0");
                pl.description = obj.get_string("description", "");
                pl.tier = obj.get_string("tier", "stable");
                pl.plugin_api = obj.get_string("plugin_api", "1");
                pl.trust_tier = obj.get_string("trust_tier", "community");
                pl.source = obj.get_string("source", "");
                pl.enabled = obj.get_bool("enabled", true);
                pl.loaded = obj.get_bool("loaded", false);
                pl.requires_new_thread = obj.get_bool("requires_new_thread", false);

                if (const auto* caps = obj.get("capabilities"); caps && caps->is_array()) {
                    std::string cs;
                    for (const auto& c : caps->as_array()) {
                        if (!c.is_string()) continue;
                        if (!cs.empty()) cs += ", ";
                        cs += c.as_string();
                    }
                    pl.capabilities = cs.empty() ? "-" : cs;
                } else {
                    pl.capabilities = "-";
                }

                if (const auto* secs = obj.get("secrets_schema"); secs && secs->is_object()) {
                    std::string ss;
                    for (const auto& [k, _] : secs->as_object()) {
                        if (!ss.empty()) ss += ", ";
                        ss += k;
                    }
                    pl.secrets = ss.empty() ? "none" : ss;
                } else {
                    pl.secrets = "none";
                }
                items.push_back(std::move(pl));
            }
        }
    } catch (const std::exception& ex) {
        ops_panel_.status_banner = std::string("plugin.list error: ") + ex.what();
    }
    ops_panel_.plugins = std::move(items);
    ops_panel_.plugins_requires_new_thread = req_new;
    if (ops_panel_.plugins.empty()) ops_panel_.selected_idx = 0;
    else if (ops_panel_.selected_idx >= ops_panel_.plugins.size()) {
        ops_panel_.selected_idx = ops_panel_.plugins.size() - 1;
    }
}

void FullscreenApp::open_automations_panel(int initial_tab) {
    overlay_.reset();
    ops_panel_.reset();
    ops_panel_.kind = tobi::ui::OpsPanelKind::Automations;
    ops_panel_.active_tab = (initial_tab == 1) ? 1 : 0;
    refresh_automations_panel();
}

void FullscreenApp::refresh_automations_panel() {
    std::string ws;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        ws = state_.workspace;
    }
    std::vector<tobi::ui::AutomationItem> autos;
    try {
        tobi::json::Value ap = tobi::json::Value::object();
        if (!ws.empty()) ap["workspace_root"] = ws;
        tobi::json::Value res = rpc_.call("automation.list", ap, 5000);
        if (const auto* arr = res.get("automations"); arr && arr->is_array()) {
            for (const auto& obj : arr->as_array()) {
                if (!obj.is_object()) continue;
                tobi::ui::AutomationItem au;
                au.id = obj.get_string("id", obj.get_string("automation_id", ""));
                au.name = obj.get_string("name", au.id);
                au.source = obj.get_string("source", "user");
                au.enabled = obj.get_bool("enabled", false);
                au.trust_state = obj.get_string("trust_state", "trusted");
                au.sha256 = obj.get_string("sha256", "");
                au.next_run_at = obj.get_string("next_run_at", "");
                au.last_run_at = obj.get_string("last_run_at", "");
                au.prompt = obj.get_string("prompt", "");
                if (const auto* trig = obj.get("trigger"); trig && trig->is_object()) {
                    au.trigger_kind = trig->get_string("kind", "manual");
                    au.trigger_cron = trig->get_string("cron", "");
                } else {
                    au.trigger_kind = "manual";
                }
                autos.push_back(std::move(au));
            }
        }
    } catch (const std::exception& ex) {
        ops_panel_.status_banner = std::string("automation.list error: ") + ex.what();
    }

    std::vector<tobi::ui::AutomationRunItem> runs;
    int pending_reviews = 0;
    try {
        tobi::json::Value rp = tobi::json::Value::object();
        if (!ws.empty()) rp["workspace_root"] = ws;
        rp["limit"] = 50;
        tobi::json::Value res = rpc_.call("automation.run.list", rp, 5000);
        if (const auto* arr = res.get("runs"); arr && arr->is_array()) {
            for (const auto& obj : arr->as_array()) {
                if (!obj.is_object()) continue;
                tobi::ui::AutomationRunItem ar;
                ar.run_id = obj.get_string("run_id", "");
                ar.automation_id = obj.get_string("automation_id", "");
                ar.automation_name = obj.get_string("automation_name", ar.automation_id);
                ar.trigger_kind = obj.get_string("trigger_kind", "-");
                ar.status = obj.get_string("status", "?");
                if (ar.status == "needs_review") ++pending_reviews;
                ar.branch = obj.get_string("worktree_branch", obj.get_string("branch", "-"));
                ar.diff_add = obj.get_int("diff_add", 0);
                ar.diff_del = obj.get_int("diff_del", 0);
                ar.cost_str = format_usd_honest(
                    obj.get("cost_usd"), obj.get_string("pricing_source", "estimated_ratio"));
                ar.summary = obj.get_string("summary", "");
                ar.error_message = obj.get_string("error_message", "");
                if (const auto* df = obj.get("diff_files"); df && df->is_array()) {
                    std::string fs;
                    for (const auto& f : df->as_array()) {
                        if (!f.is_string()) continue;
                        if (!fs.empty()) fs += ", ";
                        fs += f.as_string();
                    }
                    ar.diff_files = fs.empty() ? "none" : fs;
                } else {
                    ar.diff_files = "none";
                }
                runs.push_back(std::move(ar));
            }
        }
    } catch (const std::exception& ex) {
        ops_panel_.status_banner = std::string("automation.run.list error: ") + ex.what();
    }

    std::stable_sort(runs.begin(), runs.end(), [](const auto& a, const auto& b) {
        return (a.status == "needs_review") && (b.status != "needs_review");
    });

    ops_panel_.automations = std::move(autos);
    ops_panel_.automation_runs = std::move(runs);
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.pending_review_runs = pending_reviews;
        state_.dirty = true;
    }

    size_t cnt = ops_panel_.current_item_count();
    if (cnt == 0) ops_panel_.selected_idx = 0;
    else if (ops_panel_.selected_idx >= cnt) ops_panel_.selected_idx = cnt - 1;
    ops_needs_refresh_ = false;
}

bool FullscreenApp::handle_ops_panel_key(const tobi::term::KeyEvent& kev) {
    if (ops_panel_.stdin_mode) {
        if (kev.kind == tobi::term::KeyKind::Escape) {
            ops_panel_.stdin_mode = false;
            ops_panel_.stdin_buf.clear();
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Backspace) {
            if (!ops_panel_.stdin_buf.empty()) {
                size_t p = ops_panel_.stdin_buf.size() - 1;
                while (p > 0 && (static_cast<unsigned char>(ops_panel_.stdin_buf[p]) & 0xC0u) == 0x80u) {
                    --p;
                }
                ops_panel_.stdin_buf.erase(p);
            }
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Char && !kev.utf8.empty()) {
            ops_panel_.stdin_buf += kev.utf8;
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Enter) {
            if (!ops_panel_.tasks.empty() && !ops_panel_.stdin_buf.empty()) {
                size_t idx = std::min(ops_panel_.selected_idx, ops_panel_.tasks.size() - 1);
                tobi::json::Value p = tobi::json::Value::object();
                p["task_id"] = ops_panel_.tasks[idx].task_id;
                p["input"] = ops_panel_.stdin_buf + "\n";
                try {
                    rpc_.call("task.send_input", p, 5000);
                    ops_panel_.status_banner = "Sent stdin to " + ops_panel_.tasks[idx].task_id;
                } catch (const std::exception& ex) {
                    ops_panel_.status_banner = std::string("send_input failed: ") + ex.what();
                }
            }
            ops_panel_.stdin_mode = false;
            ops_panel_.stdin_buf.clear();
            fetch_selected_task_logs();
            return true;
        }
        return false;
    }

    if (kev.kind == tobi::term::KeyKind::Escape) {
        ops_panel_.reset();
        refresh_ops_badges();
        return true;
    }

    size_t cnt = ops_panel_.current_item_count();
    auto on_selection_changed = [&]() {
        ops_panel_.detail_scroll = 0;
        if (ops_panel_.kind == tobi::ui::OpsPanelKind::TasksAgents && ops_panel_.active_tab == 0) {
            fetch_selected_task_logs();
        }
    };

    if (kev.kind == tobi::term::KeyKind::Up || kev.kind == tobi::term::KeyKind::MouseWheelUp) {
        if (cnt > 0) {
            ops_panel_.selected_idx = (ops_panel_.selected_idx > 0) ? (ops_panel_.selected_idx - 1)
                                                                    : (cnt - 1);
            on_selection_changed();
        }
        return true;
    }
    if (kev.kind == tobi::term::KeyKind::Down || kev.kind == tobi::term::KeyKind::MouseWheelDown) {
        if (cnt > 0) {
            ops_panel_.selected_idx = (ops_panel_.selected_idx + 1) % cnt;
            on_selection_changed();
        }
        return true;
    }
    if (kev.kind == tobi::term::KeyKind::PageUp) {
        ops_panel_.detail_scroll = std::max(0, ops_panel_.detail_scroll - 4);
        return true;
    }
    if (kev.kind == tobi::term::KeyKind::PageDown) {
        ops_panel_.detail_scroll += 4;
        return true;
    }

    std::string ch = (kev.kind == tobi::term::KeyKind::Char) ? kev.utf8 : "";

    // Tab switching
    if (ops_panel_.kind == tobi::ui::OpsPanelKind::TasksAgents ||
        ops_panel_.kind == tobi::ui::OpsPanelKind::Automations) {
        if (ch == "1" || kev.kind == tobi::term::KeyKind::Left) {
            if (ops_panel_.active_tab != 0) {
                ops_panel_.active_tab = 0;
                ops_panel_.selected_idx = 0;
                ops_panel_.detail_scroll = 0;
                if (ops_panel_.kind == tobi::ui::OpsPanelKind::TasksAgents) {
                    fetch_selected_task_logs();
                }
                return true;
            }
        }
        if (ch == "2" || kev.kind == tobi::term::KeyKind::Right ||
            kev.kind == tobi::term::KeyKind::Tab) {
            int next_tab = (kev.kind == tobi::term::KeyKind::Tab) ? (1 - ops_panel_.active_tab) : 1;
            if (ops_panel_.active_tab != next_tab) {
                ops_panel_.active_tab = next_tab;
                ops_panel_.selected_idx = 0;
                ops_panel_.detail_scroll = 0;
                if (ops_panel_.kind == tobi::ui::OpsPanelKind::TasksAgents && next_tab == 0) {
                    fetch_selected_task_logs();
                }
                return true;
            }
        }
    }

    if (ch == "r") {
        ops_panel_.status_banner.clear();
        if (ops_panel_.kind == tobi::ui::OpsPanelKind::TasksAgents) refresh_tasks_agents_panel();
        else if (ops_panel_.kind == tobi::ui::OpsPanelKind::Plugins) refresh_plugins_panel();
        else if (ops_panel_.kind == tobi::ui::OpsPanelKind::Automations) refresh_automations_panel();
        return true;
    }

    if (ops_panel_.kind == tobi::ui::OpsPanelKind::TasksAgents) {
        if (ch == "k" && cnt > 0) {
            size_t idx = std::min(ops_panel_.selected_idx, cnt - 1);
            if (ops_panel_.active_tab == 0) {
                tobi::json::Value p = tobi::json::Value::object();
                p["task_id"] = ops_panel_.tasks[idx].task_id;
                try {
                    rpc_.call("task.kill", p, 5000);
                    ops_panel_.status_banner = "Killed " + ops_panel_.tasks[idx].task_id;
                } catch (const std::exception& ex) {
                    ops_panel_.status_banner = std::string("task.kill failed: ") + ex.what();
                }
            } else {
                tobi::json::Value p = tobi::json::Value::object();
                p["run_id"] = ops_panel_.subagents[idx].run_id;
                try {
                    rpc_.call("subagent.cancel", p, 5000);
                    ops_panel_.status_banner = "Cancelled " + ops_panel_.subagents[idx].run_id;
                } catch (const std::exception& ex) {
                    ops_panel_.status_banner = std::string("subagent.cancel failed: ") + ex.what();
                }
            }
            refresh_tasks_agents_panel();
            return true;
        }
        if (ch == "i" && ops_panel_.active_tab == 0 && !ops_panel_.tasks.empty()) {
            ops_panel_.stdin_mode = true;
            ops_panel_.stdin_buf.clear();
            return true;
        }
    } else if (ops_panel_.kind == tobi::ui::OpsPanelKind::Plugins) {
        if ((ch == " " || ch == "e") && !ops_panel_.plugins.empty()) {
            size_t idx = std::min(ops_panel_.selected_idx, ops_panel_.plugins.size() - 1);
            const auto& pl = ops_panel_.plugins[idx];
            if (pl.tier == "kernel") {
                ops_panel_.status_banner = "Kernel-tier plugin cannot be toggled; press R to reload.";
                return true;
            }
            tobi::json::Value p = tobi::json::Value::object();
            p["plugin_id"] = pl.plugin_id;
            std::string m = pl.enabled ? "plugin.disable" : "plugin.enable";
            try {
                rpc_.call(m, p, 10000);
                ops_panel_.status_banner =
                    pl.plugin_id + (pl.enabled ? " disabled" : " enabled") +
                    " (applies to new threads / /reload --apply)";
            } catch (const std::exception& ex) {
                ops_panel_.status_banner = m + " failed: " + ex.what();
            }
            refresh_plugins_panel();
            return true;
        }
        if (ch == "R") {
            try {
                rpc_.call("plugin.reload", tobi::json::Value::object(), 15000);
                ops_panel_.status_banner =
                    "Reloaded plugins (applies to new threads / /reload --apply)";
            } catch (const std::exception& ex) {
                ops_panel_.status_banner = std::string("plugin.reload failed: ") + ex.what();
            }
            refresh_plugins_panel();
            return true;
        }
    } else if (ops_panel_.kind == tobi::ui::OpsPanelKind::Automations && cnt > 0) {
        size_t idx = std::min(ops_panel_.selected_idx, cnt - 1);
        std::string ws;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            ws = state_.workspace;
        }
        if (ops_panel_.active_tab == 0) {
            const auto& au = ops_panel_.automations[idx];
            if (ch == " " || ch == "e") {
                tobi::json::Value p = tobi::json::Value::object();
                p["automation_id"] = au.id;
                if (!ws.empty()) p["workspace_root"] = ws;
                std::string m = au.enabled ? "automation.disable" : "automation.enable";
                try {
                    rpc_.call(m, p, 5000);
                    ops_panel_.status_banner = au.id + (au.enabled ? " disabled" : " enabled");
                } catch (const std::exception& ex) {
                    ops_panel_.status_banner = m + " failed: " + ex.what();
                }
                refresh_automations_panel();
                return true;
            }
            if (ch == "t") {
                tobi::json::Value p = tobi::json::Value::object();
                p["automation_id"] = au.id;
                p["sha256"] = au.sha256;
                p["enable"] = true;
                if (!ws.empty()) p["workspace_root"] = ws;
                try {
                    rpc_.call("automation.trust", p, 5000);
                    ops_panel_.status_banner = "Trusted " + au.id;
                } catch (const std::exception& ex) {
                    ops_panel_.status_banner = std::string("trust failed: ") + ex.what();
                }
                refresh_automations_panel();
                return true;
            }
            if (ch == "x") {
                tobi::json::Value p = tobi::json::Value::object();
                p["automation_id"] = au.id;
                p["trigger_kind"] = "manual";
                if (!ws.empty()) p["workspace_root"] = ws;
                try {
                    rpc_.call("automation.run.trigger", p, 5000);
                    ops_panel_.status_banner = "Triggered " + au.id;
                } catch (const std::exception& ex) {
                    ops_panel_.status_banner = std::string("trigger failed: ") + ex.what();
                }
                refresh_automations_panel();
                return true;
            }
        } else {
            const auto& ar = ops_panel_.automation_runs[idx];
            auto run_op = [&](const std::string& method, const std::string& verb) {
                tobi::json::Value p = tobi::json::Value::object();
                p["run_id"] = ar.run_id;
                try {
                    rpc_.call(method, p, 10000);
                    ops_panel_.status_banner = verb + " " + ar.run_id;
                } catch (const std::exception& ex) {
                    ops_panel_.status_banner = method + " failed: " + ex.what();
                }
                refresh_automations_panel();
            };
            if (ch == "a") {
                run_op("automation.run.apply", "Applied");
                return true;
            }
            if (ch == "d") {
                run_op("automation.run.discard", "Discarded");
                return true;
            }
            if (ch == "c") {
                run_op("automation.run.cancel", "Cancelled");
                return true;
            }
        }
    }
    return false;
}

}  // namespace tobi::app
