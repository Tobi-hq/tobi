// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0

#include "server_discovery.hpp"

#include "json.hpp"

#include <cstdlib>
#include <unordered_set>
#include <utility>

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <windows.h>
#else
#  if defined(__APPLE__)
#    include <mach-o/dyld.h>
#  endif
#  include <unistd.h>
#endif

namespace tobi::rpc {

std::vector<std::string> split_command_line(std::string_view cmd) {
    std::vector<std::string> out;
    std::string cur;
    bool in_arg = false;
    bool in_single = false;
    bool in_double = false;

    for (size_t i = 0; i < cmd.size(); ++i) {
        char c = cmd[i];
        if (in_single) {
            if (c == '\'') {
                in_single = false;
            } else {
                cur.push_back(c);
            }
            in_arg = true;
            continue;
        }
        if (in_double) {
            if (c == '"') {
                in_double = false;
            } else if (c == '\\' && i + 1 < cmd.size() && (cmd[i + 1] == '"' || cmd[i + 1] == '\\')) {
                cur.push_back(cmd[++i]);
            } else {
                cur.push_back(c);
            }
            in_arg = true;
            continue;
        }
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') {
            if (in_arg) {
                out.push_back(std::move(cur));
                cur.clear();
                in_arg = false;
            }
            continue;
        }
        in_arg = true;
        if (c == '\'') {
            in_single = true;
        } else if (c == '"') {
            in_double = true;
        } else {
            cur.push_back(c);
        }
    }
    if (in_arg) {
        out.push_back(std::move(cur));
    }
    return out;
}

#ifdef _WIN32
std::wstring utf8_to_wide(std::string_view s) {
    if (s.empty()) return L"";
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    if (n <= 0) return L"";
    std::wstring out(static_cast<size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), out.data(), n);
    return out;
}

std::string wide_to_utf8(std::wstring_view ws) {
    if (ws.empty()) return "";
    int n = WideCharToMultiByte(CP_UTF8, 0, ws.data(), static_cast<int>(ws.size()),
                                nullptr, 0, nullptr, nullptr);
    if (n <= 0) return "";
    std::string out(static_cast<size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, ws.data(), static_cast<int>(ws.size()),
                        out.data(), n, nullptr, nullptr);
    return out;
}
#endif

std::string get_env_utf8(const char* name) {
#ifdef _WIN32
    std::wstring wname = utf8_to_wide(name);
    DWORD need = GetEnvironmentVariableW(wname.c_str(), nullptr, 0);
    if (need == 0) return "";
    std::wstring wval(need, L'\0');
    DWORD got = GetEnvironmentVariableW(wname.c_str(), wval.data(), need);
    if (got == 0 || got >= need) return "";
    wval.resize(got);
    return wide_to_utf8(wval);
#else
    const char* val = std::getenv(name);
    return val ? std::string(val) : std::string();
#endif
}

void set_env_utf8(const char* name, std::string_view val) {
#ifdef _WIN32
    SetEnvironmentVariableW(utf8_to_wide(name).c_str(), utf8_to_wide(val).c_str());
#else
    setenv(name, std::string(val).c_str(), 1);
#endif
}

std::filesystem::path utf8_to_path(std::string_view s) {
#ifdef _WIN32
    return std::filesystem::path(utf8_to_wide(s));
#else
    return std::filesystem::path(s);
#endif
}

std::string path_to_utf8(const std::filesystem::path& p) {
#ifdef _WIN32
    return wide_to_utf8(p.native());
#else
    return p.string();
#endif
}

std::filesystem::path get_executable_dir() {
    std::error_code ec;
#ifdef _WIN32
    std::wstring buf(32768, L'\0');
    DWORD len = GetModuleFileNameW(nullptr, buf.data(), static_cast<DWORD>(buf.size()));
    if (len > 0 && len < buf.size()) {
        buf.resize(len);
        return std::filesystem::path(buf).parent_path();
    }
#elif defined(__APPLE__)
    uint32_t size = 0;
    _NSGetExecutablePath(nullptr, &size);
    if (size > 0) {
        std::string buf(size, '\0');
        if (_NSGetExecutablePath(buf.data(), &size) == 0) {
            auto p = std::filesystem::weakly_canonical(std::filesystem::path(buf.c_str()), ec);
            if (!ec && !p.empty()) return p.parent_path();
        }
    }
#else
    auto p = std::filesystem::read_symlink("/proc/self/exe", ec);
    if (!ec && !p.empty()) return p.parent_path();
#endif
    return {};
}

