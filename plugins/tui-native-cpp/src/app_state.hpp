// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Thread-safe shared session state, normalized RPC events, and text formatters.

#pragma once

#include "cli_options.hpp"
#include "json.hpp"
#include "pickers.hpp"

#include <algorithm>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <iomanip>
#include <mutex>
#include <sstream>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace tobi::app {

struct NormalizedEvent {
    std::string thread_id;
    std::string event;
    tobi::json::Value payload;
    int64_t seq_id = 0;
    bool has_seq = false;
    bool replay = false;
};

inline NormalizedEvent normalize_notification(const std::string& method,
                                              const tobi::json::Value& params) {
    NormalizedEvent ev;
    if (method == "thread.event" && params.is_object()) {
        ev.thread_id = params.get_string("thread_id", "");
        ev.event = params.get_string("event", "");
        ev.payload = params.at_or("payload", tobi::json::Value::object());
        if (const auto* sq = params.get("seq_id"); sq && sq->is_number()) {
            ev.seq_id = sq->as_int();
            ev.has_seq = true;
        }
        ev.replay = params.get_bool("replay", false);
    } else {
        ev.event = method;
        ev.payload = params.is_object() ? params : tobi::json::Value::object();
        ev.thread_id = ev.payload.get_string("thread_id", "");
        if (const auto* sq = ev.payload.get("seq_id"); sq && sq->is_number()) {
            ev.seq_id = sq->as_int();
            ev.has_seq = true;
        }
    }
    return ev;
}

inline std::string format_usd_honest(const tobi::json::Value* usd_val,
                                     std::string_view pricing_source) {
    if (pricing_source == "estimated_ratio" || usd_val == nullptr || usd_val->is_null() ||
        !usd_val->is_number()) {
        return "n/a";
    }
    std::ostringstream oss;
    oss << "$" << std::fixed << std::setprecision(4) << usd_val->as_double();
    return oss.str();
}

struct TelemetrySnapshot {
    bool valid = false;
    std::string model = "-";
    double kv_hit_rate = 0.0;
    int64_t est_active_tokens = 0;
    int64_t context_budget = 0;
    int64_t prompt_tokens = 0;
    int64_t cached_tokens = 0;
    int64_t output_tokens = 0;
    std::string pricing_source = "estimated_ratio";
    std::string turn_cost_str = "n/a";
    std::string session_cost_str = "n/a";
};

inline TelemetrySnapshot parse_telemetry(const tobi::json::Value& payload,
                                       const std::string& fallback_model = "-") {
    const tobi::json::Value* tel = payload.get("telemetry");
    if (!tel || !tel->is_object()) {
        tel = &payload;
    }
    TelemetrySnapshot t;
    t.valid = true;
    t.model = tel->get_string("model", fallback_model);
    t.kv_hit_rate = tel->get_double("kv_hit_rate", 0.0);
    t.est_active_tokens = tel->get_int("est_active_tokens", tel->get_int("prompt_tokens", 0));
    t.context_budget = tel->get_int("context_budget", 0);
    t.prompt_tokens = tel->get_int("prompt_tokens", 0);
    t.cached_tokens = tel->get_int("cached_tokens", 0);
    t.output_tokens = tel->get_int("output_tokens", 0);
    if (const auto* usage = tel->get("usage"); usage && usage->is_object()) {
        t.prompt_tokens = usage->get_int("prompt_tokens", t.prompt_tokens);
        t.cached_tokens = usage->get_int("cached_tokens", t.cached_tokens);
        t.output_tokens = usage->get_int("output_tokens", t.output_tokens);
    }
    if (const auto* cost = tel->get("cost"); cost && cost->is_object()) {
        t.pricing_source = cost->get_string("pricing_source", "estimated_ratio");
        t.turn_cost_str = format_usd_honest(cost->get("turn_cost_usd"), t.pricing_source);
        t.session_cost_str = format_usd_honest(cost->get("session_cost_usd"), t.pricing_source);
    }
    return t;
}

