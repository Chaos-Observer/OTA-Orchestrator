# -*- coding: utf-8 -*-
"""实例迁移包 - 把"定义"打包搬运，不搬运"现场事实"。

包内容：
  manifest.json          包版本、来源、逐文件哈希（含 bundle_hash）
  config/rules.schema.yaml
  config/types/*.yaml
  config/instances/<instance>.yaml
  config/manifests/*.json （本实例版本集）
  scripts/<set_id>/<version>/  生效入口、声明依赖和 script.yaml
  config/archives/...           版本档实体（仅 --with-archives）

不打包：ota.db 的切换单/任务/锁/租约、audit.wal、目标指针当前值、设备成员快照。
原因：这些是现场事实，迁移后必须重新对齐。

安全：pack/unpack 都做路径白名单与逐文件哈希校验，哈希不符整包拒绝。
"""

import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import time
from pathlib import Path
from pathlib import PureWindowsPath
from datetime import datetime, timezone
from typing import Dict, List

import yaml

from .rules import (load_archive, load_instance, load_rule_template, load_type_template,
                    validate_archive, validate_instance)

from .script_contract import entries_for, entry_file

BUNDLE_VERSION = "1.0"


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def file_hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def _safe_rel(path: str, root: str) -> str:
    """相对路径 + 白名单前缀校验，拒绝绝对路径与 .. 穿越。"""
    rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    if rel.startswith("..") or os.path.isabs(rel):
        raise ValueError("路径越界: " + path)
    return rel.replace("\\", "/")


def _segment(value):
    if (not isinstance(value, str) or not value or value in (".", "..")
            or any(c in value for c in "/\\:")):
        raise ValueError("迁移路径字段无效: " + str(value))
    return value


def _find_instance(directory, iid):
    matches = []
    for path in sorted(Path(directory).glob("*.yaml")):
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
        except yaml.YAMLError:
            continue
        if isinstance(doc, dict) and doc.get("instance_id") == iid:
            matches.append(str(path))
    if len(matches) > 1:
        raise ValueError("同一实例 ID 存在多个定义: " + iid)
    return matches[0] if matches else None


def _program_dir(inst, root):
    ref = inst.script_ref
    sid, ver = _segment(ref.script_set_id), _segment(ref.script_version)
    if ref.script_dir:
        if not os.path.isdir(ref.script_dir):
            raise ValueError("实例指定的程序目录不存在: " + ref.script_dir)
        return ref.script_dir
    direct = Path(root) / sid / ver
    if direct.is_dir():
        return str(direct)
    # A deployment may use a different directory name than its script_set_id.
    matches = []
    for path in Path(root).glob("*/*/script.yaml"):
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
        except yaml.YAMLError:
            continue
        if (isinstance(doc, dict) and doc.get("script_set_id") == sid
                and doc.get("script_version") == ver):
            matches.append(str(path.parent))
    if len(matches) > 1:
        raise ValueError("存在多份同版本程序集，请在实例中明确指定 script_dir")
    return matches[0] if matches else ""


def _artifacts(meta):
    for item in meta.get("artifact_list", []):
        name = _segment(item.get("name"))
        yield Path("archives", _segment(meta["version_set_id"]),
                   _segment(meta["version"]), name), item


def _check_artifact(path, item):
    if item.get("size") is not None and item["size"] != path.stat().st_size:
        raise ValueError("制品大小不符: " + path.name)
    digest = item.get("hash", "")
    if digest.startswith("sha256:") and file_hash(path) != digest:
        raise ValueError("制品 SHA-256 不符: " + path.name)


def _pack_versions(config_root, dest, version_set, offline):
    root = Path(config_root)
    versions, included, missing = [], [], []
    for path in sorted((root / "manifests").glob("*.json")):
        meta = json.loads(path.read_text(encoding="utf-8-sig"))
        if meta.get("version_set_id") != version_set:
            continue
        versions.append(meta["version"])
        (dest / "manifests").mkdir(exist_ok=True)
        shutil.copy2(path, dest / "manifests" / path.name)
        if not offline:
            continue
        for rel, item in _artifacts(meta):
            source = root / rel
            if not source.is_file():
                missing.append(rel.as_posix())
                continue
            if root.resolve() not in source.resolve().parents:
                raise ValueError("升级文件超出配置目录")
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest / rel)
            _check_artifact(dest / rel, item)
            included.append(rel.as_posix())
    return dict(versions=versions, artifacts=included, missing_artifacts=missing)


