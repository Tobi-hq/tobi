"""Tests for hardened apply_patch (atomic, unambiguous, diagnostic) and line-numbered read_file."""

from __future__ import annotations

import base64
import hashlib

from tobi_harness.tools import ToolRegistry, apply_patch, build_registry, read_file
from tobi_harness.tools.patch_tool import _parse_simple_patch


def _write(ws, rel: str, content: str):
    p = ws / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# 1. PatchHunk old_start parsing
# ---------------------------------------------------------------------------


def test_parse_unified_diff_captures_old_start():
    diff = (
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -10,2 +10,2 @@ def alpha():\n"
        " a = 1\n"
        "-b = 2\n"
        "+b = 3\n"
        "@@ -42 +42 @@\n"
        "-x = 0\n"
        "+x = 9\n"
    )
    fp, hunks, no_nl = _parse_simple_patch(diff)
    assert fp == "app.py"
    assert no_nl is False
    assert len(hunks) == 2
    assert hunks[0].old_start == 10
    assert hunks[1].old_start == 42


def test_parse_search_replace_leaves_old_start_none():
    patch = "<<<<<<< SEARCH\nfoo = 1\n=======\nfoo = 2\n>>>>>>> REPLACE\n"
    _fp, hunks, _no_nl = _parse_simple_patch(patch)
    assert len(hunks) == 1
    assert hunks[0].old_start is None


# ---------------------------------------------------------------------------
# 2. Strict atomicity
# ---------------------------------------------------------------------------


def test_apply_patch_strict_atomicity_on_later_hunk_mismatch(workspace):
    original = "alpha = 1\nbeta = 2\ngamma = 3\n"
    p = _write(workspace, "mod.py", original)
    patch = (
        "<<<<<<< SEARCH\n"
        "alpha = 1\n"
        "=======\n"
        "alpha = 100\n"
        ">>>>>>> REPLACE\n"
        "<<<<<<< SEARCH\n"
        "gamma = 999\n"
        "=======\n"
        "gamma = 300\n"
        ">>>>>>> REPLACE\n"
    )
    res = apply_patch(workspace, "mod.py", patch)
    assert not res.ok
    assert res.exit_code == 1
    assert p.read_text(encoding="utf-8") == original
    assert "hunk #2" in (res.error or "")


def test_apply_patch_strict_atomicity_on_later_hunk_ambiguity(workspace):
    original = "head = 1\nval = 0\nmid = 2\nval = 0\n"
    p = _write(workspace, "dup.py", original)
    patch = (
        "<<<<<<< SEARCH\n"
        "head = 1\n"
        "=======\n"
        "head = 10\n"
        ">>>>>>> REPLACE\n"
        "<<<<<<< SEARCH\n"
        "val = 0\n"
        "=======\n"
        "val = 99\n"
        ">>>>>>> REPLACE\n"
    )
    res = apply_patch(workspace, "dup.py", patch)
    assert not res.ok
    assert p.read_text(encoding="utf-8") == original
    assert "hunk #2" in (res.error or "")
    assert "ambiguous" in (res.error or "").lower()


def test_apply_patch_empty_search_on_non_empty_file_fails_atomically(workspace):
    original = "a = 1\nb = 2\n"
    p = _write(workspace, "nonempty.py", original)
    patch = (
        "<<<<<<< SEARCH\n"
        "a = 1\n"
        "=======\n"
        "a = 2\n"
        ">>>>>>> REPLACE\n"
        "<<<<<<< SEARCH\n"
        "=======\n"
        "inserted\n"
        ">>>>>>> REPLACE\n"
    )
    res = apply_patch(workspace, "nonempty.py", patch)
    assert not res.ok
    assert p.read_text(encoding="utf-8") == original


def test_apply_patch_missing_file_with_non_empty_old_does_not_create(workspace):
    patch = "<<<<<<< SEARCH\nold\n=======\nnew\n>>>>>>> REPLACE\n"
    res = apply_patch(workspace, "does_not_exist.py", patch)
    assert not res.ok
    assert not (workspace / "does_not_exist.py").exists()