struct ApprovalPrompt {
    std::string approval_id;
    std::string thread_id;
    std::string tool_name;
    std::string reason;
    std::string command_preview;
    std::string suggested_prefix;
};

inline std::string format_approval_preview(std::string_view tool_name,
                                            std::string_view raw_preview) {
    std::string trimmed = trim_copy(raw_preview);
    if (trimmed.empty()) return "";

    auto collapse_ws = [](std::string_view sv) -> std::string {
        std::string out;
        out.reserve(sv.size());
        bool prev_sp = false;
        for (char ch : sv) {
            if (ch == '\r' || ch == '\n' || ch == '\t' || ch == ' ') {
                if (!prev_sp && !out.empty()) out.push_back(' ');
                prev_sp = true;
            } else {
                out.push_back(ch);
                prev_sp = false;
            }
        }
        while (!out.empty() && out.back() == ' ') out.pop_back();
        return out;
    };

    auto prefix_shell = [&](std::string s) -> std::string {
        s = collapse_ws(s);
        if (s.empty()) return "";
        if ((tool_name == "shell" || tool_name == "bash" || tool_name == "exec") &&
            s.rfind("$ ", 0) != 0) {
            return "$ " + s;
        }
        return s;
    };

    if (trimmed.front() == '{') {
        try {
            tobi::json::Value obj = tobi::json::parse(trimmed);
            if (obj.is_object()) {
                std::string cmd = obj.get_string("command", "");
                if (!cmd.empty()) {
                    return "$ " + collapse_ws(cmd);
                }
                for (const char* k : {"path", "file_path", "target", "url"}) {
                    std::string v = obj.get_string(k, "");
                    if (!v.empty()) return collapse_ws(v);
                }
                std::string pairs;
                for (const auto& [k, v] : obj.as_object()) {
                    if (!pairs.empty()) pairs += "  ";
                    pairs += k + "=" + (v.is_string() ? v.as_string() : v.dump());
                }
                if (!pairs.empty()) return collapse_ws(pairs);
            }
        } catch (...) {
            // Fallback for truncated JSON previews like `{"command": "python ...`
            size_t ck = trimmed.find("\"command\"");
            if (ck != std::string::npos) {
                size_t colon = trimmed.find(':', ck + 9);
                if (colon != std::string::npos) {
                    size_t q = trimmed.find('"', colon + 1);
                    if (q != std::string::npos) {
                        std::string extracted;
                        bool esc = false;
                        for (size_t i = q + 1; i < trimmed.size(); ++i) {
                            char ch = trimmed[i];
                            if (esc) {
                                if (ch == 'n' || ch == 'r' || ch == 't') extracted.push_back(' ');
                                else extracted.push_back(ch);
                                esc = false;
                            } else if (ch == '\\') {
                                esc = true;
                            } else if (ch == '"') {
                                break;
                            } else {
                                extracted.push_back(ch);
                            }
                        }
                        if (!extracted.empty()) {
                            return "$ " + collapse_ws(extracted);
                        }
                    }
                }
            }
        }
    }
    return prefix_shell(trimmed);
}

inline std::string clean_approval_reason(std::string_view reason,
                                         std::string_view raw_preview) {
    std::string r = trim_copy(reason);
    if (r.empty()) return "Requires confirmation";
    constexpr std::string_view kPrefix = "shell command requires approval under on-request: ";
    if (r.rfind(kPrefix, 0) == 0 && !trim_copy(raw_preview).empty()) {
        return "shell command requires approval under on-request";
    }
    return r;
}

inline ApprovalPrompt parse_approval(const tobi::json::Value& payload,
                                     const std::string& default_tid) {
    const tobi::json::Value* ap = payload.get("approval");
    if (!ap || !ap->is_object()) {
        ap = &payload;
    }
    ApprovalPrompt out;
    out.approval_id = ap->get_string("approval_id", "");
    out.thread_id = ap->get_string("thread_id", payload.get_string("thread_id", default_tid));
    out.tool_name = ap->get_string("tool_name", "tool");
    out.reason = ap->get_string("reason", "");
    out.command_preview = ap->get_string("command_preview", "");
    out.suggested_prefix = ap->get_string("suggested_prefix", "");
    return out;
}

