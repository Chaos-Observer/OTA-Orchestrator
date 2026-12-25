#!/usr/bin/env python3
"""Protocol 2.0 example. Publish verified files locally without running them."""
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path


def regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular file: {path.name}")
    return path


def check_files(path, rows):
    if path.is_symlink() or not path.is_dir():
        raise ValueError("release directory unavailable")
    if {p.name for p in path.iterdir()} != {row["name"] for row in rows}:
        raise ValueError("release contents differ from manifest")
    for row in rows:
        file = regular(path / row["name"])
        sha = hashlib.sha256()
        with file.open("rb") as src:
            for block in iter(lambda: src.read(1024 * 1024), b""):
                sha.update(block)
        if file.stat().st_size != row["size"] or "sha256:" + sha.hexdigest() != row["hash"]:
            raise ValueError("size or SHA-256 mismatch: " + file.name)


def inputs(ctx):
    version = ctx["target_version"]["version"]
    digest = ctx["target_version"]["hash"]
    source = Path(ctx["runtime"]["artifact_dir"])
    rows = ctx["archive"]["artifact_list"]
    if (not re.fullmatch(r"\d+(?:\.\d+)+", version) or source.name != version
            or not re.fullmatch("sha256:[0-9a-f]{64}", digest)):
        raise ValueError("invalid archive identity")
    if not rows or not any(r["role"] == "payload" for r in rows):
        raise ValueError("no payload")
    names = set()
    for row in rows:
        name = row["name"]
        if (not isinstance(name, str) or not name or name in (".", "..")
                or re.search(r"[/\\:\x00-\x1f]", name) or name.casefold() in names):
            raise ValueError("unsafe or duplicate artifact name")
        if row["relative_path"] != f"archives/{source.parent.name}/{version}/{name}":
            raise ValueError("artifact does not belong to this archive")
        names.add(name.casefold())
    return source, rows, dict(version=version, manifest_hash=digest, files=len(rows),
                              bytes=sum(r["size"] for r in rows))


def stage(source, dest, rows):
    check_files(source, rows)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".stage-") as tmp:
            for row in rows:
                shutil.copyfile(regular(source / row["name"]), Path(tmp) / row["name"])
            check_files(Path(tmp), rows)
            Path(tmp).rename(dest)
    # A restart can leave an already published directory. Never overwrite it.
    check_files(dest, rows)


def publish(path, details):
    name = path.with_name(".pointer-" + uuid.uuid4().hex)
    try:
        with name.open("x", encoding="utf8") as f:
            json.dump(details, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)
    actual = json.loads(regular(path).read_text(encoding="utf8"))
    if actual != details:
        raise ValueError("active release receipt differs from request")
    return actual


def deliver(ctx):
    source, rows, receipt = inputs(ctx)
    data = Path(ctx["runtime"]["data_dir"])
    releases = data / "releases"
    if releases.is_symlink():
        raise ValueError("invalid release root")
    releases.mkdir(exist_ok=True)
    dest = releases / receipt["version"]
    if ctx["action"] == "stage":
        stage(source, dest, rows)
        return {"status": "SUCCESS", "progress": 80, "data": {"staged": receipt}}
    if ctx["action"] != "verify" or ctx["context"].get("staged") != receipt:
        raise ValueError("matching staging receipt required")
    check_files(dest, rows)
    actual = publish(data / "current.json", receipt)
    return {"status": "SUCCESS", "progress": 100, "current_version": actual["version"],
            "self_accept_result": {"passed": True, "method": "file_readback_sha256"},
            "data": {"delivery": actual, "operation": "files_only"}}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--entry", default="")
    args = parser.parse_args()
    request = json.load(sys.stdin)
    try:
        if args.entry and request.get("entrypoint") != args.entry:
            raise ValueError("entrypoint mismatch: expected %s" % args.entry)
        result = deliver(request)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result = {"status": "REJECTED", "error_code": "FIELD_ENTRY_MISMATCH" if "entrypoint mismatch" in str(exc) else "FIELD_DELIVERY_FAILED", "message": str(exc)[:180]}
    result.update(task_id=request["task_id"], operation_id=request["operation_id"],
                  protocol_version="2.0", timestamp=datetime.now(timezone.utc).isoformat(),
                  nonce=uuid.uuid4().hex)
    print(json.dumps(result))
