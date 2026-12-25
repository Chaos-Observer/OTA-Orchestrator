"""One-shot, read-only device probes propagated through the cascade sync link.

The probe is deliberately a small protocol layered on top of ``/v1/sync``.
The root creates a durable request, every node probes only its own inventory,
and the child returns one immutable subtree to its parent. No OTA run is
created and no update entrypoint is executed by this module.
"""
from __future__ import annotations

import json
import math
import secrets
from typing import Any, Dict, List

from .monitoring import inventory, probe
from .workspace import ID


MAX_REQUESTS = 16
MAX_TREE_NODES = 2000
MAX_DEVICES_PER_NODE = 10000
MAX_TOTAL_DEVICES = 20000
DEFAULT_TIMEOUT = 20
MAX_TIMEOUT = 120
MAX_LEVEL = 256


def _load(fw, request_id: str):
    row = fw.store.conn.execute(
        "SELECT data FROM cascade_probe_jobs WHERE id=?", (request_id,)
    ).fetchone()
    return json.loads(row[0]) if row else None


def _save(fw, job: Dict[str, Any]) -> None:
    fw.store.conn.execute(
        "INSERT OR REPLACE INTO cascade_probe_jobs(id,data) VALUES(?,?)",
        (job["id"], json.dumps(job, ensure_ascii=False, allow_nan=False)),
    )


def _valid_request_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.startswith("probe-")
        and ID.fullmatch(value) is not None
    )


def _scope(value: Any) -> Dict[str, List[Any]]:
    if value in (None, {}, "all"):
        return {}
    if not isinstance(value, dict):
        raise ValueError("probe scope must be an object or all")
    unknown = set(value) - {"node_ids", "levels", "instance_ids", "device_ids"}
    if unknown:
        raise ValueError("unknown probe scope: " + ", ".join(sorted(unknown)))

    out: Dict[str, List[Any]] = {}
    for key in ("node_ids", "instance_ids", "device_ids"):
        if key not in value:
            continue
        rows = value[key]
        if (
            not isinstance(rows, list)
            or len(rows) > MAX_TREE_NODES
            or not all(isinstance(item, str) and ID.fullmatch(item) for item in rows)
        ):
            raise ValueError(key + " must be a list of safe identifiers")
        out[key] = sorted(set(rows))

    if "levels" in value:
        rows = value["levels"]
        if (
            not isinstance(rows, list)
            or not rows
            or not all(type(item) is int and 1 <= item <= MAX_LEVEL for item in rows)
        ):
            raise ValueError("levels must be a non-empty list of integers")
        out["levels"] = sorted(set(rows))
    return out


def _local_allowed(job: Dict[str, Any], fw) -> bool:
    scope = job["scope"]
    return not scope.get("node_ids") or fw.node_id in scope["node_ids"]


def _device_allowed(job: Dict[str, Any], row: Dict[str, Any]) -> bool:
    scope = job["scope"]
    return (
        (not scope.get("instance_ids") or row["instance_id"] in scope["instance_ids"])
        and (not scope.get("device_ids") or row["device_id"] in scope["device_ids"])
    )


