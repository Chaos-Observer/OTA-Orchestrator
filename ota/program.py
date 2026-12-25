"""Versioned process contract. Only names referenced by the effective policy are active."""
import hashlib
import json
import os
import re

import yaml

from .parameters import dependency, describe, effective
from .script_contract import _launch_declared, entry_file, _parse_ts

STANDARD = ("probe", "precheck", "prepare", "execute", "query", "pause",
            "resume", "cancel", "verify", "on_failure", "rollback", "finalize")
AUX = ("query", "pause", "resume", "cancel", "on_failure", "finalize")
SECTIONS = ("workflow", "controls", "hooks", "parameters", "policy", "capabilities", "commands")
NAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")


def validate_overrides(options):
    if not isinstance(options, dict) or set(options) - set(SECTIONS):
        raise ValueError("实例 program 包含未知配置项")
    for key, value in options.items():
        if not isinstance(value, dict):
            raise ValueError(key + " 必须是对象")
    for key, allowed in (("workflow", ("switch", "rollback")), ("controls", AUX[:4]),
                         ("hooks", AUX[4:]), ("policy", ("query_interval_sec", "max_queries"))):
        if set(options.get(key, {})) - set(allowed):
            raise ValueError(key + " 含未知配置项")
    for name, seq in options.get("workflow", {}).items():
        if not isinstance(seq, list) or (not seq and name == "switch") or not all(
                isinstance(x, str) and NAME.fullmatch(x) for x in seq):
            raise ValueError("无效的步骤列表 " + name)
    for key in ("controls", "hooks", "capabilities"):
        for name, value in options.get(key, {}).items():
            if not isinstance(name, str) or not NAME.fullmatch(name) or not (
                    value is False or (isinstance(value, str) and NAME.fullmatch(value))):
                raise ValueError(key + " 需要入口名或 false")

    commands = options.get("commands", {})
    if not isinstance(commands, dict):
        raise ValueError("commands must be an object")
    for name, command in commands.items():
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError("commands entry name is invalid")
        if not isinstance(command, dict):
            raise ValueError("commands.%s must be an object" % name)
        if set(command) - {"file", "args", "env"}:
            raise ValueError("commands.%s has unknown fields" % name)
        if not isinstance(command.get("file"), str) or not command["file"].strip():
            raise ValueError("commands.%s.file must be a non-empty string" % name)
        args = command.get("args", [])
        env = command.get("env", {})
        if not isinstance(args, list) or not all(isinstance(x, str) for x in args):
            raise ValueError("commands.%s.args must be a string array" % name)
        if not isinstance(env, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                            for k, v in env.items()):
            raise ValueError("commands.%s.env must be a string map" % name)
    for key, n in options.get("policy", {}).items():
        if type(n) is not int or n < (1 if key == "max_queries" else 0):
            raise ValueError("无效策略 " + key)
    try:
        json.dumps(options, allow_nan=False)
    except (ValueError, TypeError) as e:
        raise ValueError("配置必须可表示为 JSON") from e


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(131072), b""):
            h.update(block)
    return h.hexdigest()



_VARIABLE = re.compile(r"\$\{([^{}]+)\}")


def _variable_value(name, ctx):
    roots = dict(ctx or {})
    parameters = roots.get("parameters", {})
    if not isinstance(parameters, dict):
        parameters = {}
    roots.setdefault("parameters", parameters)
    target = roots.get("target_version", {})
    if isinstance(target, dict):
        roots["target_version"] = target.get("version", "")
    runtime = roots.get("runtime", {})
    if isinstance(runtime, dict):
        for key, value in runtime.items():
            roots.setdefault(key, value)
    current = roots
    for part in name.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            raise ValueError("unresolved command variable: " + name)
    if isinstance(current, (dict, list, tuple, set)):
        raise ValueError("command variable must be scalar: " + name)
    return str(current)


def expand_command_value(value, ctx):
    if not isinstance(value, str):
        raise ValueError("command argument must be a string")
    return _VARIABLE.sub(lambda match: _variable_value(match.group(1), ctx), value)


def _entry_path(directory, program):
    if not isinstance(program, str) or not program or "\x00" in program:
        raise ValueError("入口文件名无效")
    root = os.path.realpath(os.path.abspath(directory))
    candidate = os.path.realpath(os.path.abspath(os.path.join(directory, program)))
    try:
        if os.path.commonpath((root, candidate)) != root:
            raise ValueError("入口文件必须位于脚本集目录")
    except ValueError as exc:
        raise ValueError("入口文件路径无效") from exc
    return entry_file(directory, program)


def resolve_command(spec, entry, ctx):
    command = (spec.get("commands") or {}).get(entry)
    if command is None:
        program = spec["files"][entry]
        return {"file": program["file"], "args": [], "env": {}}
    return {
        "file": command["file"],
        "args": [expand_command_value(value, ctx) for value in command.get("args", [])],
        "env": {key: expand_command_value(value, ctx)
                for key, value in command.get("env", {}).items()},
    }


