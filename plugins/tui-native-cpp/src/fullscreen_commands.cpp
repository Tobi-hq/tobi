// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Fullscreen completions, overlay pickers, RPC config actions, and slash commands.

#include "fullscreen_app.hpp"

#include "themes.hpp"

#include <algorithm>
#include <cctype>
#include <mutex>
#include <unordered_set>
#include <utility>

namespace tobi::app {

void FullscreenApp::restore_preview_theme() {
    if (!preview_saved_theme_.empty()) {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.theme = preview_saved_theme_;
        preview_saved_theme_.clear();
        preview_theme_name_.clear();
    }
}

void FullscreenApp::preview_theme(const std::string& name) {
    if (!tobi::ui::has_theme(name)) return;
    std::lock_guard<std::mutex> lk(state_.mu);
    if (preview_saved_theme_.empty()) {
        preview_saved_theme_ = state_.theme;
    }
    state_.theme = name;
    preview_theme_name_ = name;
}

void FullscreenApp::commit_theme(const std::string& name) {
    if (!tobi::ui::has_theme(name)) return;
    preview_saved_theme_.clear();
    preview_theme_name_.clear();
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.theme = name;
    }
    try {
        tobi::json::Value p = tobi::json::Value::object();
        p["key"] = "theme";
        p["value"] = name;
        p["scope"] = "user";
        rpc_.call("config.set", p, 5000);
    } catch (...) {
    }
    notify("Theme: " + name, 2000);
}

bool FullscreenApp::find_active_mention_query(std::string_view composer, size_t& at_pos,
                                                std::string& query) {
    if (composer.empty() || composer[0] == '/') return false;
    size_t start = composer.size();
    while (start > 0 && composer[start - 1] != ' ' && composer[start - 1] != '\t' &&
           composer[start - 1] != '\r' && composer[start - 1] != '\n') {
        --start;
    }
    std::string_view tok = composer.substr(start);
    if (tok.empty() || tok[0] != '@') return false;
    at_pos = start;
    query = std::string(tok.substr(1));
    return true;
}

void FullscreenApp::refresh_mention_candidates_if_needed() {
    size_t at_pos = 0;
    std::string query;
    if (!find_active_mention_query(composer_, at_pos, query)) {
        cached_mention_valid_ = false;
        cached_mention_query_.clear();
        cached_mention_items_.clear();
        return;
    }
    if (cached_mention_valid_ && cached_mention_query_ == query) {
        return;
    }
    std::string tid;
    std::string ws;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
        ws = state_.workspace;
    }
    tobi::json::Value params = tobi::json::Value::object();
    if (!tid.empty()) params["thread_id"] = tid;
    if (!ws.empty()) params["workspace_root"] = ws;
    params["scope"] = "all";
    params["query"] = query;
    params["limit"] = 12;

    std::vector<CompletionItem> items;
    try {
        tobi::json::Value res = rpc_.call("mention.search", params, 1500);
        auto push_entry = [&](const tobi::json::Value& it) {
            if (!it.is_object()) return;
            std::string kind = it.get_string("kind", "");
            std::string ref = it.get_string("ref", it.get_string("id", ""));
            std::string label = it.get_string("label", ref);
            if (kind.empty() || ref.empty()) return;
            std::string badge = "[" + kind + "]";
            if (kind == "conversation") badge = "[conv]";
            else if (kind == "archive_step") badge = "[step]";
            else if (kind == "plugin_item") badge = "[ext]";
            CompletionItem ci;
            ci.value = label.empty() ? ref : label;
            ci.description = it.get_string("description", "");
            ci.is_mention = true;
            ci.badge = std::move(badge);
            ci.mention = MentionAttachment{
                kind,
                ref,
                label,
                it.get_string("plugin_id", ""),
                it.get_string("prefix", ""),
            };
            items.push_back(std::move(ci));
        };
        if (const auto* arr = res.get("items"); arr && arr->is_array() && !arr->as_array().empty()) {
            for (const auto& it : arr->as_array()) push_entry(it);
        } else if (const auto* grp = res.get("groups"); grp && grp->is_object()) {
            for (const char* gname : {"conversations", "files", "rules", "skills", "archive", "plugins"}) {
                const auto* garr = grp->get(gname);
                if (!garr || !garr->is_array()) continue;
                for (const auto& it : garr->as_array()) {
                    push_entry(it);
                    if (items.size() >= 12) break;
                }
                if (items.size() >= 12) break;
            }
        }
    } catch (...) {
    }
    cached_mention_query_ = std::move(query);
    cached_mention_items_ = std::move(items);
    cached_mention_valid_ = true;
}

void FullscreenApp::on_composer_edited() {
    completions_dismissed_ = false;
    completion_idx_ = 0;
    refresh_mention_candidates_if_needed();
    auto cands = completion_candidates();
    if (is_completions_open() && !cands.empty() && cands[0].is_arg &&
        cands[0].parent_cmd == "theme") {
        preview_highlighted_completion(cands[0]);
    } else {
        restore_preview_theme();
    }
}

