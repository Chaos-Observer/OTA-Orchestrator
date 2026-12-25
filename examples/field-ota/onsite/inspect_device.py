#!/usr/bin/env python3
"""Protocol 2.0. Only query installed versions, including during switch requests."""
import json
import re
import runpy
import time
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

TOOLS = Path(__file__).resolve().parent / "tools"
VERSION = r"[vV]?(\d+(?:\.\d+){2})(?:_[\w.-]+)?"
PATTERNS = {
    # CAN and mcucfg also print the tool or SDK version. Never use it.
    "can": r"^\s*(?:mcu(?: firmware)? version|固件版本|MCU版本)\s*[:：]\s*",
    "uart": r"^\s*(?:✓\s*)?版本号\s*[:：]\s*",
    "usb": r"^\s*",
    "network": r"^\s*mcu version:\s*",
    "deb": r"^install ok installed\s+",
}


class NoResponse(ValueError):
    """The configured reader ran, but the target did not respond."""


def read_command(kind, params):
    if kind == "deb":
        return ["dpkg-query", "-W", "-f=${Status} ${Version}", "puppeteer-driver"]
    if kind == "network":
        return [str(TOOLS / "mcucfg"), "ver"]
    if kind == "can":
        bus = params["interface"]
        if not re.fullmatch(r"can[0-9]+", bus):
            raise ValueError("invalid CAN interface")
        return [str(TOOLS / "mcu_version"), bus, str(int(params["tx_id"])), str(int(params["rx_id"]))]
    if kind != "uart":
        raise ValueError("unsupported query")
    return [sys.executable, "-B", str(TOOLS / "ota_update_gripper.py"), "--check-only",
            "--port", serial_port(params), "--baud", str(int(params["baud"]))]


def serial_port(params):
    port = Path(params["port"])
    if not port.is_absolute() or not port.is_char_device():
        raise ValueError("configured serial device is unavailable")
    return str(port)


def usb_version(params):
    import serial
    # Use the vendor's parser (including checksum). Never enter its update CLI.
    tool = runpy.run_path(str(TOOLS / "ota_update_glove.py"), run_name="glove_protocol")
    cmd = tool["CMD_GET_VERSION"]
    query = bytes([tool["HEADER"], cmd, 0, cmd, tool["FOOTER"]])
    with serial.Serial(serial_port(params), int(params["baud"]), timeout=0.03,
                       write_timeout=1, exclusive=True) as port:
        # Some CDC devices discard the first request after opening the port.
        for delay in (0.45, 0.4, 0.9):
            time.sleep(delay)
            port.reset_input_buffer()
            port.write(query)
            deadline = time.monotonic() + 1.2
            data = b""
            while time.monotonic() < deadline:
                data = (data + port.read(128))[-4096:]
                payload = tool["parse_response"](data, cmd)
                if payload:
                    return parse_version("usb", payload.decode("ascii").strip("\x00"))
    raise NoResponse("USB version query timed out after 3 attempts")


def parse_version(kind, output):
    match = re.search(PATTERNS[kind] + "(" + VERSION + r")\s*$", output, re.I | re.M)
    if not match:
        raise ValueError("device version missing from query response")
    return match[2], match[1]


def query(kind, params):
    if kind == "usb":
        return usb_version(params)
    # Vendor tools create or rotate files in their working directory.
    with tempfile.TemporaryDirectory(prefix="ota-query-") as scratch:
        proc = subprocess.run(read_command(kind, params), cwd=scratch, timeout=10,
                              text=True, errors="replace", capture_output=True, stdin=subprocess.DEVNULL)
    if proc.returncode:
        detail = (proc.stdout.strip() or proc.stderr.strip() or "no response").splitlines()[-1]
        message = f"{kind} query exited {proc.returncode}: {detail[:120]}"
        if "mcu not response" in detail.lower() or "无响应" in detail:
            raise NoResponse(message)
        raise ValueError(message)
    return parse_version(kind, proc.stdout)


def observe(params):
    version, raw = query(params["category"], params)
    attributes = {"raw_version": raw, "operation": "verify_only"}
    health = "已读版本，仅核验"
    if params["category"] == "network":
        # The manifest key for a network bundle is independent of its MCU's version.
        mapping = params.get("reported_versions", {})
        if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str) and v
                                                   for k, v in mapping.items()):
            raise ValueError("invalid reported_versions")
        attributes["version_mapped"] = version in mapping
        if version in mapping:
            version = mapping[version]
        else:
            health = "档号映射未确认"
    return {"online": True, "current_version": version, "health": health,
            "version_comparable": attributes.get("version_mapped", True),
            "upgrade_allowed": False, "attributes": attributes}


def inspect(ctx):
    is_probe = ctx["action"] == "probe"
    if not is_probe and ctx["action"] != "verify_installed":
        raise ValueError("unrecognized action")
    try:
        data = observe(ctx["parameters"])
    except NoResponse as exc:
        data = {"online": False, "health": "no_response", "attributes": {"reason": str(exc)[:180]}}
    except (ImportError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {"status": "REJECTED", "error_code": "FIELD_READER_ERROR", "message": str(exc)[:180]}
    if is_probe:
        return {"status": "SUCCESS", "data": data}
    if not data["online"]:
        return {"status": "REJECTED", "error_code": "FIELD_QUERY_FAILED",
                "message": data["attributes"]["reason"], "data": data}
    installed = data["current_version"]
    target = ctx["target_version"]["version"]
    if data["attributes"].get("version_mapped") is False:
        return {"status": "REJECTED", "error_code": "FIELD_VERSION_UNMAPPED",
                "message": f"MCU {installed} 没有经确认的版本档映射，无法核验 {target}。未写入。",
                "current_version": installed, "data": data}
    if installed != target:
        return {"status": "REJECTED", "error_code": "FIELD_VERSION_DIFFERENT",
                "message": f"仅核验，实读 {installed}，目标 {target}。未写入。",
                "current_version": installed, "data": data}
    return {"status": "SUCCESS", "current_version": installed, "progress": 100,
            "self_accept_result": {"passed": True, "method": "readback_only"}, "data": data}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--entry", default="")
    args = parser.parse_args()
    request = json.load(sys.stdin)
    try:
        if args.entry and request.get("entrypoint") != args.entry:
            raise ValueError("entrypoint mismatch: expected %s" % args.entry)
        result = inspect(request)
    except (ValueError, TypeError, KeyError) as error:
        result = {"status": "REJECTED", "error_code": "FIELD_ENTRY_MISMATCH" if "entrypoint mismatch" in str(error) else "FIELD_CONFIG", "message": str(error)[:160]}
    result.update(task_id=request["task_id"], operation_id=request["operation_id"],
                  protocol_version="2.0", timestamp=datetime.now(timezone.utc).isoformat(),
                  nonce=uuid.uuid4().hex)
    print(json.dumps(result))
