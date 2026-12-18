"""Build a disposable two-site OTA rehearsal using real packages and script subprocesses."""
import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from ota import Executor, create_bundle, import_bundle, inspect_bundle, make_framework
from ota.monitoring import inventory, report
from ota.rules import load_archive, load_instance
from ota.script_selftest import instance_check


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def devices(index, number, site, fail=False):
    rows = []
    for pos in range(1, number + 1):
        params = dict(interface="mock-%s-%d" % (site, index), address=pos)
        if fail and pos == 1:
            params["fail_on"] = "2.0.0"
        rows.append(dict(id="%s-%02d-%04d" % (site, index, pos), parameters=params))
    return rows


def generate(config, sizes, versions):
    (config / "types").mkdir(parents=True)
    shutil.copy2(ROOT / "config/rules.schema.yaml", config)
    program = config / "scripts/mock-upgrade/1.0.0"
    shutil.copytree(ROOT / "examples/mock-fleet", program)
    for index, size in enumerate(sizes, 1):
        kind = ("mcu_firmware", "linux_package", "device_driver")[(index - 1) % 3]
        shutil.copy2(ROOT / ("config/types/" + kind + ".yaml"), config / "types")
        series = "series-%02d" % index
        baseline = ""
        for order, version in enumerate(versions, 1):
            payload = ("Mock payload %s %s" % (series, version)).encode()
            file = config / "archives" / series / version / "sample.bin"
            file.parent.mkdir(parents=True)
            file.write_bytes(payload)
            meta = dict(version_set_id=series, version=version, type_id=kind, security_version=order,
                        artifact_list=[dict(name=file.name, size=len(payload), hash=sha(payload))])
            meta["manifest_hash"] = sha(json.dumps(meta, sort_keys=True).encode())
            if order == 1:
                baseline = meta["manifest_hash"]
            write_json(config / "manifests" / (series + "-" + version + ".json"), meta)
        instance = dict(instance_id="fleet-%02d" % index, type_id=kind, device_type="mock",
                        target_version_ptr=dict(version_set=series, version=versions[0],
                                                artifact_hash=baseline),
                        script_ref=dict(script_set_id="mock-upgrade", script_version="1.0.0",
                                        script_hash="mock-only", script_dir=str(program.resolve()),
                                        program=dict(parameters=dict(series=series))),
                        monitoring=dict(mode="push"), strategy=dict(concurrency=4),
                        targets=devices(index, size, "A"))
        # File names deliberately differ from the instance identifiers.
        write_json(config / "instances" / ("group-%02d.yaml" % index), instance)


def load_site(fw, config):
    for path in sorted((config / "manifests").glob("*.json")):
        fw.publish_archive(load_archive(str(path)))
    for path in sorted((config / "instances").glob("*.yaml")):
        inst = load_instance(str(path))
        instance_check(inst)
        fw.register_instance(inst)


def execute(fw, version):
    executor = Executor(fw)
    runs = [fw.create_run(i.instance_id, "mock", version) for i in fw.store.list_instances()]
    for _ in range(1 + sum(len(run.tasks) for run in runs)):
        if not executor.execute_ready():
            break
    for run in runs:
        result = fw.get_run(run.run_id)
        check(result.closed, "切换单未关闭 " + run.run_id)
    return fw.cascade_status()


def rehearse(work, sizes, versions, inject=True):
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    if any(work.iterdir()):
        raise ValueError("请选择新目录或空目录")
    dest = work / "site-b/config"
    packages = []
    with tempfile.TemporaryDirectory() as source:
        config = Path(source) / "config"
        generate(config, sizes, versions)
        with make_framework(3, "site-a", state_root=str(Path(source) / "state")) as fw:
            load_site(fw, config)
            initial = execute(fw, versions[1])
            check(initial["counts"]["success"] == sum(sizes), str(initial))
            for index, size in enumerate(sizes, 1):
                iid = "fleet-%02d" % index
                package = work / (iid + ".tar.gz")
                info = create_bundle(iid, str(config), str(package), with_archives=True)
                check(info["has_program"] and len(info["artifacts"]) == len(versions), str(info))
                check(inspect_bundle(str(package), verify=True)["valid"], "包校验失败")
                targets = devices(index, size, "B", inject and index == len(sizes))
                write_json(work / (iid + "-targets.json"), dict(targets=targets))
                packages.append((package, targets))
    # The source no longer exists. Any hidden dependency on it must fail here.
    for package, targets in packages:
        preview = import_bundle(str(package), str(dest), targets=targets, dry_run=True)
        check(not preview["landed"] and not dest.exists(), "预检不应落盘")
    for package, targets in packages:
        imported = import_bundle(str(package), str(dest), targets=targets)
        check(imported["enabled_targets"] == len(targets), "目标设备数量不符")
    result = dict(instances=len(sizes), sizes=sizes, devices=sum(sizes),
                  archives=len(sizes) * len(versions), source=initial, rounds=[])
    with make_framework(3, "site-b", state_root=str(work / "site-b/state")) as fw, \
            make_framework(2, "line", state_root=str(work / "line")) as line, \
            make_framework(1, "hq", state_root=str(work / "hq")) as hq:
        load_site(fw, dest)
        check(not fw.store.list_runs(), "源端任务不应迁移")
        rows = inventory(fw)
        check(len(rows) == sum(sizes) and all(row["activity"] == "unknown" for row in rows),
              "目标端应从未知状态开始")
        for row in rows:
            report(fw, row["instance_id"], row["device_id"], {"online": True})
        check(all(row["activity"] == "online" for row in inventory(fw)), "设备上报异常")
        for version in versions[1:]:
            execute(fw, version)
            fw.report_up(line)
            line.report_up(hq)
            summary = hq.cascade_status()
            failures = int(inject and version == versions[1])
            check(summary["counts"]["failed"] == failures and
                  summary["counts"]["success"] == sum(sizes) - failures, str(summary))
            if failures:
                check(summary["reasons"] == {"MOCK_VERIFY": 1} and
                      summary["issues"][0]["path"] == ["hq", "line", "site-b"], str(summary))
            else:
                check(summary["status"] == "SUCCESS" and not summary.get("issues"), str(summary))
            result["rounds"].append(dict(version=version, **summary))
        check(all(i.target_version_ptr.version == versions[-1] for i in fw.store.list_instances()),
              "目标版本未推进")
    write_json(work / "report.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--devices", type=int, nargs="+", default=[1, 4, 10])
    parser.add_argument("--versions", type=int, default=3, help="含基线版本")
    parser.add_argument("--all-success", action="store_true")
    parser.add_argument("--output", type=Path, help="保留模拟包、状态库和报告，需使用空目录")
    args = parser.parse_args()
    if min(args.devices) <= 0 or args.versions < (2 if args.all_success else 3):
        parser.error("设备数须为正，每组至少 3 版（全成功模式至少 2 版）")
    versions = ["%d.0.0" % n for n in range(1, args.versions + 1)]
    with tempfile.TemporaryDirectory() as temp:
        result = rehearse(args.output or temp, args.devices, versions, not args.all_success)
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
