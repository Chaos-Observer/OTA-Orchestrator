# -*- coding: utf-8 -*-
"""命令行入口 - OTA 管理框架的运维操作界面。

命令：
  init              初始化配置（注册实例、发布版本档）
  plan              校验配置（规则模板/类型模板/实例）
  run               创建切换单
  precheck          执行前置校验
  report            脚本回传结果（从 JSON 文件或 stdin）
  rollback          人工确认回退
  status            查询切换单状态
  audit             查询审计链
  cascade-report    向上级框架上报汇总视图
  dispatch          查询当前可调度任务（波次/并发）
  tick              超时扫描
  abort             人工中止切换单
  audit-export      导出审计批次到文件
  audit-import      导入下级审计批次
  serve             启动常驻编排守护循环
  execute           执行一次可调度任务（调度→脚本→回传）
  approve/reject    审批切换单
  resolve/gc-versions   版本集解析与回收
  reload            热加载配置（锁定的实例跳过）
  web               启动 Web 管理界面
  bundle            实例迁移包：create/inspect/verify/import
  script-check      校验业务脚本目录是否满足接入契约

用法见 python -m ota.cli --help
"""

import argparse
import json
import os
import sys

from .models import Rollout
from .rules import (
    load_archive, load_instance, load_rule_template, load_type_template,
    validate_archive, validate_contract, validate_instance, validate_type_template,
)
from .scripts import parse_result
from .runtime import STATE_ROOT, make_framework

CONFIG_ROOT = "config"


def _framework(args):
    ws = getattr(args, "workspace", None)
    if ws:
        return ws.framework()
    return make_framework(state_root=getattr(args, "state_root", STATE_ROOT))


def cmd_init(args) -> int:
    fw = _framework(args)
    root = getattr(args, "config_root", CONFIG_ROOT)
    rules = load_rule_template(os.path.join(root, "rules.schema.yaml"))
    tt = load_type_template(os.path.join(root, "types", args.type + ".yaml"))
    errors = validate_type_template(tt, rules)
    if errors:
        print("类型模板校验失败:")
        for e in errors:
            print("  - " + e)
        return 1
    inst_path = os.path.join(root, "instances", args.instance + ".yaml")
    inst = load_instance(inst_path)
    errors = validate_instance(inst, tt, rules)
    if errors:
        print("实例校验失败:")
        for e in errors:
            print("  - " + e)
        return 1
    try:
        fw.register_instance(inst)
    except ValueError as e:
        print("注册实例失败: " + str(e))
        return 1
    print("已注册实例 %s（%d 台设备）" % (inst.instance_id,
                                    len(inst.device_selector.member_snapshot)))
    # 发布配置目录下所有 manifest：按版本档自己的 type_id 加载类型模板
    # （审查发现：原先统一用 --type 的模板，其他类型的版本档会被误判为不匹配）
    mdir = os.path.join(root, "manifests")
    count = 0
    for fn in sorted(os.listdir(mdir)) if os.path.isdir(mdir) else []:
        if not fn.endswith(".json"):
            continue
        try:
            arc = load_archive(os.path.join(mdir, fn))
        except (ValueError, KeyError, OSError) as e:
            print("  跳过版本档 %s: 无法解析 %s" % (fn, e))
            continue
        tt_path = os.path.join(root, "types", arc.type_id + ".yaml")
        if not os.path.isfile(tt_path):
            print("  跳过版本档 %s: 类型模板不存在 %s" % (fn, arc.type_id))
            continue
        errs = validate_archive(arc, load_type_template(tt_path))
        if errs:
            print("  跳过版本档 %s: %s" % (fn, "; ".join(errs)))
            continue
        try:
            fw.publish_archive(arc)
            count += 1
        except ValueError as e:
            print("  拒绝版本档 %s: %s" % (fn, e))
    print("已发布版本档 %d 个" % count)
    print("规则版本 %s，类型模板 %s" % (rules.rule_version, tt.type_id))
    return 0


def cmd_plan(args) -> int:
    root = getattr(args, "config_root", CONFIG_ROOT)
    rules = load_rule_template(os.path.join(root, "rules.schema.yaml"))
    contract_errors = validate_contract(rules)
    if contract_errors:
        print("[FAIL] 规则契约与引擎实现不一致:")
        for e in contract_errors:
            print("  - " + e)
        return 1
    print("[OK] 规则契约与引擎实现一致")
    ok = True
    tdir = os.path.join(root, "types")
    templates = {}
    for fn in sorted(os.listdir(tdir)) if os.path.isdir(tdir) else []:
        if not fn.endswith(".yaml"):
            continue
        tt = load_type_template(os.path.join(tdir, fn))
        templates[tt.type_id] = tt
        errors = validate_type_template(tt, rules)
        status = "OK" if not errors else "FAIL"
        print("[%s] 类型模板 %s: %s" % (status, tt.type_id,
                                     "; ".join(errors) if errors else "通过"))
        if errors:
            ok = False
    idir = os.path.join(root, "instances")
    for fn in sorted(os.listdir(idir)) if os.path.isdir(idir) else []:
        if not fn.endswith(".yaml"):
            continue
        try:
            inst = load_instance(os.path.join(idir, fn))
        except (ValueError, KeyError, OSError, TypeError) as exc:
            print("[FAIL] 实例 %s: 无法解析 %s" % (fn, exc))
            ok = False
            continue
        tt = templates.get(inst.type_id)
        if tt is None:
            print("[FAIL] 实例 %s: 类型模板不存在 %s" % (inst.instance_id, inst.type_id))
            ok = False
            continue
        errors = validate_instance(inst, tt, rules)
        status = "OK" if not errors else "FAIL"
        print("[%s] 实例 %s: %s" % (status, inst.instance_id,
                                 "; ".join(errors) if errors else "通过"))
        if errors:
            ok = False
    # 版本档与类型模板一致性（与 Web 的 config/plan 保持同一口径）
    mdir = os.path.join(root, "manifests")
    for fn in sorted(os.listdir(mdir)) if os.path.isdir(mdir) else []:
        if not fn.endswith(".json"):
            continue
        try:
            arc = load_archive(os.path.join(mdir, fn))
        except (ValueError, KeyError, OSError) as exc:
            print("[FAIL] 版本档 %s: 无法解析 %s" % (fn, exc))
            ok = False
            continue
        tt = templates.get(arc.type_id)
        if tt is None:
            print("[FAIL] 版本档 %s: 类型模板不存在 %s" % (fn, arc.type_id))
            ok = False
            continue
        errors = validate_archive(arc, tt)
        status = "OK" if not errors else "FAIL"
        print("[%s] 版本档 %s/%s: %s" % (status, arc.version_set_id, arc.version,
                                      "; ".join(errors) if errors else "通过"))
        if errors:
            ok = False
    return 0 if ok else 1


