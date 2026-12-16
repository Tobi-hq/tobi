"""Shared pytest fixtures for tobi-harness tests.

NOTE: pytest-asyncio is not installed in the target environment, so async tests
are run via the root ``conftest.py`` fallback (``asyncio.run``). We therefore do
NOT use async fixtures — only plain sync fixtures that build isolated ``TOBI_HOME``
trees and kernels.
"""

from __future__ import annotations

import itertools
import os
import sys
from pathlib import Path

import pytest

# Ensure src layout packages are importable when tests run from the repo root.
_ROOT = Path(__file__).resolve().parents[3]
for rel in ("packages/tobi-core/src", "packages/tobi-harness/src"):
    p = str((_ROOT / rel).resolve())
    if p not in sys.path:
        sys.path.insert(0, p)


# ---------------------------------------------------------------------------
# Windows sandbox note: ``tempfile.mkdtemp`` creates directories with a
# protected DACL that the confined token cannot write into, and pytest's tmpdir
# plugin creates its basetemp with ``mode=0o700`` (same effect). We therefore
# provide ``os.makedirs``-based temp dirs under the workspace, which the sandbox
# grants write access to. ``-p no:tmpdir`` disables the stock machinery.
# ---------------------------------------------------------------------------
_TEMP_COUNTER = itertools.count()


def _make_temp_root() -> Path:
    root = _ROOT / ".pytest_work"
    os.makedirs(root, exist_ok=True)
    return root


@pytest.fixture()
def tmp_path():
    root = _make_temp_root()
    p = root / f"case{os.getpid()}_{next(_TEMP_COUNTER)}"
    os.makedirs(p, exist_ok=True)
    return p


@pytest.fixture(scope="session")
def tmp_path_factory():
    class _Factory:
        def mktemp(self, *parts: str) -> Path:
            root = _make_temp_root()
            p = root.joinpath(*parts, f"f{os.getpid()}_{next(_TEMP_COUNTER)}")
            os.makedirs(p, exist_ok=True)
            return p

        def getbasetemp(self) -> Path:
            return _make_temp_root()

    return _Factory()


@pytest.fixture(autouse=True)
def _isolate_tobi_home(tmp_path, monkeypatch):
    home = tmp_path / "dot-tobi"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TOBI_HOME", str(home))
    return home


@pytest.fixture()
def tobi_home(_isolate_tobi_home):
    return _isolate_tobi_home


@pytest.fixture()
def workspace(tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    return ws


@pytest.fixture()
def kernel(tobi_home, workspace):
    from tobi_harness.kernel import ServerKernel

    return ServerKernel(workspace_root=str(workspace))
