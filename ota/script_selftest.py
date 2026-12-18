# -*- coding: utf-8 -*-
"""业务脚本接入自检 - 不接真实硬件就能验证脚本是否满足框架契约。

背景：框架只定义协议与回传结构，业务由脚本实现。此前业务方接入前只能靠真实
硬件跑一遍才能知道脚本合不合规。`script-check` 只校验目录结构（七个入口文件 +
script.yaml），不校验回传；`validate_result` 只校验字段与状态枚举。

本模块用 MOCK 上下文真实起子进程调用七个入口，逐项报告：

  格式合规（必须，不合规则接入会被框架拒绝）
    - 返回可解析 JSON
    - required_fields 齐全
    - status 在 status_enum 内
    - timestamp 可解析、nonce 非空
    - 时间戳不早于上下文里的 last_accepted_ts（timestamp_monotonic）

  语义提示（不是错误，框架会据此判定任务终态）
    - status=SUCCESS 但 self_accept_result.passed=false -> 框架判 SELF_ACCEPT_FAILED
    - status=SUCCESS 但 current_version != target -> 框架判 VERSION_MISMATCH
    - 非终态入口返回终态 -> 框架只接受 self_accept 的终态

⚠ 自检会真实调用入口（stdin 喂 MOCK 上下文）。请对 MOCK 脚本集或测试环境使用，
不要对生产脚本集执行 —— 入口可能真的去刷写设备。
"""

from typing import Dict, Optional

from .rules import RuleTemplate
from .script_contract import ENTRYPOINTS, validate_script_dir, workflow

from .script_contract import check_frame, _parse_ts


def mock_context(task_id: str = "SELFTEST-T1", version: str = "9.9.9",
                 last_accepted_ts: str = "") -> Dict:
    """构造自检用的 MOCK 上下文（字段与 build_context 一致，不含任何硬件信息）。"""
    return {
        "instance_id": "selftest-instance",
        "run_id": "SELFTEST-RUN",
        "task_id": task_id,
        "device_id": "SELFTEST-DEV",
        "run_kind": "switch",
        "attempt": 1,
        "last_accepted_ts": last_accepted_ts,
        "target_version": {"version": version, "hash": "sha256:selftest",
                           "download_url": ""},
        "script_version": "selftest",
        "strategy": {"timeout_sec": 30, "retry_count": 0},
        "manifest": {},
        "archive": {"artifact_list": [], "compatibility": {}},
    }