# ---------------------------------------------------------------------------
# 3. Ambiguity protection & old_start disambiguation
# ---------------------------------------------------------------------------


def test_apply_patch_refuses_ambiguous_search_replace_with_line_numbers(workspace):
    lines = ["top"] + [f"pad_{i}" for i in range(1, 5)] + ["target = 1"]
    lines += [f"mid_{i}" for i in range(1, 5)] + ["target = 1", "end"]
    original = "\n".join(lines) + "\n"
    p = _write(workspace, "ambig.py", original)

    patch = "<<<<<<< SEARCH\ntarget = 1\n=======\ntarget = 2\n>>>>>>> REPLACE\n"
    res = apply_patch(workspace, "ambig.py", patch)
    assert not res.ok
    err = res.error or ""
    assert "6" in err and "11" in err
    assert "context" in err.lower()
    assert p.read_text(encoding="utf-8") == original


def test_apply_patch_disambiguates_duplicate_with_unified_diff_old_start(workspace):
    lines = [f"line_{i}" for i in range(1, 41)]
    lines[4] = "return 0"  # line 5
    lines[34] = "return 0"  # line 35
    original = "\n".join(lines) + "\n"
    p = _write(workspace, "disambig.py", original)

    # Slightly shifted old_start (33 vs actual 35) within +-15 window uniquely selects line 35.
    diff = "--- a/disambig.py\n+++ b/disambig.py\n@@ -33,1 +33,1 @@\n-return 0\n+return 42\n"
    res = apply_patch(workspace, "disambig.py", diff)
    assert res.ok
    updated_lines = p.read_text(encoding="utf-8").splitlines()
    assert updated_lines[4] == "return 0"
    assert updated_lines[34] == "return 42"


def test_apply_patch_refuses_tie_and_out_of_window_old_start(workspace):
    lines = [f"line_{i}" for i in range(1, 61)]
    lines[9] = "dup = 1"  # line 10
    lines[19] = "dup = 1"  # line 20
    original = "\n".join(lines) + "\n"
    p = _write(workspace, "tie.py", original)

    # Tie: old_start=15 is equidistant (5 lines) from line 10 and line 20.
    tie_diff = "--- a/tie.py\n+++ b/tie.py\n@@ -15,1 +15,1 @@\n-dup = 1\n+dup = 2\n"
    res_tie = apply_patch(workspace, "tie.py", tie_diff)
    assert not res_tie.ok
    assert "10" in (res_tie.error or "") and "20" in (res_tie.error or "")
    assert p.read_text(encoding="utf-8") == original

    # Out of window: old_start=55 is >15 lines away from both line 10 and line 20.
    far_diff = "--- a/tie.py\n+++ b/tie.py\n@@ -55,1 +55,1 @@\n-dup = 1\n+dup = 2\n"
    res_far = apply_patch(workspace, "tie.py", far_diff)
    assert not res_far.ok
    assert p.read_text(encoding="utf-8") == original


def test_apply_patch_same_line_duplicate_refused(workspace):
    original = "foo bar foo\n"
    p = _write(workspace, "sameline.txt", original)
    diff = "--- a/sameline.txt\n+++ b/sameline.txt\n@@ -1,1 +1,1 @@\n-foo\n+baz\n"
    res = apply_patch(workspace, "sameline.txt", diff)
    assert not res.ok
    assert p.read_text(encoding="utf-8") == original


