"""Reconcile uncertain calls without replaying steps or rewriting closed runs."""
from uuid import uuid4

from .models import TaskState
from .scripts import build_context


def hold(fw, run, task):
    import json
    op = task.execution.get("id")
    if not op:
        return
    fw.store.conn.execute(
        """INSERT OR IGNORE INTO field_holds
           (task_id,run_id,device_id,resources,operation_id,created_at)
           VALUES(?,?,?,?,?,?)""",
        (task.task_id, run.run_id, task.device_id, json.dumps(task.resources), op, fw.clock()))
    fw._audit("field_hold", "framework", dict(run_id=run.run_id, task_id=task.task_id,
              device_id=task.device_id, resources=task.resources, operation_id=op))


def _find(fw, rid, tid, op):
    row = fw.store.conn.execute(
        "SELECT * FROM field_holds WHERE task_id=? AND run_id=? AND operation_id=?",
        (tid, rid, op)).fetchone()
    if not row:
        raise ValueError("现场占用已解除或操作编号不匹配")
    run = fw.get_run(rid)
    task = fw._task(run, tid)
    if task.state != TaskState.WAIT_CONFIRM or task.confirmed or task.execution.get("id") != op:
        raise ValueError("任务状态已变更")
    return row, run, task


def reconcile(fw, rid, tid, op, actor, decision, evidence="", version="", directory=""):
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("请填写操作人")
    if decision not in ("query", "success", "failed", "stopped"):
        raise ValueError("未知的处置动作")
    with fw._atomic():
        row, run, task = _find(fw, rid, tid, op)
        if row["until_ts"] > fw.clock():
            raise ValueError("正在查询现场，请稍后重试")
        details = dict(run_id=rid, task_id=tid, operation_id=op, device_id=task.device_id)
        if decision != "query":
            if not isinstance(evidence, str) or not 1 <= len(evidence.strip()) <= 2000:
                raise ValueError("请填写现场已停止操作的核实依据，最多 2000 字")
            if decision == "success" and version != run.target_version:
                raise ValueError("现场验收版本必须与目标版本一致")
            task.confirmed = True
            task.execution["resolution"] = dict(decision=decision, evidence=evidence.strip(),
                                                actor=actor, at=fw.clock(),
                                                version=version if decision == "success" else "")
            fw.store.save_run(run)
            fw.store.conn.execute("DELETE FROM field_holds WHERE task_id=?", (tid,))
            fw._audit("field_resolved", actor, dict(details, **task.execution["resolution"]))
            return task.execution["resolution"]
        name = run.program_snapshot["auxiliary"].get("query")
        inst = fw.store.load_instance(run.instance_id)
        if not inst or not name:
            raise ValueError("缺少实例或原操作未配置查询入口")
        token = uuid4().hex
        timeout = inst.strategy.timeout_sec
        fw.store.conn.execute("UPDATE field_holds SET token=?,until_ts=? WHERE task_id=?",
                              (token, fw.clock() + timeout + 15, tid))
        archive = fw.store.load_archive(inst.target_version_ptr.version_set, run.target_version)
        ctx = build_context(run, tid, inst, archive, {
            "target_version": run.target_version, "hash": run.target_hash,
            "device_scope": [task.device_id],
            "artifact_list": [a.get("name", "") for a in archive.artifact_list] if archive else []})
        directory = inst.script_ref.script_dir or directory
        if fw.workspace:
            ctx["runtime"] = fw.workspace.runtime(run, tid, inst, directory)
        fw._audit("field_query", actor, details)

    from .executor import Executor
    from .operations import Operation
    try:
        executor = Executor(fw)
        operation = Operation(executor, run, tid, directory,
                              ctx, timeout, token)
        frame = operation._invoke("query", name, task.execution, task.last_ts)
        if task.last_nonce == frame["timestamp"] + "~" + frame["nonce"]:
            raise ValueError("重复回传")
        result = dict(status=frame["status"], version=frame.get("current_version", ""),
                      passed=frame.get("self_accept_result", {}).get("passed"),
                      error=frame.get("error_code", ""))
    except (ValueError, OSError) as exc:
        result = dict(status="UNKNOWN", error=str(exc)[:300])
    with fw._atomic():
        row, run, task = _find(fw, rid, tid, op)
        if row["token"] != token or row["until_ts"] <= fw.clock():
            raise ValueError("查询租约已过期")
        result.update(at=fw.clock(), actor=actor)
        task.execution["field_query"] = result
        fw.store.save_run(run)
        fw.store.conn.execute("UPDATE field_holds SET token='',until_ts=0 WHERE task_id=?", (tid,))
        fw._audit("field_observed", actor, dict(details, **result))
        return result
