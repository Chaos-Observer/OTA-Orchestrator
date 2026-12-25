#!/usr/bin/env python3
"""Generate five safe field OTA instances from a real archive directory.

The generator treats the archive as data. It copies artifacts into a disposable
configuration root, writes immutable manifests and target parameters, and uses
one generic stdin/stdout rehearsal adapter. It never invokes the supplied field
scripts or touches hardware.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
ADAPTER = Path(__file__).resolve().parent / "adapter"

PROFILE_FILE = Path(__file__).resolve().parent / "profiles.yaml"

def load_profiles():
    data = yaml.safe_load(PROFILE_FILE.read_text(encoding="utf8")) or {}
    categories = data.get("categories")
    if not isinstance(categories, dict) or set(categories) != {"can", "uart", "deb", "usb", "network"}:
        raise ValueError("profiles.yaml 必须声明 can、uart、deb、usb、network 五类")
    return categories, data.get("cascade", {})


CATEGORIES, CASCADE = load_profiles()


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def version_key(value: str):
    return tuple(int(x) for x in re.findall(r"\d+", value))


def version_from_name(category: str, name: str) -> str | None:
    if category == "can":
        m = re.search(r"_V(\d+(?:\.\d+)+)_", name)
        return m.group(1) if m else None
    if category in ("uart", "usb"):
        m = re.search(r"_V(\d+(?:\.\d+)+)\.", name)
        return m.group(1) if m else None
    if category == "deb":
        m = re.search(r"_V(\d+(?:\.\d+)+)\.", name)
        return m.group(1) if m else None
    if category == "network":
        m = re.search(r"_v(\d+)_", name)
        return ("1." + m.group(1) + ".0") if m else None
    return None


def discover(source: Path, category: str):
    folder = source / CATEGORIES[category]["folder"]
    if not folder.is_dir():
        raise FileNotFoundError(folder)
    groups: dict[str, list[Path]] = {}
    all_files = [p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                 and p.suffix.lower() not in {".pyc", ".pyo"}]
    if category == "can":
        for sub in sorted(p for p in folder.iterdir() if p.is_dir()):
            m = re.search(r"_V(\d+(?:\.\d+)+)_", sub.name)
            if m:
                if m.group(1) in groups:
                    raise ValueError("duplicate CAN version: " + m.group(1))
                groups[m.group(1)] = sorted(p for p in all_files if sub in p.parents)
    elif category in ("uart", "usb"):
        for p in all_files:
            v = version_from_name(category, p.name)
            if v:
                groups.setdefault(v, []).append(p)
        shared = [p for p in all_files if not version_from_name(category, p.name)]
        for v in groups:
            groups[v].extend(shared)
    elif category == "deb":
        for p in all_files:
            v = version_from_name(category, p.name)
            if v and p.suffix.lower() == ".deb":
                if v in groups:
                    raise ValueError("duplicate DEB version: " + v)
                groups[v] = [p]
    elif category == "network":
        for p in all_files:
            v = version_from_name(category, p.name)
            if v:
                groups.setdefault(v, []).append(p)
        shared = [p for p in all_files if not version_from_name(category, p.name)]
        for v in groups:
            groups[v].extend(shared)
    if len(groups) < 2:
        raise ValueError(f"{category} 可识别版本少于 2 个: {sorted(groups)}")
    return [(v, sorted(set(paths))) for v, paths in sorted(groups.items(), key=lambda x: version_key(x[0]))]


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def make_network_type(path: Path):
    path.write_text("""# 网络型设备升级包，设备协议由外部适配器实现\ntype_id: network_bundle\nbased_on_rule_version: \"1.0.0\"\nartifact_format: opaque_bundle\nhash_algorithm: sha256\npreconditions:\n  hardware_models: [field-aiplc-network]\n  min_current_version: \"0.0.0\"\n  network_reachable: required\napply_method:\n  mode: network_command\n  atomic: false\nrollback_method:\n  mode: adapter_defined\n  guarantee: best_effort\nself_accept_probe:\n  type: version_query\n  timeout_sec: 60\nallowed_strategy_range:\n  timeout_sec: {min: 30, max: 600, default: 180}\n  retry_count: {min: 0, max: 2, default: 1}\n  concurrency: {min: 0, max: 100, default: 1}\nverification:\n  method: hash\nscript_entrypoints: [precheck, fetch_artifacts, build_manifest, apply_update, self_accept, handle_failure, handle_rollback]\n""", encoding="utf8")


