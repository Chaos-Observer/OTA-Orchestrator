# -*- coding: utf-8 -*-
"""脚本集接口 - 框架与脚本的边界（设计说明 3 节）。

框架只生成调用上下文、接收结构化回传，不解析脚本内容、不提供运行环境。
脚本由运维独立维护（source=ops_maintained），不经版本档上传接口。
"""

import json
import os
import subprocess
import sys
import threading
import uuid
from typing import Dict, List, Optional

from .engine import monotonic_ts

from .models import Instance, Run, RuleTemplate, ScriptResult, VersionArchive
from .rules import validate_result


MAX_SCRIPT_INPUT_BYTES = 4 * 1024 * 1024
MAX_SCRIPT_STDOUT_BYTES = 1024 * 1024
MAX_SCRIPT_STDERR_BYTES = 256 * 1024
SCRIPT_READ_CHUNK_BYTES = 8192


def _kill_process_tree(process):
    """Stop the adapter and any subprocesses it started."""
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=3, check=False)
            return
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            import signal
            os.killpg(process.pid, signal.SIGKILL)
            return
        except (OSError, ProcessLookupError):
            pass
    try:
        process.kill()
    except OSError:
        pass


def _capture_process_stream(stream, limit, exceeded, process, result, key):
    """Drain one child pipe while retaining at most ``limit`` bytes."""
    captured = bytearray()
    while True:
        try:
            chunk = stream.read(SCRIPT_READ_CHUNK_BYTES)
        except (OSError, ValueError):
            break
        if not chunk:
            break
        remaining = limit - len(captured)
        if len(chunk) > remaining:
            if remaining > 0:
                captured.extend(chunk[:remaining])
            exceeded.set()
            _kill_process_tree(process)
            try:
                stream.close()
            except (OSError, ValueError):
                pass
            break
        captured.extend(chunk)
    result[key] = bytes(captured)


def _write_process_input(stream, data):
    try:
        stream.write(data)
        stream.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def build_context(run: Run, task_id: str, inst: Instance,
                  archive: Optional[VersionArchive],
                  manifest: Dict) -> Dict:
    """生成框架→脚本的调用上下文（设计说明 3.1 节）。"""
    task = next((t for t in run.tasks if t.task_id == task_id), None)
    return {
        "instance_id": inst.instance_id,
        "run_id": run.run_id,
        "task_id": task_id,
        "device_id": task.device_id if task else "",
        **({"parameters": task.parameters} if task and task.parameters else {}),
        "run_kind": run.kind,          # switch / rollback：回退单走 handle_rollback
        "attempt": task.attempts if task else 0,
        "last_accepted_ts": task.last_ts if task else "",
        "target_version": {
            "version": run.target_version,
            "hash": run.target_hash,
            "download_url": "",  # 由运维脚本集自行解析存储位置
        },
        "script_version": inst.script_ref.script_version,
        "strategy": {
            "timeout_sec": inst.strategy.timeout_sec,
            "retry_count": inst.strategy.retry_count,
        },
        "manifest": manifest,
        "archive": {
            "artifact_list": archive.artifact_list if archive else [],
            "compatibility": archive.compatibility if archive else {},
        } if archive else {},
    }


def parse_result(raw: Dict, rules: RuleTemplate = None) -> ScriptResult:
    """解析脚本→框架的回传（设计说明 3.2 节 + 增强字段）。

    传入 rules 时按元规则模板校验契约；缺字段/非法状态直接拒绝。
    """
    if not isinstance(raw, dict):
        raise ValueError("回传必须是 JSON 对象")
    if rules is not None:
        errors = validate_result(raw, rules)
        if errors:
            raise ValueError("; ".join(errors))
    sa = raw.get("self_accept_result")
    if isinstance(sa, bool):
        sa = {"passed": sa}
    if sa is not None and (not isinstance(sa, dict)
                           or ("passed" in sa and not isinstance(sa["passed"], bool))):
        raise ValueError("self_accept_result.passed 必须是布尔值")
    # 状态统一大写：脚本回传 "success" 与 "SUCCESS" 语义相同，不应因大小写被拒
    status = str(raw["status"]).strip().upper()
    progress = raw.get("progress", -1)
    try:
        progress = int(progress)
    except (TypeError, ValueError):
        progress = -1
    return ScriptResult(
        task_id=raw["task_id"],
        status=status,
        current_version=raw.get("current_version", ""),
        self_accept_result=sa,
        error_code=raw.get("error_code", ""),
        message=raw["message"][:300] if isinstance(raw.get("message"), str) else "",
        log_ref=raw.get("log_ref", ""),
        timestamp=raw.get("timestamp", ""),
        nonce=raw.get("nonce", ""),
        stage=raw.get("stage", ""),
        progress=progress,
        verification_result=raw.get("verification_result", "hash:ok"),
    )


