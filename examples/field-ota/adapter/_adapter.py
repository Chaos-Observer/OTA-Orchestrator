#!/usr/bin/env python3
"""Safe field adapter for rehearsal only.

This adapter implements the framework stdin/stdout contract and never touches
CAN, UART, USB, SSH, or network devices. Replace it with a field-owned adapter
when a real rollout is approved.
"""
import json
import sys
import uuid
from datetime import datetime, timezone, timedelta


def now(last):
    value = datetime.now(timezone.utc)
    if last:
        try:
            old = datetime.fromisoformat(str(last))
            if old.tzinfo is None:
                old = old.replace(tzinfo=timezone.utc)
            if old >= value:
                value = old + timedelta(microseconds=1)
        except ValueError:
            pass
    return value.isoformat()


def main(entry):
    try:
        ctx = json.load(sys.stdin)
        params = ctx.get("parameters") or {}
        target = ctx.get("target_version") or {}
        response = {
            "task_id": ctx.get("task_id", ""),
            "status": "SUCCESS" if entry == "self_accept" else "RUNNING",
            "timestamp": now(ctx.get("last_accepted_ts", "")),
            "nonce": uuid.uuid4().hex,
            "current_version": target.get("version", ""),
            "stage": entry,
            "progress": {"precheck": 0, "fetch_artifacts": 20, "build_manifest": 40,
                         "apply_update": 80, "handle_rollback": 80,
                         "self_accept": 100, "handle_failure": 100}.get(entry, -1),
            "log_ref": "field-rehearsal://%s/%s" % (ctx.get("device_id", ""), entry),
            "data": {"simulation": True, "transport": params.get("transport", "unknown")},
        }
        if entry == "precheck":
            response["hw_model"] = params.get("hw_model", ctx.get("instance_id", "field-device"))
        if entry == "self_accept":
            response["self_accept_result"] = {"passed": True}
        print(json.dumps(response, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"task_id": "", "status": "FAILED", "timestamp": now(""),
                          "nonce": uuid.uuid4().hex, "self_accept_result": {"passed": False},
                          "error_code": "ADAPTER_ERROR", "message": str(exc)[:300]}))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "unknown"))
