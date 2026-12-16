// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Cross-platform server command discovery, UTF-8 / wide path utilities, and Windows command-line quoting.

#pragma once

#include <filesystem>
#include <string>
#include <string_view>
#include <vector>

namespace tobi::rpc {

std::vector<std::string> split_command_line(std::string_view cmd);

#ifdef _WIN32
std::wstring utf8_to_wide(std::string_view s);
std::string wide_to_utf8(std::wstring_view ws);
std::wstring build_windows_cmdline(const std::vector<std::string>& argv);
#endif

std::string get_env_utf8(const char* name);
void set_env_utf8(const char* name, std::string_view val);
std::filesystem::path utf8_to_path(std::string_view s);
std::string path_to_utf8(const std::filesystem::path& p);
std::filesystem::path get_executable_dir();
std::string find_on_path(std::string_view name, bool skip_windowsapps = false);
bool is_exec_file(const std::filesystem::path& p);
std::vector<std::filesystem::path> collect_ancestor_roots(std::string_view workspace_dir);
void maybe_prepend_repo_pythonpath(const std::vector<std::filesystem::path>& roots);
std::vector<std::string> resolve_venv_dir(const std::filesystem::path& venv_root);
std::vector<std::string> resolve_server_argv(std::string_view cli_server_cmd = "",
                                             std::string_view workspace_dir = "");

}  // namespace tobi::rpc
