"""Target observations and independent protocol 2 probes."""
import json
import math
from uuid import uuid4

from .program import NAME, context, resolve, resolve_command, validate_frame
from .scripts import invoke_script
from .targets import target_index


def policy(inst):
    opts = inst.monitoring
    defaults = dict(batch_size=1, concurrency=1, mode="disabled", entry="probe", interval_sec=30, timeout_sec=5,
                    stale_after_sec=90, enabled=True, pause_during_upgrade=True)
    if not isinstance(opts, dict) or set(opts) - set(defaults):
        raise ValueError("monitoring 配置项无效")
    cfg = {**defaults, **opts}
    if cfg["mode"] not in ("disabled", "manual", "polling", "push", "hybrid"):
        raise ValueError("监测模式无效")
    for key in ("enabled", "pause_during_upgrade"):
        if type(cfg[key]) is not bool:
            raise ValueError(key + " 必须为布尔值")
    for key in ("interval_sec", "timeout_sec", "stale_after_sec", "batch_size", "concurrency"):
        if type(cfg[key]) is not int or cfg[key] < 1:
            raise ValueError(key + " 必须为正整数")
    if cfg["concurrency"] > 32:
        raise ValueError("单轮探测并发上限为 32")
    if not isinstance(cfg["entry"], str) or not NAME.fullmatch(cfg["entry"]):
        raise ValueError("监测入口名无效")
    if not cfg["enabled"]:
        cfg["mode"] = "disabled"
    return cfg


def _state(fw, iid, did):
    row = fw.store.conn.execute(
        "SELECT data FROM device_status WHERE instance_id=? AND device_id=?", (iid, did)).fetchone()
    return json.loads(row[0]) if row else {}


def _save(fw, iid, did, state):
    fw.store.conn.execute("INSERT OR REPLACE INTO device_status VALUES (?,?,?)",
                          (iid, did, json.dumps(state, allow_nan=False)))


def _validated(data):
    if not isinstance(data, dict) or type(data.get("online")) is not bool:
        raise ValueError("data.online 必须为布尔值")
    for key, cls in (("current_version", str), ("health", str),
                     ("attributes", dict), ("upgrade_allowed", bool), ("version_comparable", bool)):
        if key in data and not isinstance(data[key], cls):
            raise ValueError("设备状态字段类型错误 " + key)
    if "version_comparable" in data and not data.get("current_version"):
        raise ValueError("version_comparable 需要同时提供 current_version")
    json.dumps(data, allow_nan=False)
    return {k: data[k] for k in ("online", "current_version", "version_comparable", "health", "attributes",
                                 "upgrade_allowed") if k in data}


def _observe(fw, iid, did, state, data, source, stamp, actor):
    previous = state.get("observed_at")
    if previous is not None and (stamp < previous or (source == "push" and stamp == previous)):
        raise ValueError("已忽略重复或过期的设备状态")
    info = _validated(data)
    old = state.get("online")
    for key in ("health", "attributes", "upgrade_allowed"):
        state.pop(key, None)
    if "current_version" in info:
        state.pop("version_comparable", None)
        state["version_at"] = stamp
    state.update(info, source=source, observed_at=stamp)
    if info["online"]:
        state["last_seen_at"] = stamp
    else:
        state.pop("upgrade_allowed", None)
    if source == "push":
        state["last_report_at"] = fw.clock()
    _save(fw, iid, did, state)
    if old != state["online"]:
        fw._audit("device_activity", actor, dict(instance_id=iid, device_id=did,
                  online=state["online"], source=source))


def _target(fw, iid, did):
    inst = fw.store.load_instance(iid)
    if not inst or not isinstance(did, str) or did not in (targets := target_index(inst)):
        raise ValueError("目标不存在、未启用或已排除")
    return inst, targets[did], policy(inst)


def report(fw, iid, did, data, stamp=None, actor="push"):
    with fw._atomic():
        _, _, cfg = _target(fw, iid, did)
        if cfg["mode"] not in ("push", "hybrid"):
            raise ValueError("实例未启用主动上报")
        now = fw.clock()
        if stamp is None:
            stamp = now
        if type(stamp) not in (int, float) or not 0 <= stamp <= now or not math.isfinite(stamp):
            raise ValueError("observed_at 应为不晚于服务器当前时间的 Unix 秒数")
        state = _state(fw, iid, did)
        _observe(fw, iid, did, state, data, "push", stamp, actor)
        return {"device_id": did, "observed_at": stamp}


