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
CAN_SFF_MASK = 0x7FF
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


def parse_can_id(value):
    """Parse a standard CAN arbitration ID from decimal or 0x notation."""
    try:
        if isinstance(value, bool):
            raise ValueError
        text = str(value).strip()
        parsed = int(text, 16 if text.lower().startswith("0x") else 10)
    except (TypeError, ValueError) as exc:
        raise ValueError("CAN ID must be decimal or 0x-prefixed integer") from exc
    if not 0 <= parsed <= CAN_SFF_MASK:
        raise ValueError("standard CAN ID must be in range 0..0x7ff")
    return parsed


def positive_millis(value, name, maximum):
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if parsed < 0 or parsed > maximum:
        raise ValueError(f"{name} must be in range 0..{maximum}")
    return parsed


def read_command(kind, params):
    if kind == "deb":
        return ["dpkg-query", "-W", "-f=${Status} ${Version}", "puppeteer-driver"]
    if kind == "network":
        return [str(TOOLS / "mcucfg"), "ver"]
    if kind == "can":
        bus = params["interface"]
        if not re.fullmatch(r"can[0-9]+", bus):
            raise ValueError("invalid CAN interface")
        command = [sys.executable, "-B", str(TOOLS / "can_probe.py"),
                   bus, str(parse_can_id(params["tx_id"])),
                   str(parse_can_id(params["rx_id"]))]
        if "timeout_ms" in params:
            command.extend(["--timeout-ms", str(positive_millis(params["timeout_ms"], "timeout_ms", 60000))])
        if "drain_ms" in params:
            command.extend(["--drain-ms", str(positive_millis(params["drain_ms"], "drain_ms", 5000))])
        if params.get("strict_rx_id") is True:
            command.append("--strict-rx-id")
        return command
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


def parse_can_response(output):
    match = re.search(
        r"CAN response:\s*id=0x([0-9a-f]+)\s+configured_rx=0x([0-9a-f]+)\s+payload=([0-9a-f]+)",
        output, re.I)
    if not match:
        return {}
    response_id = int(match.group(1), 16)
    configured_rx = int(match.group(2), 16)
    return {
        "response_id": response_id,
        "rx_id": configured_rx,
        "configured_rx_id": configured_rx,
        "rx_id_mismatch": response_id != configured_rx,
        "payload": match.group(3).lower(),
    }


def query(kind, params, return_details=False):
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
    parsed = parse_version(kind, proc.stdout)
    if return_details and kind == "can":
        return (*parsed, parse_can_response(proc.stdout))
    return parsed


def observe(params):
    if params["category"] == "can":
        version, raw, can_details = query(params["category"], params, return_details=True)
    else:
        version, raw = query(params["category"], params)
        can_details = {}
    attributes = {"raw_version": raw, "operation": "verify_only", **can_details}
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
