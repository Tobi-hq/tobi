"""Root pytest configuration for the Tobi monorepo.

pytest-asyncio may not be installed in every environment (the harness targets a
zero-extra-dependency Python workflow). To keep ``async def`` tests runnable
everywhere, we install a minimal collector hook that runs coroutine test
functions via ``asyncio.run`` when pytest-asyncio is absent. If the plugin IS
available, it takes precedence and this hook is a harmless no-op.
"""

from __future__ import annotations

import asyncio
import inspect
import itertools
import os
from pathlib import Path

import pytest

try:  # prefer the real plugin when present
    import pytest_asyncio  # noqa: F401

    _HAS_PYTEST_ASYNCIO = True
except ImportError:  # pragma: no cover - environment dependent
    _HAS_PYTEST_ASYNCIO = False


def pytest_configure(config):  # noqa: D401
    config.addinivalue_line("markers", "asyncio: async test run via asyncio.run fallback")


def pytest_pyfunc_call(pyfuncitem):
    if _HAS_PYTEST_ASYNCIO:
        return None
    testfunction = pyfuncitem.obj
    if not inspect.iscoroutinefunction(testfunction):
        return None
    funcargs = pyfuncitem.funcargs
    testargs = {
        arg: funcargs[arg] for arg in pyfuncitem._fixtureinfo.argnames if arg in funcargs
    }
    asyncio.run(testfunction(**testargs))
    return True


_ROOT = Path(__file__).resolve().parent
# Prevent any git subprocess running under .pytest_work from walking upward into
# the monorepo .git directory if a test creates a partial/broken .git folder.
_existing_ceil = os.environ.get("GIT_CEILING_DIRECTORIES", "").strip()
_ceil_parts = [p for p in _existing_ceil.split(os.pathsep) if p] if _existing_ceil else []
if str(_ROOT) not in _ceil_parts:
    _ceil_parts.append(str(_ROOT))
os.environ["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(_ceil_parts)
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
