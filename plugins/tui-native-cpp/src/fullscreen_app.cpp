// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Fullscreen VT100 TUI event loop, cursor/input editing, state updates, and turns.

#include "fullscreen_app.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <mutex>
#include <sstream>
#include <utility>

namespace tobi::app {

FullscreenApp::FullscreenApp(tobi::rpc::RpcClient& rpc, SharedState& state,
                             tobi::term::TerminalGuard& term)
    : rpc_(rpc), state_(state), term_(term) {}

FullscreenApp::~FullscreenApp() {
    if (turn_start_thread_.joinable()) {
        if (turn_start_inflight_.load()) {
            rpc_.close();
        }
        turn_start_thread_.join();
    }
}

void FullscreenApp::process_replayed(const tobi::json::Value& replay_events) {
    if (!replay_events.is_array()) return;
    for (const auto& env : replay_events.as_array()) {
        if (!env.is_object()) continue;
        NormalizedEvent ev = normalize_notification("thread.event", env);
        ev.replay = true;
        if (ev.has_seq && ev.seq_id > 0) {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.seen_seqs.insert(ev.seq_id);
        }
        apply_event_to_state(ev);
    }
    std::lock_guard<std::mutex> lk(state_.mu);
    if (!state_.turn_running) {
        state_.current_turn_id.clear();
    }
}

int FullscreenApp::run(const CliOptions& opts) {
    refresh_ops_badges();
    if (opts.has_prompt && !opts.prompt.empty()) {
        start_turn_async(opts.prompt);
    }

    auto last_spinner_tick = std::chrono::steady_clock::now();
    render();
    while (true) {
        drain_events_into_state();
        {
            std::string restored;
            bool has_restored = false;
            {
                std::lock_guard<std::mutex> lk(state_.mu);
                if (state_.has_pending_restored_prompt) {
                    restored = std::move(state_.pending_restored_prompt);
                    state_.pending_restored_prompt.clear();
                    state_.has_pending_restored_prompt = false;
                    has_restored = true;
                }
            }
            if (has_restored) {
                composer_ = std::move(restored);
                cursor_bytes_ = composer_.size();
                scroll_offset_ = 0;
                notify("Undone to selected turn", 2500);
                render();
            }
        }
        if (ops_panel_.is_open()) {
            if (ops_needs_refresh_) {
                if (ops_panel_.kind == tobi::ui::OpsPanelKind::TasksAgents) {
                    refresh_tasks_agents_panel();
                } else if (ops_panel_.kind == tobi::ui::OpsPanelKind::Automations) {
                    refresh_automations_panel();
                } else {
                    ops_needs_refresh_ = false;
                }
                render();
            } else if (ops_panel_.kind == tobi::ui::OpsPanelKind::TasksAgents &&
                       ops_panel_.active_tab == 0 && !ops_panel_.tasks.empty()) {
                auto now = std::chrono::steady_clock::now();
                if (std::chrono::duration_cast<std::chrono::milliseconds>(now - last_ops_poll_tp_)
                        .count() >= 2000) {
                    last_ops_poll_tp_ = now;
                    size_t idx = std::min(ops_panel_.selected_idx, ops_panel_.tasks.size() - 1);
                    if (ops_panel_.tasks[idx].status == "running") {
                        fetch_selected_task_logs();
                        render();
                    }
                }
            }
        } else if (ops_needs_refresh_) {
            ops_needs_refresh_ = false;
            refresh_ops_badges();
        }
        bool should_render = false;
        bool running_now = false;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            running_now = state_.turn_running;
            if (state_.dirty) {
                state_.dirty = false;
                should_render = true;
            }
        }
        if (!toast_text_.empty() && std::chrono::steady_clock::now() >= toast_until_) {
            toast_text_.clear();
            should_render = true;
        }
        if (running_now) {
            auto now = std::chrono::steady_clock::now();
            if (std::chrono::duration_cast<std::chrono::milliseconds>(now - last_spinner_tick)
                    .count() >= 100) {
                last_spinner_tick = now;
                spinner_idx_ = (spinner_idx_ + 1) % 10;
                should_render = true;
            }
        }
        if (should_render) {
            render();
        }

        tobi::term::KeyEvent kev = term_.poll_key(25);
        if (kev.kind == tobi::term::KeyKind::None) {
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Resize || kev.kind == tobi::term::KeyKind::CtrlL) {
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::MouseMove ||
            kev.kind == tobi::term::KeyKind::MouseDrag ||
            kev.kind == tobi::term::KeyKind::MouseLeftDown ||
            kev.kind == tobi::term::KeyKind::MouseLeftUp) {
            if (handle_viewport_mouse(kev)) {
                continue;
            }
        }

        ApprovalPrompt pending_ap;
        bool has_ap = false;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            if (!state_.pending_approvals.empty()) {
                pending_ap = state_.pending_approvals.front();
                has_ap = true;
            }
        }
        if (has_ap) {
            if (handle_approval_key(kev, pending_ap)) {
                render();
            }
            continue;
        }

