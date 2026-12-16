"""Module entry point so ``python -m tobi_cli`` behaves like the ``tobi`` script."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    try:
        from tobi_harness.tls import configure_tls

        configure_tls()
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
