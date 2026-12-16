// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Tobi Native C++20 TUI frontend entrypoint speaking tobi-app-server JSON-RPC 2.0 over stdio.

#include "app_state.hpp"
#include "cli_options.hpp"
#include "fullscreen_app.hpp"
#include "inline_app.hpp"
#include "json.hpp"
#include "pickers.hpp"
#include "rpc_client.hpp"
#include "terminal.hpp"

#include <algorithm>
#include <iostream>
#include <mutex>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

int main(int argc, char** argv) {
    using namespace tobi::app;

    CliOptions opts;
    std::string parse_err;
    if (!parse_args(argc, argv, opts, parse_err)) {
        std::cerr << "error: " << parse_err << "\n";
        return 2;
    }

    if (opts.show_version) {
        std::cout << "tobi-tui-native " << kVersion << "\n";
        return 0;
    }
    if (opts.show_help) {
        print_usage();
        return 0;
    }
    if (opts.show_probe) {
        tobi::json::Value probe = tobi::json::Value::object();
        probe["plugin_api"] = "1";
        probe["id"] = kFrontendId;
        probe["version"] = kVersion;
        probe["runtime"] = "native";
        tobi::json::Value modes = tobi::json::Value::array();
        modes.push_back("fullscreen");
        modes.push_back("inline");
        probe["modes"] = std::move(modes);
        tobi::json::Value transports = tobi::json::Value::array();
        transports.push_back("ws");
        transports.push_back("stdio");
        probe["transports"] = std::move(transports);
        // Emit exact single-line JSON contract
        std::cout << "{\"plugin_api\":\"1\",\"id\":\"native-cpp\",\"version\":\"0.1.0\","
                     "\"runtime\":\"native\",\"modes\":[\"fullscreen\",\"inline\"],"
                     "\"transports\":[\"ws\",\"stdio\"]}\n";
        return 0;
    }

    std::string workspace = opts.workspace;
    if (workspace.empty()) {
        workspace = tobi::rpc::get_env_utf8("TOBI_WORKSPACE_ROOT");
    }
    if (workspace.empty()) {
        workspace = get_cwd_utf8();
    }

    bool want_fullscreen = false;
    if (opts.mode == "fullscreen") {
        want_fullscreen = tobi::term::is_tty_in() && tobi::term::is_tty_out();
    } else if (opts.mode == "auto") {
        want_fullscreen = tobi::term::is_tty_in() && tobi::term::is_tty_out();
    }

    tobi::term::TerminalGuard term(want_fullscreen);
    bool use_fullscreen = term.in_fullscreen();

    std::vector<std::string> server_argv =
        tobi::rpc::resolve_server_argv(opts.server_cmd, workspace);
    tobi::rpc::RpcClient rpc;
    SharedState state;
    state.workspace = workspace;
    state.theme = load_saved_theme_from_config(workspace);

    rpc.set_notification_handler([&](const std::string& method, const tobi::json::Value& params) {
        NormalizedEvent ev = normalize_notification(method, params);
        std::lock_guard<std::mutex> lk(state.mu);
        if (ev.has_seq) {
            state.head_seq = std::max(state.head_seq, ev.seq_id);
        }
        state.event_queue.push_back(std::move(ev));
        state.dirty = true;
        state.cv.notify_all();
    });

    rpc.set_close_handler([&]() {
        std::lock_guard<std::mutex> lk(state.mu);
        state.transport_closed = true;
        state.turn_running = false;
        state.dirty = true;
        state.cv.notify_all();
    });

    try {
        bool connected_ws = false;
        if (!opts.ws_url.empty()) {
            std::string host;
            int port = 0;
            std::string path = "/ws";
            if (!tobi::rpc::parse_ws_url(opts.ws_url, host, port, path)) {
                throw std::runtime_error("Invalid loopback --ws-url: " + opts.ws_url);
            }
            rpc.start_ws(host, port, path, opts.ws_token);
            connected_ws = true;
        } else if (!opts.force_stdio && !opts.isolated && opts.server_cmd.empty() &&
                   tobi::rpc::get_env_utf8("TOBI_ISOLATED") != "1") {
            tobi::rpc::SharedServerInfo info;
            if (tobi::rpc::ensure_shared_server(server_argv, workspace, info)) {
                try {
                    rpc.start_ws(info.host, info.port, "/ws", info.token);
                    connected_ws = true;
                } catch (...) {
                    connected_ws = false;
                }
            }
        }
        if (!connected_ws) {
            rpc.start(server_argv, workspace);
        }
    } catch (const std::exception& ex) {
        term.restore();
        std::cerr << "Failed to start tobi-app-server: " << ex.what()
                  << "\nHint: pass --server-cmd \"<cmd>\" or launch via `tobi --tui-frontend native-cpp`.\n";
        return 1;
    }

    tobi::json::Value attach_snapshot = tobi::json::Value::object();
    try {
        std::string target_tid = opts.thread_id;
        bool resuming = !target_tid.empty();

        if (target_tid.empty() && opts.continue_session) {
            tobi::json::Value lp = tobi::json::Value::object();
            lp["workspace_root"] = workspace;
            lp["limit"] = 10;
            tobi::json::Value listed = rpc.call("thread.list", lp);
            const tobi::json::Value* arr = listed.is_array() ? &listed : listed.get("threads");
            if (arr && arr->is_array() && !arr->as_array().empty()) {
                const auto& first = arr->as_array()[0];
                target_tid = first.get_string("thread_id", first.get_string("threadId", ""));
                resuming = !target_tid.empty();
            }
        }

        if (target_tid.empty()) {
            tobi::json::Value cp = tobi::json::Value::object();
            cp["workspace_root"] = workspace;
            tobi::json::Value created = rpc.call("thread.create", cp);
            target_tid = created.get_string("thread_id", created.get_string("threadId", ""));
            std::lock_guard<std::mutex> lk(state.mu);
            state.apply_snapshot(created);
        }

        if (target_tid.empty()) {
            throw std::runtime_error("Server did not return a thread_id");
        }

        tobi::json::Value ap = tobi::json::Value::object();
        ap["thread_id"] = target_tid;
        if (opts.has_since_seq) {
            ap["since_seq"] = opts.since_seq;
        } else if (resuming) {
            ap["since_seq"] = 0;
        }
        attach_snapshot = rpc.call("thread.attach", ap);
        {
            std::lock_guard<std::mutex> lk(state.mu);
            state.thread_id = target_tid;
            state.apply_snapshot(attach_snapshot);
        }

        try {
            tobi::json::Value clp = tobi::json::Value::object();
            clp["thread_id"] = target_tid;
            tobi::json::Value cl = rpc.call("command.list", clp, 10000);
            const auto* arr = cl.get("commands");
            if (arr && arr->is_array()) {
                std::lock_guard<std::mutex> lk(state.mu);
                for (const auto& c : arr->as_array()) {
                    if (!c.is_object()) continue;
                    std::string cname = c.get_string("name", "");
                    if (cname.empty()) continue;
                    state.commands.push_back(CommandEntry{
                        cname,
                        c.get_string("description", ""),
                        c.get_string("category", "session"),
                    });
                }
            }
        } catch (...) {
            // Non-fatal if server omits command.list
        }

        if (use_fullscreen) {
            try {
                tobi::json::Value mp = tobi::json::Value::object();
                {
                    std::lock_guard<std::mutex> lk(state.mu);
                    if (!state.provider.empty()) mp["provider"] = state.provider;
                }
                mp["workspace_root"] = workspace;
                tobi::json::Value mr = rpc.call("provider.models", mp, 5000);
                const auto* marr = mr.get("models");
                if (marr && marr->is_array()) {
                    std::lock_guard<std::mutex> lk(state.mu);
                    for (const auto& m : marr->as_array()) {
                        if (!m.is_object()) continue;
                        std::string mid = m.get_string("id", "");
                        if (mid.empty()) continue;
                        state.models.push_back(tobi::ui::ModelOption{
                            mid, tobi::ui::to_lower_ascii(mid), m.get_int("context_window", 0)});
                    }
                }
            } catch (...) {
            }
        }
    } catch (const std::exception& ex) {
        term.restore();
        std::cerr << "RPC initialization failed: " << ex.what() << "\n";
        rpc.close();
        return 1;
    }

    int rc = 0;
    if (use_fullscreen) {
        FullscreenApp app(rpc, state, term);
        app.process_replayed(attach_snapshot.at_or("replay_events", tobi::json::Value::array()));
        rc = app.run(opts);
    } else {
        InlineApp app(rpc, state, tobi::term::use_color());
        app.process_replayed(attach_snapshot.at_or("replay_events", tobi::json::Value::array()));
        rc = app.run(opts);
    }

    rpc.close();
    term.restore();
    if (use_fullscreen) {
        std::string summary;
        {
            std::lock_guard<std::mutex> lk(state.mu);
            summary = format_disconnect_summary(
                state.thread_id, state.total_prompt_tokens, state.total_cached_tokens,
                state.total_output_tokens);
        }
        std::cout << summary;
        std::cout.flush();
    }
    return rc;
}
