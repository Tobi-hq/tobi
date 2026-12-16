// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Built-in zero-dependency loopback RFC 6455 WebSocket client & shared-server discovery.

#pragma once

#include "json.hpp"

#include <atomic>
#include <cctype>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <random>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <winsock2.h>
#  include <ws2tcpip.h>
#  include <windows.h>
#else
#  include <arpa/inet.h>
#  include <errno.h>
#  include <fcntl.h>
#  include <netdb.h>
#  include <netinet/in.h>
#  include <netinet/tcp.h>
#  include <sys/select.h>
#  include <sys/socket.h>
#  include <sys/types.h>
#  include <unistd.h>
#endif

namespace tobi::rpc {

struct SharedServerInfo {
    std::string host;
    int port = 0;
    std::string url;
    std::string token;
    int64_t pid = 0;
};

namespace ws_detail {

inline std::string to_lower_ascii(std::string_view sv) {
    std::string out(sv);
    for (char& ch : out) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    }
    return out;
}

#ifdef _WIN32
using SocketHandle = SOCKET;
inline constexpr SocketHandle kInvalidSocket = INVALID_SOCKET;

inline void ensure_wsa() {
    static std::once_flag flag;
    std::call_once(flag, []() {
        WSADATA wsa{};
        WSAStartup(MAKEWORD(2, 2), &wsa);
    });
}

inline void close_socket(SocketHandle s) {
    if (s != INVALID_SOCKET) {
        closesocket(s);
    }
}

inline void shutdown_socket(SocketHandle s) {
    if (s != INVALID_SOCKET) {
        shutdown(s, SD_BOTH);
    }
}

inline std::wstring utf8_to_wide(std::string_view s) {
    if (s.empty()) return L"";
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    if (n <= 0) return L"";
    std::wstring out(static_cast<size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), out.data(), n);
    return out;
}

inline std::string wide_to_utf8(std::wstring_view ws) {
    if (ws.empty()) return "";
    int n = WideCharToMultiByte(CP_UTF8, 0, ws.data(), static_cast<int>(ws.size()),
                                nullptr, 0, nullptr, nullptr);
    if (n <= 0) return "";
    std::string out(static_cast<size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, ws.data(), static_cast<int>(ws.size()),
                        out.data(), n, nullptr, nullptr);
    return out;
}

inline std::string get_env(const char* name) {
    std::wstring wname = utf8_to_wide(name);
    DWORD need = GetEnvironmentVariableW(wname.c_str(), nullptr, 0);
    if (need == 0) return "";
    std::wstring wval(need, L'\0');
    DWORD got = GetEnvironmentVariableW(wname.c_str(), wval.data(), need);
    if (got == 0 || got >= need) return "";
    wval.resize(got);
    return wide_to_utf8(wval);
}

inline std::filesystem::path to_path(std::string_view s) {
    return std::filesystem::path(utf8_to_wide(s));
}