std::string find_on_path(std::string_view name, bool skip_windowsapps) {
#ifdef _WIN32
    std::wstring wname = utf8_to_wide(name);
    std::wstring buf(32768, L'\0');
    DWORD len = SearchPathW(nullptr, wname.c_str(), L".exe", static_cast<DWORD>(buf.size()),
                            buf.data(), nullptr);
    if (len == 0 || len >= buf.size()) return "";
    buf.resize(len);
    std::string found = wide_to_utf8(buf);
    if (skip_windowsapps && found.find("WindowsApps") != std::string::npos) {
        return "";
    }
    return found;
#else
    (void)skip_windowsapps;
    std::string path_env = get_env_utf8("PATH");
    if (path_env.empty()) return "";
    size_t pos = 0;
    while (pos <= path_env.size()) {
        size_t sep = path_env.find(':', pos);
        std::string dir = (sep == std::string::npos) ? path_env.substr(pos)
                                                     : path_env.substr(pos, sep - pos);
        if (!dir.empty()) {
            std::filesystem::path cand = std::filesystem::path(dir) / std::string(name);
            std::error_code ec;
            if (std::filesystem::is_regular_file(cand, ec) &&
                ::access(cand.c_str(), X_OK) == 0) {
                return cand.string();
            }
        }
        if (sep == std::string::npos) break;
        pos = sep + 1;
    }
    return "";
#endif
}

bool is_exec_file(const std::filesystem::path& p) {
    std::error_code ec;
    if (!std::filesystem::is_regular_file(p, ec)) return false;
#ifdef _WIN32
    return true;
#else
    return ::access(p.c_str(), X_OK) == 0;
#endif
}

std::vector<std::filesystem::path> collect_ancestor_roots(std::string_view workspace_dir) {
    std::vector<std::filesystem::path> starts;
    std::error_code ec;
    if (!workspace_dir.empty()) {
        auto abs_ws = std::filesystem::weakly_canonical(utf8_to_path(workspace_dir), ec);
        if (!ec && !abs_ws.empty()) starts.push_back(std::move(abs_ws));
    }
    auto cwd = std::filesystem::current_path(ec);
    if (!ec && !cwd.empty()) starts.push_back(std::move(cwd));
    auto exe_dir = get_executable_dir();
    if (!exe_dir.empty()) starts.push_back(std::move(exe_dir));

    std::vector<std::filesystem::path> dirs;
    std::unordered_set<std::string> seen;
    for (const auto& start : starts) {
        std::filesystem::path cur = start;
        for (int depth = 0; depth <= 6; ++depth) {
            std::string key = path_to_utf8(cur);
            if (seen.insert(key).second) {
                dirs.push_back(cur);
            }
            auto parent = cur.parent_path();
            if (parent.empty() || parent == cur) break;
            cur = std::move(parent);
        }
    }
    return dirs;
}

void maybe_prepend_repo_pythonpath(const std::vector<std::filesystem::path>& roots) {
    std::error_code ec;
    std::vector<std::string> additions;
    std::unordered_set<std::string> seen;
    constexpr const char* kPkgSrcs[] = {
        "packages/tobi-core/src",
        "packages/tobi-harness/src",
        "packages/tobi-plugin-sdk/src",
        "packages/tobi-cli/src",
    };

    for (const auto& root : roots) {
        if (!std::filesystem::is_directory(root / "packages" / "tobi-harness" / "src", ec)) {
            continue;
        }
        for (const char* rel : kPkgSrcs) {
            std::filesystem::path cand = root / rel;
            if (std::filesystem::is_directory(cand, ec)) {
                std::string utf8 = path_to_utf8(cand);
                if (seen.insert(utf8).second) {
                    additions.push_back(std::move(utf8));
                }
            }
        }
        break;
    }
    if (additions.empty()) return;

#ifdef _WIN32
    constexpr char kSep = ';';
#else
    constexpr char kSep = ':';
#endif
    std::string existing = get_env_utf8("PYTHONPATH");
    if (!existing.empty()) {
        size_t pos = 0;
        while (pos <= existing.size()) {
            size_t sep = existing.find(kSep, pos);
            std::string seg = (sep == std::string::npos) ? existing.substr(pos)
                                                         : existing.substr(pos, sep - pos);
            if (!seg.empty() && seen.insert(seg).second) {
                additions.push_back(std::move(seg));
            }
            if (sep == std::string::npos) break;
            pos = sep + 1;
        }
    }

    std::string combined;
    for (size_t i = 0; i < additions.size(); ++i) {
        if (i > 0) combined.push_back(kSep);
        combined += additions[i];
    }
    set_env_utf8("PYTHONPATH", combined);
}