def _resolve_argv(path: str) -> List[str]:
    """根据已解析的文件确定启动方式。"""
    if path.lower().endswith(".py"):
        return [sys.executable, path]
    if path.lower().endswith((".exe", ".cmd", ".bat")):
        return [path]

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            first = f.readline().strip()
    except OSError:
        first = ""

    if first.startswith("#!"):
        interp = first[2:].strip().split()
        if interp and os.path.basename(interp[0]) == "env":
            interp = interp[1:]
        if interp:
            head = os.path.basename(interp[0]).lower()
            if head in ("python", "python3", "python.exe", "python3.exe",
                        "python2", "python2.exe"):
                # 统一用当前解释器：示例脚本只用标准库，换解释器没有意义，
                # 而 Windows 上通常只有 python.exe 没有 python3
                return [sys.executable] + interp[1:] + [path]
            return interp + [path]

    low = first.lower()
    if low.startswith("@echo off") or low.startswith("rem ") or low.startswith("::"):
        if os.name == "nt":
            return ["cmd", "/c", path]
        # 非 Windows 无法执行批处理，落到兜底

    if os.name != "nt" and os.access(path, os.X_OK):
        return [path]
    return [sys.executable, path]


def invoke_script(script_dir: str, entrypoint: str, context: Dict,
                  timeout_sec: int = 60, command: Optional[Dict] = None) -> Dict:
    """调用脚本集入口（示例实现：执行目录下同名可执行文件/脚本）。

    框架不解释脚本内容，只把上下文以 JSON 通过 stdin 传入，
    并期望 stdout 返回 JSON 结果。真实部署可替换为任何 RPC/消息机制。
    任何调用异常（超时、无权限、进程创建失败）都转成合法失败帧，
    不让异常逸出导致任务卡在 RUNNING。
    """
    from .script_contract import entry_file
    command = command or {}
    command_file = command.get("file", entrypoint)
    path = entry_file(script_dir, command_file)

    def failure_frame(code, log=""):
        # 失败路径也必须满足回传契约，否则严格契约校验会抛异常、任务卡在 RUNNING
        return {
            "task_id": context.get("task_id", ""), "status": "FAILED",
            "current_version": "", "self_accept_result": {"passed": False},
            "error_code": code, "log_ref": log,
            # 单调时间戳：不早于任务已接受的时间戳，避免被"旧帧丢弃"拒收
            "timestamp": monotonic_ts(context.get("last_accepted_ts", "")),
            "nonce": uuid.uuid4().hex,
        }

    if not os.path.exists(path):
        # 脚本缺失是执行失败，不是 API 错误：返回合法失败帧，任务进 WAIT_CONFIRM
        return failure_frame("SCRIPT_NOT_FOUND", path)
    try:
        input_bytes = json.dumps(context, allow_nan=False).encode("utf8")
    except (TypeError, ValueError, RecursionError) as exc:
        return failure_frame("INVALID_INPUT_JSON", str(exc)[:300])
    if len(input_bytes) > MAX_SCRIPT_INPUT_BYTES:
        return failure_frame("INPUT_TOO_LARGE", "stdin JSON exceeds %d bytes" % MAX_SCRIPT_INPUT_BYTES)

    argv = _resolve_argv(path) + list(command.get("args", []))
    env = os.environ.copy()
    env.update(command.get("env", {}))
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            **kwargs,
        )
    except (OSError, TypeError, ValueError) as exc:
        return failure_frame("SCRIPT_ERROR:" + type(exc).__name__, "%s: %s" % (argv[0], exc))

    exceeded = threading.Event()
    captured = {}
    stdout_reader = threading.Thread(
        target=_capture_process_stream,
        args=(proc.stdout, MAX_SCRIPT_STDOUT_BYTES, exceeded, proc, captured, "stdout"),
        daemon=True,
        name="ota-script-stdout",
    )
    stderr_reader = threading.Thread(
        target=_capture_process_stream,
        args=(proc.stderr, MAX_SCRIPT_STDERR_BYTES, exceeded, proc, captured, "stderr"),
        daemon=True,
        name="ota-script-stderr",
    )
    input_writer = threading.Thread(
        target=_write_process_input,
        args=(proc.stdin, input_bytes),
        daemon=True,
        name="ota-script-stdin",
    )
    for thread in (stdout_reader, stderr_reader, input_writer):
        thread.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_tree(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait()
    finally:
        for thread in (input_writer, stdout_reader, stderr_reader):
            thread.join(timeout=5)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    if proc.returncode is None:
        _kill_process_tree(proc)
        proc.wait()
    if exceeded.is_set():
        return failure_frame("OUTPUT_TOO_LARGE", "child stdout or stderr exceeded its byte limit")
    if timed_out:
        return failure_frame("SCRIPT_ERROR:Timeout", "%s timed out after %ss" % (entrypoint, timeout_sec))
    if proc.returncode != 0:
        stderr = captured.get("stderr", b"").decode("utf8", errors="replace")
        return failure_frame("SCRIPT_EXIT_" + str(proc.returncode), stderr[:500])
    try:
        stdout = captured.get("stdout", b"").decode("utf8", errors="strict")
        frame = json.loads(stdout.strip() or "{}")
        if not isinstance(frame, dict):
            return failure_frame("INVALID_JSON", "stdout must contain one JSON object")
        return frame
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        return failure_frame("INVALID_JSON", str(exc)[:300])