inline bool read_file_shared(const std::filesystem::path& p, std::string& out) {
    out.clear();
    HANDLE h = CreateFileW(p.c_str(),
                           GENERIC_READ,
                           FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                           nullptr,
                           OPEN_EXISTING,
                           FILE_ATTRIBUTE_NORMAL,
                           nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    char buf[4096];
    DWORD got = 0;
    while (ReadFile(h, buf, sizeof(buf), &got, nullptr) && got > 0) {
        out.append(buf, static_cast<size_t>(got));
        if (out.size() > 262144) {
            CloseHandle(h);
            return false;
        }
    }
    CloseHandle(h);
    return !out.empty();
}

inline std::wstring build_cmdline(const std::vector<std::string>& argv) {
    std::wstring cmd;
    for (size_t i = 0; i < argv.size(); ++i) {
        if (i > 0) cmd.push_back(L' ');
        std::wstring arg = utf8_to_wide(argv[i]);
        bool need_quotes = arg.empty() || arg.find_first_of(L" \t\n\v\"") != std::wstring::npos;
        if (!need_quotes) {
            cmd += arg;
            continue;
        }
        cmd.push_back(L'"');
        for (size_t j = 0;; ++j) {
            size_t backslashes = 0;
            while (j < arg.size() && arg[j] == L'\\') {
                ++backslashes;
                ++j;
            }
            if (j == arg.size()) {
                cmd.append(backslashes * 2, L'\\');
                break;
            }
            if (arg[j] == L'"') {
                cmd.append(backslashes * 2 + 1, L'\\');
                cmd.push_back(L'"');
            } else {
                cmd.append(backslashes, L'\\');
                cmd.push_back(arg[j]);
            }
        }
        cmd.push_back(L'"');
    }
    return cmd;
}
#else
using SocketHandle = int;
inline constexpr SocketHandle kInvalidSocket = -1;

inline void ensure_wsa() {}

inline void close_socket(SocketHandle s) {
    if (s >= 0) {
        ::close(s);
    }
}

inline void shutdown_socket(SocketHandle s) {
    if (s >= 0) {
        ::shutdown(s, SHUT_RDWR);
    }
}

inline std::string get_env(const char* name) {
    const char* val = std::getenv(name);
    return val ? std::string(val) : std::string();
}

inline std::filesystem::path to_path(std::string_view s) {
    return std::filesystem::path(s);
}

inline bool read_file_shared(const std::filesystem::path& p, std::string& out) {
    out.clear();
    std::ifstream ifs(p);
    if (!ifs) return false;
    out.assign((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
    return !out.empty();
}
#endif

inline bool set_nonblocking(SocketHandle s, bool nb) {
#ifdef _WIN32
    u_long mode = nb ? 1 : 0;
    return ioctlsocket(s, FIONBIO, &mode) == 0;
#else
    int flags = fcntl(s, F_GETFL, 0);
    if (flags < 0) return false;
    return fcntl(s, F_SETFL, nb ? (flags | O_NONBLOCK) : (flags & ~O_NONBLOCK)) == 0;
#endif
}

inline bool is_would_block() {
#ifdef _WIN32
    int e = WSAGetLastError();
    return e == WSAEWOULDBLOCK || e == WSAEINPROGRESS;
#else
    return errno == EINPROGRESS || errno == EWOULDBLOCK || errno == EAGAIN;
#endif
}

inline SocketHandle connect_tcp_loopback(const std::string& host, int port, int timeout_ms) {
    ensure_wsa();
    std::string clean_host = host;
    if (clean_host.size() >= 2 && clean_host.front() == '[' && clean_host.back() == ']') {
        clean_host = clean_host.substr(1, clean_host.size() - 2);
    }
    std::string port_str = std::to_string(port);

    struct addrinfo hints {};
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;

    struct addrinfo* res = nullptr;
    if (getaddrinfo(clean_host.c_str(), port_str.c_str(), &hints, &res) != 0 || !res) {
        return kInvalidSocket;
    }

    SocketHandle connected = kInvalidSocket;
    for (struct addrinfo* p = res; p != nullptr; p = p->ai_next) {
        SocketHandle s = ::socket(p->ai_family, p->ai_socktype, p->ai_protocol);
        if (s == kInvalidSocket) continue;

        set_nonblocking(s, true);
        int rc = ::connect(s, p->ai_addr, static_cast<int>(p->ai_addrlen));
        if (rc == 0) {
            set_nonblocking(s, false);
            connected = s;
            break;
        }
        if (is_would_block()) {
            fd_set wfds;
            fd_set efds;
            FD_ZERO(&wfds);
            FD_ZERO(&efds);
            FD_SET(s, &wfds);
            FD_SET(s, &efds);
            struct timeval tv {};
            tv.tv_sec = timeout_ms / 1000;
            tv.tv_usec = (timeout_ms % 1000) * 1000;
#ifdef _WIN32
            int sel = ::select(0, nullptr, &wfds, &efds, &tv);
#else
            int sel = ::select(s + 1, nullptr, &wfds, &efds, &tv);
#endif
            if (sel > 0 && FD_ISSET(s, &wfds) && !FD_ISSET(s, &efds)) {
                int so_err = 0;
                socklen_t len = sizeof(so_err);
                if (getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&so_err), &len) == 0 &&
                    so_err == 0) {
                    set_nonblocking(s, false);
                    connected = s;
                    break;
                }
            }
        }
        close_socket(s);
    }
    freeaddrinfo(res);

    if (connected != kInvalidSocket) {
        int one = 1;
        setsockopt(connected, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&one), sizeof(one));
    }
    return connected;
}