std::vector<std::string> resolve_venv_dir(const std::filesystem::path& venv_root) {
#ifdef _WIN32
    std::filesystem::path server_exe = venv_root / "Scripts" / "tobi-app-server.exe";
    if (is_exec_file(server_exe)) {
        return {path_to_utf8(server_exe), "--stdio"};
    }
    std::filesystem::path py_exe = venv_root / "Scripts" / "python.exe";
    if (is_exec_file(py_exe)) {
        return {path_to_utf8(py_exe), "-m", "tobi_harness.app_server", "--stdio"};
    }
#else
    std::filesystem::path server_exe = venv_root / "bin" / "tobi-app-server";
    if (is_exec_file(server_exe)) {
        return {path_to_utf8(server_exe), "--stdio"};
    }
    for (const char* py_name : {"python", "python3"}) {
        std::filesystem::path py_exe = venv_root / "bin" / py_name;
        if (is_exec_file(py_exe)) {
            return {path_to_utf8(py_exe), "-m", "tobi_harness.app_server", "--stdio"};
        }
    }
#endif
    return {};
}

std::vector<std::string> resolve_server_argv(std::string_view cli_server_cmd,
                                             std::string_view workspace_dir) {
    if (!cli_server_cmd.empty()) {
        auto parsed = split_command_line(cli_server_cmd);
        if (!parsed.empty()) return parsed;
    }
    std::string env_argv = get_env_utf8("TOBI_SERVER_ARGV");
    if (!env_argv.empty()) {
        try {
            json::Value v = json::parse(env_argv);
            if (v.is_array() && !v.as_array().empty()) {
                std::vector<std::string> out;
                for (const auto& item : v.as_array()) {
                    if (item.is_string() && !item.as_string().empty()) {
                        out.push_back(item.as_string());
                    }
                }
                if (!out.empty()) return out;
            }
        } catch (...) {
            // Fall through to TOBI_SERVER_CMD / auto-discovery.
        }
    }
    std::string env_cmd = get_env_utf8("TOBI_SERVER_CMD");
    if (!env_cmd.empty()) {
        auto parsed = split_command_line(env_cmd);
        if (!parsed.empty()) return parsed;
    }

    auto roots = collect_ancestor_roots(workspace_dir);
    maybe_prepend_repo_pythonpath(roots);

    // (a) Check if tobi-app-server is already on PATH.
    std::string on_path = find_on_path("tobi-app-server");
    if (!on_path.empty()) {
        return {std::move(on_path), "--stdio"};
    }

    // (b) Check VIRTUAL_ENV.
    std::string venv_env = get_env_utf8("VIRTUAL_ENV");
    if (!venv_env.empty()) {
        auto found = resolve_venv_dir(utf8_to_path(venv_env));
        if (!found.empty()) return found;
    }

    // (c) Walk up to 6 ancestor directories from workspace/CWD/exe for .venv.
    for (const auto& dir : roots) {
        auto found = resolve_venv_dir(dir / ".venv");
        if (!found.empty()) return found;
    }

    // (d) Fallback to python3 / python on PATH.
    for (const char* py_name : {"python3", "python"}) {
        std::string py_path = find_on_path(py_name, true);
        if (!py_path.empty()) {
            return {std::move(py_path), "-m", "tobi_harness.app_server", "--stdio"};
        }
    }

    // (e) Final fallback.
    return {"tobi-app-server", "--stdio"};
}

#ifdef _WIN32

std::wstring build_windows_cmdline(const std::vector<std::string>& argv) {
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
#endif

}  // namespace tobi::rpc