def test_apply_patch_multi_hunk_line_drift_disambiguation(workspace):
    lines = [f"row_{i}" for i in range(1, 51)]
    lines[1] = "HEADER"  # line 2
    lines[9] = "val = 1"  # line 10
    lines[39] = "val = 1"  # line 40
    original = "\n".join(lines) + "\n"
    p = _write(workspace, "drift.py", original)

    # Hunk 1 inserts 20 lines at line 2; hunk 2 targets original line 40 (now line 60).
    inserted = "".join(f"+extra_{i}\n" for i in range(20))
    diff = (
        "--- a/drift.py\n"
        "+++ b/drift.py\n"
        "@@ -2,1 +2,21 @@\n"
        " HEADER\n"
        f"{inserted}"
        "@@ -40,1 +60,1 @@\n"
        "-val = 1\n"
        "+val = 999\n"
    )
    res = apply_patch(workspace, "drift.py", diff)
    assert res.ok
    out_lines = p.read_text(encoding="utf-8").splitlines()
    assert out_lines[29] == "val = 1"  # original line 10 shifted by +20 -> untouched
    assert out_lines[59] == "val = 999"  # original line 40 shifted by +20 -> updated


# ---------------------------------------------------------------------------
# 4. Actionable mismatch diagnostics & preserved features
# ---------------------------------------------------------------------------


def test_apply_patch_mismatch_reports_hunk_preview_and_closest_region(workspace):
    content = "def helper():\n    return 0\n\ndef compute(x):\n    y = x + 1\n    return y * 2\n"
    _write(workspace, "calc.py", content)
    patch = (
        "<<<<<<< SEARCH\n"
        "def compute(x):\n"
        "    y = x + 999\n"
        "    return y * 2\n"
        "=======\n"
        "def compute(x):\n"
        "    y = x + 10\n"
        "    return y * 2\n"
        ">>>>>>> REPLACE\n"
    )
    res = apply_patch(workspace, "calc.py", patch)
    assert not res.ok
    err = res.error or ""
    assert "hunk #1" in err
    assert "y = x + 999" in err
    assert "lines 4-6" in err
    assert "y = x + 1" in err


def test_apply_patch_preserves_crlf_readonly_and_large_file_diff(workspace):
    # CRLF normalization
    p = workspace / "crlf.txt"
    p.write_bytes(b"first\r\nsecond\r\nthird\r\n")
    res = apply_patch(
        workspace,
        "crlf.txt",
        "<<<<<<< SEARCH\r\nsecond\r\n=======\r\nSECOND\r\n>>>>>>> REPLACE\r\n",
    )
    assert res.ok
    assert p.read_text(encoding="utf-8") == "first\nSECOND\nthird\n"

    # readonly_roots enforcement
    ro_dir = workspace / "ro"
    _write(workspace, "ro/file.txt", "keep\n")
    res_ro = apply_patch(
        workspace,
        "ro/file.txt",
        "<<<<<<< SEARCH\nkeep\n=======\nchanged\n>>>>>>> REPLACE\n",
        readonly_roots=[ro_dir],
    )
    assert not res_ro.ok
    assert "read-only" in (res_ro.error or "")
    assert (ro_dir / "file.txt").read_text(encoding="utf-8") == "keep\n"

    # Large file exercises _unified_diff_fast (>2000 lines)
    big = "\n".join(f"item_{i}" for i in range(1, 2105)) + "\n"
    _write(workspace, "big.txt", big)
    res_big = apply_patch(
        workspace,
        "big.txt",
        "<<<<<<< SEARCH\nitem_1500\n=======\nitem_1500_updated\n>>>>>>> REPLACE\n",
    )
    assert res_big.ok
    assert "-item_1500\n+item_1500_updated\n" in res_big.output


# ---------------------------------------------------------------------------
# 5. fs_tools.read_file: line_numbers & max_lines / max_bytes bounding
# ---------------------------------------------------------------------------


def test_read_file_direct_default_backward_compatible(workspace):
    _write(workspace, "plain.txt", "a\nb\nc\n")
    res = read_file(workspace, "plain.txt")
    assert res.ok
    assert res.output == "a\nb\nc\n"


def test_read_file_line_numbers_and_slice(workspace):
    _write(workspace, "nums.txt", "l1\nl2\nl3\nl4\nl5\n")
    full = read_file(workspace, "nums.txt", line_numbers=True)
    assert full.ok
    assert full.output == "1: l1\n2: l2\n3: l3\n4: l4\n5: l5\n"

    sliced = read_file(workspace, "nums.txt", start_line=3, end_line=4, line_numbers=True)
    assert sliced.ok
    assert sliced.output == "3: l3\n4: l4\n"


