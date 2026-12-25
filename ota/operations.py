"""Durable program steps. External calls always run outside SQLite transactions."""
import os
from uuid import uuid4

from .models import RunStatus, TaskState
from .program import context, digest, resolve_command, validate_frame
from .scripts import parse_result


def request_control(fw, rid, tid, action, actor, operation_id=None):
    with fw._atomic():
        run = fw.get_run(rid)
        if not run or run.closed or action not in ("query", "pause", "resume", "cancel"):
            raise ValueError("无效的任务控制请求")
        t = fw._task(run, tid)
        state = t.execution
        if t.state != TaskState.RUNNING or action not in run.program_snapshot.get("auxiliary", {}):
            raise ValueError("当前任务未启用该操作")
        if operation_id is not None and operation_id != state.get("id"):
            raise ValueError("操作编号已变更，请刷新任务")
        if run.status == RunStatus.ABORTED and action not in ("query", "cancel"):
            raise ValueError("已中止的任务只允许查询或取消")
        if state.get("request") or state.get("phase") not in ("waiting", "paused"):
            raise ValueError("操作正在执行，请等待回传")
        if action == "resume" and state["phase"] != "paused":
            raise ValueError("任务未暂停")
        if action == "pause" and state["phase"] == "paused":
            raise ValueError("任务已暂停")
        state["request"] = action
        fw.store.save_run(run)
        fw._audit("control_requested", actor, {"task_id": tid, "action": action,
                                               "operation_id": state["id"]})
        return {"task_id": tid, "requested": action, "operation_id": state["id"]}


def due(task, now):
    s = task.execution
    return (task.state == TaskState.RUNNING and s and
            (s.get("request") or (s["phase"] != "paused" and now >= s.get("next", 0))))


class ProgramChanged(ValueError):
    """A changed file cannot be used to recover a previously submitted operation."""


