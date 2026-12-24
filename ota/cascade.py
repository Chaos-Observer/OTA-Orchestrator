"""One-hop, replaceable status snapshots. No commands or raw log forwarding."""
from collections import Counter

from .errors import classify

MAX_ISSUES = 20
MAX_REASONS = 32
STATES = ("UNKNOWN", "RUNNING", "SUCCESS", "DEGRADED", "ABORTED")
COUNT_KEYS = ("success", "running", "failed", "rejected", "cancelled")
FAILURE = {"WAIT_CONFIRM": "failed", "FAILED": "failed",
           "CANCELLED": "cancelled", "REJECTED": "rejected"}
FIELDS = {"path", "code", "message", "instance_id", "run_id", "task_id",
          "operation_id", "device_id", "stage"}


def _issue(node, code, message, **refs):
    return dict(path=[node], code=code[:100], message=message[:300],
                **{k: str(v)[:256] for k, v in refs.items() if v})


def _combine(states):
    if any(v in ("ABORTED", "DEGRADED") for v in states):
        return "DEGRADED"
    if not states or all(v == "UNKNOWN" for v in states):
        return "UNKNOWN"
    return "SUCCESS" if all(v == "SUCCESS" for v in states) else "RUNNING"


def snapshot(fw, *, emit=False, aggregate=None):
    """Fold each direct child exactly once. Limits apply to examples, never to totals."""
    with fw.store.transaction(read_only=not emit):
        if emit:
            fw.scan_stale()
        children = fw.child_statuses()
        states, issues, counts = [], [], Counter()
        total = 0
        reasons = Counter()
        for child, meta in sorted(children.items()):
            states.append("DEGRADED" if meta["stale"] else meta["status"])
            if meta.get("missing"):
                total += 1
                reasons["MISSING"] += 1
                issues.append(dict(path=[fw.node_id, child], code="MISSING",
                                   message="必选下级节点尚未上报"))
            if meta["stale"]:
                total += 1
                reasons["STALE"] += 1
                issues.append(dict(path=[fw.node_id, child], code="STALE",
                                   message="下级节点心跳已过期"))
            report = meta.get("report", {})
            counts.update(report.get("counts", {}))
            reasons.update(report.get("reasons", {}))
            total += report.get("issue_count", 0)
            for item in report.get("issues", []):
                if len(issues) < MAX_ISSUES:
                    issues.append(dict(item, path=[fw.node_id] + item["path"]))
            if not report and meta["status"] in ("ABORTED", "DEGRADED"):
                total += 1
                reasons[meta["status"]] += 1
                issues.append(dict(path=[fw.node_id, child], code=meta["status"],
                                   message="旧版节点报告异常，未提供明细"))

        for rid in fw.store.cascade_heads():
            run = fw.get_run(rid)
            if not run:
                continue
            states.append(run.status.value)
            before = total
            for task in run.tasks:
                state = task.state.value
                counts[FAILURE.get(state, "success" if state == "SUCCESS" else "running")] += 1
                if state not in FAILURE:
                    continue
                total += 1
                code = str(task.error_code or state)[:100]
                reasons[code] += 1
                if len(issues) < MAX_ISSUES:
                    message = task.message or {"CANCELLED": "操作已取消", "REJECTED": "目标被拒绝",
                                               "PROGRAM_UNCERTAIN": "现场操作结果待核实"}.get(code)
                    issues.append(_issue(fw.node_id, code, message or classify(code).description,
                                         instance_id=run.instance_id, run_id=rid, task_id=task.task_id,
                                         device_id=task.device_id, stage=task.stage,
                                         operation_id=task.execution.get("id")))
            if run.status.value == "ABORTED" and total == before:
                total += 1
                reasons["ABORTED"] += 1
                issues.append(_issue(fw.node_id, "ABORTED", "切换单已中止", run_id=rid))
        if aggregate is not None:
            if aggregate not in STATES:
                raise ValueError("未知级联状态")
            if aggregate in ("ABORTED", "DEGRADED") and total == 0:
                reasons[aggregate] += 1
                issues.append(_issue(fw.node_id, aggregate, "节点报告异常"))
                total += 1
            states.append(aggregate)
        status = "DEGRADED" if total else _combine(states)
        if not states and emit:
            status = fw.view_status
            if status in ("DEGRADED", "ABORTED"):
                reasons[status] += 1
                issues.append(_issue(fw.node_id, status, "节点报告异常"))
                total += 1
        result = dict(protocol=1, node_id=fw.node_id, level=fw.level, status=status,
                      node_attributes=dict(getattr(fw, "node_attributes", {}) or {}),
                      stream_mode=getattr(getattr(fw, "workspace", None), "stream_mode", "disabled"),
                      counts={key: counts[key] for key in COUNT_KEYS}, issue_count=total)
        if total:
            result["issues"] = issues[:MAX_ISSUES]
            groups = sorted(reasons, key=lambda code: (-reasons[code], code))
            result["reasons"] = {key: reasons[key] for key in groups[:MAX_REASONS]}
            result["other_reasons"] = total - sum(result["reasons"].values())
        if emit:
            result["sequence"] = fw.store.next_report_sequence(fw.node_id)
        return result