void FullscreenApp::preview_highlighted_completion(const CompletionItem& item) {
    if (item.is_arg && item.parent_cmd == "theme") {
        preview_theme(item.value);
    }
}

void FullscreenApp::apply_completion_candidate(const CompletionItem& item, bool for_tab) {
    if (item.is_mention) {
        bool exists = false;
        for (const auto& a : pending_attachments_) {
            if (a.kind == item.mention.kind && a.ref == item.mention.ref) {
                exists = true;
                break;
            }
        }
        if (!exists && !item.mention.kind.empty() && !item.mention.ref.empty()) {
            pending_attachments_.push_back(item.mention);
        }
        std::string token_text =
            (item.mention.kind == "file" || item.mention.kind == "rule" ||
             item.mention.kind == "archive_step")
                ? item.mention.ref
                : (item.mention.label.empty() ? item.mention.ref : item.mention.label);
        size_t at_pos = 0;
        std::string unused_q;
        if (find_active_mention_query(composer_, at_pos, unused_q)) {
            composer_ = composer_.substr(0, at_pos) + "@" + token_text + " ";
        } else {
            composer_ += "@" + token_text + " ";
        }
        cursor_bytes_ = composer_.size();
        completions_dismissed_ = true;
        cached_mention_valid_ = false;
        return;
    }
    if (item.is_arg) {
        composer_ = "/" + item.parent_cmd + " " + item.value;
        cursor_bytes_ = composer_.size();
        completions_dismissed_ = true;
        if (item.parent_cmd == "theme") {
            preview_theme(item.value);
        }
        return;
    }
    composer_ = "/" + item.value;
    if (for_tab && (item.value == "theme" || item.value == "model" ||
                    item.value == "permissions" || item.value == "resume")) {
        composer_ += " ";
        completions_dismissed_ = false;
        completion_idx_ = 0;
    } else {
        completions_dismissed_ = true;
    }
    cursor_bytes_ = composer_.size();
}

std::vector<CommandEntry> FullscreenApp::merged_commands() const {
    std::vector<CommandEntry> out = {
        {"help", "Show client and server commands", "client"},
        {"model", "Select or switch LLM model", "client"},
        {"resume", "Browse and resume a previous conversation", "client"},
        {"permissions", "Configure sandbox and approval tier", "client"},
        {"theme", "Select syntax & UI theme with live preview", "client"},
        {"status", "Inspect session status, context, and cost", "client"},
        {"context", "Inspect context window & compacted segments", "client"},
        {"cost", "Inspect token usage and cost breakdown", "client"},
        {"clear", "Clear transcript / start a fresh thread", "client"},
        {"tasks", "Inspect and control background shell tasks", "client"},
        {"agents", "Inspect and cancel async subagents", "client"},
        {"plugins", "Enable, disable, and reload plugins", "client"},
        {"automations", "Manage automations and Review Inbox", "client"},
        {"copy", "Copy last assistant response to clipboard", "client"},
        {"exit", "Exit Tobi TUI cleanly", "client"},
        {"quit", "Exit Tobi TUI cleanly", "client"},
    };
    std::unordered_set<std::string> seen;
    for (const auto& c : out) seen.insert(c.name);
    std::lock_guard<std::mutex> lk(state_.mu);
    for (const auto& c : state_.commands) {
        if (seen.insert(c.name).second) {
            out.push_back(c);
        }
    }
    return out;
}

std::vector<FullscreenApp::CompletionItem> FullscreenApp::completion_candidates() const {
    if (composer_.empty()) return {};
    if (composer_[0] != '/') {
        size_t at_pos = 0;
        std::string q;
        if (find_active_mention_query(composer_, at_pos, q) && cached_mention_valid_ &&
            cached_mention_query_ == q) {
            return cached_mention_items_;
        }
        return {};
    }
    size_t sp = composer_.find(' ');
    if (sp == std::string::npos) {
        std::string needle = tobi::ui::to_lower_ascii(composer_.substr(1));
        auto all = merged_commands();
        std::vector<CompletionItem> out;
        for (const auto& c : all) {
            std::string low = tobi::ui::to_lower_ascii(c.name);
            if (needle.empty() || low.rfind(needle, 0) == 0) {
                out.push_back(CompletionItem{c.name, c.description, false, ""});
            }
        }
        if (out.empty() && !needle.empty()) {
            for (const auto& c : all) {
                if (tobi::ui::to_lower_ascii(c.name).find(needle) != std::string::npos) {
                    out.push_back(CompletionItem{c.name, c.description, false, ""});
                }
            }
        }
        return out;
    }

    std::string head = tobi::ui::to_lower_ascii(composer_.substr(1, sp - 1));
    std::string arg_q = tobi::ui::to_lower_ascii(trim_copy(composer_.substr(sp + 1)));
    std::vector<CompletionItem> out;
    if (head == "theme") {
        for (const auto& t : tobi::ui::all_theme_names()) {
            if (arg_q.empty() || tobi::ui::to_lower_ascii(t).find(arg_q) != std::string::npos) {
                out.push_back(CompletionItem{t, "Syntax & UI theme", true, "theme"});
            }
        }
    } else if (head == "model") {
        std::lock_guard<std::mutex> lk(state_.mu);
        for (const auto& m : state_.models) {
            if (arg_q.empty() || m.lower_id.find(arg_q) != std::string::npos) {
                std::string desc = m.context_window > 0
                                       ? (std::to_string(m.context_window / 1000) + "k context")
                                       : "Model";
                out.push_back(CompletionItem{m.id, desc, true, "model"});
                if (out.size() >= 30) break;
            }
        }
    } else if (head == "permissions") {
        for (const auto& t : tobi::ui::permission_tiers()) {
            if (arg_q.empty() || t.key.find(arg_q) != std::string::npos) {
                out.push_back(CompletionItem{t.key, t.sandbox + " / " + t.approval, true, "permissions"});
            }
        }
    }
    return out;
}