def inventory(fw, instance_id=None):
    result = []
    now = fw.clock()
    with fw.store.transaction():
        states = {(r[0], r[1]): json.loads(r[2]) for r in
                  fw.store.conn.execute("SELECT instance_id,device_id,data FROM device_status")}
        for inst in fw.store.list_instances():
            iid = inst.instance_id
            if instance_id and iid != instance_id:
                continue
            cfg = policy(inst)
            enabled = target_index(inst)
            head = fw.store.conn.execute(
                "SELECT run_id FROM cascade_heads WHERE instance_id=?", (iid,)).fetchone()
            run = fw.get_run(inst.locked_by or head[0]) if inst.locked_by or head else None
            tasks = {t.device_id: t for t in run.tasks} if run else {}
            for did in inst.device_selector.member_snapshot:
                state = states.get((iid, did), {})
                latest = tasks.get(did)
                task = latest if inst.locked_by else None
                status = "unknown"
                if "observed_at" in state:
                    status = "online" if state["online"] else "offline"
                    if now - state["observed_at"] >= cfg["stale_after_sec"]:
                        status = "stale"
                row = dict(state, instance_id=iid, device_id=did, enabled=did in enabled,
                           activity=status, mode=cfg["mode"], task_state=task.state.value if task else "IDLE",
                           progress=task.progress if task else -1, run_id=inst.locked_by,
                           can_probe=did in enabled and cfg["mode"] in ("manual", "polling", "hybrid"))
                row["target_version"] = inst.target_version_ptr.version
                row["version_matches"] = None
                if (status == "online" and state.get("current_version") and
                        state.get("version_comparable", True) and
                        now - state.get("version_at", float("-inf")) < cfg["stale_after_sec"]):
                    row["version_matches"] = state["current_version"] == row["target_version"]
                if latest:
                    row["latest"] = dict(run_id=run.run_id, version=run.target_version,
                                         status=latest.state.value, updated=latest.updated_at,
                                         error=latest.error_code)
                if status != "online":
                    row.pop("upgrade_allowed", None)
                result.append(row)
    return result


def _run_probe(inst, target, cfg, token, fallback):
    directory = inst.script_ref.script_dir or fallback
    spec = resolve(directory, inst.script_ref.program, extra_entries=[cfg["entry"]])
    if not spec:
        raise ValueError("独立探测需要协议 2.0 程序集")
    entry = cfg["entry"]
    base = dict(instance_id=inst.instance_id, device_id=target["id"], task_id="probe-" + token,
                run_kind="monitoring", run_id="", attempt=0, last_accepted_ts="",
                target_version={"version": inst.target_version_ptr.version},
                script_version=inst.script_ref.script_version, parameters=target.get("parameters", {}))
    ctx = context(base, spec, dict(id=token, index=0, step=entry, data={}), "probe")
    command = resolve_command(spec, entry, ctx)
    frame = invoke_script(directory, entry, ctx, cfg["timeout_sec"], command=command)
    if isinstance(frame, dict) and "operation_id" not in frame and frame.get("error_code"):
        raise ValueError(str(frame["error_code"]))
    validate_frame(frame, ctx)
    if frame["status"] != "SUCCESS":
        reason = frame.get("error_code") or frame["status"]
        if frame.get("message"):
            reason += ": " + frame["message"]
        raise ValueError(reason)
    return _validated(frame.get("data"))