def cmd_run(args) -> int:
    fw = _framework(args)
    rollout = None
    if args.rollout is not None:
        rollout = Rollout(
            mode=args.rollout,
            canary_count=args.canary_count,
            batch_size=args.batch_size,
            abort_threshold=args.abort_threshold,
        )
    try:
        run = fw.create_run(args.instance, args.operator, args.version,
                            args.hash_value, rollout)
    except ValueError as e:
        print("创建切换单失败: " + str(e))
        return 1
    print("切换单 %s 已创建" % run.run_id)
    print("  实例=%s 方向=%s 目标版本=%s" %
          (run.instance_id, run.direction, run.target_version))
    print("  设备任务=%d 灰度模式=%s" % (len(run.tasks), run.rollout.mode))
    for t in run.tasks:
        print("    %s -> %s" % (t.task_id, t.device_id))
    return 0


def cmd_precheck(args) -> int:
    fw = _framework(args)
    try:
        passed = fw.precheck(args.run, args.task, args.hw_model,
                             args.allowed.split(","))
    except ValueError as e:
        print("precheck 无法执行: " + str(e))
        return 2
    print("precheck %s: %s" % (args.task, "通过" if passed else "拒绝"))
    return 0 if passed else 1


def _read_result(args) -> dict:
    if args.result_file:
        with open(args.result_file, "r", encoding="utf-8") as f:
            return json.load(f)
    return json.load(sys.stdin)


def cmd_report(args) -> int:
    fw = _framework(args)
    raw = _read_result(args)
    rules = load_rule_template(os.path.join(getattr(args, "config_root", CONFIG_ROOT), "rules.schema.yaml"))
    try:
        result = parse_result(raw, rules)
    except ValueError as e:
        print("回传契约校验失败: " + str(e))
        return 1
    accepted, msg = fw.handle_result(args.run, result)
    print("回传 %s: %s" % (result.task_id, msg))
    run = fw.get_run(args.run)
    if run:
        print("  切换单状态=%s" % run.status.value)
    return 0 if accepted else 1


def cmd_rollback(args) -> int:
    fw = _framework(args)
    try:
        new_run = fw.confirm_rollback(args.run, args.operator)
    except ValueError as e:
        print("回退失败: " + str(e))
        return 1
    if new_run is None:
        print("切换单不存在: " + args.run)
        return 1
    print("回退切换单 %s 已创建，目标版本 %s" %
          (new_run.run_id, new_run.target_version))
    return 0


def cmd_status(args) -> int:
    fw = _framework(args)
    run = fw.get_run(args.run)
    if run is None:
        print("切换单不存在: " + args.run)
        return 1
    print("切换单 %s" % run.run_id)
    print("  实例=%s 操作者=%s 方向=%s" %
          (run.instance_id, run.operator, run.direction))
    print("  类型=%s 目标版本=%s 来源版本=%s 状态=%s 已关闭=%s 审批=%s" %
          (run.kind, run.target_version, run.from_version, run.status.value,
           run.closed, run.approval_state))
    print("  汇总=%s" % json.dumps(run.summary, ensure_ascii=False))
    for t in run.tasks:
        print("    %s %s state=%s attempts=%d precheck=%s stage=%s progress=%s err=%s log=%s claim=%s" %
              (t.task_id, t.device_id, t.state.value, t.attempts, t.precheck_passed,
               t.stage or "-", t.progress, t.error_code or "-", t.log_ref or "-",
               t.claimed_by or "-"))
        if t.resources:
            print("      互斥资源=%s" % ", ".join(t.resources))
        if t.execution:
            print("      操作=%s 状态=%s 待处理=%s" % (
                t.execution.get("id"), t.execution["phase"], t.execution.get("request", "-")))
    return 0


def cmd_audit(args) -> int:
    fw = _framework(args)
    events = fw.audit.events(args.type)
    st = fw.audit.rotation_stats()
    print("审计事件数=%d 哈希链有效=%s" % (len(events), fw.audit.chain_valid()))
    print("  分段=%d 活动段序号=%d 段内事件=%d 合计字节=%d"
          % (st["segments"], st["segment"], st["active_events"],
             st["total_bytes"]))
    for e in events[-args.last:]:
        print("  %s %s actor=%s payload=%s" %
              (e.event_id, e.event_type, e.actor,
               json.dumps(e.payload, ensure_ascii=False)))
    rc = 0 if fw.audit.chain_valid() else 1
    if getattr(args, "all", False):
        # 上面的 chain_valid 只看内存视图（轮转后即活动段）；--all 才跨段读全部
        va = fw.audit.verify_all()
        print("全链校验: %s（事件=%d 段=%d）" %
              ("通过" if va["ok"] else "失败", va["events"], va["segments"]))
        if not va["ok"]:
            print("  首个异常下标=%d 文件=%s 原因=%s"
                  % (va["first_bad"], va["file"], va["reason"]))
            rc = 1
    return rc


