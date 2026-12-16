"""End-to-end integration + invariant verification for the Tobi monorepo.

Run with the bundled Python:
    python scripts/verify.py

It performs, in order:
  1. Import smoke tests for every Python package.
  2. ruff lint over packages/ and plugins/.
  3. pytest over packages/ (core, harness, cli) and plugins/ (native).
  4. Static invariant guards:
     - no POSIX base64/sed/awk/cat file I/O in tobi-harness core tools
     - no non-whitelisted powershell.exe / cmd.exe as shells
     - apps/desktop renderer never imports node:fs / child_process
     - tobi-plugin-sdk never imports tobi_harness / tobi_core
     - desktop renderer never puts allow-same-origin on plugin iframes
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import importlib.util
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
FAILURES: list[str] = []


def _py_paths() -> list[str]:
    srcs: list[str] = []
    sdk_src = ROOT / "packages" / "tobi-plugin-sdk" / "src"
    if sdk_src.exists():
        srcs.append(str(sdk_src))
    for p in ROOT.glob("packages/*/src"):
        if str(p) not in srcs:
            srcs.append(str(p))
    for p in ROOT.glob("plugins/*/src"):
        if str(p) not in srcs:
            srcs.append(str(p))
    return srcs


# Make tobi_core / tobi_harness importable inside this script too.
for extra in _py_paths():
    if extra not in sys.path:
        sys.path.insert(0, extra)


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(_py_paths())
    return env


def strip_comments_ts(txt: str) -> str:
    """Remove // line comments and /* */ block comments from TS/JS text."""
    txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.DOTALL)
    lines = []
    for line in txt.splitlines():
        # naive but effective for guard purposes: drop from // when not in a string
        idx = line.find("//")
        if idx != -1:
            line = line[:idx]
        lines.append(line)
    return "\n".join(lines)



