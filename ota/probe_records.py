"""Durable, append-only records for one-shot cascade device observations.

One declaration per node precedes its observations. Sequence numbers are local
to a job and a hop. Neither a slow branch nor a lost reply delays other rows.
"""
import json
import math
import sqlite3

from .workspace import ID


MAX_TREE_NODES = 2000
MAX_DEVICES_PER_NODE = 10000
MAX_CHILDREN_PER_NODE = 256
MAX_TOTAL_DEVICES = 20000
MAX_LEVEL = 256
MAX_RECORD_BYTES = 128 * 1024
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
RETENTION = 3600


def load(fw, rid):
    row = fw.store.conn.execute("SELECT data FROM cascade_probe_jobs WHERE id=?", (rid,)).fetchone()
    if not row:
        return None
    job = json.loads(row[0])
    persisted = fw.store.conn.execute(
        "SELECT child,level,remaining,seq FROM cascade_probe_branches WHERE job=?", (rid,)).fetchall()
    if persisted:
        job["children"] = {r["child"]: dict(level=r["level"], remaining=r["remaining"], seq=r["seq"])
                           for r in persisted}
    else:
        job.setdefault("children", {})
    return job


def save(fw, job, *, initialize=False, dirty_children=()):
    """Write compact counters separately from immutable topology to bound write amplification."""
    if complete(job) and job.get("completed_at") is None:
        job["completed_at"] = fw.clock()
    dirty = bool(job["parent_node"]) and job["acked"] < job["revision"]
    compact = dict(job)
    compact.pop("children", None)
    fw.store.conn.execute(
        "INSERT INTO cascade_probe_jobs(id,data,expires,upstream,dirty) VALUES(?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET data=excluded.data,dirty=excluded.dirty",
        (job["id"], json.dumps(compact, allow_nan=False), job["expires"], job["parent_node"], dirty))
    selected = set(job["children"]) if initialize else set(dirty_children)
    for child in selected:
        branch = job["children"][child]
        fw.store.conn.execute(
            "INSERT INTO cascade_probe_branches(job,child,level,remaining,seq) VALUES(?,?,?,?,?) "
            "ON CONFLICT(job,child) DO UPDATE SET level=excluded.level,remaining=excluded.remaining,"
            "seq=excluded.seq",
            (job["id"], child, branch["level"], branch["remaining"], branch["seq"]))


def matches(scope, node, level):
    return (not scope.get("node_ids") or node in scope["node_ids"]) and (
        not scope.get("levels") or level in scope["levels"])


def selected(scope, iid, did):
    return (not scope.get("instance_ids") or iid in scope["instance_ids"]) and (
        not scope.get("device_ids") or did in scope["device_ids"])


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _declaration(db, rid, node):
    row = db.execute("SELECT data FROM cascade_probe_records WHERE job=? AND node=? "
                     "AND instance='' AND device=''", (rid, node)).fetchone()
    if not row:
        raise ValueError("probe node was not declared")
    return json.loads(row[0])


def _check_declaration(db, job, record, child):
    if set(record) != {"node_id", "level", "path", "expected", "children", "status", "message", "restricted", "truncated"}:
        raise ValueError("invalid probe node fields")
    path, level, node = record["path"], record["level"], record["node_id"]
    count, children = record["expected"], record["children"]
    if (type(level) is not int or not 1 <= level <= MAX_LEVEL
            or not isinstance(path, list) or not 1 <= len(path) <= level
            or not all(map(valid_id, path)) or path[-1] != node or len(set(path)) != len(path)
            or not isinstance(children, dict) or len(children) > MAX_CHILDREN_PER_NODE
            or not all(valid_id(k) and k not in path and type(v) is int and level < v <= MAX_LEVEL
                       for k, v in children.items())
            or type(count) is not int or not 0 <= count <= MAX_DEVICES_PER_NODE
            or type(record["restricted"]) is not bool or type(record["truncated"]) is not bool
            or record["status"] not in ("selected", "no_match", "skipped", "denied", "failed")
            or (record["status"] == "selected") != bool(count)
            or not isinstance(record["message"], str) or len(record["message"]) > 300):
        raise ValueError("invalid probe node declaration")
    if child:
        prefix = job.get("path", [job["node"]])
        if (len(path) <= len(prefix) or path[:len(prefix)] != prefix
                or path[len(prefix)] != child):
            raise ValueError("probe path does not start at the authenticated child")
        parent = _declaration(db, job["id"], path[-2])
        if parent["path"] != path[:-1] or parent["children"].get(node) != level:
            raise ValueError("probe path or level differs from its parent declaration")
        if count and not matches(job["scope"], node, level):
            raise ValueError("probe node outside requested scope")
    elif (node != job["node"] or path != job.get("path", [job["node"]])
          or level != job["level"]):
        raise ValueError("local probe declaration differs from request identity")
    job["nodes"] += len(children)
    job["devices"] += count
    if job["nodes"] > MAX_TREE_NODES or job["devices"] > MAX_TOTAL_DEVICES:
        raise ValueError("probe tree exceeds the node or device limit")
    return count + len(children)


