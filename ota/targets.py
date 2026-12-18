"""Normalize execution targets without interpreting device-specific parameters."""
import json


def _identifier(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _check_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("parameters 的对象键必须是字符串")
            _check_keys(item)
    elif isinstance(value, list):
        for item in value:
            _check_keys(item)


def target_index(inst):
    """Validate both formats and derive the legacy member view for existing readers."""
    targets = inst.targets
    selector = inst.device_selector
    if not isinstance(targets, list):
        raise ValueError("targets 必须是列表")
    if not isinstance(selector.member_snapshot, list):
        raise ValueError("成员快照必须是列表")
    excluded = selector.exclude_device_ids
    if not isinstance(excluded, list) or not all(_identifier(v) for v in excluded):
        raise ValueError("排除目标必须是非空字符串列表")
    rows = targets or [{"id": name} for name in selector.member_snapshot]
    index = {}
    for pos, item in enumerate(rows, 1):
        label = "目标 %d " % pos
        if not isinstance(item, dict) or set(item) - {"id", "parameters", "resources", "enabled"}:
            raise ValueError(label + "只支持 id、parameters、resources 和 enabled")
        name = item.get("id")
        if not _identifier(name) or name in index:
            raise ValueError(label + "ID 必须是非空、唯一且首尾无空白的字符串")
        if type(item.get("enabled", True)) is not bool:
            raise ValueError(label + "enabled 必须是布尔值")
        resources = item.get("resources", [])
        if (not isinstance(resources, list) or not all(_identifier(r) for r in resources)
                or len(set(resources)) != len(resources)):
            raise ValueError(label + "resources 必须是不重复的非空字符串列表")
        params = item.get("parameters", {})
        if not isinstance(params, dict):
            raise ValueError(label + "parameters 必须是对象")
        try:
            json.dumps(params, allow_nan=False)
            _check_keys(params)
        except (ValueError, TypeError, RecursionError) as exc:
            raise ValueError(label + "parameters 必须是有效的 JSON 对象") from exc
        index[name] = item
    if targets:
        selector.member_snapshot = list(index)
    return {k: row for k, row in index.items() if row.get("enabled", True) and k not in excluded}