def sh(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    p = subprocess.run(cmd, cwd=str(cwd or ROOT), capture_output=True, text=True, env=_env())
    return p.returncode, (p.stdout + p.stderr)


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    if not ok:
        FAILURES.append(f"{name}: {detail[:800]}")


def py_packages() -> list[str]:
    return _py_paths()


def verify_imports() -> None:
    for mod in ("tobi_core", "tobi_harness", "tobi_cli", "tobi_plugin_sdk"):
        try:
            __import__(mod)
            check(f"import {mod}", True)
        except Exception as e:  # pragma: no cover
            check(f"import {mod}", False, str(e))


def verify_ruff() -> None:
    rc, out = sh([PY, "-m", "ruff", "check", "packages", "plugins"])
    check("ruff check packages/ plugins/", rc == 0, out)


def _resolve_workers(cli_workers: int | None) -> int:
    if cli_workers is not None:
        return max(1, cli_workers)
    env_val = os.environ.get("TOBI_VERIFY_WORKERS")
    if env_val:
        try:
            return max(1, int(env_val))
        except ValueError:
            pass
    return max(1, min(os.cpu_count() or 4, 6))


def _collect_test_files() -> list[Path]:
    files = list((ROOT / "packages").rglob("test_*.py")) + list((ROOT / "plugins").rglob("test_*.py"))
    return sorted(files, key=lambda p: p.stat().st_size, reverse=True)


def _tally_summary(out: str, totals: dict[str, int]) -> None:
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    summary_line = lines[-1] if lines else ""
    for key in ("passed", "failed", "skipped", "error", "errors", "warnings"):
        m = re.search(rf"(\d+)\s+{key}\b", summary_line)
        if m:
            norm = "error" if key == "errors" else key
            totals[norm] = totals.get(norm, 0) + int(m.group(1))


def verify_pytest(workers: int) -> None:
    t0 = time.monotonic()
    if workers > 1 and importlib.util.find_spec("xdist") is not None:
        rc, out = sh(
            [
                PY,
                "-m",
                "pytest",
                "packages",
                "plugins",
                "-q",
                "-n",
                str(workers),
                "--dist",
                "loadscope",
                "-p",
                "no:cacheprovider",
                "-p",
                "no:tmpdir",
            ]
        )
        elapsed = time.monotonic() - t0
        check(f"pytest packages/ plugins/ (xdist x{workers}, {elapsed:.1f}s)", rc == 0, out)
        print(out[-1500:])
        return

    test_files = _collect_test_files() if workers > 1 else []
    if workers > 1 and len(test_files) > 1:
        num_buckets = min(workers, len(test_files))
        buckets: list[list[Path]] = [[] for _ in range(num_buckets)]
        for idx, path in enumerate(test_files):
            buckets[idx % num_buckets].append(path)

        def _run_bucket(bucket: list[Path]) -> tuple[int, str]:
            args = [str(f.relative_to(ROOT)) for f in bucket]
            return sh(
                [PY, "-m", "pytest", *args, "-q", "-p", "no:cacheprovider", "-p", "no:tmpdir"]
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=num_buckets) as pool:
            results = list(pool.map(_run_bucket, buckets))

        elapsed = time.monotonic() - t0
        totals: dict[str, int] = {}
        failed_outputs: list[str] = []
        for rc, out in results:
            _tally_summary(out, totals)
            if rc != 0:
                failed_outputs.append(out[-1500:])

        all_ok = all(rc == 0 for rc, _ in results)
        parts = [f"{totals[k]} {k}" for k in ("passed", "failed", "error", "skipped") if totals.get(k)]
        summary = ", ".join(parts) or "completed"
        check(
            f"pytest packages/ plugins/ ({num_buckets} workers, {summary}, {elapsed:.1f}s)",
            all_ok,
            "\n---\n".join(failed_outputs),
        )
        if failed_outputs:
            for block in failed_outputs:
                print(block)
        else:
            print(f"{summary} across {num_buckets} workers in {elapsed:.1f}s")
        return

    rc, out = sh(
        [PY, "-m", "pytest", "packages", "plugins", "-q", "-p", "no:cacheprovider", "-p", "no:tmpdir"]
    )
    elapsed = time.monotonic() - t0
    check(f"pytest packages/ plugins/ ({elapsed:.1f}s)", rc == 0, out)
    print(out[-1500:])


def verify_invariants() -> None:
    # 1. No POSIX base64/sed/awk *shell pipeline* hacks for file I/O in core tools.
    #    (The stdlib `base64` module used to b64encode binary file bytes is the
    #    pure-Python approach the spec mandates — only shell invocations are forbidden.)
    harness = ROOT / "packages" / "tobi-harness" / "src"
    if harness.exists():
        bad = []
        patterns = (
            r'subprocess[^\n]*\bbase64\b',  # invoking base64 as a subprocess
            r'\[[^\]]*["\']base64["\']',  # base64 as an argv token
            r'subprocess[^\n]*\bsed\b',
            r'subprocess[^\n]*\bawk\b',
            r'["\']cat["\']\s*,',  # cat as argv
            r'shell\s*=\s*True',
        )
        for f in harness.rglob("*.py"):
            txt = f.read_text("utf-8", errors="ignore")
            for pat in patterns:
                if re.search(pat, txt):
                    bad.append(f"{f.relative_to(ROOT)}:{pat}")
        check("no POSIX shell-pipeline hacks (base64/sed/awk/cat/shell=True)", not bad, str(bad))

    # 2. Shell blacklist honored: powershell.exe / cmd.exe may only appear in a
    #    blacklist definition context.
    if harness.exists():
        hits = []
        for f in harness.rglob("*.py"):
            txt = f.read_text("utf-8", errors="ignore")
            low = txt.lower()
            for token in ("powershell.exe", "cmd.exe"):
                if token in low and "blacklist" not in low and "black_list" not in low and "_bl" not in low:
                    hits.append(f"{f.relative_to(ROOT)}:{token}")
        check("powershell.exe/cmd.exe only referenced as blacklist", not hits, str(hits))

    # 3. Desktop RENDERER is pure-RPC (main/preload are the allowed Node transport
    #    layer). Strip comments before scanning so prose mentions don't false-positive.
    renderer = ROOT / "apps" / "desktop" / "src"
    if renderer.exists():
        bad = []
        files = (
            list((renderer / "renderer").rglob("*.ts"))
            + list((renderer / "renderer").rglob("*.tsx"))
            + list((renderer / "rpc").rglob("*.ts"))
            + list((renderer / "shared").rglob("*.ts"))
        )
        for f in files:
            txt = strip_comments_ts(f.read_text("utf-8", errors="ignore"))
            for pat in (
                r"\bnode:fs\b",
                r"\brequire\(['\"]fs['\"]\)",
                r"from\s+['\"]fs['\"]",
                r"\bnode:child_process\b",
                r"\bchild_process\b",
                r"\bexecSync\b",
                r"\bspawnSync\b",
            ):
                if re.search(pat, txt):
                    bad.append(f"{f.relative_to(ROOT)}:{pat}")
        check("desktop renderer+rpc has no fs/child_process", not bad, str(bad))

        # 3b. Confirm the Electron main process spawns the app-server but never
        #     reads workspace files itself (heuristic: no fs.readFile of workspace).
        main_dir = renderer / "main"
        if main_dir.exists():
            main_txt = "\n".join(
                strip_comments_ts(f.read_text("utf-8", errors="ignore"))
                for f in main_dir.glob("*.ts")
            )
            uses_rpc = "app-server" in main_txt or "stdio" in main_txt
            check("desktop main forwards RPC (spawns app-server / stdio)", uses_rpc)

    # 4. tobi-plugin-sdk never imports tobi_harness (or tobi_core).
    sdk_src = ROOT / "packages" / "tobi-plugin-sdk" / "src"
    if sdk_src.exists():
        forbidden = {"tobi_harness", "tobi_core"}
        bad_imports: list[str] = []
        for f in sdk_src.rglob("*.py"):
            txt = f.read_text("utf-8", errors="ignore")
            try:
                tree = ast.parse(txt, filename=str(f))
            except SyntaxError as exc:
                bad_imports.append(f"{f.relative_to(ROOT)}:SyntaxError:{exc}")
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top in forbidden:
                            bad_imports.append(f"{f.relative_to(ROOT)}:{alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    if top in forbidden:
                        bad_imports.append(f"{f.relative_to(ROOT)}:{node.module}")
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    # Catch dynamic importlib / __import__ references to tobi_harness
                    if node.value.split(".")[0] in forbidden:
                        bad_imports.append(f"{f.relative_to(ROOT)}:str:{node.value}")
        check("tobi-plugin-sdk never imports tobi_harness/tobi_core", not bad_imports, str(bad_imports))

    # 5. Desktop renderer never puts allow-same-origin on plugin iframes.
    if renderer.exists():
        renderer_root = renderer / "renderer"
        bad_iframes: list[str] = []
        iframe_rx = re.compile(r"<iframe\b[^>]*>", flags=re.IGNORECASE | re.DOTALL)
        for f in list(renderer_root.rglob("*.ts")) + list(renderer_root.rglob("*.tsx")):
            txt = strip_comments_ts(f.read_text("utf-8", errors="ignore"))
            is_plugin_file = "plugins" in f.parts
            if is_plugin_file and re.search(r"\ballow-same-origin\b", txt):
                bad_iframes.append(f"{f.relative_to(ROOT)}:allow-same-origin")
                continue
            for m in iframe_rx.finditer(txt):
                tag = m.group(0)
                if 'title="Localhost preview"' in tag or "title='Localhost preview'" in tag:
                    continue
                if re.search(r"\ballow-same-origin\b", tag):
                    bad_iframes.append(f"{f.relative_to(ROOT)}:allow-same-origin")
        check(
            "desktop renderer never puts allow-same-origin on plugin iframes",
            not bad_iframes,
            str(bad_iframes),
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Tobi verification suite.")
    parser.add_argument(
        "-j",
        "--workers",
        type=int,
        default=None,
        help="Number of parallel pytest workers (default: min(cpu_count, 6)).",
    )
    args = parser.parse_args(argv)
    workers = _resolve_workers(args.workers)

    print("=== Tobi verification ===")
    verify_imports()
    verify_ruff()
    verify_pytest(workers)
    verify_invariants()
    print("\n=== SUMMARY ===")
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S):")
        for f in FAILURES:
            print(" -", f)
        return 1
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