def selftest_script_dir(script_dir: str, rules: Optional[RuleTemplate] = None,
                        timeout_sec: int = 30, *, spec=None, target=None, instance_id="",
                        probe_entry="") -> Dict:
    """对脚本集做接入自检，返回结构化结果。

    返回 {"ok": bool, "structure": [...], "entries": {entry: {...}},
          "errors": [...], "hints": [...]}
    """
    from .scripts import invoke_script      # 延迟导入，避免循环依赖

    structure = [] if spec else validate_script_dir(script_dir, rules)
    result = {"ok": not structure, "structure": structure, "entries": {},
              "errors": list(structure), "hints": []}
    if structure:
        return result

    version = "9.9.9"
    from .program import resolve, context, validate_frame
    spec = spec or resolve(script_dir)
    if spec:
        target = target or {}
        from .parameters import effective
        try:
            effective(spec, target.get("parameters", {}), target.get("id", ""))
        except ValueError as exc:
            result.update(ok=False, errors=[str(exc)])
            return result
        # One file can serve several steps and control actions, each with its own contract.
        checks = []
        for kind, sequence in spec["workflow"].items():
            for index, entry in enumerate(sequence):
                checks.append(("%s/%d/%s" % (kind, index + 1, entry), kind, index,
                               entry, entry, entry, index == len(sequence) - 1))
        for action, name in spec["auxiliary"].items():
            checks.append((action, "switch", 0, spec["workflow"]["switch"][0], action, name, False))
        if probe_entry:
            checks.append(("monitor/probe", "monitoring", 0, probe_entry, "probe", probe_entry, False))
        for key, kind, index, step, action, name, final in checks:
            data = {}
            if action in ("on_failure", "finalize") and key == action:
                data["outcome"] = {"status": "FAILED", "error_code": "SELFTEST"}
            base = dict(mock_context(version=version), run_kind=kind, selftest=True)
            if target:
                base.update(instance_id=instance_id, device_id=target["id"], parameters=target.get("parameters", {}))
            ctx = context(base,
                          spec, dict(index=index, id="SELFTEST-OP", step=step, data=data), action)
            raw = invoke_script(script_dir, spec["files"][name]["file"], ctx, timeout_sec)
            errors = []
            try:
                validate_frame(raw, ctx)
                status = raw["status"]
                if key == "monitor/probe":
                    from .monitoring import _validated
                    _validated(raw.get("data"))
                if key in ("pause", "resume", "cancel") and status in ("SUCCESS", "SKIPPED"):
                    raise ValueError("控制回执需明确操作状态")
                if status in ("RUNNING", "UNKNOWN", "PAUSED") and "query" not in spec["auxiliary"]:
                    raise ValueError("非终态需要 query")
                if final and status in ("SUCCESS", "SKIPPED") and (
                        raw.get("current_version") != version or
                        not raw.get("self_accept_result", {}).get("passed")):
                    raise ValueError("末步成功需要目标版本和通过的验收结果")
            except ValueError as exc:
                errors.append(str(exc))
                result["errors"].append(key + ": " + str(exc))
            result["entries"][key] = dict(errors=errors, hints=[], raw_ok=not errors,
                                           status=raw.get("status") if isinstance(raw, dict) else "")
        result["ok"] = not result["errors"]
        return result
    config = workflow(script_dir)
    if config:
        for kind, sequence in config[0].items():
            last = ""
            for index, entry in enumerate(sequence):
                key = "%s/%d/%s" % (kind, index + 1, entry)
                ctx = mock_context(version=version, last_accepted_ts=last)
                ctx.update(run_kind=kind, entrypoint=entry, step=index + 1, parameters=config[1])
                raw = invoke_script(script_dir, entry, ctx, timeout_sec)
                chk = check_frame(raw, rules, entry, version, ctx["task_id"], index + 1 == len(sequence))
                frame = raw if isinstance(raw, dict) else {}
                if _parse_ts(last) and _parse_ts(frame.get("timestamp")) and _parse_ts(frame["timestamp"]) < _parse_ts(last):
                    chk["errors"].append("回传时间戳倒退")
                if str(frame.get("error_code", "")).startswith(("SCRIPT_", "INVALID_JSON")):
                    chk["errors"].append(frame["error_code"])
                last = frame.get("timestamp", "")
                result["entries"][key] = dict(chk, raw_ok=not chk["errors"], status=frame.get("status", ""))
                for field in ("errors", "hints"):
                    result[field].extend(key + ": " + msg for msg in chk[field])
        result["ok"] = not result["errors"]
        return result
    for entry in ENTRYPOINTS:
        item = {"errors": [], "hints": [], "status": "", "raw_ok": False}
        raw = invoke_script(script_dir, entry, mock_context(version=version),
                            timeout_sec=timeout_sec)
        item["raw_ok"] = isinstance(raw, dict) and "error_code" not in raw
        item["status"] = str(raw.get("status", "")) if isinstance(raw, dict) else ""
        chk = check_frame(raw, rules, entry, version, "SELFTEST-T1")
        if isinstance(raw, dict) and str(raw.get("error_code", "")).startswith(("SCRIPT_", "INVALID_JSON")):
            chk["errors"].append(raw["error_code"])
        item["errors"] = chk["errors"]
        item["hints"] = chk["hints"]
        result["entries"][entry] = item
        for e in chk["errors"]:
            result["errors"].append("%s: %s" % (entry, e))
        for h in chk["hints"]:
            result["hints"].append("%s: %s" % (entry, h))

    # 时间戳单调：把上一帧时间戳作为 last_accepted_ts 再调一次，不应倒退
    mono_err = []
    for entry in ("fetch_artifacts", "build_manifest", "apply_update",
                 "self_accept"):
        first = invoke_script(script_dir, entry, mock_context(version=version),
                              timeout_sec=timeout_sec)
        last = first.get("timestamp", "") if isinstance(first, dict) else ""
        if not last:
            continue
        second = invoke_script(script_dir, entry,
                               mock_context(version=version,
                                            last_accepted_ts=last),
                               timeout_sec=timeout_sec)
        t1, t2 = _parse_ts(last), _parse_ts(
            second.get("timestamp") if isinstance(second, dict) else "")
        if t1 and t2 and t2 < t1:
            mono_err.append("%s: 回传时间戳倒退（%s < %s），会被框架按旧帧丢弃"
                            % (entry, t2.isoformat(), t1.isoformat()))
    result["errors"].extend(mono_err)
    result["ok"] = not result["errors"]
    return result


def instance_check(inst, directory="", device="", invoke=False):
    from .monitoring import policy
    from .parameters import effective
    from .program import resolve
    from .targets import target_index

    targets = target_index(inst)
    if device:
        if device not in targets:
            raise ValueError("未找到启用目标 " + device)
        targets = {device: targets[device]}
    if not targets:
        raise ValueError("没有可检查的执行目标")
    directory = directory or inst.script_ref.script_dir
    cfg = policy(inst)
    monitor = cfg["entry"] if cfg["mode"] in ("manual", "polling", "hybrid") else ""
    spec = resolve(directory, inst.script_ref.program, extra_entries=[monitor] if monitor else [])
    if not spec:
        raise ValueError("实例自检需要协议 2.0 程序集")
    for key, target in targets.items():
        effective(spec, target.get("parameters", {}), key)
    results = []
    for key, target in targets.items():
        if not invoke:
            results.append(dict(device_id=key, ok=True, errors=[]))
            continue
        result = selftest_script_dir(directory, spec=spec, target=target, instance_id=inst.instance_id,
                                     probe_entry=monitor, timeout_sec=inst.strategy.timeout_sec)
        results.append(dict(device_id=key, ok=result["ok"], errors=result["errors"]))
    return results
