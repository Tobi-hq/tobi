// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Inline / non-TTY runner implementation.

#include "inline_app.hpp"

#include "terminal.hpp"

#include <cctype>
#include <iostream>
#include <mutex>
#include <sstream>
#include <utility>

namespace tobi::app {

InlineApp::InlineApp(tobi::rpc::RpcClient& rpc, SharedState& state, bool color)
    : rpc_(rpc), state_(state), color_(color) {}

void InlineApp::print_banner() {
    std::lock_guard<std::mutex> lk(state_.mu);
    if (color_) tobi::term::write_out("\x1b[36m");
    std::string tid_short = state_.thread_id.size() > 16
                                ? state_.thread_id.substr(0, 16)
                                : state_.thread_id;
    std::cout << "Tobi (native-cpp v" << kVersion << ")  thread=" << tid_short
              << "  model=" << state_.provider << "/" << state_.model
              << "  sandbox=" << state_.sandbox_policy << "\n";
    if (color_) tobi::term::write_out("\x1b[0m");
    std::cout << "Type a prompt or /help (/exit to quit).\n";
    std::cout.flush();
}

void InlineApp::process_replayed(const tobi::json::Value& replay_events) {
    if (!replay_events.is_array()) return;
    for (const auto& env : replay_events.as_array()) {
        if (!env.is_object()) continue;
        NormalizedEvent ev = normalize_notification("thread.event", env);
        ev.replay = true;
        handle_event(ev);
    }
}

void InlineApp::handle_pending_approvals_sync() {
    while (true) {
        ApprovalPrompt ap;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            if (state_.pending_approvals.empty()) break;
            ap = std::move(state_.pending_approvals.front());
            state_.pending_approvals.pop_front();
        }
        prompt_and_resolve_approval(ap);
    }
    PlanApprovalPrompt pa;
    bool has_pa = false;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        if (state_.has_pending_plan_approval) {
            pa = state_.pending_plan_approval;
            state_.has_pending_plan_approval = false;
            has_pa = true;
        }
    }
    if (has_pa) {
        prompt_and_resolve_plan_approval(pa);
    }
}

void InlineApp::run_turn(const std::string& prompt, const std::string& display_prompt,
                         bool force_plan_mode) {
    std::string tid;
    std::string shown = display_prompt.empty() ? prompt : display_prompt;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
        state_.turn_running = true;
        if (force_plan_mode) state_.plan_mode = true;
    }
    streamed_items_.clear();
    reasoning_started_items_.clear();
    last_ended_nl_ = true;
    has_last_tel_ = false;

    tobi::json::Value params = tobi::json::Value::object();
    params["thread_id"] = tid;
    params["prompt"] = prompt;
    if (!display_prompt.empty()) params["display_prompt"] = display_prompt;
    if (force_plan_mode) params["plan_mode"] = true;

    try {
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.optimistic_prompts.push_back(shown);
        }
        rpc_.call("turn.start", params);
    } catch (const std::exception& ex) {
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            if (!state_.optimistic_prompts.empty() && state_.optimistic_prompts.back() == shown) {
                state_.optimistic_prompts.pop_back();
            }
            state_.turn_running = false;
        }
        std::cout << "error starting turn: " << ex.what() << "\n";
        std::cout.flush();
        return;
    }

    while (true) {
        NormalizedEvent ev;
        bool got = false;
        bool done = false;
        {
            std::unique_lock<std::mutex> lk(state_.mu);
            state_.cv.wait(lk, [&]() {
                return !state_.event_queue.empty() || !state_.turn_running ||
                       state_.transport_closed;
            });
            if (!state_.event_queue.empty()) {
                ev = std::move(state_.event_queue.front());
                state_.event_queue.pop_front();
                got = true;
            } else if (!state_.turn_running || state_.transport_closed) {
                done = true;
            }
        }
        if (done) break;
        if (!got) continue;
        if (handle_event(ev)) {
            // Turn ended; drain any queued trailing events before returning.
            while (true) {
                NormalizedEvent extra;
                {
                    std::lock_guard<std::mutex> lk(state_.mu);
                    if (state_.event_queue.empty()) break;
                    extra = std::move(state_.event_queue.front());
                    state_.event_queue.pop_front();
                }
                handle_event(extra);
            }
            break;
        }
    }

    if (has_last_tel_) {
        if (color_) tobi::term::write_out("\x1b[2m");
        std::cout << format_telemetry_line(last_tel_) << "\n";
        if (color_) tobi::term::write_out("\x1b[0m");
        std::cout.flush();
    }
}

