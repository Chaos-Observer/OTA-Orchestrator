"""Durable, hop-by-hop upgrade requests. Only locally published versions can run."""
import hashlib
import json
import secrets

from .workspace import ID

FINISHED = ("SUCCESS", "DEGRADED", "ABORTED", "REJECTED")
LIMIT = 32


def _save(fw, item, dirty=True):
    fw.store.conn.execute(
        "INSERT OR REPLACE INTO campaigns(id,source,child,dirty,data) VALUES(?,?,?,?,?)",
        (item["id"], item["source"], item["child"], int(dirty and bool(item["source"])),
         json.dumps(item, ensure_ascii=False)))


def _get(fw, uid):
    row = fw.store.conn.execute("SELECT data FROM campaigns WHERE id=?", (uid,)).fetchone()
    return json.loads(row[0]) if row else None


def _local_result(fw, item):
    if item["run_id"] and not item["child"] and not item["done"]:
        run = fw.get_run(item["run_id"])
        if run:
            item.update(status=run.status.value, done=run.closed)
            if run.status.value in ("DEGRADED", "ABORTED"):
                failures = (t for t in run.tasks if t.state.value in
                            ("WAIT_CONFIRM", "FAILED", "REJECTED", "CANCELLED"))
                task = next(failures, None)
                item["message"] = ("%s · %s · %s" % (task.device_id,
                                   task.error_code or task.state.value, task.message or "")).rstrip(" ·")[:240] if task else run.status.value
    return item


def campaigns(fw, group=None):
    with fw.store.transaction(read_only=True):
        rows = fw.store.conn.execute("SELECT data FROM campaigns ORDER BY rowid DESC")
        return [_local_result(fw, data) for row in rows
                if (data := json.loads(row[0])) and (not group or data["group"] == group)]


def _summary(plan):
    targets = plan["targets"]
    online = sum(t["activity"] == "online" for t in targets)
    return dict(total=len(targets), online=online,
                denied=sum(t["allowed"] is False for t in targets),
                unknown=sum(t["allowed"] is None for t in targets),
                approval=plan["approval"], concurrency=plan["concurrency"],
                waves=len(plan["waves"]), first=plan["waves"][0])


def _valid_summary(plan):
    fields = {"total", "online", "denied", "unknown", "approval", "concurrency", "waves", "first"}
    return (isinstance(plan, dict) and set(plan) == fields and type(plan["approval"]) is bool
            and all(type(plan[k]) is int and 0 <= plan[k] <= 2**31 for k in fields - {"approval"})
            and 0 < plan["first"] <= plan["total"] and plan["online"] <= plan["total"]
            and plan["denied"] + plan["unknown"] <= plan["total"])


def _apply_id(preview_id):
    """Derive a bounded, stable execution id from any valid preview id."""
    digest = hashlib.sha256(preview_id.encode("ascii")).hexdigest()[:48]
    return "apply-" + digest


def confirm(fw, preview_id):
    """The same preview always produces the same execution request, also after a retry."""
    if not isinstance(preview_id, str) or not ID.fullmatch(preview_id):
        raise ValueError("预检编号无效")
    with fw.store.transaction(read_only=True):
        p = _get(fw, preview_id)
    if not p or p["source"] or p.get("check") != "preview" or p["status"] != "READY":
        raise ValueError("尚未收到有效预检结果")
    return submit(fw, p["route"], p["instance"], p["version"], p["group"],
                  uid=_apply_id(preview_id), expires=p["expires"], check=preview_id)


