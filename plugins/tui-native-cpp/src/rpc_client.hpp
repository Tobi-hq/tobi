// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Cross-platform JSON-RPC 2.0 client over stdio pipes or loopback WebSocket.

#pragma once

#include "json.hpp"
#include "ws_client.hpp"
#include "server_discovery.hpp"

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <future>
#include <mutex>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <unordered_map>
#include <utility>
#include <vector>

#ifndef _WIN32
#  include <sys/types.h>
#endif

namespace tobi::rpc {

class RpcError : public std::runtime_error {
public:
    RpcError(int64_t code, const std::string& message, json::Value data = nullptr)
        : std::runtime_error("[" + std::to_string(code) + "] " + message),
          code_(code),
          rpc_message_(message),
          data_(std::move(data)) {}

    int64_t code() const noexcept { return code_; }
    const std::string& rpc_message() const noexcept { return rpc_message_; }
    const json::Value& data() const noexcept { return data_; }

private:
    int64_t code_;
    std::string rpc_message_;
    json::Value data_;
};

class RpcClient {
public:
    enum class TransportMode { None, Stdio, WebSocket };
    using NotificationHandler = std::function<void(const std::string& method, const json::Value& params)>;
    using ReverseRequestHandler = std::function<json::Value(const std::string& method, const json::Value& params)>;
    using CloseHandler = std::function<void()>;

    RpcClient() = default;
    ~RpcClient();

    RpcClient(const RpcClient&) = delete;
    RpcClient& operator=(const RpcClient&) = delete;

    void set_notification_handler(NotificationHandler cb);
    void set_reverse_request_handler(ReverseRequestHandler cb);
    void set_close_handler(CloseHandler cb);

    void start(const std::vector<std::string>& argv, const std::string& cwd = "");
    void start_ws(const std::string& host, int port, const std::string& path = "/ws",
                  const std::string& token = "");
    TransportMode transport_mode() const noexcept { return mode_; }

    json::Value call(const std::string& method, const json::Value& params = json::Value::object(),
                     int timeout_ms = 60000);
    void notify(const std::string& method, const json::Value& params = json::Value::object());
    bool is_connected() const noexcept;
    void close();

private:
    TransportMode mode_ = TransportMode::None;
    WsConnection ws_;
    std::atomic<bool> started_{false};
    std::atomic<bool> closed_{false};
    std::atomic<bool> eof_reached_{false};
    std::atomic<int64_t> next_id_{1};
    bool debug_stderr_ = false;

    std::mutex write_mu_;
    std::mutex pending_mu_;
    std::unordered_map<int64_t, std::promise<json::Value>> pending_;

    std::mutex cb_mu_;
    NotificationHandler on_notification_;
    ReverseRequestHandler on_reverse_request_;
    CloseHandler on_close_;

    std::thread reader_thread_;

#ifdef _WIN32
    HANDLE child_stdin_w_ = INVALID_HANDLE_VALUE;
    HANDLE child_stdout_r_ = INVALID_HANDLE_VALUE;
    HANDLE child_proc_ = INVALID_HANDLE_VALUE;
    HANDLE job_handle_ = INVALID_HANDLE_VALUE;
#else
    int child_stdin_w_ = -1;
    int child_stdout_r_ = -1;
    pid_t child_pid_ = -1;

    static void set_cloexec(int fd);
#endif

    void spawn_child(const std::vector<std::string>& argv, const std::string& cwd);
    void write_all(const char* data, size_t len);
    ptrdiff_t read_chunk(char* buf, size_t cap);
    void close_stdin_pipe();
    void close_stdout_pipe();
    void terminate_and_reap_child();
    void send_envelope(const json::Value& env);
    void fail_all_pending(const std::string& reason);
    void reader_loop();
    void handle_line(std::string_view line);
};

}  // namespace tobi::rpc
