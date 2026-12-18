"""Optional compact inventory for authenticated parents, independent of status frames."""
import json

from .targets import target_index
from .workspace import ID


def local(fw):
    from .monitoring import inventory
    instances = fw.store.list_instances()
    versions = {}
    for arc in fw.store.list_archives():
        versions.setdefault(arc.version_set_id, []).append(arc.version)
    rows = inventory(fw)
    resources = []
    for inst in instances:
        iid = inst.instance_id
        if iid not in fw.workspace.allowed:
            continue
        ref = inst.target_version_ptr
        devices = [r for r in rows if r["enabled"] and r["instance_id"] == iid]
        resources.append(dict(instance=iid, current=ref.version, total=len(target_index(inst)),
                              online=sum(r["activity"] == "online" for r in devices),
                              locked=bool(inst.locked_by), versions=versions.get(ref.version_set, [])))
    return dict(path=[fw.node_id], status="ONLINE", instances=resources)


def descendants(fw):
    result = []
    with fw.store.transaction(read_only=True):
        meta = fw.child_statuses()
        for child in fw.workspace.children:
            row = fw.store.conn.execute("SELECT data FROM child_catalog WHERE node=?", (child,)).fetchone()
            info = meta.get(child, {})
            for node in (json.loads(row[0]) if row else []) or [dict(path=[child], instances=[], status="UNKNOWN")]:
                if not info.get("last_seen"):
                    node["status"] = "MISSING"
                elif info.get("stale"):
                    node["status"] = "STALE"
                result.append(node)
    return result


def export(fw):
    result = [local(fw)]
    for node in descendants(fw):
        node["path"].insert(0, fw.node_id)
        result.append(node)
    # Oversized or unsupported names must never block heartbeats and receipts.
    return result if valid(result, fw.node_id) else []


def valid(nodes, child):
    if not isinstance(nodes, list) or len(json.dumps(nodes)) > 131072:
        return False
    seen = set()
    for node in nodes:
        if not isinstance(node, dict) or set(node) != {"path", "status", "instances"}:
            return False
        path = node["path"]
        if (not isinstance(path, list) or not 1 <= len(path) <= 64 or path[0] != child
                or not all(isinstance(n, str) and ID.fullmatch(n) for n in path)
                or len(set(path)) != len(path) or tuple(path) in seen
                or node["status"] not in ("ONLINE", "STALE", "MISSING", "UNKNOWN")
                or not isinstance(node["instances"], list)):
            return False
        seen.add(tuple(path))
        for item in node["instances"]:
            if (not isinstance(item, dict) or set(item) != {
                    "instance", "current", "versions", "online", "total", "locked"}
                    or type(item["locked"]) is not bool
                    or type(item["total"]) is not int or type(item["online"]) is not int
                    or not 0 <= item["online"] <= item["total"]
                    or not isinstance(item["versions"], list)
                    or not all(isinstance(v, str) and len(v) <= 256
                               for v in [item["instance"], item["current"], *item["versions"]])):
                return False
    return True


def receive(fw, child, nodes):
    if not valid(nodes, child) or any(fw.node_id in n["path"] for n in nodes):
        nodes = []
    fw.store.conn.execute("INSERT OR REPLACE INTO child_catalog VALUES(?,?)",
                          (child, json.dumps(nodes)))
