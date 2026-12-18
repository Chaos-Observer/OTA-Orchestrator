# -*- coding: utf-8 -*-
"""业务脚本接入契约 - 脚本由业务实现，框架只定义协议与回传结构。

业务方交付物：
  scripts/<set_id>/<version>/
    precheck / fetch_artifacts / build_manifest / apply_update /
    self_accept / handle_failure / handle_rollback   （可执行入口）
    script.yaml       脚本集元信息（ID/版本/逐文件哈希，YAML）
    simulation.yaml   可选：行为模拟描述，供框架在没有真脚本时模拟（YAML）

协议：入口从 stdin 读 JSON 上下文，向 stdout 写 JSON 结果。
回传字段以 config/rules.schema.yaml 的 script_result_schema 为准。
"""

import os
import re
from datetime import datetime, timezone
from typing import Dict, List, Optional

import yaml

from .errors import ErrorCode
from .rules import RuleTemplate

ENTRYPOINTS = [
    "precheck", "fetch_artifacts", "build_manifest", "apply_update",
    "self_accept", "handle_failure", "handle_rollback",
]
STAGE_ENTRIES = ["fetch_artifacts", "build_manifest", "apply_update"]
FINAL_ENTRY = "self_accept"
TERMINAL_ENTRIES = (FINAL_ENTRY,)

CONTEXT_FIELDS = [
    "instance_id", "run_id", "task_id", "device_id", "target_version",
    "script_version", "strategy", "manifest", "archive",
]
RESULT_FIELDS = ["task_id", "status", "timestamp", "nonce"]


