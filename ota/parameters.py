"""Optional JSON parameter descriptions, shared by validation and the editor."""
import json
from pathlib import Path

TYPES = {"integer": (int,), "number": (int, float), "boolean": (bool,),
         "string": (str,), "object": (dict,), "array": (list,)}


def _check(key, rule, value):
    if type(value) not in TYPES[rule["type"]]:
        raise ValueError("参数 %s 类型应为 %s" % (key, rule["type"]))
    if "enum" in rule and value not in rule["enum"]:
        raise ValueError("参数 %s 不在允许列表内" % key)


def describe(schema):
    if not isinstance(schema, dict):
        raise ValueError("parameter_schema 必须是对象")
    try:
        json.dumps(schema, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise ValueError("参数描述需要有效 JSON") from exc
    defaults = {}
    for key, rule in schema.items():
        if (not isinstance(key, str) or not key or not isinstance(rule, dict)
                or not isinstance(rule.get("type"), str) or rule["type"] not in TYPES
                or rule.get("scope", "instance") not in ("instance", "target")
                or not isinstance(rule.get("title", key), str)
                or type(rule.get("required", False)) is not bool):
            raise ValueError("参数描述无效 " + str(key))
        if "enum" in rule:
            if not isinstance(rule["enum"], list) or not rule["enum"]:
                raise ValueError("enum 必须是非空列表")
            for item in rule["enum"]:
                _check(key, rule, item)
        if "default" in rule:
            _check(key, rule, rule["default"])
            defaults[key] = rule["default"]
    return defaults


def effective(spec, params, device=""):
    merged = {**spec["parameters"], **params}
    for key, rule in spec.get("schema", {}).items():
        try:
            if key in merged:
                _check(key, rule, merged[key])
            elif rule.get("required"):
                raise ValueError("缺少参数 " + key)
        except ValueError as exc:
            raise ValueError("%s %s" % (device, exc)) from exc
    return merged


def dependency(root, name):
    if (not isinstance(name, str) or not name or "\\" in name or ":" in name
            or any(part in ("", ".", "..") for part in name.split("/"))
            or name.lower() == "script.yaml"):
        raise ValueError("依赖文件需要程序集内相对路径")
    base = Path(root).resolve()
    path = (base / name).resolve()
    if base not in path.parents or not path.is_file():
        raise ValueError("依赖不存在或超出程序集目录 " + name)
    return str(path)