def _validate_timestamp(value: Any, now: float, allow_expired: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("probe expiry must be a finite timestamp")
    # A request is allowed to arrive after a network delay, but an unbounded
    # expiry would leave durable jobs in the database forever.
    if value <= now and not allow_expired:
        raise ValueError("probe expiry is outside the allowed window")
    if value > now + MAX_TIMEOUT + 5:
        raise ValueError("probe expiry is outside the allowed window")
    return float(value)


def _prune(fw, now: float) -> None:
    """Bound the durable one-shot table without touching active requests."""
    cutoff = now - 3600
    with fw.store.transaction():
        rows = fw.store.conn.execute(
            "SELECT id,data FROM cascade_probe_jobs"
        ).fetchall()
        expired = []
        for row in rows:
            try:
                expires = json.loads(row[1]).get("expires", 0)
            except (TypeError, ValueError, json.JSONDecodeError):
                expires = 0
            if isinstance(expires, (int, float)) and expires < cutoff:
                expired.append(row[0])
        if expired:
            fw.store.conn.executemany(
                "DELETE FROM cascade_probe_jobs WHERE id=?", ((item,) for item in expired)
            )


def _validate_device(device: Any) -> None:
    if not isinstance(device, dict):
        raise ValueError("probe device entry must be an object")
    for key in ("instance_id", "device_id"):
        if not isinstance(device.get(key), str) or not ID.fullmatch(device[key]):
            raise ValueError("probe device identity is invalid")
    if "online" in device and device["online"] is not None and type(device["online"]) is not bool:
        raise ValueError("probe device online must be boolean or null")
    if "attributes" in device and not isinstance(device["attributes"], dict):
        raise ValueError("probe device attributes must be an object")


def _validate_tree(tree: Any) -> None:
    if not isinstance(tree, list) or len(tree) > MAX_TREE_NODES:
        raise ValueError("probe tree exceeds the node limit")
    seen = set()
    total_devices = 0
    for node in tree:
        if not isinstance(node, dict):
            raise ValueError("probe tree node must be an object")
        node_id = node.get("node_id")
        level = node.get("level")
        devices = node.get("devices")
        path = node.get("path")
        if (
            not isinstance(node_id, str)
            or ID.fullmatch(node_id) is None
            or type(level) is not int
            or not 1 <= level <= MAX_LEVEL
            or not isinstance(devices, list)
            or len(devices) > MAX_DEVICES_PER_NODE
            or node_id in seen
            or not isinstance(path, list)
            or not 1 <= len(path) <= MAX_LEVEL
            or not all(isinstance(item, str) and ID.fullmatch(item) for item in path)
            or len(set(path)) != len(path)
            or path[-1] != node_id
        ):
            raise ValueError("probe tree node identity, path or shape is invalid")
        seen.add(node_id)
        total_devices += len(devices)
        if total_devices > MAX_TOTAL_DEVICES:
            raise ValueError("probe tree exceeds the device limit")
        for device in devices:
            _validate_device(device)


def _probe_local(fw, job: Dict[str, Any], fallback: str, actor: str) -> Dict[str, Any]:
    devices = []
    if _local_allowed(job, fw) and (
        not job["scope"].get("levels") or fw.level in job["scope"]["levels"]
    ):
        rows = inventory(fw)
        for row in rows:
            if (
                not row.get("enabled")
                or not row.get("can_probe")
                or not _device_allowed(job, row)
            ):
                continue
            if len(devices) >= MAX_DEVICES_PER_NODE:
                raise ValueError("local inventory exceeds the device limit")
            iid, did = row["instance_id"], row["device_id"]
            try:
                outcome = probe(fw, iid, did, fallback, actor=actor)
            except Exception as exc:  # a single target must not abort the snapshot
                outcome = {"device_id": did, "result": "failed", "error": str(exc)[:240]}
            latest = next(
                (item for item in inventory(fw, iid) if item["device_id"] == did), row
            )
            devices.append(
                {
                    "instance_id": iid,
                    "device_id": did,
                    "probe": outcome,
                    "online": latest.get("online"),
                    "current_version": latest.get("current_version"),
                    "target_version": latest.get("target_version"),
                    "version_matches": latest.get("version_matches"),
                    "attributes": latest.get("attributes", {}),
                    "health": latest.get("health", ""),
                }
            )
    result = {"node_id": fw.node_id, "level": fw.level, "devices": devices,
              "path": [fw.node_id]}
    _validate_tree([result])
    return result


def _complete(job: Dict[str, Any]) -> bool:
    return bool(job.get("local_done")) and all(
        value is not None for value in job.get("children", {}).values()
    )


def _aggregate(job: Dict[str, Any]) -> List[Dict[str, Any]]:
    tree: List[Dict[str, Any]] = []
    local = job.get("local") or {}
    if local:
        root = local["node_id"]
        current = dict(local)
        current["path"] = [root]
        tree.append(current)
        for child in job.get("children", {}).values():
            if not child:
                continue
            child_root = child.get("node_id")
            if not isinstance(child_root, str) or ID.fullmatch(child_root) is None:
                raise ValueError("probe child subtree identity is invalid")
            for item in child.get("tree", []):
                node = dict(item)
                node_path = item.get("path") or [item["node_id"]]
                # Older nodes emitted a one-element path for every node. Add
                # the direct child identity in that case while preserving a
                # complete path produced by upgraded descendants.
                prefix = [] if node_path[0] == child_root else [child_root]
                node["path"] = [root, *prefix, *node_path]
                tree.append(node)
    if len(tree) > MAX_TREE_NODES:
        raise ValueError("probe tree exceeds the node limit")
    _validate_tree(tree)
    return tree


def _public(job: Dict[str, Any], now: float) -> Dict[str, Any]:
    complete = _complete(job)
    status = "complete" if complete else "timeout" if now >= job["expires"] else "pending"
    return {
        "request_id": job["id"],
        "status": status,
        "created_at": job["created_at"],
        "expires_at": job["expires"],
        "root_node": job["root_node"],
        "tree": _aggregate(job),
        "pending_children": [
            key for key, value in job.get("children", {}).items() if value is None
        ],
    }


def create(
    fw,
    scope: Any = None,
    timeout_sec: int = DEFAULT_TIMEOUT,
    fallback: str = "",
    actor: str = "operator",
) -> Dict[str, Any]:
    scope = _scope(scope)
    _prune(fw, fw.clock())
    if type(timeout_sec) is not int or not 1 <= timeout_sec <= MAX_TIMEOUT:
        raise ValueError(f"timeout_sec must be in range 1..{MAX_TIMEOUT}")
    now = fw.clock()
    rid = "probe-" + secrets.token_hex(12)
    children = {node: None for node in (fw.workspace.children if fw.workspace else {})}
    job = {
        "id": rid,
        "root_node": fw.node_id,
        "scope": scope,
        "created_at": now,
        "expires": now + timeout_sec,
        "parent_node": "",
        "children": children,
        "local_done": False,
        "local": {},
    }
    with fw.store.transaction():
        _save(fw, job)
    job["local"] = _probe_local(fw, job, fallback, actor)
    job["local_done"] = True
    with fw.store.transaction():
        _save(fw, job)
    return _public(job, now)


def accept_requests(
    fw, requests: Any, parent_node: str, fallback: str = "", actor: str = "cascade"
) -> None:
    if not isinstance(requests, list) or len(requests) > MAX_REQUESTS:
        raise ValueError("probe request list is invalid")
    if not isinstance(parent_node, str) or ID.fullmatch(parent_node) is None:
        raise ValueError("probe parent identity is invalid")
    now = fw.clock()
    for req in requests:
        if not isinstance(req, dict) or set(req) != {
            "request_id", "root_node", "scope", "expires_at"
        }:
            raise ValueError("probe request fields are invalid")
        rid = req["request_id"]
        if (
            not _valid_request_id(rid)
            or not isinstance(req["root_node"], str)
            or ID.fullmatch(req["root_node"]) is None
        ):
            raise ValueError("probe request identity is invalid")
        scope = _scope(req["scope"])
        expires = _validate_timestamp(req["expires_at"], now, allow_expired=True)
        if expires <= now:
            continue
        with fw.store.transaction():
            job = _load(fw, rid)
            if job is None:
                job = {
                    "id": rid,
                    "root_node": req["root_node"],
                    "scope": scope,
                    "created_at": now,
                    "expires": expires,
                    "parent_node": parent_node,
                    "children": {
                        node: None
                        for node in (fw.workspace.children if fw.workspace else {})
                    },
                    "local_done": False,
                    "local": {},
                }
                _save(fw, job)
            elif (
                job.get("root_node") != req["root_node"]
                or job.get("scope") != scope
                or job.get("parent_node") != parent_node
                or float(job.get("expires", 0)) != expires
            ):
                raise ValueError("probe request identity collision")
        if not job.get("local_done"):
            job["local"] = _probe_local(fw, job, fallback, actor)
            job["local_done"] = True
            with fw.store.transaction():
                _save(fw, job)


def pending_requests(fw, child: str) -> List[Dict[str, Any]]:
    if not isinstance(child, str) or ID.fullmatch(child) is None:
        raise ValueError("probe child identity is invalid")
    now = fw.clock()
    _prune(fw, now)
    result = []
    with fw.store.transaction(read_only=True):
        for row in fw.store.conn.execute(
            "SELECT data FROM cascade_probe_jobs ORDER BY rowid"
        ).fetchall():
            job = json.loads(row[0])
            if (
                job.get("expires", 0) <= now
                or child not in job.get("children", {})
                or job["children"].get(child) is not None
            ):
                continue
            result.append(
                {
                    "request_id": job["id"],
                    "root_node": job["root_node"],
                    "scope": job["scope"],
                    "expires_at": job["expires"],
                }
            )
            if len(result) >= MAX_REQUESTS:
                break
    return result


def accept_results(fw, child: str, results: Any) -> None:
    if not isinstance(child, str) or ID.fullmatch(child) is None:
        raise ValueError("probe child identity is invalid")
    if not isinstance(results, list) or len(results) > MAX_REQUESTS:
        raise ValueError("probe result list is invalid")
    with fw.store.transaction():
        for item in results:
            if not isinstance(item, dict) or set(item) != {
                "request_id", "node_id", "level", "tree", "complete"
            }:
                raise ValueError("probe result fields are invalid")
            if (
                item["node_id"] != child
                or type(item["level"]) is not int
                or not 1 <= item["level"] <= MAX_LEVEL
                or type(item["complete"]) is not bool
                or not _valid_request_id(item["request_id"])
            ):
                raise ValueError("probe result source is invalid")
            _validate_tree(item["tree"])
            if not item["tree"] or not (
                item["tree"][0]["node_id"] == child
                and item["tree"][0]["level"] == item["level"]
                and item["tree"][0]["path"] == [child]
            ):
                raise ValueError("probe result tree does not contain its source node")
            job = _load(fw, item["request_id"])
            if job and child in job.get("children", {}) and item["complete"]:
                # A late result is harmless, but it must never revive a job
                # whose request has already expired.
                if job.get("expires", 0) > fw.clock():
                    job["children"][child] = {
                        "node_id": child,
                        "level": item["level"],
                        "tree": item["tree"],
                    }
                    _save(fw, job)


def outgoing_results(fw) -> List[Dict[str, Any]]:
    now = fw.clock()
    _prune(fw, now)
    result = []
    with fw.store.transaction(read_only=True):
        for row in fw.store.conn.execute(
            "SELECT data FROM cascade_probe_jobs ORDER BY rowid"
        ).fetchall():
            job = json.loads(row[0])
            if (
                not job.get("parent_node")
                or job.get("expires", 0) <= now
                or not _complete(job)
            ):
                continue
            tree = _aggregate(job)
            result.append(
                {
                    "request_id": job["id"],
                    "node_id": fw.node_id,
                    "level": fw.level,
                    "tree": tree,
                    "complete": True,
                }
            )
            if len(result) >= MAX_REQUESTS:
                break
    return result


def get(fw, request_id: str) -> Dict[str, Any]:
    _prune(fw, fw.clock())
    if not _valid_request_id(request_id):
        raise ValueError("invalid probe request id")
    with fw.store.transaction(read_only=True):
        job = _load(fw, request_id)
    if not job:
        raise ValueError("probe request not found")
    return _public(job, fw.clock())