def workflow(path: str):
    """未声明 workflow 时使用原七入口协议。只解析顺序和文件名。"""
    meta = os.path.join(path, "script.yaml")
    if not os.path.isfile(meta):
        return None
    with open(meta, encoding="utf-8") as stream:
        data = yaml.safe_load(stream)
    if not isinstance(data, dict):
        raise ValueError("script.yaml 必须是对象")
    if "workflow" not in data:
        return None
    flows = data["workflow"]
    if not isinstance(flows, dict) or "switch" not in flows or set(flows) - {"switch", "rollback"}:
        raise ValueError("workflow 需要 switch，可选 rollback")
    for kind, entries in flows.items():
        if not isinstance(entries, list) or not entries:
            raise ValueError("workflow.%s 必须是非空入口列表" % kind)
        for name in entries:
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name):
                raise ValueError("入口应为脚本集目录内的文件名")
    params = data.get("parameters", {})
    if not isinstance(params, dict):
        raise ValueError("parameters 必须是对象")
    import json
    try:
        json.dumps(params, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise ValueError("parameters 需要可序列化的 JSON 数据") from exc
    return flows, params


def entries_for(path):
    from .program import resolve
    spec = resolve(path)
    if spec:
        return list(dict.fromkeys(item["file"] for item in spec["files"].values()))
    config = workflow(path)
    if config is None:
        return list(ENTRYPOINTS)
    return list(dict.fromkeys(name for seq in config[0].values() for name in seq))


def entry_file(directory, name):
    """检查、执行和打包共享同一文件解析顺序，显式文件名优先。"""
    path = os.path.join(directory, name)
    for suffix in ("", ".exe", ".cmd", ".bat", ".py"):
        if os.path.isfile(path + suffix):
            return path + suffix
    return path


def _launch_declared(path: str) -> bool:
    """入口是否声明了启动方式。**只看仓库内容，不看文件系统权限位。**

    为什么不能用 os.access(X_OK) 判断（v2.10.4 实测）：
      Windows 上 git 的 `core.filemode` 默认 false，提交时统一记成 100644，
      检出到 Linux 就没有可执行位。原实现在非 Windows 上要求 X_OK，于是同一份
      仓库在 Windows 全绿、在 Linux 全红 —— CI 的「业务脚本接入契约」步骤
      七个入口全部报「脚本入口不可执行」，而本地永远复现不出来（`os.name`
      把这条检查短路掉了）。可执行位是文件系统属性，不是仓库内容，不能作为
      接入契约的一部分。

    为什么 shebang 就够了：
      `ota.scripts._resolve_argv` 对 python 系列 shebang 一律用 `sys.executable`
      起进程，本就不需要可执行位；对带可执行位的文件则直接执行。所以"有
      shebang"与"有可执行位"在运行期是等价的启动声明。

    两端行为因此一致：Windows 与 Linux 都靠 shebang 判定，Linux 额外接受
    带可执行位的二进制/脚本。
    """
    if path.lower().endswith(".py") or (os.name == "nt" and path.lower().endswith((".exe", ".bat", ".cmd"))):
        return True
    if os.name != "nt" and os.access(path, os.X_OK):
        return True
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.readline().lstrip().startswith("#!")
    except OSError:
        return False


def validate_script_dir(path: str, rules: Optional[RuleTemplate] = None) -> List[str]:
    """校验脚本目录是否满足接入契约。返回错误列表。"""
    errors: List[str] = []
    if not os.path.isdir(path):
        return ["脚本目录不存在: " + path]
    try:
        required = entries_for(path)
        legacy = required == ENTRYPOINTS and workflow(path) is None
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return ["script.yaml 无法解析: " + str(exc)]
    if legacy and rules and rules.required_script_entrypoints:
        required = list(dict.fromkeys(required + list(rules.required_script_entrypoints)))
    for entry in required:
        p = entry_file(path, entry)
        if not os.path.isfile(p):
            errors.append("缺少脚本入口: " + entry)
        elif not _launch_declared(p):
            errors.append("脚本入口既无可执行位也无 shebang，无法确定启动方式: "
                          + entry)
    meta = os.path.join(path, "script.yaml")
    if not os.path.isfile(meta):
        errors.append("缺少 script.yaml")
    else:
        try:
            with open(meta, "r", encoding="utf-8") as f:
                d = yaml.safe_load(f) or {}
            if not isinstance(d, dict):
                errors.append("script.yaml 必须是对象")
            else:
                for k in ("script_set_id", "script_version", "script_hash", "files"):
                    if k not in d:
                        errors.append("script.yaml 缺少字段: " + k)
        except (ValueError, OSError, yaml.YAMLError) as e:
            errors.append("script.yaml 无法解析: " + str(e))
    return errors


def load_simulation(path: str) -> Dict:
    """读取 simulation.yaml（JSON 兼容），不存在返回空。"""
    sim_file = os.path.join(path, "simulation.yaml")
    if not os.path.isfile(sim_file):
        return {}
    with open(sim_file, "r", encoding="utf-8") as f:
        d = yaml.safe_load(f) or {}
    if not isinstance(d, dict):
        raise ValueError("simulation.yaml 必须是对象")
    return d


def simulation_to_behavior(device_id: str, sim: Dict):
    """把 simulation.yaml 的行为描述转成 DeviceBehavior。"""
    from sim.device import DeviceBehavior
    return DeviceBehavior(
        device_id=device_id,
        hw_model=sim.get("hw_model", "robot-mcu-v2"),
        stage_delay=float(sim.get("stage_delay", 1.0)),
        precheck_reject=bool(sim.get("precheck_reject", False)),
        offline_until=float(sim.get("offline_until", -1)),
        fail_stage=sim.get("fail_stage", ""),
        fail_status=sim.get("fail_status", "FAILED"),
        fail_code=sim.get("fail_code", ErrorCode.UNKNOWN.value),
        accept_fail=bool(sim.get("accept_fail", False)),
        wrong_version=bool(sim.get("wrong_version", False)),
        mock_status=sim.get("mock_status", ""),
    )


def _parse_ts(v) -> Optional[datetime]:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def check_frame(raw, rules: Optional[RuleTemplate], entry: str,
               target_version: str, task_id: str = "", final: bool = False) -> Dict:
    """校验单个回传帧。返回 {errors: [...], hints: [...]}。"""
    errors: List[str] = []
    hints: List[str] = []
    if not isinstance(raw, dict):
        return {"errors": ["回传不是 JSON 对象"], "hints": []}

    schema = (rules.script_result_schema if rules else None) or {}
    required = list(schema.get("required_fields")
                    or ["task_id", "status", "self_accept_result",
                        "timestamp", "nonce"])
    status = str(raw.get("status", "")).strip().upper()
    if status == "RUNNING" and "self_accept_result" in required:
        required.remove("self_accept_result")
    for f in required:
        if f not in raw:
            errors.append("缺少字段: %s" % f)

    if task_id and raw.get("task_id") != task_id:
        errors.append("task_id 与调用不匹配")
    for field in ("task_id", "nonce", "timestamp", "current_version", "log_ref", "error_code", "stage"):
        if field in raw and not isinstance(raw[field], str):
            errors.append(field + " 必须是字符串")
    sa = raw.get("self_accept_result")
    if sa is not None and not isinstance(sa, bool) and (
            not isinstance(sa, dict) or ("passed" in sa and not isinstance(sa["passed"], bool))):
        errors.append("self_accept_result.passed 必须是布尔值")
    if final and status == "RUNNING":
        errors.append("末步需要终态或重试结果")
    allowed = schema.get("status_enum") or ["RUNNING", "SUCCESS", "FAILED", "RETRYING"]
    if allowed and status and status not in allowed:
        errors.append("状态非法: %s（允许 %s）" % (status, allowed))
    if not status:
        errors.append("status 为空")

    if not raw.get("nonce"):
        errors.append("nonce 为空（幂等键缺失，框架无法去重）")
    ts = _parse_ts(raw.get("timestamp"))
    if ts is None:
        errors.append("timestamp 缺失或无法解析: %r" % raw.get("timestamp"))

    if status == "SUCCESS":
        sa = raw.get("self_accept_result")
        passed = sa.get("passed") if isinstance(sa, dict) else sa
        if not passed:
            hints.append("status=SUCCESS 但自验收未通过 -> "
                         "框架会判 SELF_ACCEPT_FAILED 并转 WAIT_CONFIRM")
        cur = raw.get("current_version", "")
        if cur != target_version:
            hints.append("status=SUCCESS 但 current_version=%s != 目标 %s -> "
                         "框架会判 VERSION_MISMATCH" % (cur, target_version))
    elif status in ("FAILED", "RETRYING") and entry not in TERMINAL_ENTRIES:
        hints.append("过程入口 %s 返回 %s：框架会立即结束本轮并按该状态推进"
                     % (entry, status))
    if entry in TERMINAL_ENTRIES and status == "RUNNING":
        hints.append("终态入口 self_accept 只返回 RUNNING：任务会一直等到超时")

    return {"errors": errors, "hints": hints}