def submit(fw, route, instance, version, group="", uid=None, source="", expires=None, check=""):
    """Create or replay an immutable request. Forwarding nodes only persist the next hop."""
    ws = fw.workspace
    if source and source != (ws.cascade.get("parent") or {}).get("id"):
        raise ValueError("非绑定上级")
    uid = uid or secrets.token_hex(16)
    group = group or uid
    if not isinstance(check, str) or (check and not ID.fullmatch(check)):
        raise ValueError("预检标识错误")
    if uid == "preview" and check == "preview":
        raise ValueError("预检编号不能使用保留字 preview")
    if check == "preview" and expires is None:
        expires = int(fw.clock()) + 300
    if (not isinstance(route, list) or len(route) > 64 or
            not all(isinstance(x, str) and ID.fullmatch(x) for x in [uid, group, *route]) or
            len(set([fw.node_id, *route])) != len(route) + 1 or source in route or
            not all(isinstance(s, str) and 0 < len(s) <= 256 for s in [instance, version])):
        raise ValueError("升级请求标识、路径或目标版本无效")
    if expires is not None and type(expires) is not int:
        raise ValueError("请求有效期无效")
    with fw._atomic():
        old = _get(fw, uid)
        identity = dict(id=uid, group=group, route=route, instance=instance,
                        version=version, source=source)
        if check:
            identity["check"] = check
        if old:
            if old.get("check", "") != check or any(old.get(k) != v for k, v in identity.items()):
                raise ValueError("同一请求编号对应不同目标")
            return _local_result(fw, old)
        if fw.store.conn.execute("SELECT 1 FROM unmatched_receipts WHERE id=?", (uid,)).fetchone():
            raise ValueError("该编号已有未匹配的回执，请核实原任务并使用新编号")
        child = route[0] if route else ""
        item = dict(identity, child=child, expires=int(fw.clock()) + 3600 if expires is None else expires,
                    status="QUEUED", done=False, run_id="", message="")
        reason = ""
        prior = _get(fw, check) if check and check != "preview" else None
        if check and check != "preview" and (
                not prior or prior.get("check") != "preview" or prior["status"] != "READY"
                or uid != _apply_id(check) or
                any(prior[k] != item[k] for k in ("group", "source", "route", "instance", "version", "expires"))):
            reason = "找不到匹配的远程预检，请重新检查"
        elif item["expires"] <= fw.clock():
            reason = "请求已过期"
        elif child and child not in ws.children:
            reason = "未配置下一级节点"
        elif not child:
            if source and instance not in ws.allowed:
                reason = "本节点未授权该实例接受上级升级"
            else:
                db = fw.store.conn
                db.execute("SAVEPOINT campaign_run")
                try:
                    if check:
                        plan = fw.preview_run(instance, version)
                        if prior and prior["fingerprint"] != plan["fingerprint"]:
                            raise ValueError("目标、策略或设备状态已改变，请重新预检")
                    if check == "preview":
                        item.update(status="READY", done=True, plan=_summary(plan),
                                    fingerprint=plan["fingerprint"])
                    else:
                        run = fw._create_run_in_tx(instance, "campaign:" + uid, version)
                        item.update(status=run.status.value, run_id=run.run_id, done=run.closed)
                except ValueError as exc:
                    db.execute("ROLLBACK TO campaign_run")
                    reason = str(exc)[:240] or "建单失败"
                finally:
                    db.execute("RELEASE campaign_run")
        if reason:
            item.update(status="REJECTED", done=True, message=reason)
        _save(fw, item)
        fw._audit("campaign_received", source or "local",
                  dict(id=uid, group=group, status=item["status"], instance=instance, version=version))
        return item


def updates(fw):
    """Only unacknowledged changes are sent. Terminal replies survive restarts."""
    with fw.store.transaction():
        rows = fw.store.conn.execute(
            "SELECT data,dirty FROM campaigns WHERE source<>'' ORDER BY rowid").fetchall()
        result = []
        for row in rows:
            item = json.loads(row[0])
            if not item["child"] and not item["done"]:
                old = (item["status"], item["message"])
                _local_result(fw, item)
                if old != (item["status"], item["message"]) or item["done"]:
                    _save(fw, item)
                elif not row[1]:
                    continue
            elif not row[1]:
                continue
            result.append({k: item[k] for k in ("id", "status", "done", "run_id", "message")})
            if "plan" in item:
                result[-1]["plan"] = item["plan"]
            if len(result) >= LIMIT:
                break
        return result


def acknowledge(fw, sent):
    with fw.store.transaction():
        for update in sent:
            item = _get(fw, update["id"])
            if item and all(item[k] == v for k, v in update.items()):
                fw.store.conn.execute("UPDATE campaigns SET dirty=0 WHERE id=?", (item["id"],))