inline std::string base64_encode(const uint8_t* data, size_t len) {
    static constexpr char kTab[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve(((len + 2) / 3) * 4);
    for (size_t i = 0; i < len; i += 3) {
        uint32_t b0 = data[i];
        uint32_t b1 = (i + 1 < len) ? data[i + 1] : 0;
        uint32_t b2 = (i + 2 < len) ? data[i + 2] : 0;
        uint32_t triple = (b0 << 16) | (b1 << 8) | b2;
        out.push_back(kTab[(triple >> 18) & 0x3F]);
        out.push_back(kTab[(triple >> 12) & 0x3F]);
        out.push_back((i + 1 < len) ? kTab[(triple >> 6) & 0x3F] : '=');
        out.push_back((i + 2 < len) ? kTab[triple & 0x3F] : '=');
    }
    return out;
}

inline void fill_random_bytes(uint8_t* dst, size_t len) {
    std::random_device rd;
    std::mt19937 gen(rd());
    std::uniform_int_distribution<unsigned int> dist(0, 255);
    for (size_t i = 0; i < len; ++i) {
        dst[i] = static_cast<uint8_t>(dist(gen));
    }
}

inline bool send_all_sock(SocketHandle s, const char* data, size_t len) {
    size_t sent = 0;
    while (sent < len) {
        int chunk = static_cast<int>(std::min<size_t>(len - sent, 65536));
        int n = ::send(s, data + sent, chunk, 0);
        if (n <= 0) {
#ifndef _WIN32
            if (n < 0 && errno == EINTR) continue;
#endif
            return false;
        }
        sent += static_cast<size_t>(n);
    }
    return true;
}

}  // namespace ws_detail

inline bool is_loopback_host(std::string_view host) {
    std::string h = ws_detail::to_lower_ascii(host);
    return h == "127.0.0.1" || h == "localhost" || h == "::1" || h == "[::1]";
}

inline bool parse_ws_url(std::string_view url, std::string& host, int& port, std::string& path) {
    std::string s(url);
    bool is_http = false;
    std::string rest;
    if (s.rfind("ws://", 0) == 0) {
        rest = s.substr(5);
    } else if (s.rfind("http://", 0) == 0) {
        is_http = true;
        rest = s.substr(7);
    } else {
        return false;
    }

    size_t slash = rest.find('/');
    std::string authority = (slash == std::string::npos) ? rest : rest.substr(0, slash);
    path = (slash == std::string::npos) ? "/ws" : rest.substr(slash);
    if (is_http && (path.empty() || path == "/")) {
        path = "/ws";
    }
    if (authority.empty()) return false;

    if (authority.front() == '[') {
        size_t rb = authority.find(']');
        if (rb == std::string::npos) return false;
        host = authority.substr(0, rb + 1);
        std::string tail = authority.substr(rb + 1);
        if (!tail.empty()) {
            if (tail[0] != ':') return false;
            try {
                port = std::stoi(tail.substr(1));
            } catch (...) {
                return false;
            }
        } else {
            port = 80;
        }
    } else {
        size_t colon = authority.rfind(':');
        if (colon != std::string::npos) {
            host = authority.substr(0, colon);
            try {
                port = std::stoi(authority.substr(colon + 1));
            } catch (...) {
                return false;
            }
        } else {
            host = authority;
            port = 80;
        }
    }
    return port > 0 && port <= 65535 && is_loopback_host(host);
}

