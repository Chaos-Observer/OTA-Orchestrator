"""Protocol demonstration only. No hardware access."""
import json
import sys
import uuid
from datetime import datetime, timezone

ctx = json.load(sys.stdin)
action = ctx["action"]
response = {k: ctx[k] for k in ("protocol_version", "operation_id", "task_id")}
response.update(timestamp=datetime.now(timezone.utc).isoformat(), nonce=uuid.uuid4().hex,
                status="SUCCESS", current_version=ctx["target_version"]["version"],
                self_accept_result={"passed": True})
if action == "probe":
    response["data"] = {"online": ctx["parameters"].get("demo_online", True),
                        "current_version": "1.0.0", "health": "normal", "upgrade_allowed": True}
if action == "prepare":
    response["data"] = {"profile": ctx["parameters"]["profile"]}
if action in ("execute", "resume"):
    response.update(status="RUNNING", progress=40, data={"ticket": ctx["operation_id"]})
if action == "pause":
    response.update(status="PAUSED")
if action == "cancel":
    response.update(status="CANCELLED")
if action == "query" and not ctx.get("selftest"):
    assert ctx["context"]["ticket"] == ctx["operation_id"]
    response["data"] = {"confirmed": True}
if action == "verify" and ctx["run_kind"] == "switch" and not ctx.get("selftest"):
    assert ctx["context"]["confirmed"]
print(json.dumps(response))