bool FullscreenApp::is_completions_open() const {
    if (completions_dismissed_ || composer_.empty()) return false;
    if (composer_[0] != '/') {
        size_t at_pos = 0;
        std::string q;
        if (!find_active_mention_query(composer_, at_pos, q)) return false;
    }
    return !completion_candidates().empty();
}

void FullscreenApp::close_overlay(bool revert_theme) {
    if (revert_theme && overlay_.kind == tobi::ui::OverlayKind::ThemePicker) {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.theme = overlay_.initial_theme;
    }
    overlay_.reset();
}

void FullscreenApp::open_shortcuts_drawer() {
    overlay_.reset();
    overlay_.kind = tobi::ui::OverlayKind::InspectorDrawer;
    overlay_.drawer_title = "Keyboard Shortcuts";
    overlay_.drawer_body = build_shortcuts_text() +
                           "\n  Ctrl+O             Expand/collapse tool group or compacted chip\n"
                           "  Ctrl+L             Force full screen redraw\n";
    overlay_.drawer_copy_text = overlay_.drawer_body;
}

void FullscreenApp::open_theme_picker() {
    overlay_.reset();
    overlay_.kind = tobi::ui::OverlayKind::ThemePicker;
    overlay_.theme_names = tobi::ui::all_theme_names();
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        overlay_.initial_theme = state_.theme;
    }
    for (size_t i = 0; i < overlay_.theme_names.size(); ++i) {
        if (overlay_.theme_names[i] == overlay_.initial_theme) {
            overlay_.selected_idx = i;
            break;
        }
    }
}

void FullscreenApp::open_model_picker() {
    std::string prov, ws, cur_m;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        prov = state_.provider;
        ws = state_.workspace;
        cur_m = state_.model;
    }
    std::vector<tobi::ui::ModelOption> models;
    try {
        tobi::json::Value p = tobi::json::Value::object();
        if (!prov.empty()) p["provider"] = prov;
        if (!ws.empty()) p["workspace_root"] = ws;
        tobi::json::Value resp = rpc_.call("provider.models", p, 5000);
        const auto* arr = resp.get("models");
        if (arr && arr->is_array()) {
            for (const auto& item : arr->as_array()) {
                if (!item.is_object()) continue;
                std::string mid = item.get_string("id", "");
                if (mid.empty()) continue;
                models.push_back(tobi::ui::ModelOption{
                    mid, tobi::ui::to_lower_ascii(mid), item.get_int("context_window", 0)});
            }
        }
    } catch (...) {
    }
    if (models.empty()) {
        std::lock_guard<std::mutex> lk(state_.mu);
        models = state_.models;
    } else {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.models = models;
    }
    bool has_cur = false;
    for (const auto& m : models) {
        if (m.id == cur_m) {
            has_cur = true;
            break;
        }
    }
    if (!has_cur && !cur_m.empty()) {
        models.insert(models.begin(),
                      tobi::ui::ModelOption{cur_m, tobi::ui::to_lower_ascii(cur_m), 0});
    }

    overlay_.reset();
    overlay_.kind = tobi::ui::OverlayKind::ModelPicker;
    overlay_.models = std::move(models);
    overlay_.current_model = cur_m;
    for (size_t i = 0; i < overlay_.models.size(); ++i) {
        if (overlay_.models[i].id == cur_m) {
            overlay_.selected_idx = i;
            break;
        }
    }
}

void FullscreenApp::open_permissions_picker() {
    overlay_.reset();
    overlay_.kind = tobi::ui::OverlayKind::PermissionsPicker;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        overlay_.current_sandbox = state_.sandbox_policy;
        overlay_.current_approval = state_.approval_policy;
    }
    const auto& tiers = tobi::ui::permission_tiers();
    for (size_t i = 0; i < tiers.size(); ++i) {
        if (tiers[i].sandbox == overlay_.current_sandbox &&
            tiers[i].approval == overlay_.current_approval) {
            overlay_.selected_idx = i;
            break;
        }
    }
}