def _check_device(db, job, record, child):
    dev = record["device"]
    if set(record) != {"node_id", "device"} or not isinstance(dev, dict):
        raise ValueError("invalid probe device record")
    iid, did = dev.get("instance_id"), dev.get("device_id")
    sample = dev.get("probe")
    if (not valid_id(iid) or not valid_id(did)
            or not isinstance(sample, dict) or sample.get("device_id") != did
            or sample.get("result") not in ("ok", "busy", "changed", "expired", "failed", "interrupted")
            or not isinstance(sample.get("error", ""), str)
            or (sample["result"] == "ok" and type(dev.get("online")) is not bool)
            or (sample["result"] != "ok" and dev.get("online") is not None)
            or (dev.get("version_matches") is not None and type(dev["version_matches"]) is not bool)
            or not isinstance(dev.get("attributes", {}), dict)
            or not all(dev.get(key) is None or isinstance(dev[key], str)
                       for key in ("current_version", "target_version", "health"))
            or (dev.get("observed_at") is not None and
                (type(dev["observed_at"]) not in (int, float) or not math.isfinite(dev["observed_at"])))):
        raise ValueError("invalid probe observation")
    node = _declaration(db, job["id"], record["node_id"])
    if child:
        prefix = job.get("path", [job["node"]])
        if (len(node["path"]) <= len(prefix) or node["path"][:len(prefix)] != prefix
                or node["path"][len(prefix)] != child
                or not selected(job["scope"], iid, did)):
            raise ValueError("probe observation outside requested branch or scope")
    elif node["path"] != job.get("path", [job["node"]]):
        raise ValueError("local probe observation is outside its node declaration")
    count = db.execute("SELECT COUNT(*) FROM cascade_probe_records WHERE job=? AND node=?",
                       (job["id"], record["node_id"])).fetchone()[0] - 1
    if count >= node["expected"]:
        raise ValueError("more observations than declared")
    return iid, did


def append(fw, job, record, child=""):
    """Validate and append in the same transaction as the job cursor change."""
    db = fw.store.conn
    if not isinstance(record, dict) or not valid_id(record.get("node_id")):
        raise ValueError("invalid probe node identity")
    encoded = json.dumps(record, allow_nan=False)
    encoded_bytes = len(encoded.encode("utf8"))
    if encoded_bytes > MAX_RECORD_BYTES:
        raise ValueError("probe record too large")
    job["bytes"] += encoded_bytes
    if job["bytes"] > MAX_SNAPSHOT_BYTES:
        raise ValueError("probe snapshot too large")
    iid = did = ""
    if "device" in record:
        iid, did = _check_device(db, job, record, child)
        added = 0
    else:
        added = _check_declaration(db, job, record, child)
    job["revision"] += 1
    try:
        db.execute("INSERT INTO cascade_probe_records VALUES(?,?,?,?,?,?)",
                   (job["id"], job["revision"], record["node_id"], iid, did, encoded))
    except sqlite3.IntegrityError as exc:
        raise ValueError("duplicate probe node or observation") from exc
    if child:
        branch = job["children"][child]
        branch["seq"] += 1
        branch["remaining"] += added - 1


def complete(job):
    return (job.get("local_declared") is True and not job["pending"]
            and all(not b["remaining"] for b in job["children"].values()))


def public(job, records, now):
    """Assemble a read snapshot outside the database lock."""
    expired = now >= job["expires"]
    is_complete = complete(job)
    completed_at = job.get("completed_at")
    late = bool(is_complete and completed_at is not None and completed_at > job["expires"])
    status = ("partial" if late else "complete") if is_complete else "timeout" if expired else "pending"
    nodes = {}
    waiting = {}
    totals = dict(nodes=0, expected=0, received=0, online=0, offline=0, failed=0, busy=0,
                  truncated=0, denied=0, node_errors=0)
    for encoded in records:
        record = json.loads(encoded)
        name = record["node_id"]
        if "device" not in record:
            record["devices"] = []
            nodes[name] = record
            waiting.pop(name, None)
            for child, level in record.pop("children").items():
                waiting[child] = dict(node_id=child, level=level, path=record["path"] + [child])
            totals["expected"] += record["expected"]
            totals["nodes"] += 1
            if record.get("truncated"):
                totals["truncated"] += 1
            continue
        dev = record["device"]
        nodes[name]["devices"].append(dev)
        totals["received"] += 1
        outcome = dev["probe"]["result"]
        if outcome == "ok":
            totals["online" if dev["online"] else "offline"] += 1
        else:
            totals["busy" if outcome == "busy" else "failed"] += 1
        if dev.get("truncated"):
            totals["truncated"] += 1

    for node in nodes.values():
        if node["status"] == "selected":
            if len(node["devices"]) < node["expected"]:
                node["status"] = "timeout" if expired else "pending"
            elif any(d["probe"]["result"] != "ok" for d in node["devices"]):
                node["status"] = "partial"
            else:
                node["status"] = "complete"
        if node.get("restricted"):
            totals["denied"] += 1
            if node["status"] == "complete":
                node["status"] = "partial"
        if node.get("truncated") and node["status"] not in ("failed", "denied", "pending", "timeout"):
            node["status"] = "partial"
        if node["status"] == "failed":
            totals["node_errors"] += 1
    for branch in waiting.values():
        branch["status"] = "timeout" if expired else "pending"
    unmatched = sorted(set(job["scope"].get("node_ids", [])) - nodes.keys() - waiting.keys())
    if status == "complete" and (totals["failed"] or totals["denied"] or totals["truncated"]
                                 or totals["node_errors"] or unmatched
                                 or any(n["status"] in ("partial", "failed", "denied") for n in nodes.values())):
        status = "partial"
    return dict(request_id=job["id"], status=status, late=late, completed_at=completed_at,
                scope=job["scope"], revision=job["revision"],
                created_at=job["created_at"], expires_at=job["expires"], root_node=job["root_node"],
                tree=sorted(nodes.values(), key=lambda n: n["path"]), summary=totals,
                pending_children=[k for k, b in job["children"].items() if b["remaining"]],
                pending_nodes=list(waiting.values()), unmatched_nodes=unmatched)