def probe(fw, iid, did, fallback="", automatic=False, actor="operator", *,
          deadline=None, snapshot=False):
    """Optionally return the exact accepted sample, never the last cached observation."""
    token = uuid4().hex
    with fw._atomic():
        inst, target, cfg = _target(fw, iid, did)
        if cfg["mode"] not in ("polling", "hybrid") and (automatic or cfg["mode"] != "manual"):
            raise ValueError("该实例未启用探测")
        now = fw.clock()
        if deadline is not None and now >= deadline:
            return dict(device_id=did, result="expired")
        state = _state(fw, iid, did)
        if automatic and now - state.get("last_probe_at", -cfg["interval_sec"]) < cfg["interval_sec"]:
            return {"device_id": did, "result": "not_due"}
        db = fw.store.conn
        db.execute("DELETE FROM probe_leases WHERE expires<=?", (now,))
        resources = target.get("resources", [])
        busy = fw.store.busy_resources(now)
        if ((cfg["pause_during_upgrade"] and inst.locked_by)
                or db.execute("SELECT 1 FROM field_holds WHERE device_id=?", (did,)).fetchone()
                or fw.store.probing(did, now)
                or any(key in busy for key in resources)
                or db.execute("SELECT 1 FROM tasks WHERE device_id=? AND (state IN ('RUNNING','RETRYING')"
                              " OR (state='PENDING' AND claimed_by<>'' AND lease_until>?))", (did, now)).fetchone()):
            return {"device_id": did, "result": "busy"}
        timeout = cfg["timeout_sec"] if deadline is None else min(cfg["timeout_sec"], deadline - now)
        db.execute("INSERT INTO probe_leases VALUES(?,?,?,?,?)",
                   (token, iid, did, json.dumps(resources), now + timeout + 10))
    error = ""
    try:
        data = _run_probe(inst, target, dict(cfg, timeout_sec=timeout), token, fallback)
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        error = str(exc)[:240] or "探测失败"
    with fw._atomic():
        lease = db.execute("DELETE FROM probe_leases WHERE token=? AND expires>?", (token, fw.clock()))
        if not lease.rowcount or (deadline is not None and fw.clock() >= deadline):
            return {"device_id": did, "result": "expired"}
        try:
            current, current_target, current_cfg = _target(fw, iid, did)
        except ValueError:
            return {"device_id": did, "result": "changed"}
        if (current_target != target or current.script_ref != inst.script_ref or current_cfg != cfg):
            return {"device_id": did, "result": "changed"}
        latest = _state(fw, iid, did)
        latest["last_probe_at"] = fw.clock()
        latest["probe_error"] = error
        if not error and latest.get("observed_at") == state.get("observed_at"):
            stamp = fw.clock()
            _observe(fw, iid, did, latest, data, "probe", stamp, actor)
            result = dict(device_id=did, result="ok", online=data["online"], error="")
            if snapshot:
                version = data.get("current_version")
                target_version = current.target_version_ptr.version
                comparable = data["online"] and version and data.get("version_comparable", True)
                result["sample"] = dict(data, observed_at=stamp, target_version=target_version,
                                        version_matches=(version == target_version if comparable else None))
            return result
        _save(fw, iid, did, latest)
        if error:
            fw._audit("device_probe_failed", actor, dict(instance_id=iid, device_id=did))
        return dict(device_id=did, result="failed" if error else "changed", error=error)


def poll_due(fw, fallback=""):
    """Poll a configurable batch for each instance, oldest target first."""
    candidates = []
    for inst in fw.store.list_instances():
        cfg = policy(inst)
        if cfg["mode"] not in ("polling", "hybrid"):
            continue
        with fw.store.transaction():
            for did in target_index(inst):
                last = _state(fw, inst.instance_id, did).get("last_probe_at", -cfg["interval_sec"])
                if fw.clock() - last >= cfg["interval_sec"]:
                    candidates.append((last, inst.instance_id, did))
    from concurrent.futures import ThreadPoolExecutor

    def attempt(pair):
        try:
            return probe(fw, pair[0], pair[1], fallback, automatic=True, actor="daemon")
        except ValueError:
            return None  # Configuration changed after selection.

    results = []
    by_instance = {}
    for _, iid, did in sorted(candidates):
        by_instance.setdefault(iid, []).append((iid, did))
    for iid, pairs in by_instance.items():
        current = fw.store.load_instance(iid)
        if not current:
            continue
        cfg = policy(current)
        budget = cfg["batch_size"]
        width = min(budget, cfg["concurrency"], len(pairs))
        pos = 0
        with ThreadPoolExecutor(max_workers=width) as pool:
            while budget and pos < len(pairs):
                batch = pairs[pos:pos + min(width, budget)]
                pos += len(batch)
                for result in pool.map(attempt, batch):
                    if result and result["result"] not in ("busy", "not_due"):
                        results.append(result)
                        budget -= 1
    if len(results) <= 1:
        return results[0] if results else None
    return {"count": len(results), "results": results}