void FullscreenApp::open_resume_picker() {
    std::string ws, cur_tid;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        ws = state_.workspace;
        cur_tid = state_.thread_id;
    }
    std::vector<tobi::ui::ThreadOption> threads;
    try {
        tobi::json::Value p = tobi::json::Value::object();
        if (!ws.empty()) p["workspace_root"] = ws;
        p["limit"] = 50;
        tobi::json::Value resp = rpc_.call("thread.list", p, 5000);
        const tobi::json::Value* arr = resp.is_array() ? &resp : resp.get("threads");
        if (arr && arr->is_array()) {
            for (const auto& t : arr->as_array()) {
                if (!t.is_object()) continue;
                std::string tid = t.get_string("thread_id", t.get_string("threadId", ""));
                if (tid.empty()) continue;
                std::string title = t.get_string("title", "");
                std::string mod = t.get_string("model", "");
                double upd = t.get_double("updated_at", 0.0);
                threads.push_back(tobi::ui::ThreadOption{
                    tid, title, mod, upd, tobi::ui::to_lower_ascii(tid + " " + title + " " + mod)});
            }
        }
    } catch (const std::exception& ex) {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.append_transcript("error", std::string("error: ") + ex.what());
        return;
    }
    if (threads.empty()) {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.append_transcript("cmd_output", "No saved threads found in this workspace.");
        return;
    }
    overlay_.reset();
    overlay_.kind = tobi::ui::OverlayKind::ResumePicker;
    overlay_.threads = std::move(threads);
    overlay_.current_thread_id = cur_tid;
}

void FullscreenApp::open_status_drawer(int initial_tab) {
    std::string tid;
    tobi::json::Value inspect_data = tobi::json::Value::object();
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    if (!tid.empty()) {
        try {
            tobi::json::Value p = tobi::json::Value::object();
            p["thread_id"] = tid;
            tobi::json::Value resp = rpc_.call("context.inspect", p, 5000);
            if (resp.is_object()) inspect_data = std::move(resp);
        } catch (...) {
        }
    }
    overlay_.reset();
    overlay_.kind = tobi::ui::OverlayKind::StatusDrawer;
    overlay_.status_tab = initial_tab;
    overlay_.inspect_data = std::move(inspect_data);
    overlay_.status_version = kVersion;
    std::lock_guard<std::mutex> lk(state_.mu);
    overlay_.status_provider = state_.provider;
    overlay_.status_model = state_.model;
    overlay_.status_profile = state_.profile;
    overlay_.status_sandbox = state_.sandbox_policy;
    overlay_.status_approval = state_.approval_policy;
    overlay_.status_thread_id = state_.thread_id;
}

void FullscreenApp::open_inspector_drawer(const std::string& title, const std::string& body,
                                          const std::string& copy_txt, bool is_md) {
    overlay_.reset();
    overlay_.kind = tobi::ui::OverlayKind::InspectorDrawer;
    overlay_.drawer_title = title;
    overlay_.drawer_body = body;
    overlay_.drawer_copy_text = copy_txt.empty() ? body : copy_txt;
    overlay_.drawer_is_markdown = is_md;
}

void FullscreenApp::open_undo_picker() {
    std::vector<std::pair<std::string, std::string>> turns;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        for (auto it = state_.turn_history.rbegin(); it != state_.turn_history.rend(); ++it) {
            turns.push_back(*it);
        }
    }
    if (turns.empty()) {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.append_transcript("cmd_output", "No turns available to undo in this thread.");
        return;
    }
    overlay_.reset();
    overlay_.kind = tobi::ui::OverlayKind::UndoConfirm;
    overlay_.undo_turns = std::move(turns);
    overlay_.selected_idx = 0;
    overlay_.undo_restore_files = true;
    refresh_undo_preview();
}

void FullscreenApp::refresh_undo_preview() {
    if (overlay_.kind != tobi::ui::OverlayKind::UndoConfirm || overlay_.undo_turns.empty()) return;
    size_t idx = std::min(overlay_.selected_idx, overlay_.undo_turns.size() - 1);
    std::string target_tid = overlay_.undo_turns[idx].first;
    std::string tid;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    overlay_.undo_changed_files.clear();
    overlay_.undo_preview_err.clear();
    overlay_.undo_has_checkpoint = false;
    overlay_.undo_has_file_changes = false;
    if (tid.empty() || target_tid.empty()) return;
    try {
        tobi::json::Value p = tobi::json::Value::object();
        p["thread_id"] = tid;
        p["target_turn_id"] = target_tid;
        tobi::json::Value res = rpc_.call("turn.rollback_preview", p, 5000);
        overlay_.undo_has_checkpoint = res.get_bool("has_checkpoint", false);
        overlay_.undo_has_file_changes = res.get_bool("has_file_changes", false);
        overlay_.undo_restore_files = overlay_.undo_has_checkpoint;
        if (const auto* arr = res.get("changed_files"); arr && arr->is_array()) {
            for (const auto& item : arr->as_array()) {
                if (!item.is_object()) continue;
                overlay_.undo_changed_files.emplace_back(
                    item.get_string("status", "M"), item.get_string("path", ""));
            }
        }
    } catch (const std::exception& ex) {
        overlay_.undo_preview_err = ex.what();
    }
}