def adapter_hash(directory: Path, names=None) -> str:
    h = hashlib.sha256()
    files = (directory / name for name in names) if names is not None else directory.rglob("*")
    for item in sorted(p for p in files if p.is_file()):
        h.update(item.relative_to(directory).as_posix().encode())
        h.update(item.read_bytes())
    return "sha256:" + h.hexdigest()


def generate(source: Path, output: Path, devices: int = 1, *, categories=None):
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"输出目录非空: {output}，请换目录或先清空")
    output.mkdir(parents=True, exist_ok=True)
    cfg = output / "config"
    for directory in (cfg, cfg / "types", cfg / "instances", cfg / "manifests", cfg / "scripts", cfg / "archives"):
        directory.mkdir(parents=True, exist_ok=True)
    for name in ("rules.schema.yaml",):
        shutil.copy2(ROOT / "config" / name, cfg / name)
    for name in ("mcu_firmware.yaml", "linux_package.yaml", "device_driver.yaml", "kernel.yaml"):
        shutil.copy2(ROOT / "config" / "types" / name, cfg / "types" / name)
    make_network_type(cfg / "types" / "network_bundle.yaml")
    adapter_dst = cfg / "scripts" / "field-rehearsal" / "1.0.0"
    shutil.copytree(ADAPTER, adapter_dst, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    adapter_digest = adapter_hash(adapter_dst)
    script_yaml = adapter_dst / "script.yaml"
    script_yaml.write_text(script_yaml.read_text(encoding="utf8").replace("sha256:field-rehearsal", adapter_digest), encoding="utf8")
    profile = {"source": str(source), "cascade": CASCADE, "categories": {}, "safety": {"mode": "rehearsal", "real_execution": False}}
    generated = []
    for key, spec in CATEGORIES.items():
        if categories is not None and key not in categories:
            continue
        versions = discover(source, key)
        set_id = "vs-field-" + key
        manifests = []
        for version, paths in versions:
            artifact_rows = []
            names = set()
            for src in paths:
                if src.name.casefold() in names:
                    raise ValueError(f"duplicate artifact name in {key} {version}: {src.name}")
                names.add(src.name.casefold())
                dest = cfg / "archives" / set_id / version / src.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                role = "payload"
                if key in ("uart", "usb") and src.suffix.lower() == ".py": role = "tool"
                if key == "can" and src.name in {"install.sh", "ota_mcu", "mcu_version"}: role = "tool"
                if key == "network" and version_from_name(key, src.name) != version: role = "tool"
                artifact_rows.append({"name": src.name, "size": src.stat().st_size,
                                      "hash": "sha256:" + sha256(src), "role": role,
                                      "relative_path": str(dest.relative_to(cfg)).replace('\\', '/')})
            core = {"version_set_id": set_id, "version": version, "type_id": spec["type_id"],
                    "immutable": True, "artifact_list": artifact_rows,
                    "compatibility": {"hardware_models": [spec["hw_model"]], "min_current_version": "0.0.0"},
                    "dependencies": [], "security_version": len(manifests) + 1,
                    "published_at": "2026-12-24T00:00:00Z"}
            core["manifest_hash"] = "sha256:" + hashlib.sha256(
                json.dumps(core, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            manifest = cfg / "manifests" / f"{set_id}-{version}.json"
            write_json(manifest, core)
            manifests.append(core)
        targets = []
        for n in range(1, devices + 1):
            target_id = f"{key}-device-{n:02d}"
            params = dict(spec["params"], transport=spec["transport"], hw_model=spec["hw_model"])
            targets.append({"id": target_id, "enabled": True, "parameters": params,
                            "resources": [spec["transport"]]})
        inst = {"instance_id": spec["instance"], "device_type": spec["device_type"],
                "type_id": spec["type_id"], "rule_version": "1.0.0",
                "target_version_ptr": {"version_set": set_id, "version": manifests[0]["version"],
                                       "artifact_hash": manifests[0]["manifest_hash"]},
                "script_ref": {"script_set_id": "field-rehearsal-adapter", "script_version": "1.0.0",
                               "script_hash": adapter_digest, "source": "rehearsal",
                               "script_dir": "@config/scripts/field-rehearsal/1.0.0"},
                "strategy": {"timeout_sec": 60 if key != "deb" else 180,
                             "retry_count": 1, "concurrency": 1,
                             "allow_downgrade": False, "rollback_mode": "manual_confirm",
                             "default_rollout_mode": "all"},
                "device_selector": {"match_labels": {"transport": spec["transport"]},
                                    "exclude_device_ids": []},
                "targets": targets,
                "monitoring": {"mode": "push", "enabled": True, "stale_after_sec": 90}}
        write_json(cfg / "instances" / f"{spec['instance']}.yaml", inst)
        profile["categories"][key] = {"instance_id": spec["instance"], "type_id": spec["type_id"],
                                      "versions": [m["version"] for m in manifests],
                                      "artifacts": sum(len(m["artifact_list"]) for m in manifests),
                                      "production_adapter_ready": bool(
                                          spec.get("production_adapter_ready", False)),
                                      "simulation_adapter_ready": True,
                                      "target_count": devices,
                                      "source_folder": str(source / spec["folder"])}
        generated.append((spec, manifests, inst))
    write_json(output / "field-profile.json", profile)
    return cfg, profile


def rehearse(cfg: Path):
    from ota import Executor, make_framework
    from ota.rules import load_archive, load_instance, load_rule_template, load_type_template, validate_instance
    rules = load_rule_template(str(cfg / "rules.schema.yaml"))
    archives = []
    for p in sorted((cfg / "manifests").glob("*.json")):
        archives.append(load_archive(str(p)))
    with make_framework(3, "field-rehearsal", state_root=str(cfg.parent / "state")) as fw:
        for arc in archives: fw.publish_archive(arc)
        instances = []
        for p in sorted((cfg / "instances").glob("*.yaml")):
            inst = load_instance(str(p))
            errors = validate_instance(inst, load_type_template(str(cfg / "types" / (inst.type_id + ".yaml"))), rules)
            if errors: raise ValueError(inst.instance_id + ": " + "; ".join(errors))
            fw.register_instance(inst); instances.append(inst)
        runs = []
        ex = Executor(fw, owner="field-rehearsal", rules=rules)
        for inst in instances:
            versions = sorted([a.version for a in archives if a.version_set_id == inst.target_version_ptr.version_set], key=version_key)
            run = fw.create_run(inst.instance_id, "field-rehearsal", versions[-1])
            for _ in range(len(run.tasks) * 4 + 4):
                if not ex.execute_ready(run.run_id): break
            fresh = fw.get_run(run.run_id)
            runs.append({"instance_id": inst.instance_id, "run_id": run.run_id,
                         "target_version": run.target_version, "closed": fresh.closed,
                         "status": fresh.status.value, "tasks": [{"device_id": t.device_id, "state": t.state.value,
                                                                    "error_code": t.error_code} for t in fresh.tasks]})
        report = {"mode": "safe-rehearsal", "instances": runs, "cascade": fw.cascade_status()}
    write_json(cfg.parent / "rehearsal-report.json", report)
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--output", type=Path, default=ROOT / "dist" / "field-ota")
    ap.add_argument("--devices", type=int, default=1)
    ap.add_argument("--run", action="store_true")
    args = ap.parse_args()
    cfg, profile = generate(args.source.resolve(), args.output.resolve(), args.devices)
    print(json.dumps(profile, ensure_ascii=False, indent=2))
    if args.run:
        print(json.dumps(rehearse(cfg), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
