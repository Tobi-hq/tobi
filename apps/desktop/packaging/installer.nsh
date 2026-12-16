; Copyright 2026 tobi-hq Contributors
; SPDX-License-Identifier: Apache-2.0
;
; Custom NSIS hooks for Tobi Desktop + Tobi CLI (`tobi` / `tobi-app-server`).
; Handles:
;   1. Stopping the `TobiAppServer` Task Scheduler daemon (if registered) and
;      terminating running `tobi-app-server.exe` / `tobi-plugin-host.exe`
;      before install, upgrade, or uninstall.
;   2. Optional PATH registration page for `$INSTDIR\resources\backend` using
;      .NET `[Environment]::SetEnvironmentVariable` (safe beyond 1024 chars),
;      plus restarting `TobiAppServer` after an overwrite upgrade when present.
;   3. Removing `TobiAppServer` Task Scheduler registration on genuine uninstall
;      while preserving `~/.tobi` and `%APPDATA%\Tobi Desktop` by default, with an
;      explicit opt-in prompt for clean removal.

!include "LogicLib.nsh"
!include "nsDialogs.nsh"

!ifndef BUILD_UNINSTALLER
  Var TobiAddToPath
  Var TobiPathDialog
  Var TobiPathCheckbox

  LangString TOBI_CLI_PAGE_TITLE 1033 "Command Line Tools (CLI)"
  LangString TOBI_CLI_PAGE_TITLE 2052 "命令行工具（CLI）"

  LangString TOBI_CLI_PAGE_SUBTITLE 1033 "Choose whether to expose the Tobi CLI in your system PATH."
  LangString TOBI_CLI_PAGE_SUBTITLE 2052 "选择是否将 Tobi CLI 添加到系统环境变量 PATH。"

  LangString TOBI_ADD_TO_PATH_LABEL 1033 "Add Tobi CLI (tobi / tobi-app-server) to PATH"
  LangString TOBI_ADD_TO_PATH_LABEL 2052 "将 Tobi CLI（tobi / tobi-app-server）添加到系统 PATH 环境变量"

  LangString TOBI_CLI_PAGE_DESC 1033 "When enabled, you can run `tobi` and `tobi-app-server` directly from any new terminal window without installing Python separately."
  LangString TOBI_CLI_PAGE_DESC 2052 "勾选后，即可在任意新终端窗口直接运行 `tobi` 与 `tobi-app-server`，无需单独安装 Python 环境。"
!else
  LangString TOBI_UNINSTALL_DATA_PROMPT 1033 "Do you also want to remove your local Tobi data, sessions, credentials, and cache ($\"%USERPROFILE%\.tobi$\" and $\"%APPDATA%\Tobi Desktop$\")?$\r$\n$\r$\nChoose No if you plan to reinstall or upgrade Tobi later."
  LangString TOBI_UNINSTALL_DATA_PROMPT 2052 "是否同时删除本地 Tobi 配置、会话记录、凭证与缓存（%USERPROFILE%\.tobi 与 %APPDATA%\Tobi Desktop）？$\r$\n$\r$\n若计划重新安装或保留历史会话，请选择「否」。"
!endif

!macro _TobiStopBackendProcesses
  nsExec::ExecToLog `"$SYSDIR\schtasks.exe" /End /TN TobiAppServer`
  Pop $0
  nsExec::ExecToLog `"$SYSDIR\taskkill.exe" /F /IM tobi-app-server.exe /T`
  Pop $0
  nsExec::ExecToLog `"$SYSDIR\taskkill.exe" /F /IM tobi-plugin-host.exe /T`
  Pop $0
  Sleep 500
!macroend