def _validate(parent, frame):
    required = {"protocol", "node_id", "level", "sequence", "status", "counts", "issue_count"}
    if (not isinstance(frame, dict) or not required.issubset(frame)
            or set(frame) - required - {"issues", "reasons", "other_reasons",
                                        "node_attributes", "stream_mode"}
            or type(frame["protocol"]) is not int or frame["protocol"] != 1):
        raise ValueError("级联报告格式错误")
    node = frame["node_id"]
    from .identity import normalize_node_attributes
    try:
        normalize_node_attributes(frame.get("node_attributes", {}))
    except ValueError as exc:
        raise ValueError("node_attributes is invalid") from exc
    if "stream_mode" in frame and frame["stream_mode"] not in ("disabled", "push", "upstream", "downstream", "bidirectional"):
        raise ValueError("stream_mode is invalid")
    if (not isinstance(node, str) or not node.strip() or node == parent.node_id
            or type(frame["level"]) is not int or frame["level"] <= parent.level):
        raise ValueError("级联来源或层级无效")
    counts = frame["counts"]
    if not isinstance(counts, dict) or set(counts) != set(COUNT_KEYS):
        raise ValueError("级联统计字段错误")
    if any(type(n) is not int or n < 0 for n in [*counts.values(), frame["issue_count"], frame["sequence"]]) or not frame["sequence"]:
        raise ValueError("级联统计或序号无效")
    status = frame["status"]
    issues = frame.get("issues", [])
    if (status not in STATES or not isinstance(issues, list)
            or len(issues) != min(frame["issue_count"], MAX_ISSUES)
            or bool(issues) != (status in ("DEGRADED", "ABORTED"))
            or frame["issue_count"] < counts["failed"] + counts["cancelled"] + counts["rejected"]
            or (status == "SUCCESS" and counts["running"])):
        raise ValueError("级联状态与明细不一致")
    reasons, other = frame.get("reasons", {}), frame.get("other_reasons", 0)
    if (not isinstance(reasons, dict) or len(reasons) > MAX_REASONS
            or type(other) is not int or other < 0
            or any(not isinstance(key, str) or not 1 <= len(key) <= 100
                   or type(value) is not int or value < 1 for key, value in reasons.items())
            or sum(reasons.values()) + other != frame["issue_count"]):
        raise ValueError("级联原因统计与异常总数不一致")
    for item in issues:
        if (not isinstance(item, dict) or set(item) - FIELDS or not {"code", "message", "path"} <= set(item)
                or any(not isinstance(v, str) or len(v) > 300 for k, v in item.items() if k != "path")):
            raise ValueError("失败明细格式错误")
        path = item["path"]
        if (not isinstance(path, list) or not path or path[0] != node or parent.node_id in path
                or not all(isinstance(part, str) and part for part in path) or len(set(path)) != len(path)):
            raise ValueError("失败来源路径无效")


def accept(fw, report):
    """Acknowledge storage only. Replayed frames never renew a heartbeat."""
    _validate(fw, report)
    node, seq = report["node_id"], report["sequence"]
    with fw._atomic():
        previous = fw.store.load_child_views_meta().get(node, {})
        old_seq = previous.get("report", {}).get("sequence", 0)
        if seq <= old_seq:
            return dict(accepted=False, node_id=node, sequence=seq, latest=old_seq,
                        reason="duplicate" if seq == old_seq else "out_of_order")
        fw.store.save_child_view(node, report["level"], report["status"],
                                 last_seen=fw.clock(), report=report)
        stale = previous.get("stale", False)
        if stale or previous.get("status") != report["status"] or (
                previous.get("report", {}).get("issues") != report.get("issues")):
            detail = dict(from_node=node, from_level=report["level"], status=report["status"],
                          sequence=seq, issue_count=report["issue_count"], was_stale=stale)
            fw._audit("child_status_reported", "framework", detail, origin_level=report["level"])
            if stale:
                fw._audit("child_view_recovered", "framework", detail, origin_level=report["level"])
        if report["status"] in ("DEGRADED", "ABORTED"):
            fw.degraded_reports += 1
        fw.recompute_view()
        return dict(accepted=True, node_id=node, sequence=seq, upper_view=fw.view_status)