struct PlanStep {
    int64_t index = 0;
    std::string title;
    std::string status = "pending";
    std::string detail;
};

struct PlanApprovalPrompt {
    std::string approval_id;
    std::string thread_id;
    std::string turn_id;
    std::string title;
    std::string summary;
    std::string plan;
    std::string plan_file;
};

inline PlanApprovalPrompt parse_plan_approval(const tobi::json::Value& payload,
                                              const std::string& default_tid) {
    const tobi::json::Value* pa = payload.get("plan_approval");
    if (!pa || !pa->is_object()) {
        pa = &payload;
    }
    PlanApprovalPrompt out;
    out.approval_id = pa->get_string("approval_id", "");
    out.thread_id = pa->get_string("thread_id", payload.get_string("thread_id", default_tid));
    out.turn_id = pa->get_string("turn_id", "");
    out.title = pa->get_string("title", "Implementation Plan");
    out.summary = pa->get_string("summary", "");
    out.plan = pa->get_string("plan", "");
    out.plan_file = pa->get_string("plan_file", "");
    return out;
}

struct CommandEntry {
    std::string name;
    std::string description;
    std::string category;
};

struct TranscriptEntry {
    std::string role;  // user | assistant | reasoning | tool_group | folded | cmd_output | system | error
    std::string item_id;
    std::string text;
    std::vector<tobi::ui::ToolCallSummary> tool_calls;
    std::vector<int64_t> archived_steps;
    bool expanded = false;
    std::string archive_text;
    std::string turn_id;
};

struct SharedState {
    std::mutex mu;
    std::condition_variable cv;

    std::string workspace;
    std::string thread_id;
    std::string title;
    std::string provider = "";
    std::string model = "claude-sonnet-4-5";
    std::string profile = "frontier-cloud";
    std::string sandbox_policy = "workspace-write";
    std::string approval_policy = "on-request";
    std::string reasoning_effort;
    bool plan_mode = false;
    std::string plan_goal;
    std::vector<PlanStep> plan_steps;
    bool has_pending_plan_approval = false;
    PlanApprovalPrompt pending_plan_approval;
    std::string current_turn_id;
    std::vector<std::pair<std::string, std::string>> turn_history;
    std::string pending_restored_prompt;
    bool has_pending_restored_prompt = false;
    std::string theme = "default";
    bool provider_configured = false;
    int64_t head_seq = 0;

    bool turn_running = false;
    bool transport_closed = false;
    std::string last_assistant_text;

    TelemetrySnapshot telemetry;
    int64_t total_prompt_tokens = 0;
    int64_t total_cached_tokens = 0;
    int64_t total_output_tokens = 0;
    std::vector<CommandEntry> commands;
    std::vector<tobi::ui::ModelOption> models;
    std::deque<NormalizedEvent> event_queue;
    std::deque<ApprovalPrompt> pending_approvals;
    std::deque<std::string> optimistic_prompts;
    std::unordered_set<int64_t> seen_seqs;
    std::vector<TranscriptEntry> transcript;
    std::unordered_map<std::string, std::string> task_statuses;
    std::unordered_map<std::string, std::string> subagent_statuses;
    int pending_review_runs = 0;
    bool dirty = true;

    int running_task_count() const {
        int n = 0;
        for (const auto& [_, st] : task_statuses) {
            if (st == "running") ++n;
        }
        return n;
    }

    int running_subagent_count() const {
        int n = 0;
        for (const auto& [_, st] : subagent_statuses) {
            if (st == "running") ++n;
        }
        return n;
    }

    void record_telemetry(TelemetrySnapshot t) {
        telemetry = std::move(t);
        total_prompt_tokens += telemetry.prompt_tokens;
        total_cached_tokens += telemetry.cached_tokens;
        total_output_tokens += telemetry.output_tokens;
        dirty = true;
    }