def create_bundle(instance_id: str, config_root: str, output: str,
                  scripts_root: str = "", with_archives: bool = False,
                  with_members: bool = False, operator: str = "cli") -> dict:
    """创建迁移包。返回 manifest 摘要。"""
    idir = os.path.join(config_root, "instances")
    if not os.path.isdir(idir):
        raise ValueError("实例配置目录不存在: " + idir)
    inst_path = _find_instance(idir, instance_id)
    if not inst_path:
        raise ValueError("实例配置不存在: " + instance_id)
    inst = load_instance(inst_path)
    instance_id = inst.instance_id   # 用实例 ID 作为包内标识
    rules = load_rule_template(os.path.join(config_root, "rules.schema.yaml"))
    tt_path = os.path.join(config_root, "types", _segment(inst.type_id) + ".yaml")
    if not os.path.isfile(tt_path):
        raise ValueError("类型模板不存在: " + tt_path)
    load_type_template(tt_path)   # 校验可解析

    entries: List[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        layout = os.path.join(tmp, "payload")
        config = Path(layout) / "config"
        (config / "types").mkdir(parents=True)
        (config / "instances").mkdir()
        shutil.copy2(tt_path, config / "types")
        shutil.copy2(Path(config_root) / "rules.schema.yaml", config)
        contents = _pack_versions(config_root, config, inst.target_version_ptr.version_set,
                                  with_archives)
        raw_inst = yaml.safe_load(Path(inst_path).read_text(encoding="utf-8-sig"))
        raw_inst["script_ref"].pop("script_dir", None)
        if not with_members:
            raw_inst.pop("targets", None)
            raw_inst["member_snapshot"] = {"captured_at": "", "device_ids": []}
        (config / "instances" / Path(inst_path).name).write_text(
            yaml.safe_dump(raw_inst, allow_unicode=True, sort_keys=False), encoding="utf-8")
        script_dir = _program_dir(inst, scripts_root or os.path.join(config_root, "scripts"))
        contents["has_program"] = bool(script_dir)
        script_files = []
        if script_dir and os.path.isdir(script_dir):
            from .program import resolve
            from .monitoring import policy
            cfg = policy(inst)
            extra = [cfg["entry"]] if cfg["mode"] in ("manual", "polling", "hybrid") else []
            spec = resolve(script_dir, inst.script_ref.program, extra_entries=extra)
            files = ([item["file"] for item in spec["files"].values()]
                     if spec else entries_for(script_dir))
            for entry in dict.fromkeys(files):
                p = entry_file(script_dir, entry)
                if not os.path.isfile(p):
                    raise ValueError("缺少程序入口: " + entry)
                script_files.append(p)
            if not script_files:
                raise ValueError("脚本目录内没有找到入口: " + script_dir)
            arcprefix = "scripts/%s/%s" % (inst.script_ref.script_set_id,
                                           inst.script_ref.script_version)
            sd = os.path.join(layout, arcprefix)
            os.makedirs(sd, exist_ok=True)
            for p in script_files:
                shutil.copy2(p, os.path.join(sd, os.path.basename(p)))
            meta = {
                "script_set_id": inst.script_ref.script_set_id,
                "script_version": inst.script_ref.script_version,
                "script_hash": inst.script_ref.script_hash,
                "files": {os.path.basename(p): file_hash(p) for p in script_files},
            }
            from .parameters import dependency
            original = {}
            definition = Path(script_dir) / "script.yaml"
            if definition.is_file():
                original = yaml.safe_load(definition.read_text(encoding="utf-8-sig"))
            for name in original.get("dependencies", []):
                source = dependency(script_dir, name)
                dest = os.path.join(sd, name)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(source, dest)
                digest = file_hash(dest)
                if spec and digest.split(":")[-1] != spec["dependencies"].get(name):
                    raise ValueError("打包期间依赖文件已变更 " + name)
                meta["files"][name] = digest
            original.update(meta)
            meta = original
            with open(os.path.join(sd, "script.yaml"), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2, sort_keys=True)

        # 遍历 payload 生成条目
        for root, _, files in os.walk(layout):
            for fn in sorted(files):
                p = os.path.join(root, fn)
                entries.append({"path": "payload/" + _safe_rel(p, layout),
                                "sha256": file_hash(p), "size": os.path.getsize(p)})

        manifest = {
            **contents, "bundle_version": BUNDLE_VERSION,
            "created_at": _now(), "created_by": operator,
            "instance_id": instance_id, "device_type": inst.device_type,
            "type_id": inst.type_id, "rule_version": rules.rule_version,
            "target_version_baseline": inst.target_version_ptr.version,
            "script_set_id": inst.script_ref.script_set_id,
            "script_version": inst.script_ref.script_version,
            "script_hash": inst.script_ref.script_hash,
            "with_archives": with_archives, "with_members": with_members,
            "entries": sorted(entries, key=lambda e: e["path"]),
        }
        manifest["bundle_hash"] = hashlib.sha256(
            json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        mf = os.path.join(tmp, "manifest.json")
        with open(mf, "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2, sort_keys=True)

        os.makedirs(os.path.dirname(os.path.abspath(output)) or ".", exist_ok=True)
        with tarfile.open(output, "w:gz") as tar:
            tar.add(mf, arcname="manifest.json")
            tar.add(layout, arcname="payload")
    return {**contents, "bundle": output, "instance_id": instance_id,
            "files": len(manifest["entries"]),
            "bundle_hash": manifest["bundle_hash"],
            "size": os.path.getsize(output)}


def _check_path(name: str) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError("invalid bundle path")
    checked = name[:-1] if name.endswith("/") else name
    if (not checked or checked.startswith("/") or "\\" in checked or ":" in checked
            or PureWindowsPath(checked).is_absolute()
            or any(part in ("", ".", "..") for part in checked.split("/"))):
        raise ValueError("包内路径非法: " + name)
    return name


def _extract_payload(tar: tarfile.TarFile, names: List[str], destination: str) -> None:
    """Extract regular payload files with portable, root-confined paths.

    TarFile.extract(filter=...) is unavailable before Python 3.12. Explicit
    extraction keeps path and link checks on the package's Python 3.9+ range.
    """
    root = Path(destination).resolve()
    for name in names:
        checked = _check_path(name)
        if checked != "payload" and not checked.startswith("payload/"):
            continue
        member = tar.getmember(name)
        relative = checked.split("/")[1:] if checked != "payload" else []
        target = root.joinpath("payload", *relative)
        if not target.resolve().is_relative_to(root):
            raise ValueError("archive path escapes destination: " + name)
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        if not member.isfile():
            raise ValueError("archive payload must contain only regular files and directories: " + name)
        target.parent.mkdir(parents=True, exist_ok=True)
        source = tar.extractfile(member)
        if source is None:
            raise ValueError("unable to read archive file: " + name)
        with source, target.open("xb") as output:
            shutil.copyfileobj(source, output, 131072)
        try:
            os.chmod(str(target), member.mode & 0o755)
        except OSError:
            pass


def inspect_bundle(path: str, verify: bool = False) -> dict:
    """查看包内容；verify=True 时逐文件重算哈希。"""
    if not os.path.isfile(path):
        raise ValueError("迁移包不存在: " + path)
    with tarfile.open(path, "r:gz") as tar:
        names = tar.getnames()
        if "manifest.json" not in names:
            raise ValueError("迁移包缺少 manifest.json")
        data = tar.extractfile("manifest.json").read()
        manifest = json.loads(data)
        if manifest.get("bundle_version") != BUNDLE_VERSION:
            raise ValueError("不支持的包版本: " + str(manifest.get("bundle_version")))
        problems = []
        if verify:
            listed = {e["path"] for e in manifest.get("entries", [])}
            listed.add("manifest.json")
            if len(names) != len(set(names)):
                problems.append({"path": "payload", "reason": "包内路径重复"})
            for item in tar.getmembers():
                _check_path(item.name)
                if not item.isdir() and (not item.isfile() or item.name not in listed):
                    problems.append({"path": item.name, "reason": "未声明的文件或类型"})
            for e in manifest.get("entries", []):
                name = _check_path(e["path"])
                try:
                    member = tar.getmember(name)
                    if member.isfile():
                        digest = hashlib.sha256()
                        with tar.extractfile(member) as stream:
                            for block in iter(lambda: stream.read(131072), b""):
                                digest.update(block)
                        h = "sha256:" + digest.hexdigest()
                        if h != e["sha256"]:
                            problems.append({"path": name, "reason": "哈希不符"})
                    else:
                        problems.append({"path": name, "reason": "非普通文件"})
                except KeyError:
                    problems.append({"path": name, "reason": "文件缺失"})
            # manifest 自身完整性
            m2 = dict(manifest)
            m2.pop("bundle_hash", None)
            calc = hashlib.sha256(json.dumps(
                m2, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if calc != manifest.get("bundle_hash"):
                problems.append({"path": "manifest.json", "reason": "摘要不符"})
        return {
            "instance_id": manifest.get("instance_id"),
            "bundle_version": manifest.get("bundle_version"),
            "created_at": manifest.get("created_at"),
            "bundle_hash": manifest.get("bundle_hash"),
            "files": len(manifest.get("entries", [])),
            "with_members": manifest.get("with_members", False),
            "valid": not problems, "problems": problems,
            "manifest": manifest if not verify else {
                k: v for k, v in manifest.items() if k != "entries"},
            "members": names,
        }


def import_bundle(path: str, config_root: str, scripts_root: str = "",
                  operator: str = "cli", force: bool = False, *,
                  targets=None, dry_run: bool = False) -> dict:
    """导入迁移包：先校验，再精准落地配置与脚本；不触碰运行时状态。

    只落地这个实例真正需要的文件（审查发现：旧实现整目录覆盖 types/manifests/
    rules，会把目标现场其他实例的类型模板和版本档一并改掉）。
    落地前用目标现场的规则模板校验实例配置，校验不过整包拒绝。
    """
    info = inspect_bundle(path, verify=True)
    if not info["valid"]:
        raise ValueError("迁移包校验失败: " + json.dumps(info["problems"], ensure_ascii=False))
    mf = info["manifest"]
    iid = mf["instance_id"]
    idir = os.path.join(config_root, "instances")

    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(path, "r:gz") as tar:
            _extract_payload(tar, info["members"], tmp)
        payload = os.path.join(tmp, "payload")
        src = os.path.join(payload, "config")
        if not os.path.isdir(src):
            raise ValueError("迁移包缺少 config 目录")

        # ---- 定位包内实例文件并校验 ----
        src_idir = os.path.join(src, "instances")
        src_inst = None
        if os.path.isdir(src_idir):
            for fn in sorted(os.listdir(src_idir)):
                if not fn.endswith(".yaml"):
                    continue
                try:
                    cand = load_instance(os.path.join(src_idir, fn))
                except Exception:
                    continue
                if cand.instance_id == iid:
                    src_inst = os.path.join(src_idir, fn)
                    break
        if not src_inst:
            raise ValueError("迁移包内找不到实例配置: " + iid)
        raw = yaml.safe_load(Path(src_inst).read_text(encoding="utf-8-sig"))
        ref = raw["script_ref"]
        sid, ver = _segment(ref["script_set_id"]), _segment(ref["script_version"])
        src_dir = os.path.join(payload, "scripts", sid, ver)
        dst_dir = os.path.abspath(os.path.join(scripts_root or os.path.join(config_root, "scripts"),
                                               sid, ver))
        ref.pop("script_dir", None)
        if os.path.isdir(src_dir):
            ref["script_dir"] = dst_dir
        if targets is not None:
            if not isinstance(targets, list) or not targets:
                raise ValueError("目标清单必须提供非空 targets 数组")
            raw.pop("member_snapshot", None)
            raw["targets"] = targets
        config = Path(config_root).resolve()
        if (ref.get("script_dir") and (config.parent / "node.yaml").is_file()
                and Path(dst_dir).is_relative_to(config)):
            ref["script_dir"] = "@config/" + Path(dst_dir).relative_to(config).as_posix()
        Path(src_inst).write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
                                  encoding="utf-8")
        inst = load_instance(src_inst)
        from .targets import target_index
        enabled = target_index(inst)
        if targets is not None and not enabled:
            raise ValueError("替换后的目标清单没有启用的设备")
        if os.path.isdir(src_dir):
            from .monitoring import policy
            from .parameters import effective
            from .program import resolve
            cfg = policy(inst)
            extra = [cfg["entry"]] if cfg["mode"] in ("manual", "polling", "hybrid") else []
            spec = resolve(src_dir, inst.script_ref.program, extra_entries=extra)
            if spec:
                for key, row in enabled.items():
                    effective(spec, row.get("parameters", {}), key)
        inst_dest = _find_instance(idir, iid)
        if not inst_dest:
            inst_dest = os.path.join(idir, os.path.basename(src_inst))
            if os.path.exists(inst_dest):
                raise ValueError("已有其他实例占用同名文件: " + inst_dest)
        elif not force:
            raise ValueError("实例配置已存在，使用 force=True 覆盖: " + inst_dest)

        dst_rules = os.path.join(config_root, "rules.schema.yaml")
        src_rules = os.path.join(src, "rules.schema.yaml")
        rules = None
        if os.path.isfile(dst_rules):
            rules = load_rule_template(dst_rules)
        elif os.path.isfile(src_rules):
            rules = load_rule_template(src_rules)
        src_tt = os.path.join(src, "types", _segment(inst.type_id) + ".yaml")
        if not os.path.isfile(src_tt):
            raise ValueError("迁移包缺少类型模板: " + inst.type_id)
        dst_tt = os.path.join(config_root, "types", inst.type_id + ".yaml")
        tt = load_type_template(dst_tt if os.path.isfile(dst_tt) else src_tt)
        # 迁移默认清空成员快照，这里不把"缺少成员快照"当错误
        errors = (validate_instance(inst, tt, rules, require_members=False)
                  if rules else [])
        if errors:
            raise ValueError("实例配置与目标规则不一致: " + "; ".join(errors))

        # Check all destination versions before landing any instance configuration.
        script_plan = []
        for root, _, names in os.walk(src_dir):
            for name in sorted(names):
                source = os.path.join(root, name)
                rel = os.path.relpath(source, src_dir)
                dest = os.path.join(dst_dir, rel)
                if os.path.exists(dest) and file_hash(source) != file_hash(dest):
                    raise ValueError("同版本程序集文件冲突，请发布新版本: " + rel)
                script_plan.append((source, dest, os.path.join(sid, ver, rel)))

        version_set = inst.target_version_ptr.version_set
        version_plan = []
        versions, artifacts = [], []
        existing = {}
        for path in Path(config_root, "manifests").glob("*.json"):
            old = json.loads(path.read_text(encoding="utf-8-sig"))
            if old.get("version_set_id") != version_set:
                continue
            key = (version_set, old["version"])
            if key in existing:
                raise ValueError("目标目录有重复版本档: %s %s" % key)
            existing[key] = (path, old)
        for path in sorted(Path(src, "manifests").glob("*.json")):
            meta = json.loads(path.read_text(encoding="utf-8-sig"))
            if meta.get("version_set_id") != version_set:
                continue
            version = meta["version"]
            dest = Path(config_root, "manifests", path.name)
            previous = existing.get((version_set, version))
            if previous:
                dest, old = previous
                if old != meta:
                    raise ValueError("版本档冲突: %s %s" % (version_set, version))
            elif dest.exists():
                raise ValueError("其他版本档已占用文件: " + path.name)
            errors = validate_archive(load_archive(str(path)), tt)
            if errors:
                raise ValueError("目标现场不接受版本档 %s: %s" % (version, "，".join(errors)))
            if version in versions:
                raise ValueError("版本档重复: " + version)
            versions.append(version)
            version_plan.append((str(path), str(dest)))
            if mf.get("artifacts"):
                for rel, item in _artifacts(meta):
                    if rel.as_posix() not in mf["artifacts"]:
                        continue
                    source = Path(src) / rel
                    dest = Path(config_root) / rel
                    _check_artifact(source, item)
                    if dest.exists() and file_hash(source) != file_hash(dest):
                        raise ValueError("同版本升级文件冲突: " + str(rel))
                    artifacts.append(rel.as_posix())
                    version_plan.append((str(source), str(dest)))
        if sorted(artifacts) != sorted(mf.get("artifacts", [])):
            raise ValueError("升级文件与版本档不一致")

        # ---- 精准落地 ----
        landed: List[str] = []
        skipped: List[Dict] = []
        planned = []

        def land(src_path: str, dst_path: str, overwrite: bool) -> None:
            rel = os.path.relpath(dst_path, config_root)
            if os.path.exists(dst_path) and not overwrite:
                skipped.append({"path": rel, "reason": "已存在，未覆盖"})
                return
            planned.append(rel)
            if dry_run:
                return
            os.makedirs(os.path.dirname(dst_path), exist_ok=True)
            # 原子落地：直接 copy2 中途失败会留下半截 YAML/JSON，下次加载解析失败。
            # 先复制到同目录的独立临时文件再替换；Windows 上目标被占用时重试。
            with tempfile.NamedTemporaryFile(dir=os.path.dirname(dst_path), delete=False) as handle:
                tmp = handle.name
            try:
                shutil.copy2(src_path, tmp)
            except OSError:
                os.remove(tmp)
                raise
            last: Exception = OSError("replace 未执行")
            done = False
            for _ in range(20):
                try:
                    os.replace(tmp, dst_path)
                    done = True
                    break
                except PermissionError as exc:
                    last = exc
                    time.sleep(0.01)
                except OSError as exc:
                    last = exc
                    break
            if not done:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise last
            landed.append(rel)

        # force 只作用于实例配置：现场的规则模板、类型模板与版本档是契约，
        # 覆盖会连带改掉其他实例的行为，默认永不覆盖（审查发现）。
        if os.path.isfile(src_rules):
            land(src_rules, dst_rules, False)
        land(src_tt, dst_tt, False)
        for source, dest in version_plan:
            land(source, dest, False)
        copied = []
        for source, dest, rel in script_plan:
            if not os.path.isfile(dest):
                land(source, dest, False)
                if not dry_run:
                    copied.append(rel)
        # 依赖到位后最后发布实例，避免监视器抢先加载。
        land(src_inst, inst_dest, True)
        notes = []
        if not versions:
            notes.append("未随包提供版本清单")
        if not script_plan:
            notes.append("包内无程序，需在目标端配置执行目录")
        if not enabled:
            notes.append("需补齐启用的目标设备")
        elif targets is None and mf.get("with_members"):
            notes.append("已沿用源端清单，执行前请核对设备地址")
        if mf.get("missing_artifacts"):
            notes.append("未随包提供的升级文件 %d 个" % len(mf["missing_artifacts"]))
        notes.append("预检完成，未写入目标目录" if dry_run else "仅导入定义，请核对后执行 init")
        return {
            "instance_id": iid, "config_root": config_root,
            "landed": landed, "skipped": skipped,
            "needs_members": not enabled, "enabled_targets": len(enabled),
            "dry_run": dry_run, "planned": planned, "versions": versions,
            "artifacts": artifacts, "missing_artifacts": mf.get("missing_artifacts", []),
            "instance_file": inst_dest, "script_dir": dst_dir if script_plan else "",
            "targets_replaced": targets is not None,
            "scripts_copied": copied, "with_members": mf.get("with_members", False),
            "validated": True,
            "note": "。".join(notes),
            "operator": operator,
        }