        PlanApprovalPrompt pending_plan;
        bool has_plan_ap = false;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            if (state_.has_pending_plan_approval) {
                pending_plan = state_.pending_plan_approval;
                has_plan_ap = true;
            }
        }
        if (has_plan_ap) {
            if (handle_plan_approval_key(kev, pending_plan)) {
                render();
            }
            continue;
        }

        if (ops_panel_.is_open()) {
            if (kev.kind == tobi::term::KeyKind::CtrlD) {
                return 0;
            }
            if (kev.kind == tobi::term::KeyKind::CtrlC) {
                ops_panel_.reset();
                refresh_ops_badges();
                render();
                continue;
            }
            if (handle_ops_panel_key(kev)) {
                render();
            }
            continue;
        }

        if (overlay_.is_open()) {
            if (kev.kind == tobi::term::KeyKind::CtrlD) {
                return 0;
            }
            if (kev.kind == tobi::term::KeyKind::CtrlC) {
                close_overlay(true);
                render();
                continue;
            }
            if (handle_overlay_key(kev)) {
                render();
            }
            continue;
        }

        if (kev.kind == tobi::term::KeyKind::CtrlD) {
            if (composer_.empty()) {
                return 0;
            }
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::CtrlC) {
            if (text_sel_.is_nonempty()) {
                std::string copied = text_sel_.extract_text(last_plain_vlines_);
                if (!copied.empty() && tobi::term::clipboard_copy(copied)) {
                    notify("Copied " + std::to_string(copied.size()) + " chars to clipboard",
                           2200);
                }
                text_sel_.clear();
                render();
                continue;
            }
            bool running = false;
            std::string tid;
            {
                std::lock_guard<std::mutex> lk(state_.mu);
                running = state_.turn_running;
                tid = state_.thread_id;
            }
            if (running) {
                cancel_active_turn(tid);
            } else if (!composer_.empty()) {
                composer_.clear();
                cursor_bytes_ = 0;
                completions_dismissed_ = false;
                restore_preview_theme();
            } else {
                return 0;
            }
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::CtrlO) {
            toggle_latest_collapsible();
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Escape) {
            bool running = false;
            std::string tid;
            {
                std::lock_guard<std::mutex> lk(state_.mu);
                running = state_.turn_running;
                tid = state_.thread_id;
            }
            if (running) {
                cancel_active_turn(tid);
            } else if (text_sel_.is_nonempty()) {
                text_sel_.clear();
            } else if (is_completions_open()) {
                completions_dismissed_ = true;
                restore_preview_theme();
            } else if (!composer_.empty()) {
                composer_.clear();
                cursor_bytes_ = 0;
                restore_preview_theme();
            } else if (!pending_attachments_.empty()) {
                pending_attachments_.clear();
                notify("Cleared @ attachments", 1500);
            }
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::PageUp) {
            scroll_offset_ += 5;
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::PageDown) {
            scroll_offset_ = std::max(0, scroll_offset_ - 5);
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::MouseWheelUp) {
            scroll_offset_ += 3;
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::MouseWheelDown) {
            scroll_offset_ = std::max(0, scroll_offset_ - 3);
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::MouseLeftDown ||
            kev.kind == tobi::term::KeyKind::MouseLeftUp ||
            kev.kind == tobi::term::KeyKind::MouseDrag ||
            kev.kind == tobi::term::KeyKind::MouseMove) {
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Tab) {
            auto cands = completion_candidates();
            if (is_completions_open() && !cands.empty()) {
                size_t idx = std::min(completion_idx_, cands.size() - 1);
                apply_completion_candidate(cands[idx], true);
                render();
            }
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Up) {
            auto cands = completion_candidates();
            if (is_completions_open() && !cands.empty()) {
                if (completion_idx_ > 0) --completion_idx_;
                else completion_idx_ = cands.size() - 1;
                preview_highlighted_completion(cands[completion_idx_]);
            } else if (!history_.empty()) {
                if (history_idx_ == -1) history_idx_ = static_cast<int>(history_.size()) - 1;
                else if (history_idx_ > 0) --history_idx_;
                composer_ = history_[static_cast<size_t>(history_idx_)];
                cursor_bytes_ = composer_.size();
                completions_dismissed_ = false;
                restore_preview_theme();
            } else {
                scroll_offset_ += 1;
            }
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Down) {
            auto cands = completion_candidates();
            if (is_completions_open() && !cands.empty()) {
                completion_idx_ = (completion_idx_ + 1) % cands.size();
                preview_highlighted_completion(cands[completion_idx_]);
            } else if (history_idx_ >= 0) {
                if (history_idx_ + 1 < static_cast<int>(history_.size())) {
                    ++history_idx_;
                    composer_ = history_[static_cast<size_t>(history_idx_)];
                } else {
                    history_idx_ = -1;
                    composer_.clear();
                }
                cursor_bytes_ = composer_.size();
                completions_dismissed_ = false;
                restore_preview_theme();
            } else {
                scroll_offset_ = std::max(0, scroll_offset_ - 1);
            }
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Left) {
            move_cursor_left();
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Right) {
            move_cursor_right();
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Home) {
            cursor_bytes_ = 0;
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::End) {
            if (composer_.empty() && scroll_offset_ > 0) {
                scroll_offset_ = 0;
            } else {
                cursor_bytes_ = composer_.size();
            }
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Backspace) {
            delete_char_before_cursor();
            on_composer_edited();
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Delete) {
            delete_char_at_cursor();
            on_composer_edited();
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Char && !kev.utf8.empty()) {
            if (text_sel_.is_nonempty()) {
                text_sel_.clear();
            }
            if (composer_.empty() && kev.utf8 == "?") {
                open_shortcuts_drawer();
                render();
                continue;
            }
            composer_.insert(cursor_bytes_, kev.utf8);
            cursor_bytes_ += kev.utf8.size();
            on_composer_edited();
            render();
            continue;
        }
        if (kev.kind == tobi::term::KeyKind::Enter) {
            size_t at_pos = 0;
            std::string mquery;
            if (is_completions_open() && find_active_mention_query(composer_, at_pos, mquery)) {
                auto cands = completion_candidates();
                if (!cands.empty()) {
                    size_t idx = std::min(completion_idx_, cands.size() - 1);
                    apply_completion_candidate(cands[idx], true);
                    render();
                    continue;
                }
            }
            std::string submitted = trim_copy(composer_);
            if (!submitted.empty() && submitted[0] == '/' && !completions_dismissed_) {
                auto cands = completion_candidates();
                if (!cands.empty()) {
                    size_t idx = std::min(completion_idx_, cands.size() - 1);
                    if (cands[idx].is_arg) {
                        std::string prefix = "/" + cands[idx].parent_cmd + " ";
                        std::string typed_arg = submitted.size() > prefix.size()
                                                    ? submitted.substr(prefix.size())
                                                    : "";
                        bool exact = false;
                        for (const auto& c : cands) {
                            if (c.value == typed_arg) {
                                exact = true;
                                break;
                            }
                        }
                        if (!exact) {
                            submitted = prefix + cands[idx].value;
                        }
                    } else if (submitted.find(' ') == std::string::npos) {
                        bool exact = false;
                        for (const auto& c : cands) {
                            if ("/" + c.value == submitted) {
                                exact = true;
                                break;
                            }
                        }
                        if (!exact) {
                            submitted = "/" + cands[idx].value;
                        }
                    }
                }
            }
            composer_.clear();
            cursor_bytes_ = 0;
            history_idx_ = -1;
            completions_dismissed_ = false;
            completion_idx_ = 0;
            if (submitted.empty()) {
                restore_preview_theme();
                render();
                continue;
            }
            history_.push_back(submitted);
            scroll_offset_ = 0;
            if (submitted[0] == '/') {
                if (execute_slash_command(submitted)) {
                    return 0;
                }
                render();
            } else {
                restore_preview_theme();
                start_turn_async(submitted);
            }
        }
    }
}