def cmd_audit_rotate(args) -> int:
    """手工封存当前审计段（归档/巡检前的显式动作）。"""
    fw = _framework(args)
    before = fw.audit.rotation_stats()["segments"]
    if not fw.audit.rotate_now():
        print("未轮转：活动段为空，或文件正被其他进程占用（可稍后重试）")
        return 1
    st = fw.audit.rotation_stats()
    print("已轮转：分段 %d -> %d，新活动段内事件=%d，合计字节=%d"
          % (before, st["segments"], st["active_events"], st["total_bytes"]))
    va = fw.audit.verify_all()
    print("全链校验: %s（事件=%d）" %
          ("通过" if va["ok"] else "失败", va["events"]))
    if not va["ok"]:
        print("  首个异常下标=%d 文件=%s 原因=%s"
              % (va["first_bad"], va["file"], va["reason"]))
    return 0 if va["ok"] else 1


def cmd_cascade_report(args) -> int:
    with make_framework(args.level, args.node, stale_after=args.stale_after,
                        state_root=args.state_root) as fw:
        if args.run and not fw.get_run(args.run):
            raise ValueError("切换单不存在: " + args.run)
        if getattr(args, "workspace", None):
            args.workspace.attach(fw)
            if not args.snapshot:
                from .sync import CascadeRuntime
                ack = CascadeRuntime(fw).step()
                if not ack:
                    raise ValueError("未配置上级节点")
                print(json.dumps(ack, ensure_ascii=False))
                return 0
        if args.snapshot:
            print(json.dumps(fw.cascade_status(), ensure_ascii=False))
            return 0
        if args.level <= 1 or os.path.realpath(args.state_root) == os.path.realpath(args.upper_state):
            raise ValueError("请指定不同的上级状态目录和有效层级")
        with make_framework(args.level - 1, state_root=args.upper_state) as upper:
            frame = fw.cascade_report()
            ack = upper.receive_report(frame)
            print(json.dumps({"report": frame, "ack": ack}, ensure_ascii=False))
            return 0 if ack["accepted"] else 1


def cmd_dispatch(args) -> int:
    fw = _framework(args)
    ids = fw.dispatchable(args.run)
    print("可调度任务 %d: %s" % (len(ids), " ".join(ids) or "-"))
    return 0


def cmd_tick(args) -> int:
    fw = _framework(args)
    hit = fw.tick()
    print("超时任务 %d: %s" % (len(hit), " ".join(hit) or "-"))
    return 0


def cmd_abort(args) -> int:
    fw = _framework(args)
    try:
        run = fw.abort_run(args.run, args.operator)
    except ValueError as e:
        print("中止失败: " + str(e))
        return 1
    print("切换单 %s 已中止，已关闭=%s 汇总=%s" %
          (run.run_id, run.closed, json.dumps(run.summary, ensure_ascii=False)))
    return 0


def cmd_audit_export(args) -> int:
    fw = _framework(args)
    if args.since <= 0:
        # 默认导出跨段全量：轮转后只导出活动段会让人以为审计就这么点
        batch = fw.export_audit_batch_after("")
    else:
        batch = fw.export_audit_batch(args.since)
        batch["scope"] = "active_segment"
    with open(args.file, "w", encoding="utf-8") as f:
        json.dump(batch, f, ensure_ascii=False, sort_keys=True)
    # 游标是 event_id（v2.12.1 起）；旧版打印 next_index，在跨段批次里没有该字段
    print("已导出 %d 条事件 -> %s（batch_hash=%s cursor=%s）" %
          (batch["count"], args.file, batch["batch_hash"], batch.get("cursor", "")))
    return 0


def cmd_audit_import(args) -> int:
    fw = _framework(args)
    with open(args.file, "r", encoding="utf-8") as f:
        batch = json.load(f)
    ok, msg = fw.import_audit_batch(batch)
    print("导入%s: %s" % ("成功" if ok else "跳过", msg))
    return 0 if ok else 1


def cmd_reconcile(args) -> int:
    from .recovery import reconcile
    fw = _framework(args)
    try:
        result = fw.store.holds() if args.command == "holds" else reconcile(
            fw, args.run, args.task, args.operation_id, args.operator, args.decision,
            args.evidence, args.version, args.script_dir)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    finally:
        fw.close()


def cmd_control(args) -> int:
    from .operations import request_control
    fw = _framework(args)
    try:
        print(json.dumps(request_control(fw, args.run, args.task, args.action, args.operator,
                                         args.operation_id)))
        return 0
    finally:
        fw.close()


def cmd_execute(args) -> int:
    from .executor import Executor
    fw = _framework(args)
    ex = Executor(fw, script_dir=args.script_dir, owner=args.owner)
    try:
        records = ex.execute_ready(args.run)
    except Exception as e:      # 脚本或框架异常不该直接抛堆栈给运维
        print("执行失败: %s: %s" % (type(e).__name__, e))
        return 1
    print("执行任务 %d 项" % len(records))
    for r in records:
        print("  %s -> %s %s" % (r.get("task_id"), r.get("result"),
                              r.get("error_code", "")))
    return 0