void FullscreenApp::resume_thread(const std::string& target_tid) {
    try {
        std::string old_tid;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            old_tid = state_.thread_id;
        }
        if (!old_tid.empty() && old_tid != target_tid) {
            try {
                tobi::json::Value dp = tobi::json::Value::object();
                dp["thread_id"] = old_tid;
                rpc_.call("thread.detach", dp, 3000);
            } catch (...) {
            }
        }
        tobi::json::Value ap = tobi::json::Value::object();
        ap["thread_id"] = target_tid;
        ap["since_seq"] = 0;
        tobi::json::Value snap = rpc_.call("thread.attach", ap, 15000);
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.thread_id = snap.get_string("thread_id", target_tid);
            state_.transcript.clear();
            state_.turn_history.clear();
            state_.current_turn_id.clear();
            state_.pending_approvals.clear();
            state_.has_pending_plan_approval = false;
            state_.pending_plan_approval = PlanApprovalPrompt{};
            state_.plan_goal.clear();
            state_.plan_steps.clear();
            state_.optimistic_prompts.clear();
            state_.seen_seqs.clear();
            state_.turn_running = false;
            state_.last_assistant_text.clear();
            state_.total_prompt_tokens = 0;
            state_.total_cached_tokens = 0;
            state_.total_output_tokens = 0;
            state_.telemetry = TelemetrySnapshot{};
            state_.task_statuses.clear();
            state_.subagent_statuses.clear();
            state_.apply_snapshot(snap);
        }
        scroll_offset_ = 0;
        pending_attachments_.clear();
        cached_mention_valid_ = false;
        cached_mention_items_.clear();
        process_replayed(snap.at_or("replay_events", tobi::json::Value::array()));
        refresh_ops_badges();
        notify("Resumed " + target_tid.substr(0, std::min<size_t>(16, target_tid.size())), 2200);
    } catch (const std::exception& ex) {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.append_transcript("error", std::string("error: ") + ex.what());
    }
}

void FullscreenApp::configure_model(const std::string& model_id) {
    std::string tid;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    if (tid.empty()) return;
    try {
        tobi::json::Value p = tobi::json::Value::object();
        p["thread_id"] = tid;
        p["model"] = model_id;
        tobi::json::Value res = rpc_.call("thread.configure", p, 10000);
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.apply_snapshot(res);
            state_.model = model_id;
        }
        notify("Model: " + model_id, 2000);
    } catch (const std::exception& ex) {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.append_transcript("error", std::string("error: ") + ex.what());
    }
}

void FullscreenApp::configure_effort(const std::string& effort) {
    std::string tid;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    if (tid.empty()) return;
    try {
        tobi::json::Value p = tobi::json::Value::object();
        p["thread_id"] = tid;
        p["reasoning_effort"] = effort;
        tobi::json::Value res = rpc_.call("thread.configure", p, 10000);
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.apply_snapshot(res);
            if (effort == "default") state_.reasoning_effort.clear();
            else state_.reasoning_effort = effort;
        }
        notify("Reasoning effort: " + effort, 2000);
    } catch (const std::exception& ex) {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.append_transcript("error", std::string("error: ") + ex.what());
    }
}

void FullscreenApp::configure_permissions(const std::string& sandbox, const std::string& approval) {
    std::string tid;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    if (tid.empty()) return;
    try {
        tobi::json::Value p = tobi::json::Value::object();
        p["thread_id"] = tid;
        p["sandbox_policy"] = sandbox;
        p["approval_policy"] = approval;
        tobi::json::Value res = rpc_.call("thread.configure", p, 10000);
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.apply_snapshot(res);
            state_.sandbox_policy = sandbox;
            state_.approval_policy = approval;
        }
        notify("Permissions: " + sandbox + " / " + approval, 2500);
    } catch (const std::exception& ex) {
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.append_transcript("error", std::string("error: ") + ex.what());
    }
}

