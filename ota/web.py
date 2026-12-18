"""Compatibility import for the separately installed ota-manage-web package."""
from ota_web.server import *  # noqa: F401,F403

if __name__ == "__main__":
    raise SystemExit(main())
