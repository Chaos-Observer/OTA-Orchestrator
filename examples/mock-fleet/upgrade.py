"""Local test program. Verifies a synthetic artifact without contacting equipment."""
import hashlib
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path


def main(ctx):
    response = {k: ctx[k] for k in ("protocol_version", "operation_id", "task_id")}
    version = ctx["target_version"]["version"]
    params = ctx["parameters"]
    response.update(timestamp=datetime.now(timezone.utc).isoformat(), nonce=uuid.uuid4().hex,
                    status="SUCCESS", current_version=version, self_accept_result={"passed": True})
    if ctx.get("selftest"):
        return response
    item = ctx["archive"]["artifact_list"][0]
    root = Path(__file__).resolve().parents[3] / "archives"
    file = root / params["series"] / version / item["name"]
    if root not in file.resolve().parents or not file.is_file():
        response.update(status="FAILED", error_code="MOCK_FILE_MISSING")
    elif "sha256:" + hashlib.sha256(file.read_bytes()).hexdigest() != item["hash"]:
        response.update(status="FAILED", error_code="MOCK_HASH")
    elif params.get("fail_on") == version:
        response.update(status="FAILED", error_code="MOCK_VERIFY", message="模拟回读校验失败")
    return response


if __name__ == "__main__":
    print(json.dumps(main(json.load(sys.stdin))))