def resolve(directory, overrides=None, metadata=None, extra_entries=()):
    """Return a serializable snapshot, or None for the historical protocols."""
    if metadata is None:
        path = os.path.join(directory, "script.yaml")
        if not os.path.isfile(path):
            if overrides:
                raise ValueError("实例声明了 program 但找不到 script.yaml")
            return None
        with open(path, encoding="utf-8-sig") as f:
            try:
                metadata = yaml.safe_load(f)
            except yaml.YAMLError as exc:
                raise ValueError("script.yaml 无法解析") from exc
    if not isinstance(metadata, dict):
        raise ValueError("script.yaml 必须是对象")
    version = str(metadata.get("protocol_version", "1"))
    if version not in ("1", "1.0", "2", "2.0"):
        raise ValueError("未知协议版本 " + version)
    if version in ("1", "1.0") and not overrides:
        return None
    if overrides is None:
        overrides = {}
    validate_overrides(overrides)
    cfg = {}
    for section in SECTIONS:
        defaults = metadata.get(section, {})
        if not isinstance(defaults, dict):
            raise ValueError(section + " 必须是对象")
        cfg[section] = {**defaults, **overrides.get(section, {})}
    validate_overrides(cfg)
    flows = {k: v for k, v in cfg["workflow"].items() if v}
    if "switch" not in flows:
        raise ValueError("必须声明 workflow.switch")
    extra = {k: v for k, v in {**cfg["controls"], **cfg["hooks"]}.items() if v}
    if any(k in extra for k in ("pause", "resume", "cancel")) and "query" not in extra:
        raise ValueError("异步控制需要 query")
    commands = cfg.get("commands", {})
    active = [step for seq in flows.values() for step in seq] + list(extra.values()) + list(extra_entries)
    files = {}
    command_snapshot = {}
    for step in dict.fromkeys(active):
        command = commands.get(step)
        program = command.get("file") if command else cfg["capabilities"].get(step, step)
        if not program:
            raise ValueError("流程引用了已禁用的入口 " + step)
        path = _entry_path(directory, program)
        if not os.path.isfile(path) or not _launch_declared(path):
            raise ValueError("入口不存在或无法启动: " + program)
        files[step] = dict(file=os.path.basename(path), sha256=digest(path))
        if command:
            command_snapshot[step] = {
                "file": os.path.basename(path),
                "args": list(command.get("args", [])),
                "env": dict(command.get("env", {})),
            }
    schema = metadata.get("parameter_schema", {})
    defaults = describe(schema)
    deps = metadata.get("dependencies", [])
    if not isinstance(deps, list):
        raise ValueError("dependencies 必须是相对路径列表")
    hashes = {}
    for name in deps:
        hashes[name] = digest(dependency(directory, name))
    available = sorted(set(files) | {k for k, v in cfg["capabilities"].items() if v}
                       | set(commands))
    return dict(protocol_version="2.0", workflow=flows, auxiliary=extra, files=files, entries=available,
                dependencies=hashes, schema=schema,
                parameters={**defaults, **cfg["parameters"]}, interval=cfg["policy"].get("query_interval_sec", 5),
                max_queries=cfg["policy"].get("max_queries", 120),
                commands=command_snapshot,
                script_version=str(metadata.get("script_version", "")))


def context(base, spec, state, action):
    return dict(base, protocol_version="2.0", operation_id=state["id"], action=action,
                step=state["index"] + 1, entrypoint=state["step"],
                parameters=effective(spec, base.get("parameters", {}), base.get("device_id", "")),
                context=state["data"],
                script_version=spec["script_version"] or base["script_version"])


def validate_frame(raw, ctx):
    if not isinstance(raw, dict):
        raise ValueError("返回值必须是 JSON 对象")
    for key in ("task_id", "operation_id", "protocol_version"):
        if raw.get(key) != ctx[key]:
            raise ValueError(key + " 与调用不一致")
    for key in ("timestamp", "nonce", "status"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise ValueError(key + " 缺失")
    ts = _parse_ts(raw["timestamp"])
    last = _parse_ts(ctx.get("last_accepted_ts"))
    if not ts or (last and ts < last):
        raise ValueError("timestamp 无效或倒退")
    if raw["status"] not in ("SUCCESS", "RUNNING", "FAILED", "RETRYING", "UNKNOWN",
                             "PAUSED", "CANCELLED", "SKIPPED", "REJECTED"):
        raise ValueError("状态非法")
    for key in ("current_version", "error_code", "log_ref", "stage", "message"):
        if key in raw and not isinstance(raw[key], str):
            raise ValueError(key + " 需要字符串")
    if not isinstance(raw.get("data", {}), dict):
        raise ValueError("data 必须是对象")
    if "progress" in raw and (type(raw["progress"]) is not int or not 0 <= raw["progress"] <= 100):
        raise ValueError("progress 应在 0 至 100 之间")
    if "self_accept_result" in raw:
        sa = raw["self_accept_result"]
        if not isinstance(sa, dict) or type(sa.get("passed")) is not bool:
            raise ValueError("self_accept_result.passed 应为布尔值")
    try:
        json.dumps(raw, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise ValueError("输出包含无效 JSON 数据") from exc
