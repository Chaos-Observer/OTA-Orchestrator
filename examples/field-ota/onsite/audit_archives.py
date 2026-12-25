#!/usr/bin/env python3
"""Audit the ten field releases on their destination nodes without device I/O."""
import argparse
import hashlib
import json
import re
import struct
import subprocess
from pathlib import Path

from stage_release import check_files, inputs, regular


def check_hex(path):
    # Validate Intel HEX records, including EOF. No bootloader address assumptions.
    count = size = 0
    eof = False
    for line in path.read_text(encoding="ascii").splitlines():
        count += 1
        if eof or not re.fullmatch(r":[0-9a-fA-F]+", line):
            raise ValueError(f"{path.name}:{count} unexpected HEX record")
        record = bytes.fromhex(line[1:])
        if len(record) < 5 or len(record) != record[0] + 5 or sum(record) % 256:
            raise ValueError(f"{path.name}:{count} invalid HEX length or checksum")
        kind = record[3]
        if kind == 0:
            size += record[0]
        elif kind in (1, 2, 3, 4, 5):
            expected = {1: 0, 2: 2, 3: 4, 4: 2, 5: 4}
            if record[0] != expected[kind] or record[1:3] != b"\0\0":
                raise ValueError(f"{path.name}:{count} invalid HEX control record")
            eof = kind == 1
        else:
            raise ValueError(f"{path.name}:{count} unknown HEX type")
    if not eof or not size:
        raise ValueError(f"{path.name} incomplete HEX")
    return dict(format="Intel HEX", records=count, data_bytes=size)


def check_fw(path):
    raw = path.read_bytes()
    if len(raw) < 36 or raw[:4] != b"FWV1":
        raise ValueError("missing FWV1 header")
    version, size, crc = struct.unpack_from("<III", raw, 4)
    if size != len(raw) - 36:
        raise ValueError("FWV1 payload size mismatch")
    # Compare metadata as published. No inference of vendor CRC parameters.
    report = regular(path.with_suffix(".txt")).read_text(encoding="utf-8-sig")
    for value in (hashlib.sha256(raw).hexdigest(), f"0x{crc:08X}", f"0x{version:08X}"):
        if value.casefold() not in report.casefold():
            raise ValueError("FWV1 report does not match the file")
    return dict(format="FWV1", data_bytes=size, report_sha256=True, header_matches_report=True)


def check_payload(folder, rows, version, category):
    suffix = {"can": ".fw", "uart": ".hex", "usb": ".hex", "deb": ".deb", "network": ".bin"}[category]
    files = [folder / r["name"] for r in rows if r["role"] == "payload" and r["name"].lower().endswith(suffix)]
    if len(files) != 1 or not files[0].stat().st_size:
        raise ValueError(f"{category} expected one nonempty payload")
    path = files[0]
    if suffix == ".hex":
        return check_hex(path)
    if suffix == ".fw":
        return check_fw(path)
    if suffix == ".deb":
        fields = subprocess.check_output(["dpkg-deb", "-f", str(path), "Package", "Version", "Architecture"],
                                         text=True, timeout=10).splitlines()
        if set(fields) != {"Package: puppeteer-driver", "Version: " + version, "Architecture: arm64"}:
            raise ValueError("unexpected package metadata")
        return dict(format="DEB", architecture="arm64", package="puppeteer-driver")
    return dict(format="opaque", checked="size_and_sha256")


def audit(home):
    config = home / "config"
    records = []
    for file in sorted((config / "manifests").glob("vs-field-*.json")):
        arc = json.loads(file.read_text(encoding="utf8"))
        digest = arc.pop("manifest_hash")
        expected = hashlib.sha256(json.dumps(arc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if digest != "sha256:" + expected:
            raise ValueError(f"manifest digest mismatch: {file.name}")
        version, key = arc["version"], arc["version_set_id"]
        category = key.removeprefix("vs-field-")
        if category not in ("can", "uart", "usb", "network", "deb"):
            raise ValueError("unexpected version set")
        source = config / "archives" / key / version
        _, rows, receipt = inputs({"target_version": {"version": version, "hash": digest},
                                   "runtime": {"artifact_dir": str(source)}, "archive": arc})
        stage = home / "data" / ("stage-" + category)
        dest = stage / "releases" / version
        check_files(source, rows)
        check_files(dest, rows)
        active = json.loads(regular(stage / "current.json").read_text(encoding="utf8"))
        records.append(dict(category=category, active=active == receipt,
                            **receipt, **check_payload(dest, rows, version, category)))
    if not records:
        raise ValueError("no field releases")
    for category in {r["category"] for r in records}:
        if sum(r["active"] for r in records if r["category"] == category) != 1:
            raise ValueError(f"{category} missing or invalid active pointer")
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True, help="completed delivery workspace")
    print(json.dumps(audit(parser.parse_args().home), indent=2))
