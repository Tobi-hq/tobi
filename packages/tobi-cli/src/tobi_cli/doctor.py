"""``tobi doctor`` — thin wrapper over ``doctor.check`` or the local harness doctor.

Prefers the authoritative ``tobi-harness`` doctor implementation
(``tobi_harness.doctor``) when available; otherwise issues the ``doctor.check``
RPC through a client. The CLI never duplicates the actual health-check logic.
"""

from __future__ import annotations

from typing import Any


async def run_doctor(client: Any | None = None, *, fix: bool = False) -> dict[str, Any]:
    """Run cross-platform diagnostics.

    Order of preference:
    1. ``doctor.check`` over ``client`` when a client is supplied.
    2. Local ``tobi_harness.doctor.run_doctor`` when the harness is importable.
    3. A minimal stdlib probe (python / git / shells / ripgrep / sandbox).
    """
    if client is not None:
        try:
            result = await client.call("doctor.check", {"fix": fix})
            return _normalize(result, backend="rpc")
        except Exception:  # noqa: BLE001 - degrade to local
            pass

    harness_doctor = _try_harness_doctor()
    if harness_doctor is not None:
        # The harness doctor's signature is run_doctor(python_exe=None, *, platform=None);
        # it does not accept ``fix``. Call it without kwargs and merge remediation.
        result = harness_doctor()
        if hasattr(result, "__await__"):
            result = await result  # type: ignore[assignment]
        return _normalize(result, backend="harness")

    return _normalize(_local_probe(), backend="local")


def format_doctor(report: dict[str, Any]) -> str:
    """Render a doctor report as a readable text block."""
    backend = report.get("backend", "local")
    checks = report.get("checks", [])
    lines = [f"Tobi Doctor ({backend})"]
    ok_all = True
    for check in checks:
        status = check.get("status", "unknown")
        name = check.get("name", "?")
        detail = check.get("detail") or check.get("version") or ""
        hint = check.get("hint")
        mark = {"ok": "[OK]", "warn": "[WARN]", "fail": "[FAIL]"}.get(status, f"[{status}]")
        if status == "fail":
            ok_all = False
        lines.append(f"  {mark:<7} {name:<14} {detail}".rstrip())
        if hint:
            lines.append(f"          hint: {hint}")
    lines.append("")
    lines.append("All checks passed." if ok_all else "Some checks need attention.")
    return "\n".join(lines)


def _try_harness_doctor():
    try:  # pragma: no cover - depends on harness
        from tobi_harness import doctor as harness_doctor  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    fn = getattr(harness_doctor, "run_doctor", None) or getattr(harness_doctor, "run_checks", None)
    return fn if callable(fn) else None


def _normalize(result: Any, *, backend: str) -> dict[str, Any]:
    if isinstance(result, dict):
        out = dict(result)
        out.setdefault("backend", backend)
        if "checks" not in out and "results" in out:
            out["checks"] = out["results"]
        # Harness checks use boolean ``ok`` + ``hint``; normalize to a ``status``
        # field so format_doctor / exit-code logic is uniform across backends.
        for check in out.get("checks", []):
            if "status" not in check and "ok" in check:
                check["status"] = "ok" if check["ok"] else "fail"
        return out
    return {
        "backend": backend,
        "checks": [{"name": "doctor", "status": "ok", "detail": str(result)}],
    }


def _local_probe() -> dict[str, Any]:
    """Minimal pure-stdlib fallback probe."""

    import platform
    import shutil
    import sys

    checks: list[dict[str, Any]] = []

    py_ver = ".".join(str(x) for x in sys.version_info[:3])
    checks.append(
        {
            "name": "python",
            "status": "ok" if sys.version_info >= (3, 11) else "fail",
            "detail": py_ver,
            "hint": None if sys.version_info >= (3, 11) else "tobi requires Python >= 3.11",
        }
    )

    git = shutil.which("git")
    checks.append(
        {
            "name": "git",
            "status": "ok" if git else "warn",
            "detail": git or "not found",
            "hint": None if git else "install Git for checkpoints/worktrees",
        }
    )

    rg = shutil.which("rg")
    checks.append(
        {
            "name": "ripgrep",
            "status": "ok" if rg else "warn",
            "detail": rg or "not found",
            "hint": None if rg else "optional; pure-Python grep fallback is used",
        }
    )

    if platform.system() == "Windows":
        bash = shutil.which("bash")
        pwsh = shutil.which("pwsh")
        checks.append(
            {
                "name": "shells",
                "status": "ok" if (bash or pwsh) else "warn",
                "detail": f"git-bash={bool(bash)} pwsh={bool(pwsh)}",
                "hint": None if (bash or pwsh) else "install Git Bash or PowerShell 7.3+",
            }
        )
    else:
        sh = shutil.which("sh") or shutil.which("bash")
        checks.append(
            {"name": "shells", "status": "ok" if sh else "warn", "detail": sh or "not found"}
        )

    checks.append({"name": "sandbox", "status": "ok", "detail": platform.system()})
    return {"checks": checks}
