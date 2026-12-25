#!/usr/bin/env python3
"""Start the field Web UI for remote access with a private token file."""

import argparse
import subprocess
import sys
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description="serve OTA Web from a field workspace")
    parser.add_argument("workspace", help="workspace directory")
    parser.add_argument("port", type=int, nargs="?", default=28741)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--writable", action="store_true")
    args = parser.parse_args(argv)
    workspace = Path(args.workspace).expanduser().resolve()
    token_file = workspace / "web.token"
    if not token_file.is_file():
        parser.error("missing private token file: %s" % token_file)
    command = [
        sys.executable, "-m", "ota_web.server",
        "--home", str(workspace),
        "--host", args.host,
        "--port", str(args.port),
        "--token-file", str(token_file),
    ]
    if args.writable:
        command.append("--writable")
    return subprocess.call(command)


if __name__ == "__main__":
    raise SystemExit(main())