!macro _TobiUpdatePath action binDir
  Push $0
  Push $1
  Push $2
  System::Call `Kernel32::SetEnvironmentVariable(t, t) i ("TOBI_NSIS_BIN_DIR", "${binDir}").r0`
  System::Call `Kernel32::SetEnvironmentVariable(t, t) i ("TOBI_NSIS_PATH_ACTION", "${action}").r0`
  ${If} $installMode == "all"
    StrCpy $1 "Machine"
  ${Else}
    StrCpy $1 "User"
  ${EndIf}
  System::Call `Kernel32::SetEnvironmentVariable(t, t) i ("TOBI_NSIS_PATH_SCOPE", "$1").r0`

  ${If} ${FileExists} "$PROGRAMFILES64\PowerShell\7\pwsh.exe"
    StrCpy $2 "$PROGRAMFILES64\PowerShell\7\pwsh.exe"
  ${Else}
    StrCpy $2 "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
  ${EndIf}

  nsExec::ExecToLog `"$2" -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$$target = [System.IO.Path]::GetFullPath($$env:TOBI_NSIS_BIN_DIR).TrimEnd([char]92); $$scope = $$env:TOBI_NSIS_PATH_SCOPE; $$act = $$env:TOBI_NSIS_PATH_ACTION; $$cur = [Environment]::GetEnvironmentVariable('Path', $$scope); $$items = @(); if ($$cur) { $$items = $$cur -split ';' | Where-Object { $$_ -and $$_.Trim() -ne '' } }; $$filtered = @(); foreach ($$it in $$items) { $$norm = $$it.Trim().TrimEnd([char]92); if ($$norm -ine $$target) { $$filtered += $$it.Trim() } }; if ($$act -eq 'add') { $$filtered += $$target }; [Environment]::SetEnvironmentVariable('Path', ($$filtered -join ';'), $$scope)"`
  Pop $0
  Pop $2
  Pop $1
  Pop $0
!macroend

!macro customInit
  StrCpy $TobiAddToPath "1"
  !insertmacro _TobiStopBackendProcesses
!macroend

!macro customUnInit
  !insertmacro _TobiStopBackendProcesses
!macroend

!macro customPageAfterChangeDir
  Page custom TobiCliOptionsCreate TobiCliOptionsLeave

  Function TobiCliOptionsCreate
    !insertmacro MUI_HEADER_TEXT "$(TOBI_CLI_PAGE_TITLE)" "$(TOBI_CLI_PAGE_SUBTITLE)"
    nsDialogs::Create 1018
    Pop $TobiPathDialog
    ${If} $TobiPathDialog == error
      Abort
    ${EndIf}

    ${NSD_CreateCheckbox} 0u 12u 100% 14u "$(TOBI_ADD_TO_PATH_LABEL)"
    Pop $TobiPathCheckbox
    ${If} $TobiAddToPath == "1"
      ${NSD_SetState} $TobiPathCheckbox ${BST_CHECKED}
    ${Else}
      ${NSD_SetState} $TobiPathCheckbox ${BST_UNCHECKED}
    ${EndIf}

    ${NSD_CreateLabel} 0u 34u 100% 36u "$(TOBI_CLI_PAGE_DESC)"
    Pop $0

    nsDialogs::Show
  FunctionEnd

  Function TobiCliOptionsLeave
    ${NSD_GetState} $TobiPathCheckbox $0
    ${If} $0 == ${BST_CHECKED}
      StrCpy $TobiAddToPath "1"
    ${Else}
      StrCpy $TobiAddToPath "0"
    ${EndIf}
  FunctionEnd
!macroend

!macro customInstall
  ${If} $TobiAddToPath == "1"
    !insertmacro _TobiUpdatePath "add" "$INSTDIR\resources\backend"
  ${EndIf}
  nsExec::ExecToLog `"$SYSDIR\schtasks.exe" /Query /TN TobiAppServer`
  Pop $0
  ${If} $0 == 0
    nsExec::ExecToLog `"$SYSDIR\schtasks.exe" /Run /TN TobiAppServer`
    Pop $0
  ${EndIf}
!macroend

!macro customUnInstall
  ${IfNot} ${isUpdated}
    !insertmacro _TobiUpdatePath "remove" "$INSTDIR\resources\backend"
    nsExec::ExecToLog `"$SYSDIR\schtasks.exe" /End /TN TobiAppServer`
    Pop $0
    nsExec::ExecToLog `"$SYSDIR\schtasks.exe" /Delete /TN TobiAppServer /F`
    Pop $0
    Delete "$PROFILE\.tobi\run\TobiAppServer.xml"
    ${IfNot} ${Silent}
      MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "$(TOBI_UNINSTALL_DATA_PROMPT)" IDYES tobi_purge_data IDNO tobi_keep_data
      tobi_purge_data:
        RMDir /r "$PROFILE\.tobi"
        RMDir /r "$APPDATA\Tobi Desktop"
      tobi_keep_data:
    ${EndIf}
  ${EndIf}
!macroend