def cmd_approve(args) -> int:
    fw = _framework(args)
    try:
        run = fw.approve_run(args.run, args.operator, args.level)
    except ValueError as e:
        print("批准失败: " + str(e))
        return 1
    print("切换单 %s 已批准（审批人=%s 级别=%d）" %
          (run.run_id, run.approver, args.level))
    return 0


def cmd_reject(args) -> int:
    fw = _framework(args)
    try:
        run = fw.reject_run(args.run, args.operator, args.reason)
    except ValueError as e:
        print("拒绝失败: " + str(e))
        return 1
    print("切换单 %s 已拒绝" % run.run_id)
    return 0


def cmd_resolve(args) -> int:
    fw = _framework(args)
    arc = fw.resolve_version(args.version_set, args.policy, args.version or "",
                             args.device_type)
    if arc is None:
        print("未找到匹配版本档")
        return 1
    print("解析结果: %s %s（hash=%s 安全版本=%d）" %
          (arc.version_set_id, arc.version, arc.manifest_hash, arc.security_version))
    return 0


def cmd_gc_versions(args) -> int:
    fw = _framework(args)
    removed = fw.gc_versions(args.version_set, args.retain,
                             [v for v in args.protect.split(",") if v])
    print("已回收版本档 %d 个: %s" % (len(removed), " ".join(removed) or "-"))
    return 0


def reload_config(fw, config_root: str) -> dict:
    """把配置目录里的实例定义重新注册进运行库。锁定的实例跳过。

    CLI 的 reload 与守护循环的配置热加载共用这段逻辑（审查发现：serve 的
    on_config_change 是个空 lambda，检测到变更却什么都不做）。
    """
    from .rules import ConfigError
    rules_path = os.path.join(config_root, "rules.schema.yaml")
    rules = load_rule_template(rules_path)
    tdir = os.path.join(config_root, "types")
    idir = os.path.join(config_root, "instances")
    loaded, skipped = [], []
    for fn in sorted(os.listdir(idir)) if os.path.isdir(idir) else []:
        if not fn.endswith(".yaml"):
            continue
        try:
            inst = load_instance(os.path.join(idir, fn))
        except (ConfigError, KeyError, OSError, TypeError) as exc:
            skipped.append({"instance": fn, "reason": "无法解析: %s" % exc})
            continue
        old = fw.store.load_instance(inst.instance_id)
        if old and old.locked_by:
            skipped.append({"instance": inst.instance_id,
                            "reason": "locked: " + old.locked_by})
            continue
        tt_path = os.path.join(tdir, inst.type_id + ".yaml")
        if not os.path.isfile(tt_path):
            skipped.append({"instance": inst.instance_id, "reason": "类型模板不存在"})
            continue
        errs = validate_instance(inst, load_type_template(tt_path), rules)
        if errs:
            skipped.append({"instance": inst.instance_id, "reason": "; ".join(errs)})
            continue
        fw.register_instance(inst)
        loaded.append(inst.instance_id)
    return {"loaded": loaded, "skipped": skipped}


def cmd_reload(args) -> int:
    from .config_watch import ConfigWatcher
    from .rules import config_paths
    fw = _framework(args)
    watcher = ConfigWatcher(config_paths(getattr(args, "config_root", CONFIG_ROOT)), root=getattr(args, "config_root", CONFIG_ROOT))
    changed = watcher.changed()
    if not changed:
        print("配置无变更")
        return 0
    result = reload_config(fw, getattr(args, "config_root", CONFIG_ROOT))
    fw.append_audit("config_reloaded", "cli", {
        "changed": changed, "loaded": result["loaded"], "skipped": result["skipped"]})
    for item in result["skipped"]:
        print("  跳过 %s: %s" % (item["instance"], item["reason"]))
    print("配置变更 %d 个文件，重载实例 %d 个" % (len(changed), len(result["loaded"])))
    return 0


def cmd_workspace(args):
    from .workspace import Workspace
    if not args.home:
        raise ValueError("请指定 --home")
    if args.action == "init":
        ws = Workspace.init(args.home, args.node, args.level)
    elif args.action == "restore":
        if not args.backup:
            raise ValueError("请指定 --backup 备份目录")
        ws = Workspace.restore(args.backup, args.home)
    else:
        ws = Workspace.open(args.home)
    if args.action == "backup":
        if not args.backup:
            raise ValueError("请指定 --backup 新目录")
        result = ws.backup(args.backup)
    elif args.action == "clean":
        result = ws.clean(args.days, args.apply)
    else:
        with ws.framework() as fw:
            result = ws.inspect(fw, check=args.action in ("check", "restore"))
    print(json.dumps(result, ensure_ascii=False))
    return int(not result.get("ok", True))


def cmd_campaign(args):
    from .campaign import campaigns, submit
    if not args.home:
        raise ValueError("请指定 --home")
    with args.workspace.framework() as fw:
        if args.action == "submit":
            result = submit(fw, args.route, args.instance, args.version, args.group, args.id)
        else:
            result = campaigns(fw, args.group)
        print(json.dumps(result, ensure_ascii=False))
        return int(isinstance(result, dict) and result["status"] == "REJECTED")


