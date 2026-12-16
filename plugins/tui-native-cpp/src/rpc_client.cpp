// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0

#include "rpc_client.hpp"

#ifndef _WIN32
#  include <errno.h>
#  include <fcntl.h>
#  include <signal.h>
#  include <sys/types.h>
#  include <sys/wait.h>
#  include <unistd.h>
#endif

namespace tobi::rpc {

RpcClient::~RpcClient() {
close();
}

void RpcClient::set_notification_handler(NotificationHandler cb) {
std::lock_guard<std::mutex> lk(cb_mu_);
on_notification_ = std::move(cb);
}

void RpcClient::set_reverse_request_handler(ReverseRequestHandler cb) {
std::lock_guard<std::mutex> lk(cb_mu_);
on_reverse_request_ = std::move(cb);
}

void RpcClient::set_close_handler(CloseHandler cb) {
std::lock_guard<std::mutex> lk(cb_mu_);
on_close_ = std::move(cb);
}

void RpcClient::start(const std::vector<std::string>& argv, const std::string& cwd) {
if (argv.empty()) {
    throw std::runtime_error("Cannot start RPC server with empty argv");
}
bool expected = false;
if (!started_.compare_exchange_strong(expected, true)) {
    throw std::runtime_error("RpcClient already started");
}
closed_.store(false);
eof_reached_.store(false);
mode_ = TransportMode::Stdio;
debug_stderr_ = (get_env_utf8("TOBI_TUI_DEBUG") == "1");

try {
    spawn_child(argv, cwd);
} catch (...) {
    mode_ = TransportMode::None;
    started_.store(false);
    throw;
}
reader_thread_ = std::thread([this]() { reader_loop(); });
}

void RpcClient::start_ws(const std::string& host, int port, const std::string& path,
                     const std::string& token) {
bool expected = false;
if (!started_.compare_exchange_strong(expected, true)) {
    throw std::runtime_error("RpcClient already started");
}
closed_.store(false);
eof_reached_.store(false);
mode_ = TransportMode::WebSocket;
try {
    ws_.connect(host, port, path, token, 5000);
} catch (...) {
    mode_ = TransportMode::None;
    started_.store(false);
    throw;
}
reader_thread_ = std::thread([this]() { reader_loop(); });
}

json::Value RpcClient::call(const std::string& method, const json::Value& params,
                        int timeout_ms) {
if (closed_.load() || !started_.load()) {
    throw RpcError(-32000, "RPC client is closed");
}

int64_t id = next_id_.fetch_add(1);
std::promise<json::Value> prom;
std::future<json::Value> fut = prom.get_future();
{
    std::lock_guard<std::mutex> lk(pending_mu_);
    if (eof_reached_.load()) {
        throw RpcError(-32000, "RPC transport closed");
    }
    pending_.emplace(id, std::move(prom));
}

json::Value req = json::Value::object();
req["jsonrpc"] = "2.0";
req["id"] = id;
req["method"] = method;
req["params"] = params.is_object() ? params : json::Value::object();

try {
    send_envelope(req);
} catch (...) {
    std::lock_guard<std::mutex> lk(pending_mu_);
    pending_.erase(id);
    throw;
}

if (timeout_ms > 0) {
    if (fut.wait_for(std::chrono::milliseconds(timeout_ms)) == std::future_status::timeout) {
        std::lock_guard<std::mutex> lk(pending_mu_);
        pending_.erase(id);
        throw RpcError(-32000, "RPC call timed out: " + method);
    }
}
return fut.get();
}

void RpcClient::notify(const std::string& method, const json::Value& params) {
if (closed_.load() || !started_.load()) return;
json::Value msg = json::Value::object();
msg["jsonrpc"] = "2.0";
msg["method"] = method;
msg["params"] = params.is_object() ? params : json::Value::object();
send_envelope(msg);
}

bool RpcClient::is_connected() const noexcept {
return started_.load() && !closed_.load() && !eof_reached_.load();
}

void RpcClient::close() {
bool was_closed = closed_.exchange(true);
if (was_closed && !started_.load()) return;

if (mode_ == TransportMode::WebSocket) {
    ws_.close();
} else if (mode_ == TransportMode::Stdio) {
    close_stdin_pipe();
    terminate_and_reap_child();
    close_stdout_pipe();
}

if (reader_thread_.joinable()) {
    reader_thread_.join();
}
fail_all_pending("RPC client closed");
mode_ = TransportMode::None;
started_.store(false);
}

#ifdef _WIN32
void RpcClient::spawn_child(const std::vector<std::string>& argv, const std::string& cwd) {
    SECURITY_ATTRIBUTES sa{};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;
    sa.lpSecurityDescriptor = nullptr;

    HANDLE stdin_r = INVALID_HANDLE_VALUE;
    HANDLE stdin_w = INVALID_HANDLE_VALUE;
    HANDLE stdout_r = INVALID_HANDLE_VALUE;
    HANDLE stdout_w = INVALID_HANDLE_VALUE;
    HANDLE nul_err = INVALID_HANDLE_VALUE;

    if (!CreatePipe(&stdin_r, &stdin_w, &sa, 0)) {
        throw std::runtime_error("CreatePipe(stdin) failed");
    }
    if (!SetHandleInformation(stdin_w, HANDLE_FLAG_INHERIT, 0)) {
        CloseHandle(stdin_r);
        CloseHandle(stdin_w);
        throw std::runtime_error("SetHandleInformation(stdin_w) failed");
    }

    if (!CreatePipe(&stdout_r, &stdout_w, &sa, 0)) {
        CloseHandle(stdin_r);
        CloseHandle(stdin_w);
        throw std::runtime_error("CreatePipe(stdout) failed");
    }
    if (!SetHandleInformation(stdout_r, HANDLE_FLAG_INHERIT, 0)) {
        CloseHandle(stdin_r);
        CloseHandle(stdin_w);
        CloseHandle(stdout_r);
        CloseHandle(stdout_w);
        throw std::runtime_error("SetHandleInformation(stdout_r) failed");
    }

    HANDLE err_handle = GetStdHandle(STD_ERROR_HANDLE);
    if (!debug_stderr_) {
        nul_err = CreateFileW(L"NUL", GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                              &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (nul_err != INVALID_HANDLE_VALUE) {
            err_handle = nul_err;
        }
    }

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = stdin_r;
    si.hStdOutput = stdout_w;
    si.hStdError = err_handle;

    PROCESS_INFORMATION pi{};
    std::wstring cmdline = build_windows_cmdline(argv);
    std::wstring wcwd = utf8_to_wide(cwd);
    const wchar_t* cwd_ptr = wcwd.empty() ? nullptr : wcwd.c_str();

    BOOL ok = CreateProcessW(
        nullptr,
        cmdline.data(),
        nullptr,
        nullptr,
        TRUE,
        CREATE_NO_WINDOW,
        nullptr,
        cwd_ptr,
        &si,
        &pi);

    CloseHandle(stdin_r);
    CloseHandle(stdout_w);
    if (nul_err != INVALID_HANDLE_VALUE) {
        CloseHandle(nul_err);
    }

    if (!ok) {
        DWORD err = GetLastError();
        CloseHandle(stdin_w);
        CloseHandle(stdout_r);
        throw std::runtime_error("CreateProcessW failed for '" + argv[0] +
                                 "' (Win32 error " + std::to_string(err) + ")");
    }

    CloseHandle(pi.hThread);
    child_stdin_w_ = stdin_w;
    child_stdout_r_ = stdout_r;
    child_proc_ = pi.hProcess;

    HANDLE job = CreateJobObjectW(nullptr, nullptr);
    if (job != nullptr) {
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION jeli{};
        jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (SetInformationJobObject(job, JobObjectExtendedLimitInformation, &jeli, sizeof(jeli)) &&
            AssignProcessToJobObject(job, child_proc_)) {
            job_handle_ = job;
        } else {
            CloseHandle(job);
        }
    }
}

void RpcClient::write_all(const char* data, size_t len) {
    if (child_stdin_w_ == INVALID_HANDLE_VALUE) {
        throw RpcError(-32000, "Server stdin pipe is closed");
    }
    size_t sent = 0;
    while (sent < len) {
        DWORD chunk = static_cast<DWORD>(len - sent);
        DWORD written = 0;
        if (!WriteFile(child_stdin_w_, data + sent, chunk, &written, nullptr) || written == 0) {
            throw RpcError(-32000, "WriteFile to server stdin failed");
        }
        sent += written;
    }
}

ptrdiff_t RpcClient::read_chunk(char* buf, size_t cap) {
    if (child_stdout_r_ == INVALID_HANDLE_VALUE) return 0;
    DWORD got = 0;
    if (!ReadFile(child_stdout_r_, buf, static_cast<DWORD>(cap), &got, nullptr)) {
        return 0;
    }
    return static_cast<ptrdiff_t>(got);
}

void RpcClient::close_stdin_pipe() {
    std::lock_guard<std::mutex> lk(write_mu_);
    if (child_stdin_w_ != INVALID_HANDLE_VALUE) {
        CloseHandle(child_stdin_w_);
        child_stdin_w_ = INVALID_HANDLE_VALUE;
    }
}

void RpcClient::close_stdout_pipe() {
    if (child_stdout_r_ != INVALID_HANDLE_VALUE) {
        CloseHandle(child_stdout_r_);
        child_stdout_r_ = INVALID_HANDLE_VALUE;
    }
}

void RpcClient::terminate_and_reap_child() {
    if (child_proc_ != INVALID_HANDLE_VALUE) {
        DWORD wait_res = WaitForSingleObject(child_proc_, 1500);
        if (wait_res == WAIT_TIMEOUT) {
            TerminateProcess(child_proc_, 1);
            WaitForSingleObject(child_proc_, 1500);
        }
        CloseHandle(child_proc_);
        child_proc_ = INVALID_HANDLE_VALUE;
    }
    if (job_handle_ != INVALID_HANDLE_VALUE) {
        CloseHandle(job_handle_);
        job_handle_ = INVALID_HANDLE_VALUE;
    }
}
#else
void RpcClient::set_cloexec(int fd) {
    int flags = fcntl(fd, F_GETFD);
    if (flags >= 0) {
        fcntl(fd, F_SETFD, flags | FD_CLOEXEC);
    }
}

void RpcClient::spawn_child(const std::vector<std::string>& argv, const std::string& cwd) {
    int in_pipe[2]{-1, -1};
    int out_pipe[2]{-1, -1};
    if (pipe(in_pipe) != 0) {
        throw std::runtime_error("pipe(stdin) failed");
    }
    if (pipe(out_pipe) != 0) {
        ::close(in_pipe[0]);
        ::close(in_pipe[1]);
        throw std::runtime_error("pipe(stdout) failed");
    }
    set_cloexec(in_pipe[1]);
    set_cloexec(out_pipe[0]);

    pid_t pid = fork();
    if (pid < 0) {
        ::close(in_pipe[0]);
        ::close(in_pipe[1]);
        ::close(out_pipe[0]);
        ::close(out_pipe[1]);
        throw std::runtime_error("fork() failed");
    }
    if (pid == 0) {
        dup2(in_pipe[0], STDIN_FILENO);
        dup2(out_pipe[1], STDOUT_FILENO);
        if (!debug_stderr_) {
            int devnull = open("/dev/null", O_WRONLY);
            if (devnull >= 0) {
                dup2(devnull, STDERR_FILENO);
                ::close(devnull);
            }
        }
        ::close(in_pipe[0]);
        ::close(in_pipe[1]);
        ::close(out_pipe[0]);
        ::close(out_pipe[1]);
        if (!cwd.empty()) {
            if (chdir(cwd.c_str()) != 0) {
                _exit(127);
            }
        }
        std::vector<char*> c_argv;
        c_argv.reserve(argv.size() + 1);
        for (const auto& s : argv) {
            c_argv.push_back(const_cast<char*>(s.c_str()));
        }
        c_argv.push_back(nullptr);
        execvp(c_argv[0], c_argv.data());
        _exit(127);
    }

    ::close(in_pipe[0]);
    ::close(out_pipe[1]);
    child_stdin_w_ = in_pipe[1];
    child_stdout_r_ = out_pipe[0];
    child_pid_ = pid;
}

void RpcClient::write_all(const char* data, size_t len) {
    if (child_stdin_w_ < 0) {
        throw RpcError(-32000, "Server stdin pipe is closed");
    }
    size_t sent = 0;
    while (sent < len) {
        ssize_t n = ::write(child_stdin_w_, data + sent, len - sent);
        if (n < 0) {
            if (errno == EINTR) continue;
            throw RpcError(-32000, "write() to server stdin failed");
        }
        if (n == 0) {
            throw RpcError(-32000, "write() returned 0");
        }
        sent += static_cast<size_t>(n);
    }
}

ptrdiff_t RpcClient::read_chunk(char* buf, size_t cap) {
    if (child_stdout_r_ < 0) return 0;
    while (true) {
        ssize_t n = ::read(child_stdout_r_, buf, cap);
        if (n < 0 && errno == EINTR) continue;
        return n > 0 ? static_cast<ptrdiff_t>(n) : 0;
    }
}

void RpcClient::close_stdin_pipe() {
    std::lock_guard<std::mutex> lk(write_mu_);
    if (child_stdin_w_ >= 0) {
        ::close(child_stdin_w_);
        child_stdin_w_ = -1;
    }
}

void RpcClient::close_stdout_pipe() {
    if (child_stdout_r_ >= 0) {
        ::close(child_stdout_r_);
        child_stdout_r_ = -1;
    }
}

void RpcClient::terminate_and_reap_child() {
    if (child_pid_ <= 0) return;
    int status = 0;
    for (int i = 0; i < 30; ++i) {
        pid_t r = waitpid(child_pid_, &status, WNOHANG);
        if (r == child_pid_ || r < 0) {
            child_pid_ = -1;
            return;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    kill(child_pid_, SIGTERM);
    for (int i = 0; i < 20; ++i) {
        pid_t r = waitpid(child_pid_, &status, WNOHANG);
        if (r == child_pid_ || r < 0) {
            child_pid_ = -1;
            return;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    kill(child_pid_, SIGKILL);
    waitpid(child_pid_, &status, 0);
    child_pid_ = -1;
}
#endif

void RpcClient::send_envelope(const json::Value& env) {
    if (mode_ == TransportMode::WebSocket) {
        ws_.send_text(env.dump());
        return;
    }
    std::string line = env.dump() + "\n";
    std::lock_guard<std::mutex> lk(write_mu_);
    write_all(line.data(), line.size());
}

void RpcClient::fail_all_pending(const std::string& reason) {
    std::unordered_map<int64_t, std::promise<json::Value>> drained;
    {
        std::lock_guard<std::mutex> lk(pending_mu_);
        drained.swap(pending_);
    }
    for (auto& [id, prom] : drained) {
        (void)id;
        prom.set_exception(std::make_exception_ptr(RpcError(-32000, reason)));
    }
}

void RpcClient::reader_loop() {
    if (mode_ == TransportMode::WebSocket) {
        std::string msg;
        while (ws_.read_message(msg)) {
            if (!msg.empty()) {
                handle_line(msg);
            }
        }
        eof_reached_.store(true);
        fail_all_pending("WebSocket closed");
        CloseHandler on_close;
        {
            std::lock_guard<std::mutex> lk(cb_mu_);
            on_close = on_close_;
        }
        if (on_close) {
            on_close();
        }
        return;
    }
    std::string buffer;
    char chunk[8192];
    while (true) {
        ptrdiff_t n = read_chunk(chunk, sizeof(chunk));
        if (n <= 0) break;
        buffer.append(chunk, static_cast<size_t>(n));
        size_t pos = 0;
        while (true) {
            size_t nl = buffer.find('\n', pos);
            if (nl == std::string::npos) break;
            std::string_view line(buffer.data() + pos, nl - pos);
            if (!line.empty() && line.back() == '\r') {
                line.remove_suffix(1);
            }
            pos = nl + 1;
            if (!line.empty()) {
                handle_line(line);
            }
        }
        if (pos > 0) {
            buffer.erase(0, pos);
        }
    }
    eof_reached_.store(true);
    fail_all_pending("RPC server closed stdout");
    CloseHandler on_close;
    {
        std::lock_guard<std::mutex> lk(cb_mu_);
        on_close = on_close_;
    }
    if (on_close) {
        on_close();
    }
}

void RpcClient::handle_line(std::string_view line) {
    json::Value msg;
    try {
        msg = json::parse(line);
    } catch (...) {
        return;
    }
    if (!msg.is_object()) return;

    const json::Value* id_val = msg.get("id");
    const json::Value* method_val = msg.get("method");
    const json::Value* result_val = msg.get("result");
    const json::Value* error_val = msg.get("error");

    // Response to a client->server request
    if (id_val && !id_val->is_null() && !method_val && (result_val || error_val)) {
        if (!id_val->is_number()) return;
        int64_t rid = id_val->as_int();
        std::promise<json::Value> prom;
        bool found = false;
        {
            std::lock_guard<std::mutex> lk(pending_mu_);
            auto it = pending_.find(rid);
            if (it != pending_.end()) {
                prom = std::move(it->second);
                pending_.erase(it);
                found = true;
            }
        }
        if (!found) return;
        if (error_val && error_val->is_object()) {
            int64_t code = error_val->get_int("code", -32603);
            std::string emsg = error_val->get_string("message", "Unknown RPC error");
            json::Value edata = error_val->at_or("data", nullptr);
            prom.set_exception(std::make_exception_ptr(RpcError(code, emsg, std::move(edata))));
        } else {
            prom.set_value(result_val ? *result_val : json::Value(nullptr));
        }
        return;
    }

    // Server->client reverse request
    if (id_val && !id_val->is_null() && method_val && method_val->is_string()) {
        ReverseRequestHandler handler;
        {
            std::lock_guard<std::mutex> lk(cb_mu_);
            handler = on_reverse_request_;
        }
        json::Value reply = json::Value::object();
        reply["jsonrpc"] = "2.0";
        reply["id"] = *id_val;
        if (handler) {
            try {
                reply["result"] = handler(method_val->as_string(),
                                          msg.at_or("params", json::Value::object()));
            } catch (const RpcError& ex) {
                json::Value err = json::Value::object();
                err["code"] = ex.code();
                err["message"] = ex.rpc_message();
                if (!ex.data().is_null()) err["data"] = ex.data();
                reply["error"] = std::move(err);
            } catch (const std::exception& ex) {
                json::Value err = json::Value::object();
                err["code"] = -32603;
                err["message"] = ex.what();
                reply["error"] = std::move(err);
            }
        } else {
            reply["result"] = nullptr;
        }
        try {
            send_envelope(reply);
        } catch (...) {
        }
        return;
    }

    // Server->client notification
    if (method_val && method_val->is_string()) {
        NotificationHandler handler;
        {
            std::lock_guard<std::mutex> lk(cb_mu_);
            handler = on_notification_;
        }
        if (handler) {
            handler(method_val->as_string(), msg.at_or("params", json::Value::object()));
        }
    }
}

}  // namespace tobi::rpc