    void apply_snapshot(const tobi::json::Value& snap) {
        if (!snap.is_object()) return;
        std::string tid = snap.get_string("thread_id", "");
        if (!tid.empty()) thread_id = tid;
        if (const auto* tl = snap.get("title"); tl && tl->is_string()) {
            title = tl->as_string();
        }
        if (const auto* at = snap.get("active_turn_id"); at && at->is_string() && !at->as_string().empty()) {
            turn_running = true;
        } else if (snap.get("active_turn_id") != nullptr && snap.get("active_turn_id")->is_null()) {
            turn_running = false;
        }
        if (const auto* p = snap.get("provider"); p && p->is_string() && !p->as_string().empty()) {
            provider = p->as_string();
            provider_configured = (provider != "offline");
        }
        if (const auto* m = snap.get("model"); m && m->is_string() && !m->as_string().empty()) {
            model = m->as_string();
        }
        if (const auto* pr = snap.get("profile"); pr && pr->is_string() && !pr->as_string().empty()) {
            profile = pr->as_string();
        }
        if (const auto* s = snap.get("sandbox_policy"); s && s->is_string() && !s->as_string().empty()) {
            sandbox_policy = s->as_string();
        }
        if (const auto* a = snap.get("approval_policy"); a && a->is_string() && !a->as_string().empty()) {
            approval_policy = a->as_string();
        }
        if (const auto* re = snap.get("reasoning_effort"); re != nullptr) {
            if (re->is_null()) reasoning_effort.clear();
            else if (re->is_string()) reasoning_effort = re->as_string();
        }
        if (const auto* pm = snap.get("plan_mode"); pm && pm->is_bool()) {
            plan_mode = pm->as_bool();
        }
        if (const auto* pg = snap.get("plan_goal"); pg && pg->is_string()) {
            plan_goal = pg->as_string();
        }
        if (const auto* ps = snap.get("plan_steps"); ps && ps->is_array()) {
            plan_steps.clear();
            for (const auto& s : ps->as_array()) {
                if (!s.is_object()) continue;
                plan_steps.push_back(PlanStep{
                    s.get_int("index", static_cast<int64_t>(plan_steps.size() + 1)),
                    s.get_string("title", ""),
                    s.get_string("status", "pending"),
                    s.get_string("detail", ""),
                });
            }
        }
        if (const auto* ppa = snap.get("pending_plan_approval"); ppa != nullptr) {
            if (ppa->is_object()) {
                PlanApprovalPrompt parsed_pa = parse_plan_approval(*ppa, thread_id);
                if (!parsed_pa.approval_id.empty()) {
                    pending_plan_approval = std::move(parsed_pa);
                    has_pending_plan_approval = true;
                }
            } else if (ppa->is_null()) {
                has_pending_plan_approval = false;
                pending_plan_approval = PlanApprovalPrompt{};
            }
        }
        if (const auto* hs = snap.get("head_seq"); hs && hs->is_number()) {
            head_seq = std::max(head_seq, hs->as_int());
        }
        if (const auto* pas = snap.get("pending_approvals"); pas && pas->is_array()) {
            for (const auto& item : pas->as_array()) {
                ApprovalPrompt ap = parse_approval(item, thread_id);
                if (!ap.approval_id.empty()) {
                    pending_approvals.push_back(std::move(ap));
                }
            }
        }
        dirty = true;
    }

    void append_transcript(const std::string& role, const std::string& text,
                           const std::string& item_id = "") {
        transcript.push_back(TranscriptEntry{role, item_id, text, {}, {}, false, "", current_turn_id});
        dirty = true;
    }

    void append_folded_entry(const std::string& item_id, const std::string& goal,
                             std::vector<int64_t> steps) {
        std::string label =
            "Compacted: " + goal + " (" + std::to_string(steps.size()) + " steps)";
        transcript.push_back(TranscriptEntry{
            "folded", item_id, std::move(label), {}, std::move(steps), false, "", current_turn_id});
        dirty = true;
    }

