#!/usr/bin/env python3
"""Build separate device readback, file delivery or isolated dpkg node configs."""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from build_instances import CASCADE, CATEGORIES, adapter_hash, generate, write_json

TOOLS = {"can": "mcu_version", "usb": "ota_update_glove.py",
         "uart": "ota_update_gripper.py", "network": "mcucfg"}


def install_program(cfg, category, latest, mode):
    source = "inspect_device.py" if mode == "live" else "stage_release.py"
    set_id = {"live": "inspect-" + category, "delivery": "field-stage", "deb-lab": "deb-lab"}[mode]
    version = "1.0.0" if mode == "delivery" else "1.0.1"
    rel = Path("scripts") / set_id / version
    directory = cfg / rel
    directory.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HERE / source, directory / source)
    deps = []
    if mode == "deb-lab":
        shutil.copyfile(HERE / "deb_lab.py", directory / "deb_lab.py")
        flow = {"switch": ["stage", "install_isolated"]}
        capabilities = {"stage": source, "install_isolated": "deb_lab.py"}
    elif mode == "delivery":
        flow = {"switch": ["stage", "verify"], "rollback": ["stage", "verify"]}
        capabilities = {"stage": source, "verify": source}
    else:
        flow = {"switch": ["verify_installed"]}
        capabilities = {"probe": source, "verify_installed": source}
        if category in TOOLS:
            tool = TOOLS[category]
            path = directory / "tools" / tool
            path.parent.mkdir(exist_ok=True)
            shutil.copyfile(latest / tool, path)
            path.chmod(0o700)
            deps = ["tools/" + tool]
    # Hash only executable inputs, excluding metadata that embeds this digest.
    files = sorted(set(capabilities.values()))
    digest = adapter_hash(directory, files + deps)
    commands = {
        entry: {"file": program, "args": ["--entry", entry]}
        for entry, program in capabilities.items()
    }
    meta = dict(protocol_version="2.0", script_set_id=set_id, script_version=version,
                script_hash=digest, files=files, dependencies=deps, workflow=flow,
                capabilities=capabilities, commands=commands)
    write_json(directory / "script.yaml", meta)
    return dict(script_set_id=set_id, script_version=version, script_hash=digest,
                script_dir="@config/" + rel.as_posix(), source="ops_maintained")


def build(source, output, targets=None, mode="live"):
    if output.exists() and any(output.iterdir()):
        raise ValueError("choose an empty output directory")
    if mode == "live" and (not isinstance(targets, dict) or set(targets) != set(CATEGORIES)):
        raise ValueError("supply a target list for each field category")
    with tempfile.TemporaryDirectory() as tmp:
        layout = {"level_1": ["deb"]} if mode == "deb-lab" else CASCADE
        generated, profile = generate(source, Path(tmp), categories={k for keys in layout.values() for k in keys})
        for node, keys in layout.items():
            cfg = output / node / "config"
            (cfg / "types").mkdir(parents=True)
            shutil.copyfile(generated / "rules.schema.yaml", cfg / "rules.schema.yaml")
            for key in keys:
                spec = profile["categories"][key]
                path = generated / "instances" / (spec["instance_id"] + ".yaml")
                inst = json.loads(path.read_text(encoding="utf-8"))
                type_file = Path("types") / (spec["type_id"] + ".yaml")
                shutil.copyfile(generated / type_file, cfg / type_file)
                pointer = inst["target_version_ptr"]
                version_set = pointer["version_set"]
                tree = Path("archives") / version_set
                shutil.copytree(generated / tree, cfg / tree)
                (cfg / "manifests").mkdir(exist_ok=True)
                for version in spec["versions"]:
                    manifest = Path("manifests") / f"{version_set}-{version}.json"
                    shutil.copyfile(generated / manifest, cfg / manifest)
                latest = spec["versions"][-1]
                inst["script_ref"] = install_program(cfg, key, cfg / tree / latest, mode)
                inst["strategy"]["retry_count"] = 0
                inst["device_selector"] = {}
                if mode != "live":
                    inst["instance_id"] = "lab-deb" if mode == "deb-lab" else "stage-" + key
                    inst["targets"] = [{"id": node + "-cache-" + key,
                                        "parameters": {"category": key}}]
                    inst["monitoring"] = {"mode": "disabled"}
                else:
                    # This pointer names a reference archive, never an observed version.
                    ref = cfg / "manifests" / f"{version_set}-{latest}.json"
                    arc = json.loads(ref.read_text(encoding="utf-8"))
                    pointer.update(version=latest, artifact_hash=arc["manifest_hash"])
                    inst["monitoring"] = {"mode": "manual", "timeout_sec": 15, "stale_after_sec": 300}
                    inst["targets"] = device_targets(key, targets[key])
                write_json(cfg / "instances" / (inst["instance_id"] + ".yaml"), inst)


def device_targets(category, rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("empty target list for " + category)
    result = []
    for row in rows:
        params = dict(row.get("parameters", {}), category=category)
        if category in ("uart", "usb"):
            port = params.get("port", "")
            if not port.startswith("/dev/") or "REPLACE_" in port:
                raise ValueError("configure the actual serial device for " + category)
            params.setdefault("baud", 115200)
        if category == "can" and not {"interface", "tx_id", "rx_id"} <= params.keys():
            raise ValueError("CAN requires interface, tx_id and rx_id")
        result.append(dict(row, parameters=params))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--targets", type=Path, help="private YAML for device readback")
    mode.add_argument("--delivery", action="store_true", help="stage versioned files only")
    mode.add_argument("--deb-lab", action="store_true", help="install the ARM64 driver inside bubblewrap")
    args = parser.parse_args()
    targets = yaml.safe_load(args.targets.read_text(encoding="utf-8")) if args.targets else None
    action = "deb-lab" if args.deb_lab else "delivery" if args.delivery else "live"
    build(args.source.resolve(), args.output.resolve(), targets, action)


if __name__ == "__main__":
    main()
