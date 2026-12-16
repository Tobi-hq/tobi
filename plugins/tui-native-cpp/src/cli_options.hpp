// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// CLI argument parsing, path formatting, and startup theme discovery.

#pragma once

#include "rpc_client.hpp"
#include "themes.hpp"

#include <cctype>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>
#include <vector>

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <windows.h>
#else
#  include <limits.h>
#  include <unistd.h>
#endif

namespace tobi::app {

inline constexpr const char* kVersion = "0.1.0";
inline constexpr const char* kFrontendId = "native-cpp";
inline constexpr const char* kClientId = "tobi-tui-native";

struct CliOptions {
    bool show_version = false;
    bool show_probe = false;
    bool show_help = false;
    bool continue_session = false;
    bool has_since_seq = false;
    int64_t since_seq = 0;
    std::string workspace;
    std::string thread_id;
    std::string mode = "auto";  // fullscreen | inline | auto
    bool has_prompt = false;
    std::string prompt;
    std::string server_cmd;
    bool force_stdio = false;
    bool isolated = false;
    std::string ws_url;
    std::string ws_token;
};

inline std::string get_cwd_utf8() {
#ifdef _WIN32
    DWORD need = GetCurrentDirectoryW(0, nullptr);
    if (need == 0) return ".";
    std::wstring buf(need, L'\0');
    DWORD got = GetCurrentDirectoryW(need, buf.data());
    if (got == 0 || got >= need) return ".";
    buf.resize(got);
    int ulen = WideCharToMultiByte(CP_UTF8, 0, buf.data(), static_cast<int>(buf.size()),
                                   nullptr, 0, nullptr, nullptr);
    if (ulen <= 0) return ".";
    std::string out(static_cast<size_t>(ulen), '\0');
    WideCharToMultiByte(CP_UTF8, 0, buf.data(), static_cast<int>(buf.size()),
                        out.data(), ulen, nullptr, nullptr);
    return out;
#else
    char buf[PATH_MAX];
    if (getcwd(buf, sizeof(buf)) != nullptr) {
        return std::string(buf);
    }
    return ".";
#endif
}

inline void print_usage() {
    std::cout << "tobi-tui-native " << kVersion << "\n"
              << "Usage: tobi-tui-native [OPTIONS]\n\n"
              << "Options:\n"
              << "  --version               Print version and exit\n"
              << "  --probe                 Print JSON frontend capability probe and exit\n"
              << "  --workspace <dir>       Workspace root directory\n"
              << "  --thread <id>           Attach to an existing thread ID\n"
              << "  --continue              Continue the most recent workspace thread\n"
              << "  --since-seq <n>         Replay events after sequence ID <n>\n"
              << "  --mode <mode>           UI mode: fullscreen | inline | auto (default: auto)\n"
              << "  --prompt <text>         Initial prompt to execute on startup\n"
              << "  --server-cmd <cmd>      Command to launch tobi-app-server --stdio\n"
              << "  --stdio                 Force private stdio child server\n"
              << "  --isolated              Do not attach to the shared local server\n"
              << "  --ws-url <url>          Attach to a running loopback WebSocket server\n"
              << "  --ws-token <token>      Bearer token for --ws-url\n"
              << "  -h, --help              Show this help message\n";
}

inline bool parse_args(int argc, char** argv, CliOptions& opts, std::string& err) {
    auto take_val = [&](int& i, std::string_view flag, std::string& out) -> bool {
        if (i + 1 >= argc) {
            err = "Missing value for " + std::string(flag);
            return false;
        }
        out = argv[++i];
        return true;
    };

    for (int i = 1; i < argc; ++i) {
        std::string_view arg = argv[i];
        std::string key(arg);
        std::string inline_val;
        bool has_eq = false;
        size_t eq = arg.find('=');
        if (eq != std::string_view::npos && arg.rfind("--", 0) == 0) {
            key = std::string(arg.substr(0, eq));
            inline_val = std::string(arg.substr(eq + 1));
            has_eq = true;
        }

        if (key == "--version") {
            opts.show_version = true;
        } else if (key == "--probe") {
            opts.show_probe = true;
        } else if (key == "-h" || key == "--help") {
            opts.show_help = true;
        } else if (key == "--continue" || key == "-c") {
            opts.continue_session = true;
        } else if (key == "--workspace") {
            if (has_eq) opts.workspace = inline_val;
            else if (!take_val(i, key, opts.workspace)) return false;
        } else if (key == "--thread") {
            if (has_eq) opts.thread_id = inline_val;
            else if (!take_val(i, key, opts.thread_id)) return false;
        } else if (key == "--mode") {
            if (has_eq) opts.mode = inline_val;
            else if (!take_val(i, key, opts.mode)) return false;
            if (opts.mode != "fullscreen" && opts.mode != "inline" && opts.mode != "auto") {
                err = "Invalid --mode '" + opts.mode + "' (expected fullscreen, inline, or auto)";
                return false;
            }
        } else if (key == "--prompt" || key == "-p") {
            opts.has_prompt = true;
            if (has_eq) opts.prompt = inline_val;
            else if (!take_val(i, key, opts.prompt)) return false;
        } else if (key == "--server-cmd") {
            if (has_eq) opts.server_cmd = inline_val;
            else if (!take_val(i, key, opts.server_cmd)) return false;
        } else if (key == "--stdio" || key == "--stdio-rpc") {
            opts.force_stdio = true;
        } else if (key == "--isolated") {
            opts.isolated = true;
        } else if (key == "--ws-url") {
            if (has_eq) opts.ws_url = inline_val;
            else if (!take_val(i, key, opts.ws_url)) return false;
        } else if (key == "--ws-token") {
            if (has_eq) opts.ws_token = inline_val;
            else if (!take_val(i, key, opts.ws_token)) return false;
        } else if (key == "--since-seq") {
            std::string raw;
            if (has_eq) raw = inline_val;
            else if (!take_val(i, key, raw)) return false;
            try {
                size_t idx = 0;
                opts.since_seq = std::stoll(raw, &idx, 10);
                if (idx != raw.size() || opts.since_seq < 0) {
                    err = "Invalid --since-seq value: " + raw;
                    return false;
                }
                opts.has_since_seq = true;
            } catch (...) {
                err = "Invalid --since-seq value: " + raw;
                return false;
            }
        } else {
            err = "Unknown argument: " + std::string(arg);
            return false;
        }
    }
    return true;
}

inline std::string trim_copy(std::string_view sv) {
    size_t a = 0;
    while (a < sv.size() && (sv[a] == ' ' || sv[a] == '\t' || sv[a] == '\r' || sv[a] == '\n')) {
        ++a;
    }
    size_t b = sv.size();
    while (b > a && (sv[b - 1] == ' ' || sv[b - 1] == '\t' || sv[b - 1] == '\r' || sv[b - 1] == '\n')) {
        --b;
    }
    return std::string(sv.substr(a, b - a));
}

inline std::string short_ws_path(std::string_view workspace) {
    if (workspace.empty()) return ".";
    std::string norm(workspace);
    for (char& ch : norm) {
        if (ch == '\\') ch = '/';
    }
    while (norm.size() > 1 && norm.back() == '/') {
        if (norm.size() == 3 && norm[1] == ':') break;
        norm.pop_back();
    }

    std::string home = tobi::rpc::get_env_utf8("USERPROFILE");
    if (home.empty()) home = tobi::rpc::get_env_utf8("HOME");
    if (!home.empty()) {
        for (char& ch : home) {
            if (ch == '\\') ch = '/';
        }
        while (home.size() > 1 && home.back() == '/') {
            home.pop_back();
        }
        auto iequals = [](std::string_view a, std::string_view b) {
            if (a.size() != b.size()) return false;
            for (size_t i = 0; i < a.size(); ++i) {
                char ca = static_cast<char>(std::tolower(static_cast<unsigned char>(a[i])));
                char cb = static_cast<char>(std::tolower(static_cast<unsigned char>(b[i])));
                if (ca != cb) return false;
            }
            return true;
        };
#ifdef _WIN32
        bool match = norm.size() >= home.size() && iequals(std::string_view(norm).substr(0, home.size()), home);
#else
        bool match = norm.size() >= home.size() && std::string_view(norm).substr(0, home.size()) == home;
#endif
        if (match) {
            if (norm.size() == home.size()) return "~";
            if (norm[home.size()] == '/') {
                return "~" + norm.substr(home.size());
            }
        }
    }
    return norm;
}

inline std::string load_saved_theme_from_config(std::string_view workspace) {
    std::vector<std::string> cands;
    if (!workspace.empty()) {
        cands.push_back(std::string(workspace) + "/.tobi/config.toml");
    }
    std::string tobi_home = tobi::rpc::get_env_utf8("TOBI_HOME");
    if (tobi_home.empty()) {
        std::string home = tobi::rpc::get_env_utf8("USERPROFILE");
        if (home.empty()) home = tobi::rpc::get_env_utf8("HOME");
        if (!home.empty()) tobi_home = home + "/.tobi";
    }
    if (!tobi_home.empty()) {
        cands.push_back(tobi_home + "/config.toml");
    }
    for (const auto& path : cands) {
        std::ifstream ifs(tobi::rpc::utf8_to_path(path));
        if (!ifs) continue;
        std::string line;
        bool in_root_or_tui = true;
        while (std::getline(ifs, line)) {
            std::string t = trim_copy(line);
            if (t.empty() || t[0] == '#') continue;
            if (t[0] == '[') {
                in_root_or_tui = (t == "[tui]");
                continue;
            }
            if (!in_root_or_tui) continue;
            auto eq = t.find('=');
            if (eq == std::string::npos) continue;
            std::string k = trim_copy(std::string_view(t).substr(0, eq));
            if (k == "theme") {
                std::string v = trim_copy(std::string_view(t).substr(eq + 1));
                if (v.size() >= 2 && ((v.front() == '"' && v.back() == '"') ||
                                      (v.front() == '\'' && v.back() == '\''))) {
                    v = v.substr(1, v.size() - 2);
                }
                if (tobi::ui::has_theme(v)) {
                    return v;
                }
            }
        }
    }
    return "default";
}

}  // namespace tobi::app