    void upsert_tool_started(const std::string& item_id, const std::string& tool_name,
                             const std::string& args_summary) {
        if (transcript.empty() || transcript.back().role != "tool_group") {
            transcript.push_back(TranscriptEntry{"tool_group", "", "", {}, {}, false, "", current_turn_id});
        }
        auto& group = transcript.back().tool_calls;
        if (!item_id.empty()) {
            for (auto& tc : group) {
                if (tc.item_id == item_id) {
                    tc.tool_name = tool_name;
                    if (!args_summary.empty()) tc.args_summary = args_summary;
                    tc.running = true;
                    dirty = true;
                    return;
                }
            }
        }
        group.push_back(tobi::ui::ToolCallSummary{item_id, tool_name, args_summary, "", true, true});
        dirty = true;
    }

    void upsert_tool_completed(const std::string& item_id, const std::string& tool_name,
                               const std::string& args_summary, const std::string& status_line,
                               bool ok) {
        if (transcript.empty() || transcript.back().role != "tool_group") {
            transcript.push_back(TranscriptEntry{"tool_group", "", "", {}, {}, false, "", current_turn_id});
        }
        auto& group = transcript.back().tool_calls;
        if (!item_id.empty()) {
            for (auto& tc : group) {
                if (tc.item_id == item_id) {
                    tc.tool_name = tool_name;
                    if (!args_summary.empty()) tc.args_summary = args_summary;
                    tc.status_line = status_line;
                    tc.running = false;
                    tc.ok = ok;
                    dirty = true;
                    return;
                }
            }
        }
        group.push_back(
            tobi::ui::ToolCallSummary{item_id, tool_name, args_summary, status_line, false, ok});
        dirty = true;
    }

    void append_delta_to_transcript(const std::string& item_id, const std::string& delta) {
        if (delta.empty()) return;
        if (!item_id.empty()) {
            for (auto it = transcript.rbegin(); it != transcript.rend(); ++it) {
                if (it->role == "assistant" && it->item_id == item_id) {
                    it->text += delta;
                    dirty = true;
                    return;
                }
            }
        }
        transcript.push_back(
            TranscriptEntry{"assistant", item_id, delta, {}, {}, false, "", current_turn_id});
        dirty = true;
    }

    void append_reasoning_delta(const std::string& item_id, const std::string& delta) {
        if (delta.empty()) return;
        if (!item_id.empty()) {
            for (auto it = transcript.rbegin(); it != transcript.rend(); ++it) {
                if (it->role == "reasoning" && it->item_id == item_id) {
                    it->text += delta;
                    dirty = true;
                    return;
                }
            }
        }
        transcript.push_back(
            TranscriptEntry{"reasoning", item_id, delta, {}, {}, false, "", current_turn_id});
        dirty = true;
    }

    void finalize_reasoning(const std::string& item_id, const std::string& full_reasoning) {
        if (full_reasoning.empty()) return;
        if (!item_id.empty()) {
            for (auto it = transcript.rbegin(); it != transcript.rend(); ++it) {
                if (it->role == "reasoning" && it->item_id == item_id) {
                    it->text = full_reasoning;
                    dirty = true;
                    return;
                }
            }
        }
        for (auto it = transcript.rbegin(); it != transcript.rend(); ++it) {
            if (it->role == "assistant" && it->item_id == item_id) {
                transcript.insert(
                    it.base() - 1,
                    TranscriptEntry{"reasoning", item_id, full_reasoning, {}, {}, false, "", current_turn_id});
                dirty = true;
                return;
            }
        }
        transcript.push_back(
            TranscriptEntry{"reasoning", item_id, full_reasoning, {}, {}, false, "", current_turn_id});
        dirty = true;
    }

    void rollback_to_turn(const std::string& target_turn_id, const std::string& restored_prompt) {
        if (!target_turn_id.empty()) {
            for (size_t i = 0; i < transcript.size(); ++i) {
                if (transcript[i].turn_id == target_turn_id) {
                    transcript.erase(transcript.begin() + static_cast<ptrdiff_t>(i),
                                     transcript.end());
                    break;
                }
            }
            for (size_t i = 0; i < turn_history.size(); ++i) {
                if (turn_history[i].first == target_turn_id) {
                    turn_history.erase(turn_history.begin() + static_cast<ptrdiff_t>(i),
                                       turn_history.end());
                    break;
                }
            }
        }
        pending_approvals.clear();
        has_pending_plan_approval = false;
        pending_plan_approval = PlanApprovalPrompt{};
        plan_goal.clear();
        plan_steps.clear();
        current_turn_id.clear();
        turn_running = false;
        if (!restored_prompt.empty()) {
            pending_restored_prompt = restored_prompt;
            has_pending_restored_prompt = true;
        }
        dirty = true;
    }
};