void FullscreenApp::notify(const std::string& msg, int ms) {
    toast_text_ = msg;
    toast_until_ = std::chrono::steady_clock::now() + std::chrono::milliseconds(ms);
}

void FullscreenApp::move_cursor_left() {
    if (cursor_bytes_ == 0) return;
    size_t p = cursor_bytes_ - 1;
    while (p > 0 && (static_cast<unsigned char>(composer_[p]) & 0xC0u) == 0x80u) {
        --p;
    }
    cursor_bytes_ = p;
}

void FullscreenApp::move_cursor_right() {
    if (cursor_bytes_ >= composer_.size()) return;
    size_t p = cursor_bytes_ + 1;
    while (p < composer_.size() && (static_cast<unsigned char>(composer_[p]) & 0xC0u) == 0x80u) {
        ++p;
    }
    cursor_bytes_ = p;
}

void FullscreenApp::delete_char_before_cursor() {
    if (cursor_bytes_ == 0) return;
    size_t prev = cursor_bytes_;
    move_cursor_left();
    composer_.erase(cursor_bytes_, prev - cursor_bytes_);
}

void FullscreenApp::delete_char_at_cursor() {
    if (cursor_bytes_ >= composer_.size()) return;
    size_t next = cursor_bytes_ + 1;
    while (next < composer_.size() &&
           (static_cast<unsigned char>(composer_[next]) & 0xC0u) == 0x80u) {
        ++next;
    }
    composer_.erase(cursor_bytes_, next - cursor_bytes_);
}

void FullscreenApp::cancel_active_turn(const std::string& tid) {
    try {
        tobi::json::Value p = tobi::json::Value::object();
        p["thread_id"] = tid;
        rpc_.call("turn.cancel", p, 5000);
    } catch (...) {
    }
}