def test_read_file_max_lines_truncation_and_pagination(workspace):
    content = "".join(f"line {i}\n" for i in range(1, 26))
    _write(workspace, "paged.txt", content)

    p1 = read_file(workspace, "paged.txt", line_numbers=True, max_lines=10)
    assert p1.ok
    assert p1.output.startswith("1: line 1\n")
    assert "10: line 10\n" in p1.output
    assert "11: line 11" not in p1.output
    assert "1-10 of 25" in p1.output
    assert "start_line=11" in p1.output

    p2 = read_file(workspace, "paged.txt", start_line=11, line_numbers=True, max_lines=10)
    assert p2.ok
    assert p2.output.startswith("11: line 11\n")
    assert "20: line 20\n" in p2.output
    assert "start_line=21" in p2.output

    p3 = read_file(workspace, "paged.txt", start_line=21, line_numbers=True, max_lines=10)
    assert p3.ok
    assert p3.output.startswith("21: line 21\n")
    assert "25: line 25\n" in p3.output
    assert "[truncated:" not in p3.output


def test_read_file_max_bytes_truncation_footer(workspace):
    _write(workspace, "bytes.txt", "abcdefghij" * 10)  # 100 bytes, no newline
    res = read_file(workspace, "bytes.txt", line_numbers=True, max_bytes=25)
    assert res.ok
    assert res.output.startswith("1: " + ("abcdefghij" * 2 + "abcde") + "\n[truncated:")
    assert "max_bytes=25" in res.output
    assert "start_line=" in res.output


def test_read_file_binary_and_empty_with_line_numbers(workspace):
    raw = b"\x00\x01\x02hello"
    (workspace / "bin.dat").write_bytes(raw)
    res_bin = read_file(workspace, "bin.dat", encoding="binary", line_numbers=True)
    assert res_bin.ok
    assert base64.b64decode(res_bin.output) == raw

    _write(workspace, "empty.txt", "")
    res_empty = read_file(workspace, "empty.txt", line_numbers=True)
    assert res_empty.ok
    assert res_empty.output == ""


# ---------------------------------------------------------------------------
# 6. ToolRegistry defaults & updated tool descriptions/schemas
# ---------------------------------------------------------------------------


async def test_registry_read_file_defaults_line_numbered_and_bounded(workspace):
    content = "".join(f"row_{i}\n" for i in range(1, 501))
    _write(workspace, "big.py", content)
    reg = build_registry(workspace)

    # Default read is 1-based line-numbered and bounded to 400 lines.
    r1 = await reg.dispatch("read_file", {"path": "big.py"})
    assert r1.ok
    assert r1.output.startswith("1: row_1\n")
    assert "400: row_400\n" in r1.output
    assert "401: row_401" not in r1.output
    assert "1-400 of 500" in r1.output
    assert "start_line=401" in r1.output

    # Continuing from start_line=401 reads the rest cleanly.
    r2 = await reg.dispatch("read_file", {"path": "big.py", "start_line": 401})
    assert r2.ok
    assert r2.output.startswith("401: row_401\n")
    assert "500: row_500\n" in r2.output
    assert "[truncated:" not in r2.output

    # Explicit start_line + end_line range exceeding 400 is honored in full.
    r3 = await reg.dispatch("read_file", {"path": "big.py", "start_line": 1, "end_line": 450})
    assert r3.ok
    assert "450: row_450\n" in r3.output
    assert "[truncated:" not in r3.output

    # Caller can explicitly opt out of line numbers.
    r4 = await reg.dispatch(
        "read_file", {"path": "big.py", "start_line": 1, "end_line": 2, "line_numbers": False}
    )
    assert r4.ok
    assert r4.output == "row_1\nrow_2\n"