def cmd_serve(args) -> int:
    from .daemon import Daemon
    fw = make_framework(args.level, args.node, stale_after=args.stale_after,
                        state_root=getattr(args, "state_root", STATE_ROOT),
                        audit_rotate_mb=getattr(args, "audit_rotate_mb", 0),
                        audit_rotate_events=getattr(args, "audit_rotate_events", 0))
    ws = getattr(args, "workspace", None)
    if ws:
        ws.attach(fw)
        if args.upper_level or args.cascade:
            fw.close()
            raise ValueError("工作空间模式使用 node.yaml 配置级联")
    upper = None
    if args.cascade and (not 0 < args.upper_level < args.level
                         or os.path.realpath(args.state_root) == os.path.realpath(args.upper_state)):
        fw.close()
        raise ValueError("级联需要不同的上级状态目录以及小于本级的正数 --upper-level")
    if args.upper_level > 0:
        upper = make_framework(args.upper_level, state_root=args.upper_state)
        print("上报目标：本级 L%d -> 上级 L%d（%s）" %
              (args.level, args.upper_level, args.upper_state))
    from .config_watch import ConfigWatcher
    from .rules import config_paths
    from .rules import load_rule_template as _lrt
    watcher = (ConfigWatcher(config_paths(getattr(args, "config_root", CONFIG_ROOT)), root=getattr(args, "config_root", CONFIG_ROOT))
               if args.watch_config else None)

    def on_config_change(changed):
        """配置热加载：锁定的实例跳过，变更写审计。"""
        result = reload_config(fw, getattr(args, "config_root", CONFIG_ROOT))
        fw.append_audit("config_reloaded", "daemon", {
            "changed": changed, "loaded": result["loaded"],
            "skipped": result["skipped"]})
        print("[daemon] 配置变更 %d 项，重载实例 %d 个，跳过 %d 个" %
              (len(changed), len(result["loaded"]), len(result["skipped"])), flush=True)

    executor = None
    if args.script_dir or (ws and ws.spec.get("execute")):
        from .executor import Executor
        executor = Executor(fw, script_dir=args.script_dir,
                            owner=args.node or "executor-1",
                            rules=_lrt(os.path.join(args.config_root, "rules.schema.yaml")))
    d = Daemon(fw, upper, interval=args.interval,
               cursor_path=os.path.join(getattr(args, "state_root", STATE_ROOT), "audit_cursor.json"),
               audit_batch_size=args.batch_size, executor=executor,
               config_watcher=watcher, on_config_change=on_config_change,
               cascade_topic="ota/status" if args.cascade else "",
               upload_audit=not args.cascade or args.with_audit,
               heartbeat_every=getattr(args, "heartbeat_every", 0))
    try:
        if ws:
            from .sync import CascadeRuntime
            with CascadeRuntime(fw):
                d.run()
        else:
            d.run()
    finally:
        fw.close()
        if upper:
            upper.close()
    return 0


def cmd_web(args) -> int:
    try:
        from ota_web.server import main as web_main
    except ModuleNotFoundError as exc:
        if exc.name != "ota_web":
            raise
        raise ValueError("请安装 ota-manage-web，源码部署可执行 python -m pip install ./ota_web") from exc
    return web_main((["--home", args.home] if args.home else []) + [
        "--state-root", getattr(args, "state_root", STATE_ROOT), "--host", args.host,
        "--port", str(args.port), "--level", str(args.level),
        "--node", args.node,
        "--script-dir", args.script_dir,
        "--upper-state", args.upper_state,
        "--config-root", getattr(args, "config_root", CONFIG_ROOT),
    ] + (["--token-file", args.token_file] if getattr(args, "token_file", "") else [])
      + (["--token", args.token] if getattr(args, "token", "") else [])
      + (["--writable"] if args.writable else []))


def cmd_bundle(args) -> int:
    from .bundle import create_bundle, import_bundle, inspect_bundle
    try:
        if args.action != "import" and (args.dry_run or args.targets_file):
            raise ValueError("--dry-run 和 --targets-file 仅供 import 使用")
        if args.action == "create":
            r = create_bundle(args.instance, getattr(args, "config_root", CONFIG_ROOT), args.output,
                              scripts_root=args.scripts_root,
                              with_archives=args.with_archives,
                              with_members=args.with_members,
                              operator=args.operator)
            print("已创建迁移包 %s（%d 文件，hash=%s）" %
                  (r["bundle"], r["files"], r["bundle_hash"][:16]))
            print("  版本档 %d 个，制品 %d 个" % (len(r["versions"]), len(r["artifacts"])))
            if not r["has_program"]:
                print("  注意：包内无程序，请核对脚本根目录或在目标端配置执行目录")
            for name in r["missing_artifacts"]:
                print("  未随包提供: " + name)
        elif args.action in ("inspect", "verify"):
            r = inspect_bundle(args.bundle, verify=(args.action == "verify"))
            print("实例=%s 包版本=%s 文件=%d 校验=%s" %
                  (r["instance_id"], r["bundle_version"], r["files"],
                   "通过" if r["valid"] else "失败"))
            if r["problems"]:
                for p in r["problems"][:10]:
                    print("  - %s: %s" % (p["path"], p["reason"]))
                return 1
            if args.action == "inspect":
                m = r["manifest"]
                for k in ("created_at", "created_by", "target_version_baseline",
                          "script_set_id", "script_version", "with_archives", "with_members"):
                    print("  %s: %s" % (k, m.get(k)))
        elif args.action == "import":
            targets = None
            if args.targets_file:
                import yaml
                try:
                    with open(args.targets_file, encoding="utf-8-sig") as file:
                        data = yaml.safe_load(file)
                except yaml.YAMLError as exc:
                    raise ValueError("设备清单格式错误") from exc
                targets = data.get("targets") if isinstance(data, dict) else data
                if not isinstance(targets, list):
                    raise ValueError("设备清单需要 targets 数组")
            r = import_bundle(args.bundle, getattr(args, "config_root", CONFIG_ROOT),
                              scripts_root=args.scripts_root,
                              operator=args.operator, force=args.force,
                              targets=targets, dry_run=args.dry_run)
            print("%s %s，启用设备 %d 台，版本档 %d 个，制品 %d 个" %
                  ("预检实例" if args.dry_run else "已导入实例", r["instance_id"],
                   r["enabled_targets"], len(r["versions"]), len(r["artifacts"])))
            print("  实例文件: " + r["instance_file"])
            print("  程序目录: " + (r["script_dir"] or "未随包提供"))
            if args.dry_run:
                for name in r["planned"]:
                    print("  计划写入: " + name)
            print("  " + r["note"])
        return 0
    except (ValueError, OSError) as e:
        print("bundle 操作失败: " + str(e))
        return 1