void FullscreenApp::toggle_collapsible_at(size_t target_idx) {
    std::string tid;
    std::vector<int64_t> need_archive_steps;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        if (target_idx >= state_.transcript.size()) return;
        tid = state_.thread_id;
        auto& entry = state_.transcript[target_idx];
        if (entry.role != "tool_group" && entry.role != "folded" && entry.role != "reasoning") return;
        entry.expanded = !entry.expanded;
        if (entry.expanded && entry.role == "folded" && entry.archive_text.empty() &&
            !entry.archived_steps.empty()) {
            need_archive_steps = entry.archived_steps;
        }
    }
    if (!need_archive_steps.empty() && !tid.empty()) {
        try {
            tobi::json::Value ap = tobi::json::Value::object();
            ap["thread_id"] = tid;
            tobi::json::Value arr = tobi::json::Value::array();
            for (int64_t s : need_archive_steps) arr.push_back(s);
            ap["step_ids"] = std::move(arr);
            tobi::json::Value res = rpc_.call("archive.get", ap, 10000);
            std::ostringstream oss;
            const auto* steps = res.get("steps");
            if (steps && steps->is_array()) {
                for (const auto& item : steps->as_array()) {
                    if (!item.is_object()) continue;
                    oss << "--- step " << item.get_int("step_id", 0) << " ---\n"
                        << item.get_string("content", "") << "\n";
                }
            }
            std::lock_guard<std::mutex> lk(state_.mu);
            if (target_idx < state_.transcript.size()) {
                state_.transcript[target_idx].archive_text =
                    oss.str().empty() ? "(empty archive)" : oss.str();
            }
        } catch (const std::exception& ex) {
            std::lock_guard<std::mutex> lk(state_.mu);
            if (target_idx < state_.transcript.size()) {
                state_.transcript[target_idx].archive_text =
                    std::string("archive.get failed: ") + ex.what();
            }
        }
    }
}

void FullscreenApp::toggle_latest_collapsible() {
    int target_idx = -1;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        for (int i = static_cast<int>(state_.transcript.size()) - 1; i >= 0; --i) {
            const auto& r = state_.transcript[static_cast<size_t>(i)].role;
            if (r == "tool_group" || r == "folded" || r == "reasoning") {
                target_idx = i;
                break;
            }
        }
    }
    if (target_idx < 0) {
        notify("No tool group or compacted chip to expand", 1800);
        return;
    }
    toggle_collapsible_at(static_cast<size_t>(target_idx));
}

void FullscreenApp::drain_events_into_state() {
    std::lock_guard<std::mutex> lk(state_.mu);
    while (!state_.event_queue.empty()) {
        NormalizedEvent ev = std::move(state_.event_queue.front());
        state_.event_queue.pop_front();
        apply_event_to_state_locked(ev);
    }
}

static std::string extract_error_message(const tobi::json::Value& payload,
                                         const std::string& fallback) {
    std::string msg = payload.get_string("message", "");
    if (!msg.empty()) return msg;
    if (const auto* err = payload.get("error")) {
        if (err->is_object()) {
            std::string inner = err->get_string("message", "");
            if (!inner.empty()) {
                std::string etype = err->get_string("type", "");
                if (!etype.empty() && inner.find(etype) == std::string::npos) {
                    return etype + ": " + inner;
                }
                return inner;
            }
        } else if (err->is_string()) {
            std::string s = err->as_string();
            if (!s.empty()) return s;
        }
    }
    return fallback;
}

void FullscreenApp::apply_event_to_state(const NormalizedEvent& ev) {
    std::lock_guard<std::mutex> lk(state_.mu);
    apply_event_to_state_locked(ev);
}

