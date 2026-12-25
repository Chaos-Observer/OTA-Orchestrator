"""Durable, asynchronous read-only device probes over the cascade sync link.

The worker runs in the optional Web/runtime process. Node declarations and
individual target observations are append-only rows so partial branches and
small result chunks remain useful when a slower branch times out.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
from typing import Any, Dict, List

from .probe_records import (
    MAX_CHILDREN_PER_NODE, MAX_DEVICES_PER_NODE, MAX_LEVEL, MAX_RECORD_BYTES,
    RETENTION, append, complete as finished, load as load_job, matches, public,
    save, selected, valid_id,
)
from .workspace import ID


MAX_REQUESTS = 16
DEFAULT_TIMEOUT = 20
MAX_TIMEOUT = 120
RESULT_BATCH = 128
RESULT_BATCH_BYTES = 384 * 1024
MAX_SCOPE_BYTES = 64 * 1024
MAX_REQUEST_BYTES = 512 * 1024
MAX_PROBE_WORKERS = 16
MAX_DEVICE_ATTRIBUTES_BYTES = 1024


def _scope(value: Any) -> Dict[str, List[Any]]:
    if value in (None, {}, "all"):
        return {}
    if not isinstance(value, dict):
        raise ValueError("probe scope must be an object or all")
    unknown = set(value) - {"node_ids", "levels", "instance_ids", "device_ids"}
    if unknown:
        raise ValueError("unknown probe scope: " + ", ".join(sorted(unknown)))
    out = {}
    for key in ("node_ids", "instance_ids", "device_ids"):
        if key not in value:
            continue
        rows = value[key]
        if (not isinstance(rows, list) or len(rows) > MAX_DEVICES_PER_NODE
                or not all(valid_id(item) for item in rows)):
            raise ValueError(key + " must be a list of safe identifiers")
        out[key] = sorted(set(rows))
    if "levels" in value:
        rows = value["levels"]
        if (not isinstance(rows, list) or not rows
                or not all(type(item) is int and 1 <= item <= MAX_LEVEL for item in rows)):
            raise ValueError("levels must be a non-empty list of integers")
        out["levels"] = sorted(set(rows))
    if len(json.dumps(out, ensure_ascii=False).encode("utf8")) > MAX_SCOPE_BYTES:
        raise ValueError("probe scope exceeds the request-size limit")
    return out


def _validate_timestamp(value: Any, now: float, *, allow_expired=False):
    if type(value) not in (int, float) or not math_isfinite(value):
        raise ValueError("probe expiry must be a finite timestamp")
    if value <= now - RETENTION or value > now + MAX_TIMEOUT + 5:
        raise ValueError("probe expiry is outside the allowed window")
    if value <= now and not allow_expired:
        raise ValueError("probe expiry is outside the allowed window")
    return float(value)


def math_isfinite(value):
    return value == value and abs(value) != float("inf")


def _streams(fw, direction):
    ws = fw.workspace
    if not ws:
        return []
    explicit = getattr(ws, "streams_configured", False)
    mode = getattr(ws, "stream_mode", "downstream" if ws.children else "disabled")
    if explicit and mode not in (("downstream", "bidirectional") if direction == "down"
                                  else ("upstream", "bidirectional")):
        return []
    upstream = getattr(ws, "upstream", None)
    return list(ws.children) if direction == "down" else ([upstream["id"]]
           if upstream else [])


def _children_for(fw, scope):
    children = _streams(fw, "down")
    max_level = max(scope.get("levels", [MAX_LEVEL]))
    eligible = [(node, int(fw.workspace.children[node]["level"])) for node in children
                if fw.workspace.children[node]["level"] <= max_level]
    eligible.sort()
    truncated = len(eligible) > MAX_CHILDREN_PER_NODE
    return dict(eligible[:MAX_CHILDREN_PER_NODE]), truncated


def _new(fw, rid, root, scope, expires, parent, fallback="", parent_path=None):
    children, children_truncated = _children_for(fw, scope)
    upstream = _streams(fw, "up")
    if parent not in upstream and parent:
        raise ValueError("probe request was not received from the configured upstream")
    path = list(parent_path) + [fw.node_id] if parent_path is not None else [fw.node_id]
    return dict(id=rid, root_node=root, node=fw.node_id, level=fw.level, scope=scope, path=path,
                created_at=fw.clock(), expires=expires, parent_node=parent,
                children={k: dict(level=v, remaining=1, seq=0) for k, v in children.items()},
                pending=0, nodes=0, devices=0, revision=0, acked=0, bytes=0,
                fallback=fallback, local_declared=False, children_truncated=children_truncated)


def _rows(fw, job, all_rows):
    can_visit = matches(job["scope"], fw.node_id, fw.level)
    allowed = getattr(fw.workspace, "probe_allowed", None) if fw.workspace else None
    allowed = set(allowed or []) if fw.workspace and job["parent_node"] else None
    all_rows = all_rows if can_visit else []
    requested_instances = job["scope"].get("instance_ids") or sorted(
        {row["instance_id"] for row in all_rows})
    restricted_instances = ([iid for iid in requested_instances if iid not in allowed]
                            if allowed is not None else [])
    restricted = bool(restricted_instances)
    rows = [row for row in all_rows
            if row.get("enabled") and row.get("can_probe")
            and (allowed is None or row["instance_id"] in allowed)
            and selected(job["scope"], row["instance_id"], row["device_id"])]
    rows = [row for row in rows if fw.store.load_instance(row["instance_id"])]
    capped = len(rows) > MAX_DEVICES_PER_NODE
    rows = rows[:MAX_DEVICES_PER_NODE]
    root = dict(node_id=fw.node_id, level=fw.level, path=job["path"],
                expected=len(rows), children={k: v["level"] for k, v in job["children"].items()},
                status=("selected" if rows else "denied" if restricted else
                        "no_match" if can_visit else "skipped"),
                message=("远端策略未开放 " + str(len(restricted_instances)) + " 个请求实例"
                         if restricted else ""),
                restricted=restricted, truncated=bool(capped or job.get("children_truncated")))
    job["pending"] = len(rows)
    for row in rows:
        iid, did = row["instance_id"], row["device_id"]
        inst = fw.store.load_instance(iid)
        if not inst:
            continue
        fw.store.conn.execute(
            "INSERT OR IGNORE INTO cascade_probe_work(job,instance,device,target,timeout,lease) "
            "VALUES(?,?,?,?,?,0)",
            (job["id"], iid, did, inst.target_version_ptr.version,
             int(inst.monitoring.get("timeout_sec", 5))))
    append(fw, job, root)
    job["local_declared"] = True
    save(fw, job)


def _device_row(iid, did, outcome, target):
    if not isinstance(outcome, dict):
        outcome = dict(device_id=did, result="failed", error="probe returned an invalid result")
    outcome = dict(outcome)
    result = outcome.get("result", "failed")
    error = str(outcome.get("error", ""))[:240]
    sample = outcome.get("sample") if result == "ok" and isinstance(outcome.get("sample"), dict) else None
    if result == "ok" and (not sample or type(sample.get("online")) is not bool):
        result, error, sample = "failed", "probe returned no valid device sample", None
    device = dict(
        instance_id=iid,
        device_id=did,
        probe=dict(device_id=did, result=result, error=error),
        online=sample.get("online") if sample else None,
        current_version=(str(sample.get("current_version", ""))[:512] if sample else ""),
        target_version=(str(sample.get("target_version", target))[:512] if sample else str(target)[:512]),
        version_matches=sample.get("version_matches") if sample else None,
        observed_at=sample.get("observed_at") if sample else None,
        attributes=sample.get("attributes", {}) if sample else {},
        health=str(sample.get("health", ""))[:128] if sample else "",
        truncated=False,
    )
    record = dict(node_id="", device=device)
    try:
        attributes_size = len(json.dumps(device["attributes"], allow_nan=False).encode("utf8"))
    except (TypeError, ValueError, RecursionError):
        attributes_size = MAX_DEVICE_ATTRIBUTES_BYTES + 1
    if attributes_size > MAX_DEVICE_ATTRIBUTES_BYTES:
        device["attributes"] = {}
        device["truncated"] = True
        device["probe"]["error"] = (error or "device attributes were truncated")[:120]
    _fit_device_record(record)
    return record["device"]


def _fit_device_record(record):
    """Bound hostile or oversized observation fields before persistence or relay."""
    device = record.get("device") if isinstance(record, dict) else None
    if not isinstance(device, dict):
        return record
    device["attributes"] = device.get("attributes") if isinstance(device.get("attributes"), dict) else {}
    for key, limit in (("current_version", 512), ("target_version", 512), ("health", 128)):
        if isinstance(device.get(key), str):
            device[key] = device[key][:limit]
    probe = device.get("probe")
    if isinstance(probe, dict) and isinstance(probe.get("error"), str):
        probe["error"] = probe["error"][:240]
    try:
        attributes_size = len(json.dumps(device["attributes"], allow_nan=False).encode("utf8"))
        record_size = len(json.dumps(record, allow_nan=False).encode("utf8"))
        too_large = attributes_size > MAX_DEVICE_ATTRIBUTES_BYTES or record_size > MAX_RECORD_BYTES
    except (TypeError, ValueError, RecursionError):
        too_large = True
    if too_large:
        device["attributes"] = {}
        device["current_version"] = str(device.get("current_version") or "")[:256]
        device["target_version"] = str(device.get("target_version") or "")[:256]
        device["health"] = str(device.get("health") or "")[:128]
        device["truncated"] = True
        probe = device.get("probe")
        if isinstance(probe, dict):
            probe["error"] = str(probe.get("error") or "device observation was truncated")[:120]
    try:
        if len(json.dumps(record, allow_nan=False).encode("utf8")) > MAX_RECORD_BYTES:
            raise ValueError("probe device record exceeds its byte limit after truncation")
    except (TypeError, RecursionError) as exc:
        raise ValueError("probe device record is not JSON serializable") from exc
    return record


def _recover(fw):
    now = fw.clock()
    with fw.store.transaction():
        rows = fw.store.conn.execute(
            "SELECT job,instance,device,target FROM cascade_probe_work WHERE lease>0 AND lease<=?",
            (now,)).fetchall()
        for row in rows:
            job = load_job(fw, row["job"])
            if not job:
                continue
            outcome = dict(device_id=row["device"], result="interrupted",
                           error="节点在设备调取期间重启，原探测未重放")
            append(fw, job, dict(node_id=fw.node_id,
                   device=_device_row(row["instance"], row["device"], outcome, row["target"])))
            job["pending"] = max(0, job["pending"] - 1)
            save(fw, job)
            fw.store.conn.execute(
                "DELETE FROM cascade_probe_work WHERE job=? AND instance=? AND device=?",
                (row["job"], row["instance"], row["device"]))


def _expire_queued_work(fw, job):
    """Close the local branch at its deadline while preserving in-flight work."""
    decl = fw.store.conn.execute(
        "SELECT 1 FROM cascade_probe_records WHERE job=? AND node=? AND instance='' AND device=''",
        (job["id"], fw.node_id)).fetchone()
    if not decl:
        fw.store.conn.execute("DELETE FROM cascade_probe_work WHERE job=? AND lease=0", (job["id"],))
        append(fw, job, dict(
            node_id=fw.node_id, level=fw.level, path=job["path"], expected=0,
            children={k: v["level"] for k, v in job["children"].items()},
            status="failed", message="probe deadline elapsed before local inventory completed",
            restricted=False, truncated=bool(job.get("children_truncated"))))
        job["local_declared"] = True
        job["pending"] = 0
        save(fw, job)
        return True

    work = fw.store.conn.execute(
        "SELECT instance,device,target FROM cascade_probe_work "
        "WHERE job=? AND lease=0 ORDER BY instance,device LIMIT 1", (job["id"],)).fetchone()
    if not work:
        return False
    outcome = dict(device_id=work["device"], result="expired",
                   error="probe deadline elapsed before device work started")
    append(fw, job, dict(node_id=fw.node_id,
           device=_device_row(work["instance"], work["device"], outcome, work["target"])))
    job["pending"] = max(0, job["pending"] - 1)
    save(fw, job)
    fw.store.conn.execute(
        "DELETE FROM cascade_probe_work WHERE job=? AND instance=? AND device=? AND lease=0",
        (job["id"], work["instance"], work["device"]))
    return True


class _Worker:
    def __init__(self, fw):
        self.fw = fw
        self.stop = threading.Event()
        self.threads = [threading.Thread(target=self._loop, daemon=True,
                                         name="ota-cascade-probes-%d" % n)
                        for n in range(MAX_PROBE_WORKERS)]
        self.thread = self.threads[0]
        _recover(fw)
        for thread in self.threads:
            thread.start()

    @property
    def alive(self):
        return any(thread.is_alive() for thread in self.threads)

    def close(self):
        self.stop.set()
        for thread in self.threads:
            if thread is not threading.current_thread():
                thread.join()

    def _loop(self):
        while not self.stop.is_set():
            did_work = False
            now = self.fw.clock()
            with self.fw.store.transaction(read_only=True):
                rows = self.fw.store.conn.execute(
                    "SELECT id,data,expires FROM cascade_probe_jobs WHERE expires>? ORDER BY rowid LIMIT 512",
                    (now - RETENTION,)).fetchall()
                ids = []
                for row in rows:
                    try:
                        job_data = json.loads(row["data"])
                    except (TypeError, ValueError):
                        continue
                    if job_data.get("pending", 0) or not job_data.get("local_declared"):
                        ids.append(row["id"])
            for rid in ids:
                if self.stop.is_set():
                    return
                try:
                    if self._one(rid):
                        did_work = True
                except Exception:
                    logging.getLogger(__name__).exception("cascade probe worker iteration failed")
            if not did_work:
                self.stop.wait(0.1)
                if not self.stop.is_set():
                    try:
                        _recover(self.fw)
                    except Exception:
                        logging.getLogger(__name__).exception("cascade probe recovery failed")

    def _one(self, rid):
        fw = self.fw
        now = fw.clock()
        with fw.store.transaction():
            job = load_job(fw, rid)
            if not job:
                return False
            if job["expires"] <= now:
                return _expire_queued_work(fw, job)
            decl = fw.store.conn.execute(
                "SELECT 1 FROM cascade_probe_records WHERE job=? AND node=? AND instance='' AND device=''",
                (rid, fw.node_id)).fetchone()
            needs_declaration = not decl
            work = None
            if not needs_declaration:
                candidates = fw.store.conn.execute(
                    "SELECT instance,MIN(device) AS device FROM cascade_probe_work "
                    "WHERE job=? AND lease=0 GROUP BY instance ORDER BY instance LIMIT 64", (rid,)).fetchall()
                for candidate in candidates:
                    inst = fw.store.load_instance(candidate["instance"])
                    if inst:
                        try:
                            from .monitoring import policy
                            concurrency = policy(inst)["concurrency"]
                        except (TypeError, ValueError):
                            concurrency = 1
                    else:
                        concurrency = 1
                    active = fw.store.conn.execute(
                        "SELECT COUNT(*) FROM cascade_probe_work WHERE instance=? AND lease>?",
                        (candidate["instance"], now)).fetchone()[0]
                    if active >= concurrency:
                        continue
                    work = fw.store.conn.execute(
                        "SELECT * FROM cascade_probe_work WHERE job=? AND instance=? AND lease=0 "
                        "ORDER BY device LIMIT 1", (rid, candidate["instance"])).fetchone()
                    if work:
                        break
                if work:
                    timeout = min(int(work["timeout"]), max(1, int(job["expires"] - now)))
                    fw.store.conn.execute(
                        "UPDATE cascade_probe_work SET lease=? WHERE job=? AND instance=? AND device=? AND lease=0",
                        (now + timeout + 30, rid, work["instance"], work["device"]))

        if needs_declaration:
            # Inventory can read a large configured device set. Keep it outside
            # the outer write transaction so cascade sync can proceed.
            try:
                from .monitoring import inventory
                all_rows = inventory(fw)
            except Exception as exc:
                with fw.store.transaction():
                    latest = load_job(fw, rid)
                    if not latest or fw.store.conn.execute(
                            "SELECT 1 FROM cascade_probe_records WHERE job=? AND node=? "
                            "AND instance='' AND device=''", (rid, fw.node_id)).fetchone():
                        return True
                    if latest["expires"] <= fw.clock():
                        return _expire_queued_work(fw, latest)
                    append(fw, latest, dict(
                        node_id=fw.node_id, level=fw.level, path=latest["path"], expected=0,
                        children={k: v["level"] for k, v in latest["children"].items()},
                        status="failed", message=(str(exc) or type(exc).__name__)[:300],
                        restricted=False, truncated=bool(latest.get("children_truncated"))))
                    latest["local_declared"] = True
                    save(fw, latest)
                return True
            with fw.store.transaction():
                latest = load_job(fw, rid)
                if not latest or fw.store.conn.execute(
                        "SELECT 1 FROM cascade_probe_records WHERE job=? AND node=? "
                        "AND instance='' AND device=''", (rid, fw.node_id)).fetchone():
                    return True
                if latest["expires"] <= fw.clock():
                    return _expire_queued_work(fw, latest)
                _rows(fw, latest, all_rows)
            return True

        if not work:
            return False
        iid, did = work["instance"], work["device"]
        try:
            from .monitoring import probe
            outcome = probe(fw, iid, did, job.get("fallback", ""),
                            actor="cascade", deadline=job["expires"], snapshot=True)
            target = work["target"]
        except Exception as exc:
            outcome = dict(device_id=did, result="failed", error=(str(exc) or type(exc).__name__)[:240])
            target = work["target"]
        with fw.store.transaction():
            latest = load_job(fw, rid)
            exists = fw.store.conn.execute(
                "SELECT 1 FROM cascade_probe_work WHERE job=? AND instance=? AND device=? AND lease>0",
                (rid, iid, did)).fetchone()
            if not latest or not exists:
                return True
            append(fw, latest, dict(node_id=fw.node_id,
                   device=_device_row(iid, did, outcome, target)))
            latest["pending"] = max(0, latest["pending"] - 1)
            save(fw, latest)
            fw.store.conn.execute(
                "DELETE FROM cascade_probe_work WHERE job=? AND instance=? AND device=?",
                (rid, iid, did))
        return True


def _wake(fw):
    with fw._probe_lock:
        if fw._probe_closed:
            raise RuntimeError("framework is closing")
        if fw._probe_worker is None or not fw._probe_worker.alive:
            fw._probe_worker = _Worker(fw)


def _snapshot(fw, job):
    rows = fw.store.conn.execute(
        "SELECT data FROM cascade_probe_records WHERE job=? ORDER BY seq", (job["id"],)).fetchall()
    return public(job, [r[0] for r in rows], fw.clock())


def create(fw, scope=None, timeout_sec=DEFAULT_TIMEOUT, fallback="", actor="operator"):
    scope = _scope(scope)
    if type(timeout_sec) is not int or not 1 <= timeout_sec <= MAX_TIMEOUT:
        raise ValueError("timeout_sec must be in range 1..%d" % MAX_TIMEOUT)
    now = fw.clock()
    rid = "probe-" + secrets.token_hex(12)
    job = _new(fw, rid, fw.node_id, scope, now + timeout_sec, "", fallback)
    with fw.store.transaction():
        fw.store.conn.execute(
            "DELETE FROM cascade_probe_jobs WHERE expires<?", (now - RETENTION,))
        if fw.store.conn.execute("SELECT COUNT(*) FROM cascade_probe_jobs").fetchone()[0] >= 512:
            raise ValueError("探测任务存量已满，请稍后重试")
        save(fw, job, initialize=True)
    _wake(fw)
    return get(fw, rid)


def get(fw, request_id):
    if not isinstance(request_id, str) or not request_id.startswith("probe-") or ID.fullmatch(request_id) is None:
        raise ValueError("invalid probe request id")
    with fw.store.transaction(read_only=True):
        if not load_job(fw, request_id):
            raise ValueError("probe request not found")
    # A browser or CLI poll after process restart also resumes persisted work.
    _wake(fw)
    with fw.store.transaction(read_only=True):
        job = load_job(fw, request_id)
        if not job:
            raise ValueError("probe request not found")
        return _snapshot(fw, job)


def accept_requests(fw, requests, parent_node, fallback="", actor="cascade"):
    if not isinstance(requests, list) or len(requests) > MAX_REQUESTS:
        raise ValueError("probe request list is invalid")
    if not isinstance(parent_node, str) or ID.fullmatch(parent_node) is None:
        raise ValueError("probe parent identity is invalid")
    if not requests:
        return
    now = fw.clock()
    if parent_node not in _streams(fw, "up"):
        raise ValueError("probe request came from a non-upstream node")
    for req in requests:
        if not isinstance(req, dict) or set(req) != {"request_id", "root_node", "scope", "expires_at", "path"}:
            raise ValueError("probe request fields are invalid")
        rid = req["request_id"]
        if (not isinstance(rid, str) or not rid.startswith("probe-") or ID.fullmatch(rid) is None
                or not valid_id(req["root_node"])):
            raise ValueError("probe request identity is invalid")
        scope = _scope(req["scope"])
        parent_path = req["path"]
        if (not isinstance(parent_path, list) or not 1 <= len(parent_path) < MAX_LEVEL
                or not all(valid_id(node) for node in parent_path)
                or len(set(parent_path)) != len(parent_path)
                or parent_path[0] != req["root_node"] or parent_path[-1] != parent_node
                or fw.node_id in parent_path):
            raise ValueError("probe request path does not match its authenticated route")
        expires = _validate_timestamp(req["expires_at"], now, allow_expired=True)
        if expires <= now:
            continue
        with fw.store.transaction():
            job = load_job(fw, rid)
            if job is None:
                if fw.node_id == req["root_node"]:
                    raise ValueError("probe root cannot receive its own request")
                job = _new(fw, rid, req["root_node"], scope, expires, parent_node, fallback, parent_path)
                if fw.store.conn.execute("SELECT COUNT(*) FROM cascade_probe_jobs").fetchone()[0] >= 512:
                    continue
                save(fw, job, initialize=True)
            elif (job["root_node"] != req["root_node"] or job["scope"] != scope
                  or job["parent_node"] != parent_node or job["expires"] != expires
                  or job.get("path") != parent_path + [fw.node_id]):
                raise ValueError("probe request identity collision")
        if expires > now:
            _wake(fw)


def pending_requests(fw, child):
    if child not in _streams(fw, "down"):
        return []
    now = fw.clock()
    with fw.store.transaction(read_only=True):
        rows = fw.store.conn.execute(
            "SELECT id FROM cascade_probe_jobs WHERE expires>? ORDER BY rowid LIMIT 64",
            (now,)).fetchall()
        result = []
        for row in rows:
            job = load_job(fw, row["id"])
            branch = job["children"].get(child)
            if not branch or branch["remaining"] <= 0:
                continue
            request = dict(request_id=job["id"], root_node=job["root_node"],
                           scope=job["scope"], expires_at=job["expires"], path=job["path"])
            proposed = result + [request]
            if len(json.dumps(proposed, ensure_ascii=False).encode("utf8")) > MAX_REQUEST_BYTES:
                break
            result = proposed
            if len(result) == MAX_REQUESTS:
                break
        return result


def _result_records(fw, job, after):
    return [(r[0], r[1]) for r in fw.store.conn.execute(
        "SELECT data,seq FROM cascade_probe_records WHERE job=? AND seq>? ORDER BY seq LIMIT ?",
        (job["id"], after, RESULT_BATCH)).fetchall()]


def outgoing_results(fw):
    now = fw.clock()
    result = []
    with fw.store.transaction(read_only=True):
        jobs = fw.store.conn.execute(
            "SELECT id FROM cascade_probe_jobs WHERE upstream<>'' AND dirty=1 "
            "ORDER BY sent,id LIMIT 16").fetchall()
        budget = RESULT_BATCH_BYTES
        for row in jobs:
            job = load_job(fw, row["id"])
            records = _result_records(fw, job, job["acked"])
            selected_rows = []
            size = 0
            cursor = job["acked"]
            for encoded, seq in records:
                byte_count = len(encoded.encode("utf8"))
                if size + byte_count > budget:
                    break
                selected_rows.append(dict(sequence=seq, record=json.loads(encoded)))
                size += byte_count
                cursor = seq
            if selected_rows:
                result.append(dict(request_id=job["id"], node_id=fw.node_id,
                                   revision=cursor, complete=finished(job) and cursor == job["revision"],
                                   records=selected_rows))
                budget -= size
            if budget <= 0:
                break
    return result


def accept_results(fw, child, results):
    if child not in _streams(fw, "down"):
        raise ValueError("probe result came from a non-downstream node")
    if not isinstance(results, list) or len(results) > MAX_REQUESTS:
        raise ValueError("probe result list is invalid")
    acknowledgements = []
    now = fw.clock()
    with fw.store.transaction():
        for item in results:
            if (not isinstance(item, dict) or set(item) !=
                    {"request_id", "node_id", "revision", "records", "complete"}
                    or item["node_id"] != child or type(item["revision"]) is not int
                    or not 0 < item["revision"] <= 25000 or type(item["complete"]) is not bool
                    or not isinstance(item["request_id"], str) or ID.fullmatch(item["request_id"]) is None
                    or not item["request_id"].startswith("probe-")
                    or not isinstance(item["records"], list) or len(item["records"]) > RESULT_BATCH):
                raise ValueError("probe result fields are invalid")
            if not item["records"]:
                raise ValueError("probe result batch must contain at least one record")
            last = item["records"][-1]
            if (not isinstance(last, dict) or set(last) != {"sequence", "record"}
                    or type(last.get("sequence")) is not int
                    or item["revision"] != last["sequence"]):
                raise ValueError("probe result cursor does not match its final record")
            job = load_job(fw, item["request_id"])
            if (not job or child not in job["children"]
                    or (job["expires"] < now - RETENTION)):
                acknowledgements.append(dict(request_id=item["request_id"], revision=item["revision"]))
                continue
            branch = job["children"][child]
            for entry in item["records"]:
                if (not isinstance(entry, dict) or set(entry) != {"sequence", "record"}
                        or type(entry["sequence"]) is not int
                        or not isinstance(entry["record"], dict)):
                    raise ValueError("invalid probe result sequence")
                seq = entry["sequence"]
                if seq <= branch["seq"]:
                    continue
                if seq != branch["seq"] + 1:
                    raise ValueError("probe result sequence gap")
                record = dict(entry["record"])
                if "device" in record:
                    _fit_device_record(record)
                append(fw, job, record, child=child)
                branch["seq"] = seq
            if item["complete"] and branch["remaining"] != 0:
                raise ValueError("probe branch declared completion with missing records")
            save(fw, job, dirty_children={child})
            acknowledgements.append(dict(request_id=item["request_id"], revision=branch["seq"]))
    return acknowledgements


def accept_acks(fw, parent, acknowledgements):
    if not acknowledgements:
        return
    if parent not in _streams(fw, "up"):
        raise ValueError("probe acknowledgement came from a non-upstream node")
    if not isinstance(acknowledgements, list) or len(acknowledgements) > MAX_REQUESTS * 4:
        raise ValueError("probe acknowledgements are invalid")
    now = fw.clock()
    with fw.store.transaction():
        for ack in acknowledgements:
            if not isinstance(ack, dict) or set(ack) != {"request_id", "revision"}:
                raise ValueError("probe acknowledgement fields are invalid")
            if (not isinstance(ack["request_id"], str) or not ack["request_id"].startswith("probe-")
                    or ID.fullmatch(ack["request_id"]) is None or type(ack["revision"]) is not int
                    or not 0 <= ack["revision"] <= 25000):
                raise ValueError("probe acknowledgement identity is invalid")
            job = load_job(fw, ack["request_id"])
            if job and job["parent_node"] == parent and job["expires"] >= now - RETENTION:
                job["acked"] = min(job["revision"], max(job["acked"], ack["revision"]))
                save(fw, job)
                fw.store.conn.execute("UPDATE cascade_probe_jobs SET sent=? WHERE id=?",
                                      (now, job["id"]))


def summary_status(snapshot):
    if snapshot["status"] != "complete":
        return snapshot["status"]
    if (snapshot["summary"]["failed"] or snapshot["summary"]["denied"]
            or snapshot["summary"]["truncated"] or snapshot["unmatched_nodes"]
            or any(x["status"] in ("partial", "failed", "denied") for x in snapshot["tree"])):
        return "partial"
    return "complete"