bool FullscreenApp::handle_overlay_key(const tobi::term::KeyEvent& kev) {
    if (overlay_.kind == tobi::ui::OverlayKind::StatusDrawer) {
        if (kev.kind == tobi::term::KeyKind::Escape ||
            (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "q" || kev.utf8 == "Q"))) {
            close_overlay(false);
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Left ||
            (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "h" || kev.utf8 == "H"))) {
            overlay_.status_tab = (overlay_.status_tab + 2) % 3;
            overlay_.scroll_top = 0;
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Right || kev.kind == tobi::term::KeyKind::Tab ||
            (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "l" || kev.utf8 == "L"))) {
            overlay_.status_tab = (overlay_.status_tab + 1) % 3;
            overlay_.scroll_top = 0;
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Char &&
            (kev.utf8 == "1" || kev.utf8 == "2" || kev.utf8 == "3")) {
            overlay_.status_tab = kev.utf8[0] - '1';
            overlay_.scroll_top = 0;
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Down ||
            (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "j" || kev.utf8 == "J"))) {
            ++overlay_.scroll_top;
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Up ||
            (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "k" || kev.utf8 == "K"))) {
            overlay_.scroll_top = std::max(0, overlay_.scroll_top - 1);
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::PageUp ||
            kev.kind == tobi::term::KeyKind::MouseWheelUp) {
            overlay_.scroll_top =
                std::max(0, overlay_.scroll_top - (kev.kind == tobi::term::KeyKind::PageUp ? 6 : 3));
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::PageDown ||
            kev.kind == tobi::term::KeyKind::MouseWheelDown) {
            overlay_.scroll_top += (kev.kind == tobi::term::KeyKind::PageDown ? 6 : 3);
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "c" || kev.utf8 == "C")) {
            auto [_, plain] = overlay_.status_tab_text();
            tobi::term::clipboard_copy(plain);
            notify("Copied status to clipboard", 1800);
            return true;
        }
        return false;
    }

    if (overlay_.kind == tobi::ui::OverlayKind::InspectorDrawer) {
        if (kev.kind == tobi::term::KeyKind::Escape ||
            (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "q" || kev.utf8 == "Q"))) {
            close_overlay(false);
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Down ||
            (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "j" || kev.utf8 == "J"))) {
            ++overlay_.scroll_top;
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Up ||
            (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "k" || kev.utf8 == "K"))) {
            overlay_.scroll_top = std::max(0, overlay_.scroll_top - 1);
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::PageUp ||
            kev.kind == tobi::term::KeyKind::MouseWheelUp) {
            overlay_.scroll_top =
                std::max(0, overlay_.scroll_top - (kev.kind == tobi::term::KeyKind::PageUp ? 6 : 3));
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::PageDown ||
            kev.kind == tobi::term::KeyKind::MouseWheelDown) {
            overlay_.scroll_top += (kev.kind == tobi::term::KeyKind::PageDown ? 6 : 3);
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "c" || kev.utf8 == "C")) {
            tobi::term::clipboard_copy(overlay_.drawer_copy_text);
            notify("Copied to clipboard", 1800);
            return true;
        }
        return false;
    }

    if (overlay_.kind == tobi::ui::OverlayKind::UndoConfirm) {
        if (kev.kind == tobi::term::KeyKind::Escape ||
            (kev.kind == tobi::term::KeyKind::Char && (kev.utf8 == "q" || kev.utf8 == "Q"))) {
            close_overlay(false);
            return true;
        }
        size_t n_u = overlay_.undo_turns.size();
        if ((kev.kind == tobi::term::KeyKind::Down || kev.kind == tobi::term::KeyKind::MouseWheelDown) &&
            n_u > 0) {
            size_t next = (overlay_.selected_idx + 1) % n_u;
            if (next != overlay_.selected_idx) {
                overlay_.selected_idx = next;
                refresh_undo_preview();
            }
            return true;
        }
        if ((kev.kind == tobi::term::KeyKind::Up || kev.kind == tobi::term::KeyKind::MouseWheelUp) &&
            n_u > 0) {
            size_t next = (overlay_.selected_idx > 0) ? (overlay_.selected_idx - 1) : (n_u - 1);
            if (next != overlay_.selected_idx) {
                overlay_.selected_idx = next;
                refresh_undo_preview();
            }
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Char &&
            (kev.utf8 == " " || kev.utf8 == "r" || kev.utf8 == "R")) {
            if (overlay_.undo_has_checkpoint) {
                overlay_.undo_restore_files = !overlay_.undo_restore_files;
            }
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Enter) {
            if (!overlay_.undo_turns.empty()) {
                size_t idx = std::min(overlay_.selected_idx, overlay_.undo_turns.size() - 1);
                std::string target_tid = overlay_.undo_turns[idx].first;
                bool restore = overlay_.undo_has_checkpoint && overlay_.undo_restore_files;
                std::string tid;
                {
                    std::lock_guard<std::mutex> lk(state_.mu);
                    tid = state_.thread_id;
                }
                close_overlay(false);
                if (!tid.empty() && !target_tid.empty()) {
                    try {
                        tobi::json::Value rp = tobi::json::Value::object();
                        rp["thread_id"] = tid;
                        rp["target_turn_id"] = target_tid;
                        rp["restore_workspace"] = restore;
                        rpc_.call("turn.rollback", rp, 15000);
                    } catch (const std::exception& ex) {
                        std::lock_guard<std::mutex> lk(state_.mu);
                        state_.append_transcript("error", std::string("undo error: ") + ex.what());
                    }
                }
            } else {
                close_overlay(false);
            }
            return true;
        }
        return false;
    }

    // Picker panels (Theme / Model / Resume / Permissions)
    if (kev.kind == tobi::term::KeyKind::Escape) {
        close_overlay(true);
        return true;
    }

    auto sync_theme_preview = [&]() {
        if (overlay_.kind == tobi::ui::OverlayKind::ThemePicker) {
            auto matched = overlay_.filtered_themes();
            if (!matched.empty()) {
                size_t idx = std::min(overlay_.selected_idx, matched.size() - 1);
                std::lock_guard<std::mutex> lk(state_.mu);
                state_.theme = matched[idx];
            }
        }
    };

    size_t n_opts = overlay_.option_count();
    if (kev.kind == tobi::term::KeyKind::Down) {
        if (n_opts > 0) {
            overlay_.selected_idx = (overlay_.selected_idx + 1) % n_opts;
            sync_theme_preview();
        }
        return true;
    }
    if (kev.kind == tobi::term::KeyKind::Up) {
        if (n_opts > 0) {
            overlay_.selected_idx = (overlay_.selected_idx > 0) ? (overlay_.selected_idx - 1) : (n_opts - 1);
            sync_theme_preview();
        }
        return true;
    }
    if (kev.kind == tobi::term::KeyKind::MouseWheelUp) {
        if (n_opts > 0 && overlay_.selected_idx > 0) {
            --overlay_.selected_idx;
            sync_theme_preview();
        }
        return true;
    }
    if (kev.kind == tobi::term::KeyKind::MouseWheelDown) {
        if (n_opts > 0 && overlay_.selected_idx + 1 < n_opts) {
            ++overlay_.selected_idx;
            sync_theme_preview();
        }
        return true;
    }

    if (overlay_.has_filter_input()) {
        if (kev.kind == tobi::term::KeyKind::Backspace) {
            if (!overlay_.filter.empty()) {
                size_t p = overlay_.filter.size() - 1;
                while (p > 0 && (static_cast<unsigned char>(overlay_.filter[p]) & 0xC0u) == 0x80u) {
                    --p;
                }
                overlay_.filter.erase(p);
                overlay_.selected_idx = 0;
                sync_theme_preview();
            }
            return true;
        }
        if (kev.kind == tobi::term::KeyKind::Char && !kev.utf8.empty()) {
            overlay_.filter += kev.utf8;
            overlay_.selected_idx = 0;
            sync_theme_preview();
            return true;
        }
    }

    if (kev.kind == tobi::term::KeyKind::Enter) {
        if (overlay_.kind == tobi::ui::OverlayKind::ThemePicker) {
            auto matched = overlay_.filtered_themes();
            if (!matched.empty()) {
                std::string chosen = matched[std::min(overlay_.selected_idx, matched.size() - 1)];
                close_overlay(false);
                commit_theme(chosen);
            } else {
                close_overlay(true);
            }
            return true;
        }
        if (overlay_.kind == tobi::ui::OverlayKind::ModelPicker) {
            auto matched = overlay_.filtered_model_indices();
            std::string chosen;
            if (!matched.empty()) {
                size_t idx = std::min(overlay_.selected_idx, std::min<size_t>(80, matched.size()) - 1);
                chosen = overlay_.models[matched[idx]].id;
            } else {
                chosen = trim_copy(overlay_.filter);
            }
            close_overlay(false);
            if (!chosen.empty()) configure_model(chosen);
            return true;
        }
        if (overlay_.kind == tobi::ui::OverlayKind::ResumePicker) {
            auto matched = overlay_.filtered_thread_indices();
            std::string chosen;
            if (!matched.empty()) {
                size_t idx = std::min(overlay_.selected_idx, std::min<size_t>(80, matched.size()) - 1);
                chosen = overlay_.threads[matched[idx]].thread_id;
            }
            close_overlay(false);
            if (!chosen.empty()) resume_thread(chosen);
            return true;
        }
        if (overlay_.kind == tobi::ui::OverlayKind::PermissionsPicker) {
            const auto& tiers = tobi::ui::permission_tiers();
            const auto& t = tiers[std::min(overlay_.selected_idx, tiers.size() - 1)];
            close_overlay(false);
            configure_permissions(t.sandbox, t.approval);
            return true;
        }
    }
    return false;
}