class Operation:
    def __init__(self, executor, run, tid, directory, base, timeout, owner):
        self.ex = executor
        self.fw = executor.fw
        self.rid, self.tid = run.run_id, tid
        self.directory, self.base, self.timeout = directory, base, timeout
        self.owner = owner
        self.operation_id = None
        self.spec = run.program_snapshot
        self.flow = self.spec["workflow"][run.kind]
        self.aux = self.spec["auxiliary"]

    def _load(self):
        run = self.fw.get_run(self.rid)
        task = self.fw._task(run, self.tid)
        if task.claimed_by != self.owner or run.closed or task.state in TaskState.terminal():
            raise RuntimeError("任务租约已变更或任务已结束")
        if self.operation_id and task.execution.get("id") != self.operation_id:
            raise RuntimeError("操作编号已变更")
        return run, task

    def _invoke(self, action, name, state, last):
        program = self.spec["files"][name]
        path = os.path.join(self.directory, program["file"])
        from .parameters import dependency
        try:
            for key, expected in self.spec.get("dependencies", {}).items():
                if digest(dependency(self.directory, key)) != expected:
                    raise ValueError("依赖文件摘要不符: " + key)
            if digest(path) != program["sha256"]:
                raise ValueError("程序与已保存的摘要不符: " + name)
        except (ValueError, OSError) as exc:
            raise ProgramChanged(str(exc)) from exc
        ctx = context(dict(self.base, last_accepted_ts=last), self.spec, state, action)
        command = resolve_command(self.spec, name, ctx)
        frame = self.ex._invoke(self.directory, program["file"], ctx, self.timeout, self.tid, last, command)
        if "operation_id" not in frame and frame.get("error_code"):
            raise ValueError(str(frame["error_code"]))
        validate_frame(frame, ctx)
        return frame

    def _pending_hooks(self, frame):
        failed = frame["status"] in ("FAILED", "REJECTED", "RETRYING")
        if frame["status"] == "SUCCESS":
            failed = (frame.get("current_version") != self.base["target_version"]["version"]
                      or not frame.get("self_accept_result", {}).get("passed"))
        hooks = ["on_failure", "finalize"] if failed else ["finalize"]
        return [name for name in hooks if name in self.aux]

    def _finish(self):
        """Recover an accepted outcome without polling or repeating the main step."""
        while True:
            with self.fw._atomic():
                run, task = self._load()
                state = task.execution
                frame = state["outcome"]
                if not state["hooks_left"]:
                    del state["hooks_left"], state["outcome"]
                    state.update(phase="done", uncertain=False)
                    state.pop("request", None)
                    if frame["status"] in ("CANCELLED", "REJECTED"):
                        task.state = TaskState(frame["status"])
                        task.error_code = frame.get("error_code") or frame["status"]
                        task.message = frame.get("message", "")[:300]
                        task.last_ts = frame["timestamp"]
                        task.last_nonce = task.last_ts + "~" + frame["nonce"]
                        task.updated_at = self.fw.clock()
                        task.log_ref = frame.get("log_ref", task.log_ref)
                        self.fw._audit("program_stopped", self.owner, {
                            "task_id": self.tid, "operation_id": state["id"],
                            "status": frame["status"], "error_code": task.error_code})
                        self.fw._after_change(run)
                        return dict(task_id=self.tid, result=frame["status"], operation_id=state["id"])
                    return self._apply(run, task, frame)
                name = state["hooks_left"][0]
                task.lease_until = self.fw.clock() + max(self.ex.lease_ttl_sec, self.timeout + 10)
                self.fw.store.save_run(run)
            try:
                outcome = frame
                if frame["status"] == "RETRYING":
                    outcome = dict(frame, status="FAILED",
                                   error_code="RETRY_EXHAUSTED:" + (frame.get("error_code") or "RETRY"))
                payload = dict(state, data=dict(state["data"], outcome=outcome))
                result = self._invoke(name, self.aux[name], payload, frame["timestamp"])
                status = result["status"]
            except (ValueError, OSError) as exc:
                status = str(exc)[:200]
            with self.fw._atomic():
                run, task = self._load()
                task.execution["hooks_left"].pop(0)
                self.fw.store.save_run(run)
                self.fw._audit("program_hook", self.owner, {"task_id": self.tid, "action": name,
                               "operation_id": state["id"], "status": status})

    def _apply(self, run, task, frame):
        """Apply a validated frame in the same transaction as the step checkpoint."""
        result = parse_result(frame)
        result.stage = result.stage or task.execution["step"]
        if task.execution["phase"] in ("ready", "waiting", "paused") and result.status != "RETRYING":
            result.status = "RUNNING"
        self.fw.store.save_run(run)
        ok, msg = self.fw._handle_result_in_tx(self.rid, result)
        if not ok:
            raise ValueError(msg)
        actual = self.fw._task(self.fw.get_run(self.rid), self.tid)
        return dict(task_id=self.tid, result=actual.state.value, status=frame["status"],
                    error_code=actual.error_code, operation_id=self.operation_id)

    def run(self):
        try:
            return self._drive()
        except (ValueError, OSError) as exc:
            with self.fw._atomic():
                run = self.fw.get_run(self.rid)
                t = self.fw._task(run, self.tid)
                if (t.claimed_by != self.owner or run.closed or t.state in TaskState.terminal()
                        or (self.operation_id and t.execution.get("id") != self.operation_id)):
                    return dict(task_id=self.tid, result="STOPPED")
                t.execution.update(phase="unknown", uncertain=True)
                t.log_ref = str(exc)[:400]
                self.fw._fail(run, t, "PROGRAM_UNCERTAIN")
                self.fw._after_change(run)
            return dict(task_id=self.tid, result="WAIT_CONFIRM", error_code=str(exc))
        except RuntimeError as exc:
            return dict(task_id=self.tid, result="STOPPED", error_code=str(exc))

    def _drive(self):
        while True:
            with self.fw._atomic():
                run, t = self._load()
                if t.state in (TaskState.PENDING, TaskState.RETRYING):
                    self.fw.begin_program(self.rid, self.tid)
                    run, t = self._load()
                s = t.execution
                if not s:
                    s.update(index=0, data={}, phase="ready")
                if s["phase"] == "finishing":
                    self.operation_id = s["id"]
                    break
                primary = s["phase"] == "ready"
                if primary:
                    if run.status == RunStatus.ABORTED:
                        t.state = TaskState.CANCELLED
                        self.fw._after_change(run)
                        return dict(task_id=self.tid, result="CANCELLED")
                    step = self.flow[s["index"]]
                    if not s.get("id"):
                        s.update(id=uuid4().hex, step=step, queries=0)
                    action = name = step
                else:
                    action = s.pop("request", "") or "query"
                    name = self.aux.get(action)
                    if not name:
                        raise ValueError("操作结果未知，缺少查询能力")
                    if action == "query":
                        s["queries"] += 1
                        if s["queries"] > self.spec["max_queries"]:
                            raise ValueError("已达到查询上限")
                self.operation_id = s["id"]
                s.update(phase="calling", action=action, next=0)
                t.lease_until = self.fw.clock() + max(self.ex.lease_ttl_sec, self.timeout * 4 + 10)
                t.stage = s["step"]
                self.fw.store.save_run(run)
                self.fw._audit("program_call", self.owner, {"task_id": self.tid,
                               "action": action, "operation_id": s["id"], "index": s["index"]})
                last = t.last_ts

            try:
                frame = self._invoke(action, name, s, last)
            except (OSError, ValueError) as exc:
                if "query" not in self.aux or isinstance(exc, ProgramChanged):
                    raise
                with self.fw._atomic():
                    run, t = self._load()
                    t.execution.update(phase="waiting", next=self.fw.clock() + self.spec["interval"],
                                       uncertain=True)
                    t.log_ref = str(exc)[:400]
                    self.fw.store.save_run(run)
                return dict(task_id=self.tid, result="UNKNOWN", error_code=str(exc))
            status = frame["status"]
            final = s["index"] == len(self.flow) - 1
            control = not primary and action != "query"
            # A control response describes the command. Only an explicit device
            # state can advance the operation. A retry on query only polls again.
            if ((control and status not in ("PAUSED", "RUNNING", "CANCELLED", "UNKNOWN"))
                    or (not primary and status == "RETRYING")):
                with self.fw._atomic():
                    run, t = self._load()
                    self.fw._audit("control_uncertain", self.owner, {
                        "task_id": self.tid, "operation_id": self.operation_id,
                        "action": action, "status": status, "error_code": frame.get("error_code", "")})
                frame = dict(frame, status="UNKNOWN", data={},
                             log_ref=action + ": " + (frame.get("error_code") or status))
                status = "UNKNOWN"
            if status == "SKIPPED":
                status = frame["status"] = "SUCCESS"
            if status in ("RUNNING", "UNKNOWN", "PAUSED") and "query" not in self.aux:
                raise ValueError("非终态需要 query")
            with self.fw._atomic():
                run, t = self._load()
                s = t.execution
                if t.last_nonce == frame["timestamp"] + "~" + frame["nonce"]:
                    raise ValueError("重复回传")
                s["data"].update(frame.get("data", {}))
                s["uncertain"] = status == "UNKNOWN"
                if status == "RETRYING" and run.status == RunStatus.ABORTED:
                    status = frame["status"] = "CANCELLED"
                if (status in ("FAILED", "REJECTED", "CANCELLED")
                        or (final and status == "SUCCESS")
                        or (status == "RETRYING" and t.attempts >= t.max_retry)):
                    s.update(phase="finishing", outcome=frame, hooks_left=self._pending_hooks(frame))
                    s.pop("request", None)
                    self.fw.store.save_run(run)
                    break
                if status == "SUCCESS":
                    s.update(index=s["index"] + 1, phase="ready", id="")
                    s.pop("request", None)
                    self._apply(run, t, frame)
                    self.operation_id = None
                    continue
                if status == "RETRYING":
                    s["phase"] = "ready"
                else:
                    paused = status == "PAUSED" and run.status != RunStatus.ABORTED
                    s.update(phase="paused" if paused else "waiting",
                             next=self.fw.clock() + self.spec["interval"])
                return self._apply(run, t, frame)
        return self._finish()