inline bool http_get_health(const std::string& host, int port, int timeout_ms = 600) {
    if (!is_loopback_host(host) || port <= 0) return false;
    ws_detail::SocketHandle s = ws_detail::connect_tcp_loopback(host, port, timeout_ms);
    if (s == ws_detail::kInvalidSocket) return false;

#ifdef _WIN32
    DWORD rcv_to = static_cast<DWORD>(timeout_ms);
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&rcv_to), sizeof(rcv_to));
#else
    struct timeval tv {};
    tv.tv_sec = timeout_ms / 1000;
    tv.tv_usec = (timeout_ms % 1000) * 1000;
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
#endif

    std::string req = "GET /health HTTP/1.1\r\nHost: " + host + ":" + std::to_string(port) +
                      "\r\nConnection: close\r\n\r\n";
    bool ok = ws_detail::send_all_sock(s, req.data(), req.size());
    std::string resp;
    if (ok) {
        char buf[2048];
        while (resp.size() < 16384) {
            int n = ::recv(s, buf, sizeof(buf), 0);
            if (n <= 0) break;
            resp.append(buf, static_cast<size_t>(n));
        }
    }
    ws_detail::close_socket(s);
    if (!ok || resp.empty()) return false;

    size_t hdr_end = resp.find("\r\n\r\n");
    if (hdr_end == std::string::npos) return false;
    std::string status_line = resp.substr(0, resp.find("\r\n"));
    if (status_line.find("200") == std::string::npos) return false;
    std::string body = resp.substr(hdr_end + 4);
    try {
        json::Value j = json::parse(body);
        return j.is_object() && j.get_string("status", "") == "ok";
    } catch (...) {
        return false;
    }
}

inline bool discover_shared_server(SharedServerInfo& out) {
    std::string tobi_home = ws_detail::get_env("TOBI_HOME");
    if (tobi_home.empty()) {
        std::string home = ws_detail::get_env("USERPROFILE");
        if (home.empty()) home = ws_detail::get_env("HOME");
        if (home.empty()) return false;
        tobi_home = home + "/.tobi";
    }
    std::filesystem::path p = ws_detail::to_path(tobi_home) / "run" / "server.json";
    std::string raw;
    if (!ws_detail::read_file_shared(p, raw)) return false;

    json::Value info;
    try {
        info = json::parse(raw);
    } catch (...) {
        return false;
    }
    if (!info.is_object()) return false;

    SharedServerInfo cand;
    cand.url = info.get_string("url", "");
    cand.host = info.get_string("host", "");
    cand.port = static_cast<int>(info.get_int("port", 0));
    cand.token = info.get_string("token", "");
    cand.pid = info.get_int("pid", 0);

    if (!cand.url.empty()) {
        std::string path_unused;
        if (!parse_ws_url(cand.url, cand.host, cand.port, path_unused)) {
            return false;
        }
    } else if (!is_loopback_host(cand.host) || cand.port <= 0) {
        return false;
    }

    if (!http_get_health(cand.host, cand.port, 600)) {
        return false;
    }
    out = std::move(cand);
    return true;
}