def cmd_instance_check(args) -> int:
    from .script_selftest import instance_check
    results = instance_check(load_instance(args.config), args.script_dir, args.device, args.invoke)
    for item in results:
        print(item["device_id"], " / ".join(item["errors"]) or ("自检通过" if args.invoke else "配置通过"))
    return int(any(not item["ok"] for item in results))


def cmd_script_selftest(args) -> int:
    """业务脚本接入自检：真实起子进程运行声明的入口，校验回传契约。"""
    from .script_selftest import selftest_script_dir
    rules_path = os.path.join(getattr(args, "config_root", CONFIG_ROOT),
                              "rules.schema.yaml")
    rules = load_rule_template(rules_path) if os.path.isfile(rules_path) else None
    r = selftest_script_dir(args.script_dir, rules,
                            timeout_sec=getattr(args, "timeout", 30))
    if r["structure"]:
        print("脚本目录结构不合规：")
        for e in r["structure"]:
            print("  - " + e)
        return 1
    print("接入自检：%s" % args.script_dir)
    for entry, item in r["entries"].items():
        mark = "OK " if not item["errors"] else "ERR"
        print("  [%s] %-18s status=%s" % (mark, entry, item["status"] or "-"))
        for e in item["errors"]:
            print("        错误: " + e)
        for h in item["hints"]:
            print("        提示: " + h)
    if r["errors"]:
        print("\n自检未通过：%d 项格式问题（接入后会被框架拒绝）" % len(r["errors"]))
        return 1
    print("\n自检通过：已声明的入口回传均满足框架契约")
    if r["hints"]:
        print("另有 %d 项语义提示（不是错误，框架会据此判定任务终态）"
              % len(r["hints"]))
    return 0