void FullscreenApp::apply_event_to_state_locked(const NormalizedEvent& ev) {
    if (!ev.thread_id.empty() && !state_.thread_id.empty() && ev.thread_id != state_.thread_id) {
        return;
    }
    if (!ev.replay && ev.has_seq && ev.seq_id > 0) {
        if (!state_.seen_seqs.insert(ev.seq_id).second) {
            return;
        }
    }

    std::string item_id = ev.payload.get_string("item_id", "");
    std::string kind = ev.payload.get_string("kind", "");

    if (ev.event == "turn.started") {
        if (!ev.replay && !state_.turn_running) {
            state_.turn_running = true;
            turn_start_tp_ = std::chrono::steady_clock::now();
            spinner_idx_ = 0;
        }
        std::string tid_turn = ev.payload.get_string("turn_id", "");
        state_.current_turn_id = tid_turn;
        std::string pt = trim_copy(
            ev.payload.get_string("display_prompt", ev.payload.get_string("prompt", "")));
        if (!pt.empty()) {
            if (!tid_turn.empty()) {
                state_.turn_history.emplace_back(tid_turn, pt);
            }
            if (!ev.replay && !state_.optimistic_prompts.empty() &&
                trim_copy(state_.optimistic_prompts.front()) == pt) {
                state_.optimistic_prompts.pop_front();
                for (auto it = state_.transcript.rbegin(); it != state_.transcript.rend(); ++it) {
                    if (it->role == "user" && it->turn_id.empty()) {
                        it->turn_id = tid_turn;
                        break;
                    }
                }
            } else {
                state_.append_transcript("user", pt);
            }
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "thread.renamed") {
        std::string new_title = ev.payload.get_string("title", "");
        if (!new_title.empty()) {
            state_.title = std::move(new_title);
            state_.dirty = true;
        }
        return;
    }
    if (ev.event == "thread.configured") {
        if (const auto* s = ev.payload.get("settings"); s && s->is_object()) {
            state_.apply_snapshot(*s);
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "plan.mode_changed") {
        bool pm = ev.payload.get_bool("plan_mode", false);
        state_.plan_mode = pm;
        if (!ev.replay) {
            state_.append_transcript("system", std::string("[plan mode: ") + (pm ? "ON]" : "OFF]"));
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "plan.updated") {
        if (const auto* pg = ev.payload.get("goal"); pg && pg->is_string()) {
            state_.plan_goal = pg->as_string();
        }
        if (const auto* ps = ev.payload.get("steps"); ps && ps->is_array()) {
            state_.plan_steps.clear();
            for (const auto& s : ps->as_array()) {
                if (!s.is_object()) continue;
                state_.plan_steps.push_back(PlanStep{
                    s.get_int("index", static_cast<int64_t>(state_.plan_steps.size() + 1)),
                    s.get_string("title", ""),
                    s.get_string("status", "pending"),
                    s.get_string("detail", ""),
                });
            }
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "plan.approval_requested") {
        PlanApprovalPrompt pa = parse_plan_approval(ev.payload, state_.thread_id);
        if (!pa.approval_id.empty()) {
            state_.pending_plan_approval = std::move(pa);
            state_.has_pending_plan_approval = true;
            plan_selected_btn_ = 0;
            plan_scroll_ = 0;
            plan_revise_mode_ = false;
            plan_feedback_.clear();
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "plan.approval_resolved") {
        std::string aid = ev.payload.get_string("approval_id", "");
        if (!aid.empty() && state_.has_pending_plan_approval &&
            state_.pending_plan_approval.approval_id == aid) {
            state_.has_pending_plan_approval = false;
            state_.pending_plan_approval = PlanApprovalPrompt{};
            plan_revise_mode_ = false;
            plan_feedback_.clear();
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "thread.rolled_back") {
        std::string target_tid = ev.payload.get_string("target_turn_id", "");
        std::string restored = ev.payload.get_string("restored_prompt", "");
        if (ev.replay) restored.clear();
        state_.rollback_to_turn(target_tid, restored);
        return;
    }

    if (ev.event == "item.delta" && (kind.empty() || kind == "assistant_message")) {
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
            state_.append_reasoning_delta(item_id, delta_reasoning);
        }
        if (!delta_text.empty()) {
            state_.append_delta_to_transcript(item_id, delta_text);
            state_.last_assistant_text += delta_text;
        }
        return;
    }
    if (ev.event == "item.started" && kind == "tool_call") {
        std::string tname = ev.payload.get_string("tool_name", ev.payload.get_string("name", "tool"));
        std::string args_s = tobi::ui::summarize_tool_args_json(tname, ev.payload.get("arguments"));
        state_.upsert_tool_started(item_id, tname, args_s);
        return;
    }
    if (ev.event == "item.completed") {
        if (kind == "assistant_message") {
            std::string full_reasoning = ev.payload.get_string("reasoning", "");
            if (!full_reasoning.empty()) {
                state_.finalize_reasoning(item_id, full_reasoning);
            }
            std::string full_text = ev.payload.get_string("text", "");
            if (!full_text.empty()) {
                state_.last_assistant_text = full_text;
                bool updated = false;
                if (!item_id.empty()) {
                    for (auto it = state_.transcript.rbegin(); it != state_.transcript.rend(); ++it) {
                        if (it->role == "assistant" && it->item_id == item_id) {
                            it->text = full_text;
                            updated = true;
                            break;
                        }
                    }
                }
                if (!updated) {
                    state_.append_transcript("assistant", full_text, item_id);
                }
            }
        } else if (kind == "tool_call") {
            std::string tname = ev.payload.get_string("tool_name", ev.payload.get_string("name", "tool"));
            std::string args_s = tobi::ui::summarize_tool_args_json(tname, ev.payload.get("arguments"));
            std::string line = format_tool_completed_line(ev.payload);
            bool ok = true;
            if (const auto* res = ev.payload.get("result"); res && res->is_object()) {
                ok = res->get_bool("ok", res->get_int("exit_code", 0) == 0);
            }
            state_.upsert_tool_completed(item_id, tname, args_s, line, ok);
        } else if (kind == "folded_segment") {
            const auto* seg = ev.payload.get("segment");
            std::string goal = seg ? seg->get_string("goal", "?") : "?";
            std::vector<int64_t> steps;
            if (seg) {
                if (const auto* arr = seg->get("archived_steps"); arr && arr->is_array()) {
                    for (const auto& s : arr->as_array()) {
                        if (s.is_number()) steps.push_back(s.as_int());
                    }
                }
            }
            state_.append_folded_entry(item_id, goal, std::move(steps));
        } else if (kind == "telemetry") {
            state_.record_telemetry(parse_telemetry(ev.payload, state_.model));
        } else if (kind == "error") {
            std::string msg = extract_error_message(ev.payload, "Unknown error");
            state_.append_transcript("error", "error: " + msg, item_id);
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "telemetry.updated") {
        state_.record_telemetry(parse_telemetry(ev.payload, state_.model));
        return;
    }
    if (ev.event == "task.updated") {
        const auto* tk = ev.payload.get("task");
        if (!tk || !tk->is_object()) tk = &ev.payload;
        std::string tid = tk->get_string("task_id", "");
        std::string st = tk->get_string("status", "");
        if (!tid.empty()) {
            state_.task_statuses[tid] = st;
            state_.dirty = true;
            ops_needs_refresh_ = true;
        }
        return;
    }
    if (ev.event == "subagent.updated") {
        const auto* run = ev.payload.get("run");
        if (!run || !run->is_object()) run = &ev.payload;
        std::string rid = run->get_string("run_id", "");
        std::string st = run->get_string("status", "");
        if (!rid.empty()) {
            state_.subagent_statuses[rid] = st;
            state_.dirty = true;
            ops_needs_refresh_ = true;
        }
        return;
    }
    if (ev.event.rfind("automation.", 0) == 0) {
        state_.dirty = true;
        ops_needs_refresh_ = true;
        return;
    }
    if (ev.event == "approval.requested") {
        ApprovalPrompt ap = parse_approval(ev.payload, state_.thread_id);
        if (!ap.approval_id.empty()) {
            if (state_.pending_approvals.empty()) {
                approval_selected_btn_ = 0;
            }
            state_.pending_approvals.push_back(std::move(ap));
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "approval.resolved") {
        std::string aid = ev.payload.get_string("approval_id", "");
        for (auto it = state_.pending_approvals.begin(); it != state_.pending_approvals.end();) {
            if (it->approval_id == aid) it = state_.pending_approvals.erase(it);
            else ++it;
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "error") {
        std::string msg = extract_error_message(ev.payload, ev.payload.dump());
        state_.append_transcript("error", "error: " + msg);
        if (!ev.payload.get_string("turn_id", "").empty() || state_.turn_running) {
            for (auto& entry : state_.transcript) {
                if (entry.role != "tool_group") continue;
                for (auto& tc : entry.tool_calls) {
                    if (!tc.running) continue;
                    tc.running = false;
                    tc.ok = false;
                    if (tc.status_line.empty()) tc.status_line = "[failed]";
                }
            }
            state_.pending_approvals.clear();
            state_.has_pending_plan_approval = false;
            state_.turn_running = false;
            state_.current_turn_id.clear();
        }
        state_.dirty = true;
        return;
    }
    if (ev.event == "turn.completed" || ev.event == "turn.failed" || ev.event == "turn.cancelled") {
        bool interrupted = (ev.event == "turn.failed" || ev.event == "turn.cancelled");
        for (auto& entry : state_.transcript) {
            if (entry.role != "tool_group") continue;
            for (auto& tc : entry.tool_calls) {
                if (!tc.running) continue;
                tc.running = false;
                if (interrupted) {
                    tc.ok = false;
                    if (tc.status_line.empty()) {
                        tc.status_line = (ev.event == "turn.cancelled") ? "[cancelled]" : "[failed]";
                    }
                }
            }
        }
        if (interrupted) {
            state_.pending_approvals.clear();
            state_.has_pending_plan_approval = false;
        }
        if (ev.event == "turn.failed") {
            state_.append_transcript(
                "error", "turn failed: " + ev.payload.get_string("error", "Turn failed"));
        } else if (ev.event == "turn.cancelled") {
            state_.append_transcript("system", "[turn cancelled]");
        }
        state_.turn_running = false;
        state_.current_turn_id.clear();
        state_.dirty = true;
    }
}

bool FullscreenApp::handle_approval_key(const tobi::term::KeyEvent& kev, const ApprovalPrompt& ap) {
    if (kev.kind == tobi::term::KeyKind::MouseWheelUp || kev.kind == tobi::term::KeyKind::PageUp) {
        scroll_offset_ += (kev.kind == tobi::term::KeyKind::PageUp) ? 5 : 3;
        return true;
    }
    if (kev.kind == tobi::term::KeyKind::MouseWheelDown || kev.kind == tobi::term::KeyKind::PageDown) {
        scroll_offset_ = std::max(0, scroll_offset_ - ((kev.kind == tobi::term::KeyKind::PageDown) ? 5 : 3));
        return true;
    }
    const bool has_prefix = !ap.suggested_prefix.empty();
    const int btn_count = has_prefix ? 4 : 3;
    if (kev.kind == tobi::term::KeyKind::Left) {
        approval_selected_btn_ = (approval_selected_btn_ + btn_count - 1) % btn_count;
        return true;
    }
    if (kev.kind == tobi::term::KeyKind::Right || kev.kind == tobi::term::KeyKind::Tab) {
        approval_selected_btn_ = (approval_selected_btn_ + 1) % btn_count;
        return true;
    }

    std::string decision;
    if (kev.kind == tobi::term::KeyKind::MouseLeftDown) {
        if (back_to_bottom_rect_.contains(kev.mouse_col, kev.mouse_row)) {
            scroll_offset_ = 0;
            return true;
        }
        if (approval_btn_rects_[0].contains(kev.mouse_col, kev.mouse_row)) {
            decision = "allow_once";
        } else if (approval_btn_rects_[1].contains(kev.mouse_col, kev.mouse_row)) {
            decision = "allow_thread";
        } else if (approval_btn_rects_[2].contains(kev.mouse_col, kev.mouse_row)) {
            decision = has_prefix ? "allow_prefix" : "deny";
        } else if (has_prefix && approval_btn_rects_[3].contains(kev.mouse_col, kev.mouse_row)) {
            decision = "deny";
        } else {
            return false;
        }
    } else if (kev.kind == tobi::term::KeyKind::Char && !kev.utf8.empty()) {
        char c = static_cast<char>(std::tolower(static_cast<unsigned char>(kev.utf8[0])));
        if (c == 'y') decision = "allow_once";
        else if (c == 'a') decision = "allow_thread";
        else if (c == 'p' && has_prefix) decision = "allow_prefix";
        else if (c == 'n') decision = "deny";
        else return false;
    } else if (kev.kind == tobi::term::KeyKind::Enter) {
        if (approval_selected_btn_ == 0) decision = "allow_once";
        else if (approval_selected_btn_ == 1) decision = "allow_thread";
        else if (approval_selected_btn_ == 2 && has_prefix) decision = "allow_prefix";
        else decision = "deny";
    } else if (kev.kind == tobi::term::KeyKind::Escape) {
        decision = "deny";
    } else {
        return false;
    }

    approval_selected_btn_ = 0;

    {
        std::lock_guard<std::mutex> lk(state_.mu);
        if (!state_.pending_approvals.empty() &&
            state_.pending_approvals.front().approval_id == ap.approval_id) {
            state_.pending_approvals.pop_front();
        }
        state_.append_transcript("system",
                                 "[approval " + ap.tool_name + " -> " + decision + "]");
    }
    tobi::json::Value req = tobi::json::Value::object();
    req["thread_id"] = ap.thread_id.empty() ? state_.thread_id : ap.thread_id;
    req["approval_id"] = ap.approval_id;
    req["decision"] = decision;
    req["client_id"] = kClientId;
    try {
        rpc_.call("approval.resolve", req, 10000);
    } catch (...) {
    }
    return true;
}

bool FullscreenApp::handle_plan_approval_key(const tobi::term::KeyEvent& kev,
                                           const PlanApprovalPrompt& pa) {
    if (kev.kind == tobi::term::KeyKind::MouseWheelUp || kev.kind == tobi::term::KeyKind::PageUp ||
        kev.kind == tobi::term::KeyKind::Up) {
        if (kev.kind == tobi::term::KeyKind::Up && !plan_revise_mode_) {
            plan_scroll_ = std::max(0, plan_scroll_ - 1);
            return true;
        }
        if (kev.kind != tobi::term::KeyKind::Up) {
            plan_scroll_ = std::max(0, plan_scroll_ - ((kev.kind == tobi::term::KeyKind::PageUp) ? 5 : 2));
            return true;
        }
    }
    if (kev.kind == tobi::term::KeyKind::MouseWheelDown || kev.kind == tobi::term::KeyKind::PageDown ||
        kev.kind == tobi::term::KeyKind::Down) {
        if (kev.kind == tobi::term::KeyKind::Down && !plan_revise_mode_) {
            ++plan_scroll_;
            return true;
        }
        if (kev.kind != tobi::term::KeyKind::Down) {
            plan_scroll_ += (kev.kind == tobi::term::KeyKind::PageDown) ? 5 : 2;
            return true;
        }
    }

    if (plan_revise_mode_) {
        if (kev.kind == tobi::term::KeyKind::Escape) {
            plan_revise_mode_ = false;
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Backspace) {
            if (!plan_feedback_.empty()) {
                size_t p = plan_feedback_.size() - 1;
                while (p > 0 && (static_cast<unsigned char>(plan_feedback_[p]) & 0xC0u) == 0x80u) {
                    --p;
                }
                plan_feedback_.erase(p);
            }
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Char && !kev.utf8.empty()) {
            plan_feedback_ += kev.utf8;
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Enter) {
            std::string fb = trim_copy(plan_feedback_);
            {
                std::lock_guard<std::mutex> lk(state_.mu);
                state_.has_pending_plan_approval = false;
                state_.pending_plan_approval = PlanApprovalPrompt{};
                state_.append_transcript("system", "[plan -> revise" +
                                                       (fb.empty() ? "" : (": " + fb)) + "]");
            }
            tobi::json::Value req = tobi::json::Value::object();
            req["thread_id"] = pa.thread_id.empty() ? state_.thread_id : pa.thread_id;
            req["approval_id"] = pa.approval_id;
            req["decision"] = "revise";
            if (!fb.empty()) req["feedback"] = fb;
            plan_revise_mode_ = false;
            plan_feedback_.clear();
            plan_selected_btn_ = 0;
            try {
                rpc_.call("plan.resolve", req, 10000);
            } catch (...) {
            }
            return true;
        }
        return false;
    }

    if (kev.kind == tobi::term::KeyKind::Left) {
        plan_selected_btn_ = (plan_selected_btn_ + 2) % 3;
        return true;
    }
    if (kev.kind == tobi::term::KeyKind::Right || kev.kind == tobi::term::KeyKind::Tab) {
        plan_selected_btn_ = (plan_selected_btn_ + 1) % 3;
        return true;
    }

    std::string decision;
    if (kev.kind == tobi::term::KeyKind::MouseLeftDown) {
        if (back_to_bottom_rect_.contains(kev.mouse_col, kev.mouse_row)) {
            scroll_offset_ = 0;
            return true;
        }
        if (plan_btn_rects_[0].contains(kev.mouse_col, kev.mouse_row)) {
            decision = "approve";
        } else if (plan_btn_rects_[1].contains(kev.mouse_col, kev.mouse_row)) {
            plan_revise_mode_ = true;
            plan_selected_btn_ = 1;
            return true;
        } else if (plan_btn_rects_[2].contains(kev.mouse_col, kev.mouse_row)) {
            decision = "reject";
        } else {
            return false;
        }
    } else if (kev.kind == tobi::term::KeyKind::Char && !kev.utf8.empty()) {
        char c = static_cast<char>(std::tolower(static_cast<unsigned char>(kev.utf8[0])));
        if (c == 'y') decision = "approve";
        else if (c == 'r') {
            plan_revise_mode_ = true;
            plan_selected_btn_ = 1;
            return true;
        } else if (c == 'n') decision = "reject";
        else return false;
    } else if (kev.kind == tobi::term::KeyKind::Enter) {
        if (plan_selected_btn_ == 0) decision = "approve";
        else if (plan_selected_btn_ == 1) {
            plan_revise_mode_ = true;
            return true;
        } else decision = "reject";
    } else if (kev.kind == tobi::term::KeyKind::Escape) {
        decision = "reject";
    } else {
        return false;
    }

    plan_selected_btn_ = 0;
    plan_revise_mode_ = false;
    plan_feedback_.clear();
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.has_pending_plan_approval = false;
        state_.pending_plan_approval = PlanApprovalPrompt{};
        if (decision == "approve" || decision == "reject") {
            state_.plan_mode = false;
        }
        state_.append_transcript("system", "[plan -> " + decision + "]");
    }
    tobi::json::Value req = tobi::json::Value::object();
    req["thread_id"] = pa.thread_id.empty() ? state_.thread_id : pa.thread_id;
    req["approval_id"] = pa.approval_id;
    req["decision"] = decision;
    try {
        rpc_.call("plan.resolve", req, 10000);
    } catch (...) {
    }
    return true;
}

void FullscreenApp::start_turn_async(const std::string& prompt, const std::string& display_prompt,
                                     bool force_plan_mode) {
    std::string tid;
    std::string shown = display_prompt.empty() ? prompt : display_prompt;
    bool busy = false;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        if (state_.turn_running || turn_start_inflight_.load()) {
            state_.append_transcript("system", "[a turn is already running; Esc or Ctrl-C to cancel]");
            state_.dirty = false;
            busy = true;
        } else {
            tid = state_.thread_id;
            state_.turn_running = true;
            if (force_plan_mode) state_.plan_mode = true;
            turn_start_tp_ = std::chrono::steady_clock::now();
            spinner_idx_ = 0;
            state_.optimistic_prompts.push_back(shown);
            state_.append_transcript("user", shown);
            state_.dirty = false;
        }
    }
    // Render immediately on Enter (outside lock) so prompt and Working spinner appear without waiting.
    render();
    if (busy) {
        return;
    }

    std::vector<MentionAttachment> attachments;
    attachments.swap(pending_attachments_);
    cached_mention_valid_ = false;
    if (turn_start_thread_.joinable()) {
        turn_start_thread_.join();
    }
    turn_start_inflight_.store(true);
    turn_start_thread_ = std::thread([this, tid, prompt, display_prompt, force_plan_mode, shown,
                                      attachments = std::move(attachments)]() {
        tobi::json::Value params = tobi::json::Value::object();
        params["thread_id"] = tid;
        params["prompt"] = prompt;
        if (!display_prompt.empty()) {
            params["display_prompt"] = display_prompt;
        }
        if (force_plan_mode) {
            params["plan_mode"] = true;
        }
        if (!attachments.empty()) {
            tobi::json::Value arr = tobi::json::Value::array();
            for (const auto& a : attachments) {
                tobi::json::Value obj = tobi::json::Value::object();
                obj["kind"] = a.kind;
                obj["ref"] = a.ref;
                if (!a.label.empty()) obj["label"] = a.label;
                if (!a.plugin_id.empty()) obj["plugin_id"] = a.plugin_id;
                if (!a.prefix.empty()) obj["prefix"] = a.prefix;
                arr.push_back(std::move(obj));
            }
            params["attachments"] = std::move(arr);
        }
        try {
            rpc_.call("turn.start", params, 30000);
        } catch (const std::exception& ex) {
            std::lock_guard<std::mutex> lk(state_.mu);
            if (!state_.optimistic_prompts.empty() &&
                state_.optimistic_prompts.back() == shown) {
                state_.optimistic_prompts.pop_back();
            }
            state_.turn_running = false;
            state_.append_transcript("error", std::string("error starting turn: ") + ex.what());
            state_.dirty = true;
            state_.cv.notify_all();
        }
        turn_start_inflight_.store(false);
    });
}

}  // namespace tobi::app