inline bool ensure_shared_server(const std::vector<std::string>& base_server_argv,
                                 const std::string& cwd,
                                 SharedServerInfo& out,
                                 int timeout_ms = 8000) {
    if (discover_shared_server(out)) {
        return true;
    }
    if (base_server_argv.empty()) return false;

    std::vector<std::string> argv;
    for (const auto& a : base_server_argv) {
        if (a == "--stdio" || a == "--stdio-rpc") continue;
        argv.push_back(a);
    }
    argv.push_back("--host");
    argv.push_back("127.0.0.1");
    argv.push_back("--port");
    argv.push_back("0");

#ifdef _WIN32
    // On Windows, launching console-subsystem tobi-app-server.exe / python.exe
    // detached under Windows Terminal opens a visible console window. Prefer
    // sibling GUI-subsystem pythonw.exe so the shared daemon starts windowlessly.
    if (!argv.empty()) {
        std::filesystem::path exe_path = ws_detail::to_path(argv[0]);
        std::string fname =
            ws_detail::to_lower_ascii(ws_detail::wide_to_utf8(exe_path.filename().native()));
        if (fname == "tobi-app-server.exe" || fname == "python.exe") {
            std::filesystem::path pythonw = exe_path.parent_path() / L"pythonw.exe";
            std::error_code ec;
            if (std::filesystem::is_regular_file(pythonw, ec)) {
                argv = {
                    ws_detail::wide_to_utf8(pythonw.native()),
                    "-m",
                    "tobi_harness.app_server",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "0",
                };
            }
        }
    }

    SECURITY_ATTRIBUTES sa{};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;
    HANDLE nul_in = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    HANDLE nul_out = CreateFileW(L"NUL", GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                 &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);

    PROCESS_INFORMATION pi{};
    std::wstring cmdline = ws_detail::build_cmdline(argv);
    std::wstring wcwd = ws_detail::utf8_to_wide(cwd);
    const wchar_t* cwd_ptr = wcwd.empty() ? nullptr : wcwd.c_str();
    DWORD base_flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP;
    BOOL ok = FALSE;

    // Limit handle inheritance strictly to {nul_in, nul_out} so detached server
    // never holds onto parent PowerShell/terminal pipes.
    HANDLE inherit_list[2]{};
    DWORD inherit_count = 0;
    if (nul_in != INVALID_HANDLE_VALUE) inherit_list[inherit_count++] = nul_in;
    if (nul_out != INVALID_HANDLE_VALUE) inherit_list[inherit_count++] = nul_out;

    SIZE_T attr_size = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &attr_size);
    std::vector<uint8_t> attr_buf(attr_size);
    LPPROC_THREAD_ATTRIBUTE_LIST attr_list =
        attr_size > 0 ? reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(attr_buf.data()) : nullptr;
    if (attr_list && inherit_count > 0 &&
        InitializeProcThreadAttributeList(attr_list, 1, 0, &attr_size) &&
        UpdateProcThreadAttribute(attr_list, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                  inherit_list, inherit_count * sizeof(HANDLE), nullptr, nullptr)) {
        STARTUPINFOEXW siex{};
        siex.StartupInfo.cb = sizeof(siex);
        siex.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        siex.StartupInfo.hStdInput = nul_in;
        siex.StartupInfo.hStdOutput = nul_out;
        siex.StartupInfo.hStdError = nul_out;
        siex.lpAttributeList = attr_list;
        ok = CreateProcessW(nullptr, cmdline.data(), nullptr, nullptr, TRUE,
                            base_flags | EXTENDED_STARTUPINFO_PRESENT,
                            nullptr, cwd_ptr, &siex.StartupInfo, &pi);
        DeleteProcThreadAttributeList(attr_list);
    } else {
        STARTUPINFOW si{};
        si.cb = sizeof(si);
        ok = CreateProcessW(nullptr, cmdline.data(), nullptr, nullptr, FALSE,
                            base_flags, nullptr, cwd_ptr, &si, &pi);
    }
    if (nul_in != INVALID_HANDLE_VALUE) CloseHandle(nul_in);
    if (nul_out != INVALID_HANDLE_VALUE) CloseHandle(nul_out);
    if (!ok) return false;
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
#else
    pid_t pid = fork();
    if (pid < 0) return false;
    if (pid == 0) {
        setsid();
        int devnull_r = open("/dev/null", O_RDONLY);
        int devnull_w = open("/dev/null", O_WRONLY);
        if (devnull_r >= 0) {
            dup2(devnull_r, STDIN_FILENO);
            ::close(devnull_r);
        }
        if (devnull_w >= 0) {
            dup2(devnull_w, STDOUT_FILENO);
            dup2(devnull_w, STDERR_FILENO);
            ::close(devnull_w);
        }
        if (!cwd.empty()) {
            if (chdir(cwd.c_str()) != 0) _exit(127);
        }
        std::vector<char*> c_argv;
        c_argv.reserve(argv.size() + 1);
        for (const auto& s : argv) c_argv.push_back(const_cast<char*>(s.c_str()));
        c_argv.push_back(nullptr);
        execvp(c_argv[0], c_argv.data());
        _exit(127);
    }
#endif

    auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
    while (std::chrono::steady_clock::now() < deadline) {
        if (discover_shared_server(out)) {
            return true;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(80));
    }
    return false;
}

class WsConnection {
public:
    WsConnection() = default;
    ~WsConnection() { close(); }

    WsConnection(const WsConnection&) = delete;
    WsConnection& operator=(const WsConnection&) = delete;

