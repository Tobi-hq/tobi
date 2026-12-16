"""Tests for core pure-Python tools and path-traversal rejection."""

from __future__ import annotations

import pytest

from tobi_harness.errors import PATH_OUTSIDE_WORKSPACE, RpcError
from tobi_harness.tools import apply_patch, glob, grep, read_file, resolve_within


def _write(ws, rel, content):
    p = ws / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def test_read_file_basic(workspace):
    _write(workspace, "a.txt", "line1\nline2\nline3\n")
    res = read_file(workspace, "a.txt")
    assert res.ok
    assert "line1" in res.output
    assert res.file_paths == ["a.txt"]


def test_read_file_line_range(workspace):
    _write(workspace, "a.txt", "l1\nl2\nl3\nl4\n")
    res = read_file(workspace, "a.txt", start_line=2, end_line=3)
    assert res.output == "l2\nl3\n"


def test_read_file_missing(workspace):
    res = read_file(workspace, "nope.txt")
    assert not res.ok


def test_path_traversal_rejected(workspace):
    with pytest.raises(RpcError) as ei:
        resolve_within(workspace, "../outside.txt")
    assert ei.value.code == PATH_OUTSIDE_WORKSPACE


def test_read_file_traversal_rejected(workspace):
    with pytest.raises(RpcError):
        read_file(workspace, "../../etc/passwd")


def test_apply_patch_search_replace(workspace):
    _write(workspace, "f.py", "x = 1\ny = 2\n")
    patch = "<<<<<<< SEARCH\nx = 1\n=======\nx = 100\n>>>>>>> REPLACE\n"
    res = apply_patch(workspace, "f.py", patch)
    assert res.ok
    assert res.is_edit
    assert (workspace / "f.py").read_text() == "x = 100\ny = 2\n"


def test_apply_patch_no_match(workspace):
    _write(workspace, "f.py", "a\n")
    res = apply_patch(workspace, "f.py", "<<<<<<< SEARCH\nzzz\n=======\nyyy\n>>>>>>> REPLACE\n")
    assert not res.ok


def test_apply_patch_unified_diff_new_and_existing_file(workspace):
    # New file created with unified diff strips diff headers and leading '+' prefixes.
    new_diff = "--- /dev/null\n+++ b/sub/new.py\n@@ -0,0 +1,2 @@\n+x = 1\n+y = 2\n"
    res_new = apply_patch(workspace, "sub/new.py", new_diff)
    assert res_new.ok
    assert res_new.is_edit
    assert (workspace / "sub" / "new.py").read_text(encoding="utf-8") == "x = 1\ny = 2\n"

    # Existing file edited with unified diff applies cleanly.
    edit_diff = "--- a/sub/new.py\n+++ b/sub/new.py\n@@ -1,2 +1,2 @@\n x = 1\n-y = 2\n+y = 42\n"
    res_edit = apply_patch(workspace, "sub/new.py", edit_diff)
    assert res_edit.ok
    assert (workspace / "sub" / "new.py").read_text(encoding="utf-8") == "x = 1\ny = 42\n"

    # Raw content still works for brand-new files.
    res_raw = apply_patch(workspace, "raw.txt", "hello world\n")
    assert res_raw.ok
    assert (workspace / "raw.txt").read_text(encoding="utf-8") == "hello world\n"

    # Unrecognized patch format on an existing file fails loudly rather than no-oping.
    res_bad = apply_patch(workspace, "raw.txt", "just plain text without hunks")
    assert not res_bad.ok


def test_grep_finds_matches(workspace):
    _write(workspace, "src/a.py", "def foo():\n    return 1\ndef bar():\n    pass\n")
    res = grep(workspace, r"def \w+", path=".")
    assert res.ok
    assert "a.py" in res.output
    assert "foo" in res.output


def test_grep_include_filter(workspace):
    _write(workspace, "a.py", "hello\n")
    _write(workspace, "b.txt", "hello\n")
    res = grep(workspace, "hello", include="*.py")
    assert "a.py" in res.output
    assert "b.txt" not in res.output


def test_glob_pattern(workspace):
    _write(workspace, "x/one.py", "")
    _write(workspace, "x/two.py", "")
    _write(workspace, "x/three.txt", "")
    res = glob(workspace, "*.py", path="x")
    assert "x/one.py" in res.output
    assert "x/two.py" in res.output
    assert "three.txt" not in res.output