int InlineApp::run(const CliOptions& opts) {
    print_banner();
    handle_pending_approvals_sync();
    if (opts.has_prompt && !opts.prompt.empty()) {
        run_turn(opts.prompt);
    }

    std::string line;
    while (true) {
        if (tobi::term::is_tty_in()) {
            std::cout << "\n> ";
            std::cout.flush();
        }
        if (!tobi::term::read_line_plain(line)) {
            wait_until_turn_idle();
            if (tobi::term::is_tty_in()) {
                std::cout << "\n";
                std::cout.flush();
            }
            return 0;
        }
        std::string trimmed = trim_copy(line);
        if (trimmed.empty()) continue;

        if (trimmed[0] == '/') {
            if (handle_slash_command(trimmed)) {
                return 0;
            }
            continue;
        }
        run_turn(trimmed);
    }
}

void InlineApp::wait_until_turn_idle() {
    std::unique_lock<std::mutex> lk(state_.mu);
    state_.cv.wait(lk, [&]() {
        return !state_.turn_running || state_.transport_closed;
    });
}

void InlineApp::prompt_and_resolve_approval(const ApprovalPrompt& ap) {
    if (ap.approval_id.empty()) return;
    std::cout << "\n[approval needed] " << ap.tool_name;
    if (!ap.reason.empty()) std::cout << ": " << ap.reason;
    std::cout << "\n";
    if (!ap.command_preview.empty()) {
        std::cout << "  preview: " << ap.command_preview << "\n";
    }
    if (!ap.suggested_prefix.empty()) {
        std::cout << "  Allow? [y] once / [a] thread / [p] always \"" << ap.suggested_prefix << "\" / [N] deny: ";
    } else {
        std::cout << "  Allow? [y] once / [a] thread / [N] deny: ";
    }
    std::cout.flush();

    std::string ans;
    std::string decision = "deny";
    if (tobi::term::read_line_plain(ans)) {
        std::string low = trim_copy(ans);
        for (char& ch : low) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
        if (low == "y" || low == "yes") {
            decision = "allow_once";
        } else if (low == "a" || low == "all" || low == "thread") {
            decision = "allow_thread";
        } else if (!ap.suggested_prefix.empty() && (low == "p" || low == "prefix")) {
            decision = "allow_prefix";
        }
    }
    std::string tid = ap.thread_id;
    if (tid.empty()) {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    tobi::json::Value req = tobi::json::Value::object();
    req["thread_id"] = tid;
    req["approval_id"] = ap.approval_id;
    req["decision"] = decision;
    req["client_id"] = kClientId;
    try {
        rpc_.call("approval.resolve", req);
    } catch (...) {
    }
}

void InlineApp::prompt_and_resolve_plan_approval(const PlanApprovalPrompt& pa) {
    if (pa.approval_id.empty()) return;
    if (!last_ended_nl_) {
        std::cout << "\n";
        last_ended_nl_ = true;
    }
    std::cout << "\n[plan ready for review] " << pa.title << "\n";
    if (!pa.summary.empty()) std::cout << pa.summary << "\n";
    if (!pa.plan.empty()) std::cout << pa.plan << "\n";
    std::string decision = "approve";
    std::string feedback;
    if (tobi::term::is_tty_in()) {
        std::cout << "  Approve plan? [Y] approve / [r] revise / [n] reject: ";
        std::cout.flush();
        std::string ans;
        if (tobi::term::read_line_plain(ans)) {
            std::string low = trim_copy(ans);
            for (char& ch : low) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
            if (low == "n" || low == "no" || low == "reject") {
                decision = "reject";
            } else if (low == "r" || low == "revise") {
                decision = "revise";
                std::cout << "  Revision feedback: ";
                std::cout.flush();
                std::string fb;
                if (tobi::term::read_line_plain(fb)) feedback = trim_copy(fb);
            }
        }
    }
    std::string tid = pa.thread_id;
    if (tid.empty()) {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    tobi::json::Value req = tobi::json::Value::object();
    req["thread_id"] = tid;
    req["approval_id"] = pa.approval_id;
    req["decision"] = decision;
    if (!feedback.empty()) req["feedback"] = feedback;
    try {
        rpc_.call("plan.resolve", req);
    } catch (...) {
    }
}

bool InlineApp::handle_event(const NormalizedEvent& ev) {
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        if (!ev.thread_id.empty() && !state_.thread_id.empty() && ev.thread_id != state_.thread_id) {
            return false;
        }
        if (ev.has_seq && ev.seq_id > 0) {
            bool first_seen = state_.seen_seqs.insert(ev.seq_id).second;
            if (!ev.replay && !first_seen) {
                return false;
            }
        }
    }

    std::string item_id = ev.payload.get_string("item_id", "");
    std::string kind = ev.payload.get_string("kind", "");

    if (ev.event == "turn.started") {
        std::string pt = trim_copy(
            ev.payload.get_string("display_prompt", ev.payload.get_string("prompt", "")));
        if (!pt.empty()) {
            bool mine = false;
            {
                std::lock_guard<std::mutex> lk(state_.mu);
                if (!ev.replay && !state_.optimistic_prompts.empty() &&
                    trim_copy(state_.optimistic_prompts.front()) == pt) {
                    state_.optimistic_prompts.pop_front();
                    mine = true;
                }
            }
            if (!mine) {
                std::cout << "\n> " << pt << "\n";
                std::cout.flush();
                last_ended_nl_ = true;
            }
        }
        return false;
    }

    if (ev.event == "thread.configured") {
        if (const auto* s = ev.payload.get("settings"); s && s->is_object()) {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.apply_snapshot(*s);
        }
        return false;
    }

    if (ev.event == "plan.mode_changed") {
        bool pm = ev.payload.get_bool("plan_mode", false);
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.plan_mode = pm;
        }
        if (!ev.replay) {
            std::cout << "\n[plan mode: " << (pm ? "ON" : "OFF") << "]\n";
            std::cout.flush();
            last_ended_nl_ = true;
        }
        return false;
    }

    if (ev.event == "plan.updated") {
        if (!ev.replay) {
            if (const auto* ps = ev.payload.get("steps"); ps && ps->is_array() && !ps->as_array().empty()) {
                size_t done = 0;
                for (const auto& s : ps->as_array()) {
                    if (s.is_object() && s.get_string("status", "") == "done") ++done;
                }
                std::cout << "[plan: " << done << "/" << ps->as_array().size() << " steps]\n";
                std::cout.flush();
                last_ended_nl_ = true;
            }
        }
        return false;
    }

    if (ev.event == "plan.approval_requested") {
        std::string tid;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            tid = state_.thread_id;
        }
        PlanApprovalPrompt pa = parse_plan_approval(ev.payload, tid);
        prompt_and_resolve_plan_approval(pa);
        return false;
    }

    if (ev.event == "plan.approval_resolved") {
        std::string aid = ev.payload.get_string("approval_id", "");
        if (!aid.empty()) {
            std::lock_guard<std::mutex> lk(state_.mu);
            if (state_.has_pending_plan_approval && state_.pending_plan_approval.approval_id == aid) {
                state_.has_pending_plan_approval = false;
                state_.pending_plan_approval = PlanApprovalPrompt{};
            }
        }
        return false;
    }

    if (ev.event == "thread.rolled_back") {
        std::string target_tid = ev.payload.get_string("target_turn_id", "");
        std::cout << "\n[rolled back to " << (target_tid.empty() ? "?" : target_tid) << "]\n";
        std::cout.flush();
        last_ended_nl_ = true;
        return false;
    }

    if (ev.event == "item.delta") {
        if (kind.empty() || kind == "assistant_message") {
            std::string delta_text;
            std::string delta_reasoning;
            if (const auto* d = ev.payload.get("delta"); d && d->is_object()) {
                delta_text = d->get_string("text", "");
                delta_reasoning = d->get_string("reasoning", "");
            }
            if (delta_text.empty() && delta_reasoning.empty()) {
                delta_text = ev.payload.get_string("text_delta", ev.payload.get_string("text", ""));
            }
            if (!delta_reasoning.empty()) {
                std::string rkey = item_id.empty() ? "__anon__" : item_id;
                if (reasoning_started_items_.insert(rkey).second) {
                    if (!last_ended_nl_) std::cout << "\n";
                    if (color_) tobi::term::write_out("\x1b[2m");
                    std::cout << "[thinking...]\n";
                    if (color_) tobi::term::write_out("\x1b[0m");
                    std::cout.flush();
                    last_ended_nl_ = true;
                }
            }
            if (!delta_text.empty()) {
                std::cout << delta_text;
                std::cout.flush();
                streamed_items_.insert(item_id.empty() ? "__anon__" : item_id);
                last_ended_nl_ = (delta_text.back() == '\n');
                std::lock_guard<std::mutex> lk(state_.mu);
                state_.last_assistant_text += delta_text;
            }
        }
        return false;
    }

    if (ev.event == "item.started" && kind == "tool_call") {
        if (!last_ended_nl_) {
            std::cout << "\n";
            last_ended_nl_ = true;
        }
        std::string tname = ev.payload.get_string("tool_name", ev.payload.get_string("name", "tool"));
        std::cout << ">> tool " << tname << " [running]\n";
        std::cout.flush();
        return false;
    }

    if (ev.event == "item.completed") {
        if (kind == "assistant_message") {
            std::string full_text = ev.payload.get_string("text", "");
            if (!full_text.empty()) {
                std::lock_guard<std::mutex> lk(state_.mu);
                state_.last_assistant_text = full_text;
            }
            std::string key = item_id.empty() ? "__anon__" : item_id;
            bool already = streamed_items_.count(key) > 0;
            if (already) {
                if (!last_ended_nl_) {
                    std::cout << "\n";
                    std::cout.flush();
                    last_ended_nl_ = true;
                }
            } else if (!full_text.empty()) {
                std::cout << full_text;
                if (full_text.back() != '\n') std::cout << "\n";
                std::cout.flush();
                last_ended_nl_ = true;
            }
        } else if (kind == "tool_call") {
            if (!last_ended_nl_) {
                std::cout << "\n";
                last_ended_nl_ = true;
            }
            std::cout << format_tool_completed_line(ev.payload) << "\n";
            std::cout.flush();
        } else if (kind == "folded_segment") {
            const auto* seg = ev.payload.get("segment");
            std::string goal = seg ? seg->get_string("goal", "?") : "?";
            size_t steps = 0;
            if (seg) {
                if (const auto* arr = seg->get("archived_steps"); arr && arr->is_array()) {
                    steps = arr->as_array().size();
                }
            }
            std::cout << "[Folded: " << goal << " (" << steps << " steps)]\n";
            std::cout.flush();
        } else if (kind == "telemetry") {
            std::string m;
            {
                std::lock_guard<std::mutex> lk(state_.mu);
                m = state_.model;
            }
            last_tel_ = parse_telemetry(ev.payload, m);
            has_last_tel_ = true;
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.record_telemetry(last_tel_);
        } else if (kind == "error") {
            std::string msg = ev.payload.get_string("message", "");
            if (msg.empty()) {
                if (const auto* err_obj = ev.payload.get("error"); err_obj && err_obj->is_object()) {
                    msg = err_obj->get_string("message", "Unknown error");
                }
            }
            std::cout << "!! error: " << msg << "\n";
            std::cout.flush();
        }
        return false;
    }

    if (ev.event == "telemetry.updated") {
        std::string m;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            m = state_.model;
        }
        last_tel_ = parse_telemetry(ev.payload, m);
        has_last_tel_ = true;
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.record_telemetry(last_tel_);
        return false;
    }

    if (ev.event == "approval.requested") {
        std::string tid;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            tid = state_.thread_id;
        }
        ApprovalPrompt ap = parse_approval(ev.payload, tid);
        prompt_and_resolve_approval(ap);
        return false;
    }

    if (ev.event == "approval.resolved") {
        std::string aid = ev.payload.get_string("approval_id", "");
        if (!aid.empty()) {
            std::lock_guard<std::mutex> lk(state_.mu);
            for (auto it = state_.pending_approvals.begin(); it != state_.pending_approvals.end();) {
                if (it->approval_id == aid) it = state_.pending_approvals.erase(it);
                else ++it;
            }
        }
        return false;
    }

    if (ev.event == "error") {
        std::string msg = ev.payload.get_string("message", "");
        if (msg.empty()) {
            if (const auto* err_obj = ev.payload.get("error"); err_obj && err_obj->is_object()) {
                msg = err_obj->get_string("message", ev.payload.dump());
            } else {
                msg = ev.payload.dump();
            }
        }
        std::cout << "!! error: " << msg << "\n";
        std::cout.flush();
        return !ev.payload.get_string("turn_id", "").empty();
    }

    if (ev.event == "turn.completed" || ev.event == "turn.failed" || ev.event == "turn.cancelled") {
        if (!last_ended_nl_) {
            std::cout << "\n";
            std::cout.flush();
            last_ended_nl_ = true;
        }
        if (ev.event == "turn.failed") {
            std::string msg = ev.payload.get_string("error", ev.payload.get_string("message", "Turn failed"));
            std::cout << "!! turn failed: " << msg << "\n";
            std::cout.flush();
        } else if (ev.event == "turn.cancelled") {
            std::cout << "[turn cancelled]\n";
            std::cout.flush();
        }
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.turn_running = false;
        return true;
    }

    return false;
}