    void connect(const std::string& host,
                 int port,
                 const std::string& path = "/ws",
                 const std::string& token = "",
                 int timeout_ms = 5000) {
        if (!is_loopback_host(host)) {
            throw std::runtime_error("Refusing non-loopback WebSocket host: " + host);
        }
        ws_detail::SocketHandle s = ws_detail::connect_tcp_loopback(host, port, timeout_ms);
        if (s == ws_detail::kInvalidSocket) {
            throw std::runtime_error("WebSocket TCP connect failed to " + host + ":" +
                                     std::to_string(port));
        }

        uint8_t key_raw[16];
        ws_detail::fill_random_bytes(key_raw, sizeof(key_raw));
        std::string key_b64 = ws_detail::base64_encode(key_raw, sizeof(key_raw));

        std::string req_path = path.empty() ? "/ws" : path;
        std::string req = "GET " + req_path + " HTTP/1.1\r\n" +
                          "Host: " + host + ":" + std::to_string(port) + "\r\n" +
                          "Upgrade: websocket\r\n" +
                          "Connection: Upgrade\r\n" +
                          "Sec-WebSocket-Key: " + key_b64 + "\r\n" +
                          "Sec-WebSocket-Version: 13\r\n";
        if (!token.empty()) {
            req += "Authorization: Bearer " + token + "\r\n";
        }
        req += "\r\n";

        if (!ws_detail::send_all_sock(s, req.data(), req.size())) {
            ws_detail::close_socket(s);
            throw std::runtime_error("Failed sending WebSocket upgrade handshake");
        }

        std::string hs_buf;
        size_t hdr_end = std::string::npos;
        char chunk[2048];
        while (hs_buf.size() < 16384) {
            int n = ::recv(s, chunk, sizeof(chunk), 0);
            if (n <= 0) {
                ws_detail::close_socket(s);
                throw std::runtime_error("WebSocket handshake EOF before HTTP 101");
            }
            hs_buf.append(chunk, static_cast<size_t>(n));
            hdr_end = hs_buf.find("\r\n\r\n");
            if (hdr_end != std::string::npos) break;
        }
        if (hdr_end == std::string::npos) {
            ws_detail::close_socket(s);
            throw std::runtime_error("WebSocket handshake headers too large");
        }
        std::string status_line = hs_buf.substr(0, hs_buf.find("\r\n"));
        if (status_line.find(" 101 ") == std::string::npos) {
            ws_detail::close_socket(s);
            throw std::runtime_error("WebSocket upgrade rejected: " + status_line);
        }

        // Preserve any frame bytes that arrived immediately after \r\n\r\n.
        rx_buf_ = hs_buf.substr(hdr_end + 4);
        rx_pos_ = 0;
        sock_ = s;
        closed_.store(false);
    }

    void send_text(std::string_view payload) {
        send_frame(0x1, payload);
    }

    bool read_message(std::string& out) {
        out.clear();
        std::string parts;
        while (!closed_.load()) {
            uint8_t b0 = 0;
            uint8_t b1 = 0;
            uint8_t hdr[2]{};
            if (!read_exact(hdr, 2)) return false;
            b0 = hdr[0];
            b1 = hdr[1];

            bool fin = (b0 & 0x80) != 0;
            uint8_t opcode = static_cast<uint8_t>(b0 & 0x0F);
            bool masked = (b1 & 0x80) != 0;
            uint64_t len = static_cast<uint64_t>(b1 & 0x7F);

            if (len == 126) {
                uint8_t ext[2]{};
                if (!read_exact(ext, 2)) return false;
                len = (static_cast<uint64_t>(ext[0]) << 8) | static_cast<uint64_t>(ext[1]);
            } else if (len == 127) {
                uint8_t ext[8]{};
                if (!read_exact(ext, 8)) return false;
                len = 0;
                for (int i = 0; i < 8; ++i) {
                    len = (len << 8) | static_cast<uint64_t>(ext[i]);
                }
            }
            if (len > 64ULL * 1024ULL * 1024ULL) {
                return false;
            }

            uint8_t mask[4]{};
            if (masked && !read_exact(mask, 4)) return false;

            std::string payload(static_cast<size_t>(len), '\0');
            if (len > 0 && !read_exact(payload.data(), static_cast<size_t>(len))) {
                return false;
            }
            if (masked && len > 0) {
                for (size_t i = 0; i < payload.size(); ++i) {
                    payload[i] = static_cast<char>(
                        static_cast<uint8_t>(payload[i]) ^ mask[i & 3]);
                }
            }

            if (opcode == 0x8) {  // CLOSE
                return false;
            }
            if (opcode == 0x9) {  // PING -> PONG
                try {
                    send_frame(0xA, payload);
                } catch (...) {
                }
                continue;
            }
            if (opcode == 0xA) {  // PONG
                continue;
            }
            if (opcode == 0x1 || opcode == 0x2 || opcode == 0x0) {
                parts.append(payload);
            } else {
                continue;
            }
            if (fin) {
                out = std::move(parts);
                return true;
            }
        }
        return false;
    }

