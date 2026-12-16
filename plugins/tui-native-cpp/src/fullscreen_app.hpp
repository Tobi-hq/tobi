// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Fullscreen VT100 TUI controller class declaration.

#pragma once

#include "app_state.hpp"
#include "cli_options.hpp"
#include "json.hpp"
#include "ops_panels.hpp"
#include "pickers.hpp"
#include "rpc_client.hpp"
#include "terminal.hpp"
#include "text_selection.hpp"

#include <atomic>
#include <chrono>
#include <cstddef>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace tobi::app {

class FullscreenApp {
public:
    FullscreenApp(tobi::rpc::RpcClient& rpc, SharedState& state, tobi::term::TerminalGuard& term);
    ~FullscreenApp();

    void process_replayed(const tobi::json::Value& replay_events);
    int run(const CliOptions& opts);

private:
    struct MentionAttachment {
        std::string kind;
        std::string ref;
        std::string label;
        std::string plugin_id;
        std::string prefix;
    };

    struct CompletionItem {
        std::string value;
        std::string description;
        bool is_arg = false;
        std::string parent_cmd;
        bool is_mention = false;
        std::string badge;
        MentionAttachment mention;
    };

    struct HitRect {
        int row = -1;
        int col_start = -1;
        int col_end = -1;

        bool contains(int c, int r) const noexcept {
            return row > 0 && r == row && c >= col_start && c <= col_end;
        }
    };

    tobi::rpc::RpcClient& rpc_;
    SharedState& state_;
    tobi::term::TerminalGuard& term_;

    std::string composer_;
    size_t cursor_bytes_ = 0;
    int scroll_offset_ = 0;
    std::vector<std::string> history_;
    int history_idx_ = -1;
    bool completions_dismissed_ = false;
    size_t completion_idx_ = 0;
    size_t spinner_idx_ = 0;
    std::chrono::steady_clock::time_point turn_start_tp_ = std::chrono::steady_clock::now();

    std::string preview_saved_theme_;
    std::string preview_theme_name_;
    std::string toast_text_;
    std::chrono::steady_clock::time_point toast_until_ = std::chrono::steady_clock::now();

    tobi::ui::ActiveOverlay overlay_;
    tobi::ui::OpsPanelState ops_panel_;
    bool ops_needs_refresh_ = false;
    std::chrono::steady_clock::time_point last_ops_poll_tp_ = std::chrono::steady_clock::now();
    std::vector<MentionAttachment> pending_attachments_;
    std::string cached_mention_query_;
    std::vector<CompletionItem> cached_mention_items_;
    bool cached_mention_valid_ = false;
    std::thread turn_start_thread_;
    std::atomic<bool> turn_start_inflight_{false};

    // Last rendered screen hit-test geometry (1-based coordinates)
    HitRect back_to_bottom_rect_;
    int approval_selected_btn_ = 0;  // 0: allow_once, 1: allow_thread, 2: allow_prefix|deny, 3: deny
    HitRect approval_btn_rects_[4]{};
    int plan_selected_btn_ = 0;  // 0: approve, 1: revise, 2: reject
    HitRect plan_btn_rects_[3]{};
    int plan_scroll_ = 0;
    bool plan_revise_mode_ = false;
    std::string plan_feedback_;
    int viewport_row_start_ = -1;
    int viewport_row_end_ = -1;
    int scrollbar_col_ = -1;
    int last_max_scroll_ = 0;
    int last_cols_ = 80;
    int last_thumb_row_start_ = -1;
    int last_thumb_size_ = 0;
    bool scrollbar_hovered_ = false;
    bool scrollbar_dragging_ = false;
    int scrollbar_drag_anchor_ = 0;
    bool back_to_bottom_hovered_ = false;
    tobi::ui::TextSelection text_sel_;
    int last_viewport_start_idx_ = 0;
    int last_inner_w_ = 76;
    std::vector<std::string> last_plain_vlines_;
    std::vector<std::pair<int, size_t>> collapsible_row_hits_;

    // Core loop, input editing, state transitions, and turn control (fullscreen_app.cpp)
    bool is_on_scrollbar(int col, int row) const noexcept;
    bool update_scrollbar_drag(int mouse_row);
    bool handle_viewport_mouse(const tobi::term::KeyEvent& kev);
    void notify(const std::string& msg, int ms = 2500);
    void move_cursor_left();
    void move_cursor_right();
    void delete_char_before_cursor();
    void delete_char_at_cursor();
    void cancel_active_turn(const std::string& tid);
    void toggle_collapsible_at(size_t target_idx);
    void toggle_latest_collapsible();
    void drain_events_into_state();
    void apply_event_to_state(const NormalizedEvent& ev);
    void apply_event_to_state_locked(const NormalizedEvent& ev);
    bool handle_approval_key(const tobi::term::KeyEvent& kev, const ApprovalPrompt& ap);
    bool handle_plan_approval_key(const tobi::term::KeyEvent& kev, const PlanApprovalPrompt& pa);
    void start_turn_async(const std::string& prompt, const std::string& display_prompt = "",
                          bool force_plan_mode = false);

    // Completions, overlays, RPC actions, and slash commands (fullscreen_commands.cpp)
    void restore_preview_theme();
    void preview_theme(const std::string& name);
    void commit_theme(const std::string& name);
    void on_composer_edited();
    void refresh_mention_candidates_if_needed();
    static bool find_active_mention_query(std::string_view composer, size_t& at_pos,
                                          std::string& query);
    void preview_highlighted_completion(const CompletionItem& item);
    void apply_completion_candidate(const CompletionItem& item, bool for_tab);
    std::vector<CommandEntry> merged_commands() const;
    std::vector<CompletionItem> completion_candidates() const;
    bool is_completions_open() const;
    void close_overlay(bool revert_theme);
    void open_shortcuts_drawer();
    void open_theme_picker();
    void open_model_picker();
    void open_permissions_picker();
    void open_resume_picker();
    void open_status_drawer(int initial_tab);
    void open_inspector_drawer(const std::string& title, const std::string& body,
                               const std::string& copy_txt = "", bool is_md = false);
    void open_undo_picker();
    void refresh_undo_preview();
    void resume_thread(const std::string& target_tid);
    void configure_model(const std::string& model_id);
    void configure_effort(const std::string& effort);
    void configure_permissions(const std::string& sandbox, const std::string& approval);
    bool handle_overlay_key(const tobi::term::KeyEvent& kev);
    bool execute_slash_command(const std::string& raw);

    // Fullscreen ops panels (fullscreen_ops.cpp)
    void refresh_ops_badges();
    void open_tasks_agents_panel(int initial_tab);
    void refresh_tasks_agents_panel();
    void fetch_selected_task_logs();
    void open_plugins_panel();
    void refresh_plugins_panel();
    void open_automations_panel(int initial_tab);
    void refresh_automations_panel();
    bool handle_ops_panel_key(const tobi::term::KeyEvent& kev);

    // Fullscreen VT100 renderer (fullscreen_render.cpp)
    void render();
};

}  // namespace tobi::app