def test_registry_tool_descriptions_and_schemas(workspace):
    reg = build_registry(workspace)
    by_name = {spec["name"]: spec for spec in reg.schema()}

    rf = by_name["read_file"]
    assert "line numbers" in rf["description"].lower()
    assert "line_numbers" in rf["input_schema"]["properties"]
    assert "max_lines" in rf["input_schema"]["properties"]

    ap = by_name["apply_patch"]
    assert "atomically" in ap["description"].lower()
    assert "uniquely" in ap["description"].lower()


# ---------------------------------------------------------------------------
# 7. Wave 2: External file-drift guard & read-before-edit concurrency
# ---------------------------------------------------------------------------


def test_apply_patch_direct_expected_sha256_mismatch_and_match(workspace):
    p = _write(workspace, "guarded.py", "x = 1\ny = 2\n")
    good_sha = hashlib.sha256(p.read_bytes()).hexdigest()

    # Wrong sha256 aborts without touching disk.
    bad_res = apply_patch(
        workspace,
        "guarded.py",
        "<<<<<<< SEARCH\nx = 1\n=======\nx = 99\n>>>>>>> REPLACE\n",
        expected_sha256="0" * 64,
    )
    assert not bad_res.ok
    assert bad_res.exit_code == 1
    assert "changed on disk since last read (stale sha256)" in (bad_res.error or "")
    assert "read_file" in (bad_res.error or "")
    assert p.read_text(encoding="utf-8") == "x = 1\ny = 2\n"

    # Matching sha256 succeeds and returns refreshed sha256 in raw_stdout.
    ok_res = apply_patch(
        workspace,
        "guarded.py",
        "<<<<<<< SEARCH\nx = 1\n=======\nx = 99\n>>>>>>> REPLACE\n",
        expected_sha256=good_sha,
    )
    assert ok_res.ok
    assert p.read_text(encoding="utf-8") == "x = 99\ny = 2\n"
    assert ok_res.raw_stdout == hashlib.sha256(p.read_bytes()).hexdigest()


async def test_registry_external_drift_rejected_and_reread_recovers(workspace):
    p = _write(workspace, "app.py", "a = 1\nb = 2\n")
    reg = build_registry(workspace)

    # 1. Agent reads file -> fingerprint recorded.
    rd1 = await reg.dispatch("read_file", {"path": "app.py"})
    assert rd1.ok

    # 2. External modification on disk (e.g. user edit or git checkout).
    external_content = "a = 1\nb = 2\nc = 3  # external edit\n"
    p.write_text(external_content, encoding="utf-8")

    # 3. Agent tries to patch -> rejected without corrupting external edit.
    stale_res = await reg.dispatch(
        "apply_patch",
        {
            "path": "app.py",
            "patch": "<<<<<<< SEARCH\na = 1\n=======\na = 10\n>>>>>>> REPLACE\n",
        },
    )
    assert not stale_res.ok
    assert "stale sha256" in (stale_res.error or "")
    assert p.read_text(encoding="utf-8") == external_content

    # 4. Agent re-reads -> fingerprint refreshed -> patch succeeds cleanly.
    rd2 = await reg.dispatch("read_file", {"path": "app.py"})
    assert rd2.ok
    ok_res = await reg.dispatch(
        "apply_patch",
        {
            "path": "app.py",
            "patch": "<<<<<<< SEARCH\na = 1\n=======\na = 10\n>>>>>>> REPLACE\n",
        },
    )
    assert ok_res.ok
    assert p.read_text(encoding="utf-8") == "a = 10\nb = 2\nc = 3  # external edit\n"


async def test_registry_consecutive_apply_patch_succeeds_without_reread(workspace):
    p = _write(workspace, "sub/seq.py", "v1 = 1\nv2 = 2\nv3 = 3\n")
    reg = build_registry(workspace)

    # Read via normalized path variant, then apply two patches in a row.
    rd = await reg.dispatch("read_file", {"path": "./sub/seq.py"})
    assert rd.ok

    p1 = await reg.dispatch(
        "apply_patch",
        {
            "path": "sub/seq.py",
            "patch": "<<<<<<< SEARCH\nv1 = 1\n=======\nv1 = 10\n>>>>>>> REPLACE\n",
        },
    )
    assert p1.ok

    p2 = await reg.dispatch(
        "apply_patch",
        {
            "path": str(p),
            "patch": "<<<<<<< SEARCH\nv2 = 2\n=======\nv2 = 20\n>>>>>>> REPLACE\n",
        },
    )
    assert p2.ok
    assert p.read_text(encoding="utf-8") == "v1 = 10\nv2 = 20\nv3 = 3\n"


