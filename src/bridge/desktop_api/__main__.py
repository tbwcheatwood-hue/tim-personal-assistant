"""Module entrypoint for `python -m bridge.desktop_api`."""

from __future__ import annotations

from bridge.desktop_api.app import main

if __name__ == "__main__":
    raise SystemExit(main())