def cmd_script_check(args) -> int:
    from .script_contract import validate_script_dir
    rules_path = os.path.join(getattr(args, "config_root", CONFIG_ROOT), "rules.schema.yaml")
    rules = load_rule_template(rules_path) if os.path.isfile(rules_path) else None
    errors = validate_script_dir(args.script_dir, rules)
    if errors:
        print("脚本契约校验失败:")
        for e in errors:
            print("  - " + e)
        return 1
    print("脚本契约校验通过: %s（已核对入口和 script.yaml）" % args.script_dir)
    if rules is None:
        print("  提示：未找到 %s，未按元规则模板校验必需入口" % rules_path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    # Directory options are accepted both before and after the subcommand.
    # Subparser defaults are suppressed so a value supplied before the command
    # is not silently replaced by a subparser default.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--home", default=argparse.SUPPRESS,
                        help="Node workspace, using its config and state")
    common.add_argument("--state-root", default=argparse.SUPPRESS,
                        help="Runtime state directory (SQLite and audit WAL)")
    common.add_argument(
        "--config-root", default=argparse.SUPPRESS,
        help="Configuration root used by commands that read configuration files")
    p = argparse.ArgumentParser(prog="ota", description="OTA orchestration tool")
    # Keep the root actions separate from ``common``.  argparse copies parser
    # defaults to subparsers when a parent parser is used, which would otherwise
    # overwrite a value supplied before the subcommand.
    p.add_argument("--home", default=None,
                   help="Node workspace, using its config and state")
    p.add_argument("--state-root", default=STATE_ROOT,
                   help="Runtime state directory (SQLite and audit WAL)")
    p.add_argument("--config-root", default=CONFIG_ROOT,
                   help="Configuration root used by commands that read configuration files")
    sub = p.add_subparsers(dest="command")

    def add(name: str, **kw):
        return sub.add_parser(name, parents=[common], **kw)

    sp = add("workspace", help="节点目录、完整性和离线备份")
    sp.add_argument("action", choices=["init", "inspect", "check", "backup", "restore", "clean"])
    sp.add_argument("--node", default="local")
    sp.add_argument("--level", type=int, default=1)
    sp.add_argument("--backup", help="外部备份目录")
    sp.add_argument("--days", type=int, default=7)
    sp.add_argument("--apply", action="store_true", help="实际清理成功任务工作目录，默认只预览")
    sp.set_defaults(func=cmd_workspace)

    sp = add("campaign", help="按路径下发升级请求或查询任务组")
    sp.add_argument("action", choices=["submit", "list"])
    sp.add_argument("--route", nargs="+", default=[])
    sp.add_argument("--instance")
    sp.add_argument("--version")
    sp.add_argument("--group", help="跨节点升级任务组 ID")
    sp.add_argument("--id", help="幂等请求 ID")
    sp.set_defaults(func=cmd_campaign)

    add("holds", help="列出待核实设备及资源").set_defaults(func=cmd_reconcile)
    sp = add("reconcile", help="按原操作编号复查现场，或记录人工核实结果并解除占用")
    for key in ("run", "task", "operation-id", "operator"):
        sp.add_argument("--" + key, required=True)
    sp.add_argument("--decision", required=True, choices=["query", "success", "failed", "stopped"])
    sp.add_argument("--evidence", default="")
    sp.add_argument("--version", default="")
    sp.add_argument("--script-dir", default="")
    sp.set_defaults(func=cmd_reconcile)

    sp = add("control", help="提交异步任务控制请求，由下一轮执行器处理")
    sp.add_argument("--run", required=True)
    sp.add_argument("--task", required=True)
    sp.add_argument("--operator", required=True)
    sp.add_argument("--operation-id", help="仅对匹配的操作编号提交请求")
    sp.add_argument("--action", choices=["query", "pause", "resume", "cancel"], required=True)
    sp.set_defaults(func=cmd_control)

    sp = add("init", help="注册实例与发布版本档")
    sp.add_argument("--instance", default="robot-mcu-v2")
    sp.add_argument("--type", default="mcu_firmware")
    sp.set_defaults(func=cmd_init)

    sp = add("plan", help="校验所有配置")
    sp.set_defaults(func=cmd_plan)

    sp = add("run", help="创建切换单")
    sp.add_argument("--instance", required=True)
    sp.add_argument("--operator", required=True)
    sp.add_argument("--version", required=True)
    sp.add_argument("--hash", dest="hash_value", default="",
                    help="可选；缺省取版本档 manifest_hash，给出则必须一致")
    sp.add_argument("--rollout", choices=["all", "canary", "staged"], help="省略时使用实例默认灰度策略")
    sp.add_argument("--canary-count", type=int, default=1)
    sp.add_argument("--batch-size", type=int, default=1)
    sp.add_argument("--abort-threshold", type=float, default=0.1)
    sp.set_defaults(func=cmd_run)

    sp = add("precheck", help="执行前置校验")
    sp.add_argument("--run", required=True)
    sp.add_argument("--task", required=True)
    sp.add_argument("--hw-model", required=True)
    sp.add_argument("--allowed", required=True, help="逗号分隔的允许型号")
    sp.set_defaults(func=cmd_precheck)

    sp = add("report", help="脚本回传结果")
    sp.add_argument("--run", required=True)
    sp.add_argument("--result-file", help="结果 JSON 文件，缺省从 stdin 读")
    sp.set_defaults(func=cmd_report)

    sp = add("rollback", help="人工确认回退")
    sp.add_argument("--run", required=True)
    sp.add_argument("--operator", required=True)
    sp.set_defaults(func=cmd_rollback)

    sp = add("status", help="查询切换单")
    sp.add_argument("--run", required=True)
    sp.set_defaults(func=cmd_status)

    sp = add("audit", help="查询审计链")
    sp.add_argument("--type", help="按事件类型过滤")
    sp.add_argument("--last", type=int, default=50)
    sp.add_argument("--all", action="store_true",
                    help="跨段校验整条链（含已封存段；默认只看当前视图）")
    sp.set_defaults(func=cmd_audit)

    sp = add("audit-rotate", help="手工封存当前审计段")
    sp.set_defaults(func=cmd_audit_rotate)

    sp = add("cascade-report", help="按实例汇总本级和下级的最新状态")
    sp.add_argument("--run", help="兼容原调用，校验本级切换单存在，仍汇总整个节点")
    sp.add_argument("--snapshot", action="store_true", help="只查看当前汇总，不发送")
    sp.add_argument("--stale-after", type=float, default=0.0)
    sp.add_argument("--level", type=int, default=2)
    sp.add_argument("--node", default="", help="本节点 ID（同层多台区分），缺省 L<level>")
    sp.add_argument("--upper-state", default="",
                    help="上级状态目录，缺省 <state-root>/upper")
    sp.set_defaults(func=cmd_cascade_report)

    sp = add("dispatch", help="查询当前可调度任务")
    sp.add_argument("--run", required=True)
    sp.set_defaults(func=cmd_dispatch)

    sp = add("tick", help="超时扫描")
    sp.set_defaults(func=cmd_tick)

    sp = add("abort", help="人工中止切换单")
    sp.add_argument("--run", required=True)
    sp.add_argument("--operator", required=True)
    sp.set_defaults(func=cmd_abort)

    sp = add("audit-export", help="导出审计批次到文件")
    sp.add_argument("--since", type=int, default=0, help="起始事件索引，默认 0")
    sp.add_argument("--file", required=True)
    sp.set_defaults(func=cmd_audit_export)

    sp = add("audit-import", help="导入下级审计批次")
    sp.add_argument("--file", required=True)
    sp.set_defaults(func=cmd_audit_import)

    sp = add("serve", help="启动常驻编排守护循环")
    sp.add_argument("--level", type=int, default=1)
    sp.add_argument("--node", default="")
    sp.add_argument("--interval", type=float, default=5.0)
    sp.add_argument("--stale-after", type=float, default=0.0,
                    help="子节点视图过期秒数，0=关闭")
    sp.add_argument("--with-audit", action="store_true", help="使用 --cascade 时额外启用独立审计批次上报")
    sp.add_argument("--cascade", action="store_true", help="每轮向上级发送本级状态及有界失败摘要")
    sp.add_argument("--upper-level", type=int, default=0, help="上级层级，未指定 --cascade 时沿用审计上报")
    sp.add_argument("--upper-state", default="")
    sp.add_argument("--batch-size", type=int, default=0)
    sp.add_argument("--script-dir", default="", help="脚本集目录；给出时启用执行器")
    sp.add_argument("--watch-config", action="store_true", help="监视配置变更并热加载")
    sp.add_argument("--heartbeat-every", type=int, default=0,
                    help="空转轮次每隔多少轮写一条 daemon_step 审计；0=每轮都写")
    sp.add_argument("--audit-rotate-mb", type=float, default=256.0,
                    help="审计段超过该大小(MB)自动封存为新段；0=不轮转"
                         "（单文件默认 1.9GB/年，常驻部署建议保持默认 256）")
    sp.add_argument("--audit-rotate-events", type=int, default=0,
                    help="审计段超过该事件数自动封存；0=不按条数轮转")
    sp.set_defaults(func=cmd_serve)

    sp = add("execute", help="执行一次可调度任务")
    sp.add_argument("--run", default="")
    sp.add_argument("--script-dir", default="")
    sp.add_argument("--owner", default="executor-1")
    sp.set_defaults(func=cmd_execute)

    sp = add("approve", help="批准切换单")
    sp.add_argument("--run", required=True)
    sp.add_argument("--operator", required=True)
    sp.add_argument("--level", type=int, default=1)
    sp.set_defaults(func=cmd_approve)

    sp = add("reject", help="拒绝切换单")
    sp.add_argument("--run", required=True)
    sp.add_argument("--operator", required=True)
    sp.add_argument("--reason", default="")
    sp.set_defaults(func=cmd_reject)

    sp = add("resolve", help="解析目标版本")
    sp.add_argument("--version-set", required=True)
    sp.add_argument("--policy", choices=["latest", "exact"], default="latest")
    sp.add_argument("--version", default="")
    sp.add_argument("--device-type", default="")
    sp.set_defaults(func=cmd_resolve)

    sp = add("gc-versions", help="回收旧版本档")
    sp.add_argument("--version-set", required=True)
    sp.add_argument("--retain", type=int, default=5)
    sp.add_argument("--protect", default="")
    sp.set_defaults(func=cmd_gc_versions)

    sp = add("reload", help="热加载配置")
    sp.set_defaults(func=cmd_reload)

    sp = add("web", help="启动 Web 管理界面")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8080)
    sp.add_argument("--level", type=int, default=1)
    sp.add_argument("--node", default="")
    sp.add_argument("--token", default="")
    sp.add_argument("--token-file", default="")
    sp.add_argument("--writable", action="store_true", help="允许写操作（默认只读）")
    sp.add_argument("--script-dir", default="")
    sp.add_argument("--upper-state", default="")
    sp.set_defaults(func=cmd_web)

    sp = add("bundle", help="实例迁移包管理")
    sp.add_argument("action", choices=["create", "inspect", "verify", "import"])
    sp.add_argument("--instance", default="inst-robot-mcu-v2")
    sp.add_argument("--bundle", default="", help="包路径（inspect/verify/import）")
    sp.add_argument("--output", default="ota-bundle.tar.gz", help="输出路径（create）")
    sp.add_argument("--scripts-root", default="")
    sp.add_argument("--with-archives", action="store_true", help="携带配置目录 archives 下可用的制品")
    sp.add_argument("--dry-run", action="store_true", help="import 仅预检，不写入")
    sp.add_argument("--targets-file", help="import 使用目标现场的 YAML/JSON 清单替换成员")
    sp.add_argument("--with-members", action="store_true")
    sp.add_argument("--force", action="store_true", help="覆盖已存在实例配置")
    sp.add_argument("--operator", default="cli")
    sp.set_defaults(func=cmd_bundle)

    sp = add("instance-check", help="检查实例 YAML、目标和程序入口")
    sp.add_argument("--config", required=True)
    sp.add_argument("--script-dir", default="")
    sp.add_argument("--device", default="")
    sp.add_argument("--invoke", action="store_true", help="真实调用程序，仅用于支持 selftest 的测试环境")
    sp.set_defaults(func=cmd_instance_check)

    sp = add("script-selftest",
             help="脚本接入自检：真实调用生效入口并校验回传契约（勿对生产脚本集执行）")
    sp.add_argument("--script-dir", required=True,
                    help="脚本集目录（与 script-check 一致）")
    sp.add_argument("--timeout", type=int, default=30,
                    help="单入口超时秒数")
    sp.set_defaults(func=cmd_script_selftest)

    sp = add("script-check", help="校验业务脚本目录接入契约")
    sp.add_argument("--script-dir", required=True)
    sp.set_defaults(func=cmd_script_check)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    if getattr(args, "upper_state", "") == "" and args.command == "serve":
        args.upper_state = os.path.join(getattr(args, "state_root", STATE_ROOT), "upper")
    if getattr(args, "upper_state", "") == "" and args.command == "cascade-report":
        args.upper_state = os.path.join(getattr(args, "state_root", STATE_ROOT), "upper")
    try:
        if args.home and args.command != "workspace":
            from .workspace import Workspace
            ws = args.workspace = Workspace.open(args.home)
            args.state_root, args.config_root = str(ws.state), str(ws.config)
            if args.command in ("serve", "web", "cascade-report"):
                args.node, args.level = ws.node, ws.level
                args.stale_after = ws.cascade.get("stale_after_sec", 30)
            if args.command == "serve" and "--interval" not in sys.argv[1:]:
                args.interval = ws.cascade.get("interval_sec", 5)
        return args.func(args)
    except KeyboardInterrupt:
        print("\n已中断")
        return 130
    except (ValueError, OSError) as e:
        # 配置/状态类错误给运维一句人话，而不是整页堆栈
        print("操作失败: %s: %s" % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