    void close() {
        bool was = closed_.exchange(true);
        ws_detail::SocketHandle s = ws_detail::kInvalidSocket;
        {
            std::lock_guard<std::mutex> lk(write_mu_);
            if (!was && sock_ != ws_detail::kInvalidSocket) {
                try {
                    std::string frame = build_masked_frame(0x8, "");
                    ws_detail::send_all_sock(sock_, frame.data(), frame.size());
                } catch (...) {
                }
            }
            s = sock_;
            sock_ = ws_detail::kInvalidSocket;
        }
        if (s != ws_detail::kInvalidSocket) {
            ws_detail::shutdown_socket(s);
            ws_detail::close_socket(s);
        }
    }

private:
    ws_detail::SocketHandle sock_ = ws_detail::kInvalidSocket;
    std::atomic<bool> closed_{true};
    std::mutex write_mu_;
    std::string rx_buf_;
    size_t rx_pos_ = 0;

    static std::string build_masked_frame(uint8_t opcode, std::string_view payload) {
        size_t len = payload.size();
        std::string frame;
        frame.reserve(len + 14);
        frame.push_back(static_cast<char>(0x80 | (opcode & 0x0F)));
        if (len < 126) {
            frame.push_back(static_cast<char>(0x80 | static_cast<uint8_t>(len)));
        } else if (len < 65536) {
            frame.push_back(static_cast<char>(0x80 | 126));
            frame.push_back(static_cast<char>((len >> 8) & 0xFF));
            frame.push_back(static_cast<char>(len & 0xFF));
        } else {
            frame.push_back(static_cast<char>(0x80 | 127));
            uint64_t l64 = static_cast<uint64_t>(len);
            for (int shift = 56; shift >= 0; shift -= 8) {
                frame.push_back(static_cast<char>((l64 >> shift) & 0xFF));
            }
        }
        uint8_t mask[4]{};
        ws_detail::fill_random_bytes(mask, sizeof(mask));
        for (int i = 0; i < 4; ++i) frame.push_back(static_cast<char>(mask[i]));
        for (size_t i = 0; i < len; ++i) {
            frame.push_back(static_cast<char>(
                static_cast<uint8_t>(payload[i]) ^ mask[i & 3]));
        }
        return frame;
    }

    void send_frame(uint8_t opcode, std::string_view payload) {
        std::string frame = build_masked_frame(opcode, payload);
        std::lock_guard<std::mutex> lk(write_mu_);
        if (closed_.load() || sock_ == ws_detail::kInvalidSocket) {
            throw std::runtime_error("WebSocket connection is closed");
        }
        if (!ws_detail::send_all_sock(sock_, frame.data(), frame.size())) {
            throw std::runtime_error("WebSocket send failed");
        }
    }

    bool read_exact(void* dst, size_t n) {
        uint8_t* out = static_cast<uint8_t*>(dst);
        size_t got = 0;
        if (rx_pos_ < rx_buf_.size()) {
            size_t avail = rx_buf_.size() - rx_pos_;
            size_t take = std::min(avail, n);
            std::memcpy(out, rx_buf_.data() + rx_pos_, take);
            rx_pos_ += take;
            got += take;
            if (rx_pos_ >= rx_buf_.size()) {
                rx_buf_.clear();
                rx_pos_ = 0;
            }
        }
        while (got < n) {
            if (closed_.load() || sock_ == ws_detail::kInvalidSocket) return false;
            int chunk = ::recv(sock_, reinterpret_cast<char*>(out + got),
                               static_cast<int>(n - got), 0);
            if (chunk <= 0) {
#ifndef _WIN32
                if (chunk < 0 && errno == EINTR) continue;
#endif
                return false;
            }
            got += static_cast<size_t>(chunk);
        }
        return true;
    }
};

}  // namespace tobi::rpc