async def test_registry_require_read_before_edit_blocks_unread_but_allows_new_file(workspace):
    existing = _write(workspace, "exist.py", "old = 1\n")
    reg = ToolRegistry(workspace, require_read_before_edit=True)
    reg.freeze()

    # Existing unread file is blocked.
    blocked = await reg.dispatch(
        "apply_patch",
        {
            "path": "exist.py",
            "patch": "<<<<<<< SEARCH\nold = 1\n=======\nold = 2\n>>>>>>> REPLACE\n",
        },
    )
    assert not blocked.ok
    assert "read_file" in (blocked.error or "")
    assert existing.read_text(encoding="utf-8") == "old = 1\n"

    # After reading, patching the existing file succeeds.
    rd = await reg.dispatch("read_file", {"path": "exist.py"})
    assert rd.ok
    ok_exist = await reg.dispatch(
        "apply_patch",
        {
            "path": "exist.py",
            "patch": "<<<<<<< SEARCH\nold = 1\n=======\nold = 2\n>>>>>>> REPLACE\n",
        },
    )
    assert ok_exist.ok
    assert existing.read_text(encoding="utf-8") == "old = 2\n"

    # Brand-new file creation is allowed without a prior read_file, and records fingerprint.
    created = await reg.dispatch(
        "apply_patch",
        {"path": "brand_new.py", "patch": "hello = 1\n"},
    )
    assert created.ok
    assert (workspace / "brand_new.py").read_text(encoding="utf-8") == "hello = 1\n"

    # Consecutive edit on the newly created file also succeeds without needing read_file.
    follow_up = await reg.dispatch(
        "apply_patch",
        {
            "path": "brand_new.py",
            "patch": "<<<<<<< SEARCH\nhello = 1\n=======\nhello = 2\n>>>>>>> REPLACE\n",
        },
    )
    assert follow_up.ok
    assert (workspace / "brand_new.py").read_text(encoding="utf-8") == "hello = 2\n"


# ---------------------------------------------------------------------------
# 8. Wave 3: config.toml wiring ([tools], [shell], [compaction], [profiles])
# ---------------------------------------------------------------------------


async def test_tools_config_toml_wiring_and_explicit_precedence(workspace):
    _write(
        workspace,
        ".tobi/config.toml",
        (
            "[tools]\n"
            "read_max_lines = 5\n"
            "max_read_bytes = 512\n"
            "shell_timeout_s = 12.5\n"
            "require_read_before_edit = true\n"
        ),
    )
    _write(workspace, "ten.txt", "".join(f"r{i}\n" for i in range(1, 11)))

    observed_timeouts: list[float] = []

    class _FakeSandbox:
        async def run(self, command: str, *, timeout: float | None = None):
            observed_timeouts.append(float(timeout or 0.0))
            return {"exit_code": 0, "stdout": f"ok:{command}", "stderr": "", "blocked": False}

    reg = ToolRegistry(workspace, sandbox=_FakeSandbox())
    reg.freeze()
    assert reg.read_max_lines == 5
    assert reg.max_read_bytes == 512
    assert reg.shell_timeout_s == 12.5
    assert reg.require_read_before_edit is True

    # Default read_file uses read_max_lines=5 from config.toml.
    rd = await reg.dispatch("read_file", {"path": "ten.txt"})
    assert rd.ok
    assert "5: r5\n" in rd.output
    assert "6: r6" not in rd.output
    assert "1-5 of 10" in rd.output

    # Default shell call uses shell_timeout_s=12.5; explicit timeout_s wins.
    sh1 = await reg.dispatch("shell", {"command": "echo hi"})
    assert sh1.ok
    sh2 = await reg.dispatch("shell", {"command": "echo hi", "timeout_s": 3.0})
    assert sh2.ok
    assert observed_timeouts == [12.5, 3.0]

    # require_read_before_edit=true blocks patching an unread existing file.
    _write(workspace, "unread.py", "x = 1\n")
    blocked = await reg.dispatch(
        "apply_patch",
        {
            "path": "unread.py",
            "patch": "<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n",
        },
    )
    assert not blocked.ok
    assert "read_file" in (blocked.error or "")

    # Explicit constructor kwargs take precedence over config.toml.
    reg_override = ToolRegistry(
        workspace,
        read_max_lines=8,
        max_read_bytes=1024,
        shell_timeout_s=45.0,
        require_read_before_edit=False,
    )
    assert reg_override.read_max_lines == 8
    assert reg_override.max_read_bytes == 1024
    assert reg_override.shell_timeout_s == 45.0
    assert reg_override.require_read_before_edit is False