def mark_for_recovery(fw):
    """After restore, only reconcile outstanding remote requests. Never dispatch them."""
    db = fw.store.conn
    rows = db.execute("SELECT data FROM campaigns WHERE child<>''").fetchall()
    for row in rows:
        item = json.loads(row[0])
        if not item["done"]:
            item["recovering"] = True
            db.execute("UPDATE campaigns SET dirty=0,data=? WHERE id=?",
                       (json.dumps(item, ensure_ascii=False), item["id"]))


def _receipt_key(item, route):
    fields = [item[k] for k in ("id", "group", "instance", "version", "expires")]
    fields.extend([route, item.get("check", "")])
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def resend_receipts(fw, parent, queries):
    """Answer a read-only lookup using an existing record, never submit a request."""
    if not isinstance(queries, dict) or len(queries) > LIMIT:
        raise ValueError("回执查询无效")
    for uid, key in queries.items():
        item = _get(fw, uid)
        if (item and item["source"] == parent and not item.get("recovering")
                and _receipt_key(item, item["route"]) == key):
            fw.store.conn.execute("UPDATE campaigns SET dirty=1 WHERE id=?", (uid,))


def exchange(fw, child, replies, supports_check=False, queries=None, sequence=0):
    """Apply replies scoped to the authenticated child, then return pending requests."""
    if not isinstance(replies, list) or len(replies) > LIMIT:
        raise ValueError("回执列表无效")
    with fw.store.transaction():
        for update in replies:
            if (not isinstance(update, dict) or set(update) - {"plan"} != {"id", "status", "done", "run_id", "message"}
                    or ("plan" in update) != (update["status"] == "READY")
                    or ("plan" in update and not _valid_summary(update["plan"]))
                    or type(update["done"]) is not bool
                    or not all(isinstance(update[k], str) and len(update[k]) <= 256
                               for k in ("id", "run_id", "message"))
                    or update["status"] not in (FINISHED + ("READY",) if update["done"] else ("RUNNING", "QUEUED", "DEGRADED", "ABORTED"))):
                raise ValueError("任务回执无效")
            item = _get(fw, update["id"])
            if not item or item["child"] != child:
                # A restored database can predate the request. Commit evidence in
                # the same transaction as the heartbeat before acknowledging it.
                reason = "来源节点不符" if item else "本节点无对应请求"
                saved = fw.store.conn.execute(
                    """INSERT INTO unmatched_receipts(child,id,observed,reason,data)
                       VALUES(?,?,?,?,?) ON CONFLICT(child,id) DO UPDATE SET
                       observed=excluded.observed, reason=excluded.reason, data=excluded.data
                       WHERE data<>excluded.data OR reason<>excluded.reason""",
                    (child, update["id"], fw.clock(), reason,
                     json.dumps(update, sort_keys=True, ensure_ascii=False)))
                if saved.rowcount:
                    fw._audit("campaign_unmatched", child, dict(update, reason=reason))
                continue
            if update["status"] == "READY" and item.get("check") != "preview":
                raise ValueError("非预检任务收到预检回执")
            if item["done"]:
                continue
            item.pop("recovering", None)
            item.update(update, delivered=True)
            _save(fw, item)
            fw._audit("campaign_result", child, update)
        rows = fw.store.conn.execute("SELECT data FROM campaigns WHERE child=? ORDER BY rowid",
                                     (child,)).fetchall()
        pending = []
        recovering = []
        for row in rows:
            item = json.loads(row[0])
            if item.get("recovering"):
                if queries is not None:
                    recovering.append(item)
                continue
            if len(pending) == LIMIT or item.get("delivered") or item["done"]:
                continue
            request = {k: item[k] for k in ("group", "instance", "version", "expires")}
            if item.get("check"):
                if not supports_check:
                    item.update(done=True, status="REJECTED", message="下级版本不支持远程预检")
                    _save(fw, item)
                    continue
                request["check"] = item["check"]
            pending.append(dict(request, uid=item["id"], route=item["route"][1:]))
        if recovering:
            # Rotate batches so a missing receipt cannot block the following ones.
            start = (sequence % ((len(recovering) + LIMIT - 1) // LIMIT)) * LIMIT
            for item in recovering[start:start + LIMIT]:
                queries[item["id"]] = _receipt_key(item, item["route"][1:])
        return pending
