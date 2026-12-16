// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Inline / non-TTY interactive TUI runner.

#pragma once

#include "app_state.hpp"
#include "cli_options.hpp"
#include "json.hpp"
#include "rpc_client.hpp"

#include <string>
#include <unordered_set>

namespace tobi::app {

class InlineApp {
public:
    InlineApp(tobi::rpc::RpcClient& rpc, SharedState& state, bool color);

    void print_banner();
    void process_replayed(const tobi::json::Value& replay_events);
    void handle_pending_approvals_sync();
    void run_turn(const std::string& prompt, const std::string& display_prompt = "",
                  bool force_plan_mode = false);
    int run(const CliOptions& opts);

private:
    tobi::rpc::RpcClient& rpc_;
    SharedState& state_;
    bool color_ = false;
    std::unordered_set<std::string> streamed_items_;
    std::unordered_set<std::string> reasoning_started_items_;
    bool last_ended_nl_ = true;
    bool has_last_tel_ = false;
    TelemetrySnapshot last_tel_;

    void wait_until_turn_idle();
    void prompt_and_resolve_approval(const ApprovalPrompt& ap);
    void prompt_and_resolve_plan_approval(const PlanApprovalPrompt& pa);
    // Returns true if this event terminates the active turn.
    bool handle_event(const NormalizedEvent& ev);
    // Returns true if user requested exit.
    bool handle_slash_command(const std::string& raw);
};

}  // namespace tobi::app