async def test_kernel_threads_wires_tools_shell_compaction_and_profiles(kernel, workspace):
    _write(
        workspace,
        ".tobi/config.toml",
        (
            "[shell]\n"
            'preferred = "custom-bash"\n'
            "\n"
            "[tools]\n"
            "read_max_lines = 12\n"
            "shell_timeout_s = 22.0\n"
            "require_read_before_edit = true\n"
            "\n"
            "[profiles.frontier-cloud]\n"
            "context_window = 150000\n"
            "compact_trigger_ratio = 0.68\n"
            "\n"
            "[compaction]\n"
            "compact_trigger_ratio = 0.62\n"
            "compact_target_low_ratio = 0.45\n"
            "keep_recent_turns = 5\n"
            "max_segment_steps = 12\n"
            "context_budget = 90000\n"
        ),
    )

    created = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "profile": "frontier-cloud"},
    )
    st = kernel._require_thread(created["thread_id"])

    # [shell].preferred wired into SandboxLauncher and LocalOsSandboxSession.
    assert st.sandbox.user_shell_pref == "custom-bash"
    assert st.sandbox_session._launcher.user_shell_pref == "custom-bash"

    # [tools] wired into thread registry.
    assert st.registry.read_max_lines == 12
    assert st.registry.shell_timeout_s == 22.0
    assert st.registry.require_read_before_edit is True

    # [compaction] overrides [profiles.frontier-cloud] overrides.
    eng_cfg = st.engine.config
    assert eng_cfg.context_budget == 90_000
    assert eng_cfg.compact_trigger_ratio == 0.62
    assert eng_cfg.compact_target_low_ratio == 0.45
    assert eng_cfg.keep_recent_turns == 5
    assert eng_cfg.max_segment_steps == 12

    # Explicit per-thread compaction params override [compaction] in config.toml.
    created2 = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "bare": True,
            "profile": "frontier-cloud",
            "compaction": {"keep_recent_turns": 7, "context_budget": 64_000},
        },
    )
    st2 = kernel._require_thread(created2["thread_id"])
    assert st2.engine.config.keep_recent_turns == 7
    assert st2.engine.config.context_budget == 64_000
    assert st2.engine.config.compact_trigger_ratio == 0.62


async def test_kernel_config_for_applies_profile_overrides_when_compaction_absent(
    kernel, workspace
):
    _write(
        workspace,
        ".tobi/config.toml",
        (
            "[profiles.local-vllm]\n"
            "context_window = 48000\n"
            "compact_trigger_ratio = 0.58\n"
            'prefill = ""\n'
            "\n"
            "[compaction]\n"
            "keep_recent_turns = -1\n"  # invalid -> ignored safely
            "compact_trigger_ratio = true\n"  # bool -> ignored safely
        ),
    )
    cfg = kernel._config_for(
        "local-vllm",
        model="custom-local-model",
        workspace_root=str(workspace),
    )
    assert cfg.context_budget == 48_000
    assert cfg.compact_trigger_ratio == 0.58
    assert cfg.keep_recent_turns == 3
