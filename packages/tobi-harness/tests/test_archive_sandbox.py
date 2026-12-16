"""Tests for ArchiveStore roundtrip and shell resolver blacklist."""

from __future__ import annotations

from tobi_core.types import TurnMeta

from tobi_harness.sandbox.shell_resolver import (
    BLACKLIST,
    is_blacklisted,
    resolve_shell,
    shell_available,
)
from tobi_harness.stores.archive_store import ArchiveStore


def test_archive_roundtrip(tobi_home):
    store = ArchiveStore()
    meta = TurnMeta(step=5, tool_name="shell", returncodes=[0], commands=["echo hi"], raw_chars=4)
    path = store.archive_step("thr_1", meta, "hi\n")
    assert path.endswith("step_5.txt")
    steps = store.get_steps("thr_1", [5])
    assert len(steps) == 1
    assert steps[0]["step_id"] == 5
    assert "hi" in steps[0]["content"]
    assert steps[0]["exit_code"] == 0
    assert steps[0]["commands"] == ["echo hi"]


def test_archive_missing_step(tobi_home):
    store = ArchiveStore()
    steps = store.get_steps("thr_1", [99])
    assert steps[0]["missing"] is True


def test_archive_list_steps(tobi_home):
    store = ArchiveStore()
    for n in (1, 2, 3):
        store.archive_step("thr_2", TurnMeta(step=n, tool_name="t"), "x")
    assert store.list_steps("thr_2") == [1, 2, 3]


def test_archive_truncation(tobi_home):
    store = ArchiveStore()
    store.archive_step("thr_3", TurnMeta(step=1, tool_name="t"), "abcdefghij")
    steps = store.get_steps("thr_3", [1], limit_bytes=4)
    assert steps[0]["truncated"] is True
    assert len(steps[0]["content"]) == 4


def test_blacklist_contains_cmd_and_powershell():
    assert "cmd.exe" in BLACKLIST
    assert "powershell.exe" in BLACKLIST
    assert is_blacklisted("C:/Windows/System32/cmd.exe")
    assert is_blacklisted("powershell.exe")
    assert not is_blacklisted("pwsh.exe")
    assert not is_blacklisted("bash.exe")


def test_resolve_shell_never_blacklisted():
    sh = resolve_shell()
    if sh is not None:
        assert not is_blacklisted(sh.executable)


def test_shell_available_shape():
    avail = shell_available()
    assert set(avail) >= {"git_bash", "pwsh", "wsl"}


def test_resolve_shell_posix_platform():
    sh = resolve_shell(platform="linux")
    assert sh is not None
    assert sh.kind == "posix"


def test_resolve_shell_user_pref_blacklisted_ignored():
    # A blacklisted preference must never be honored.
    sh = resolve_shell(user_pref="cmd.exe", platform="win32")
    if sh is not None:
        assert not is_blacklisted(sh.executable)