bool FullscreenApp::execute_slash_command(const std::string& raw) {
    size_t sp = raw.find(' ');
    std::string head = (sp == std::string::npos) ? raw : raw.substr(0, sp);
    std::string args = (sp == std::string::npos) ? "" : trim_copy(raw.substr(sp + 1));
    for (char& ch : head) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));

    if (head == "/exit" || head == "/quit") return true;

    if (head == "/theme") {
        if (args.empty()) {
            restore_preview_theme();
            open_theme_picker();
        } else if (tobi::ui::has_theme(args)) {
            commit_theme(args);
        } else {
            restore_preview_theme();
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.append_transcript(
                "cmd_output",
                "Unknown theme '" + args + "'. Run /theme to browse all " +
                    std::to_string(tobi::ui::all_theme_names().size()) + " themes.");
        }
        return false;
    }
    restore_preview_theme();

    if (head == "/model" && args.empty()) {
        open_model_picker();
        return false;
    }
    if (head == "/model" && !args.empty()) {
        configure_model(args);
        return false;
    }
    if (head == "/effort" && !args.empty()) {
        configure_effort(args);
        return false;
    }
    if ((head == "/undo" || head == "/rewind") && args.empty()) {
        open_undo_picker();
        return false;
    }
    if (head == "/permissions" && args.empty()) {
        open_permissions_picker();
        return false;
    }
    if (head == "/permissions" && !args.empty()) {
        std::string low = tobi::ui::to_lower_ascii(args);
        for (const auto& t : tobi::ui::permission_tiers()) {
            if (t.key == low) {
                configure_permissions(t.sandbox, t.approval);
                return false;
            }
        }
    }
    if (head == "/tasks" && args.empty()) {
        open_tasks_agents_panel(0);
        return false;
    }
    if (head == "/agents" && args.empty()) {
        open_tasks_agents_panel(1);
        return false;
    }
    if ((head == "/plugins" || head == "/plugin") && args.empty()) {
        open_plugins_panel();
        return false;
    }
    if (head == "/automations" && args.empty()) {
        open_automations_panel(0);
        return false;
    }
    if (head == "/resume" && args.empty()) {
        open_resume_picker();
        return false;
    }
    if (head == "/status") {
        open_status_drawer(0);
        return false;
    }
    if (head == "/context") {
        open_status_drawer(1);
        return false;
    }
    if (head == "/cost" || head == "/usage" || head == "/stats") {
        open_status_drawer(2);
        return false;
    }
    if (head == "/help" && args.empty()) {
        std::vector<CommandEntry> cmds;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            cmds = state_.commands;
        }
        std::string h = build_help_text(cmds);
        open_inspector_drawer("Help", h, h, false);
        return false;
    }
    if (head == "/copy") {
        std::string last;
        {
            std::lock_guard<std::mutex> lk(state_.mu);
            last = state_.last_assistant_text;
        }
        if (last.empty()) {
            notify("Nothing to copy yet", 1800);
        } else if (tobi::term::clipboard_copy(last)) {
            notify("Copied " + std::to_string(last.size()) + " chars to clipboard", 2200);
        } else {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.append_transcript("cmd_output", last);
        }
        return false;
    }

    std::string cmd_name = head.substr(1);
    std::string tid;
    {
        std::lock_guard<std::mutex> lk(state_.mu);
        tid = state_.thread_id;
    }
    tobi::json::Value params = tobi::json::Value::object();
    if (!tid.empty()) params["thread_id"] = tid;
    params["command"] = cmd_name;
    params["args"] = args;
    params["raw_input"] = raw;
    try {
        tobi::json::Value res = rpc_.call("command.execute", params, 30000);
        if (res.is_object()) {
            if (res.get_string("kind", "") == "prompt" &&
                !res.get_string("prompt", "").empty()) {
                start_turn_async(res.get_string("prompt", ""),
                                 res.get_string("display_prompt", ""),
                                 res.get_bool("plan_mode", false));
                return false;
            }
            if (res.get_string("action", "") == "switch_thread") {
                std::string new_tid = res.get_string("thread_id", "");
                if (!new_tid.empty()) {
                    resume_thread(new_tid);
                    return false;
                }
            }
            if ((head == "/clear" || head == "/new" || head == "/reset") &&
                !res.get_string("thread_id", "").empty()) {
                std::string new_tid = res.get_string("thread_id", "");
                resume_thread(new_tid);
                notify("Started new thread " + new_tid.substr(0, std::min<size_t>(16, new_tid.size())), 2000);
                return false;
            }
            if (head == "/resume" && !args.empty() && !res.get_string("thread_id", "").empty()) {
                resume_thread(res.get_string("thread_id", ""));
                return false;
            }

            const auto* out_val = res.get("output");
            std::string text;
            if (out_val && out_val->is_string()) {
                text = out_val->as_string();
            } else if (out_val && !out_val->is_null()) {
                text = out_val->dump(2);
            } else {
                text = res.dump(2);
            }
            {
                std::lock_guard<std::mutex> lk(state_.mu);
                state_.apply_snapshot(res);
            }

            if (head == "/clear" || head == "/new" || head == "/reset") {
                std::lock_guard<std::mutex> lk(state_.mu);
                state_.transcript.clear();
                scroll_offset_ = 0;
                state_.dirty = true;
                return false;
            }

            if (head == "/help" || head == "/doctor" || head == "/mcp" || head == "/plugins" ||
                head == "/plugin" || head == "/hooks" || head == "/diff" ||
                head == "/worktree" || head == "/remote-control" || head == "/rc" ||
                head == "/archive" || (head == "/config" && args.find('=') == std::string::npos)) {
                open_inspector_drawer(head, text, text, false);
            } else {
                std::lock_guard<std::mutex> lk(state_.mu);
                state_.append_transcript("cmd_output", text);
            }
        }
    } catch (const std::exception& ex) {
        if (head == "/clear") {
            std::lock_guard<std::mutex> lk(state_.mu);
            state_.transcript.clear();
            scroll_offset_ = 0;
            state_.dirty = true;
            return false;
        }
        std::lock_guard<std::mutex> lk(state_.mu);
        state_.append_transcript("error", std::string("error: ") + ex.what());
    }
    return false;
}

}  // namespace tobi::app