bool InlineApp::handle_slash_command(const std::string& raw) {
    size_t sp = raw.find(' ');
    std::string head = (sp == std::string::npos) ? raw : raw.substr(0, sp);
    std::string args = (sp == std::string::npos) ? "" : trim_copy(raw.substr(sp + 1));
    for (char& ch : head) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));

    if (head == "/exit" || head == "/quit") {
        std::cout << "bye\n";
        std::cout.flush();
        return true;
    }
    if (head == "/help") {
        std::vector<CommandEntry> cmds;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            cmds = state_.commands;
        }
        std::cout << build_help_text(cmds);
        std::cout.flush();
        return false;
    }
    if (head == "/theme") {
        if (args == "default" || args == "ocean" || args == "amber" || args == "mono") {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.theme = args;
            std::cout << "Theme set to: " << args << "\n";
        } else if (args.empty()) {
            std::cout << "Themes: default, ocean, amber, mono\n";
        } else {
            std::cout << "Unknown theme: " << args << " (choose default, ocean, amber, mono)\n";
        }
        std::cout.flush();
        return false;
    }
    if (head == "/copy") {
        std::string last;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            last = state_.last_assistant_text;
        }
        if (last.empty()) {
            std::cout << "Nothing to copy yet.\n";
        } else {
            std::cout << "Last response (" << last.size() << " chars):\n" << last << "\n";
        }
        std::cout.flush();
        return false;
    }

    std::string cmd_name = head.substr(1);
    std::string tid;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    if (head == "/effort" && !args.empty() && !tid.empty()) {
        try {
            tobi::json::Value ep = tobi::json::Value::object();
            ep["thread_id"] = tid;
            ep["reasoning_effort"] = args;
            tobi::json::Value res = rpc_.call("thread.configure", ep);
            {
                std::lock_guard<std::mutex> lk(state_.mu);
                state_.apply_snapshot(res);
            }
            std::cout << "Reasoning effort set to: " << args << "\n";
        } catch (const std::exception& ex) {
            std::cout << "error: " << ex.what() << "\n";
        }
        std::cout.flush();
        return false;
    }
    tobi::json::Value params = tobi::json::Value::object();
    if (!tid.empty()) params["thread_id"] = tid;
    params["command"] = cmd_name;
    params["args"] = args;
    params["raw_input"] = raw;

    try {
        tobi::json::Value res = rpc_.call("command.execute", params);
        if (res.is_object()) {
            if (res.get_string("kind", "") == "prompt" &&
                !res.get_string("prompt", "").empty()) {
                run_turn(res.get_string("prompt", ""),
                         res.get_string("display_prompt", ""),
                         res.get_bool("plan_mode", false));
                return false;
            }
            if (res.get_string("action", "") == "switch_thread") {
                std::string new_tid = res.get_string("thread_id", "");
                if (!new_tid.empty()) {
                    tobi::json::Value attach_p = tobi::json::Value::object();
                    attach_p["thread_id"] = new_tid;
                    tobi::json::Value snap = rpc_.call("thread.attach", attach_p);
                    std::lock_guard<std::mutex> lk(state_.mu);
                    state_.thread_id = new_tid;
                    state_.apply_snapshot(snap);
                }
            }
            const auto* out_val = res.get("output");
            if (out_val) {
                if (out_val->is_string()) {
                    std::cout << out_val->as_string() << "\n";
                } else if (!out_val->is_null()) {
                    std::cout << out_val->dump(2) << "\n";
                }
            } else {
                std::cout << res.dump(2) << "\n";
            }
        } else {
            std::cout << res.dump(2) << "\n";
        }
    } catch (const std::exception& ex) {
        std::cout << "error: " << ex.what() << "\n";
    }
    std::cout.flush();
    return false;
}

}  // namespace tobi::app