inline std::string build_help_text(const std::vector<CommandEntry>& server_cmds) {
    std::ostringstream oss;
    oss << "Client commands:\n"
        << "  /help              Show client and server commands\n"
        << "  /clear             Clear the visible transcript\n"
        << "  /theme [name]      Switch UI theme (default, ocean, amber, mono)\n"
        << "  /copy              Display last assistant response\n"
        << "  /exit, /quit       Exit Tobi TUI cleanly\n";
    if (!server_cmds.empty()) {
        oss << "\nServer commands:\n";
        for (const auto& c : server_cmds) {
            oss << "  /" << std::left << std::setw(18) << c.name << c.description << "\n";
        }
    }
    return oss.str();
}

inline std::string build_shortcuts_text() {
    return "Keyboard & mouse shortcuts:\n"
           "  Enter              Send prompt or execute slash command\n"
           "  Tab / Up / Down    Autocomplete / navigate slash commands or history\n"
           "  Esc                Interrupt running turn / close popup / clear input\n"
           "  PgUp / PgDn        Scroll conversation transcript\n"
           "  Mouse Wheel        Scroll transcript, drawers, and picker lists\n"
           "  Click              Jump via '↓ Back to bottom', click scrollbar or chips\n"
           "  End (empty input)  Jump back to bottom of transcript\n"
           "  Ctrl+C             Interrupt active turn, clear input, or quit\n"
           "  Ctrl+D             Disconnect and exit when input is empty\n";
}

inline std::string format_disconnect_summary(const std::string& thread_id, int64_t inp,
                                             int64_t cached, int64_t out) {
    std::ostringstream oss;
    oss << "Disconnected from this thread.\n";
    if (!thread_id.empty()) {
        oss << "To reconnect, run:\n  tobi -r " << thread_id << "\n";
    }
    int64_t total = inp + out;
    if (total > 0) {
        oss << "Token usage so far: total=" << total << " input=" << inp << " (+ " << cached
            << " cached) output=" << out << "\n";
    }
    return oss.str();
}

inline std::string format_tool_completed_line(const tobi::json::Value& payload) {
    std::string name = payload.get_string("tool_name", payload.get_string("name", "tool"));
    bool ok = true;
    std::string preview;
    if (const auto* res = payload.get("result"); res && res->is_object()) {
        int64_t exit_code = res->get_int("exit_code", 0);
        ok = res->get_bool("ok", exit_code == 0);
        std::string raw = res->get_string("output", res->get_string("error", ""));
        std::string one_line;
        one_line.reserve(std::min<size_t>(raw.size(), 120));
        for (char ch : raw) {
            if (ch == '\n' || ch == '\r' || ch == '\t') one_line.push_back(' ');
            else one_line.push_back(ch);
            if (one_line.size() >= 100) break;
        }
        preview = trim_copy(one_line);
        if (raw.size() > 100 && preview.size() >= 97) {
            preview += "...";
        }
    }
    std::ostringstream oss;
    oss << ">> tool " << name << (ok ? " [ok]" : " [err]");
    if (!preview.empty()) {
        oss << " " << preview;
    }
    return oss.str();
}

inline std::string format_telemetry_line(const TelemetrySnapshot& t) {
    std::ostringstream oss;
    oss << "[telemetry: " << t.model
        << " kv_hit=" << std::fixed << std::setprecision(3) << t.kv_hit_rate;
    if (t.context_budget > 0) {
        oss << " ctx=" << t.est_active_tokens << "/" << t.context_budget;
    }
    oss << " cost=" << t.turn_cost_str << "]";
    return oss.str();
}

}  // namespace tobi::app
