"""One independently deployable node. No services are started by opening a workspace."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import time

import yaml

from .runtime import make_framework

DIRS = ("config/instances", "config/types", "config/scripts", "config/archives",
        "config/manifests", "state/bundles", "work", "logs", "inventory", "data", "cache")
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")
def _attributes(value):
    from .identity import normalize_node_attributes
    return normalize_node_attributes(value)


def component(name):
    # Store untrusted business identifiers in a single portable path component.
    if ID.fullmatch(name) and not name.endswith(".") and name.split(".")[0].upper() not in {
            "AUX", "NUL", "PRN", "CON", *("COM%d" % n for n in range(1, 10)),
            *("LPT%d" % n for n in range(1, 10))}:
        return name
    return "_" + hashlib.sha256(name.encode()).hexdigest()


def _hashes(base):
    from .bundle import file_hash
    result = {}
    for path in base.rglob("*"):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("不能复制链接目录或文件 " + str(path))
        if path.is_file():
            result[path.relative_to(base).as_posix()] = file_hash(str(path))
    return result


class Workspace:
    def __init__(self, root, spec):
        self.home = Path(root).expanduser().resolve()
        self.config = self.home / "config"
        self.state = self.home / "state"
        if not isinstance(spec, dict) or spec.get("schema") != 1:
            raise ValueError("node.yaml 需要 schema: 1")
        self.node = spec.get("id")
        self.level = spec.get("level")
        if not isinstance(self.node, str) or not ID.fullmatch(self.node):
            raise ValueError("节点 ID 无效")
        if type(self.level) is not int or self.level < 1:
            raise ValueError("节点层级必须为正整数")
        self.spec = spec
        self.identity = _attributes(spec.get("identity", spec.get("node_attributes", {})))
        raw_cascade = spec.get("cascade", {})
        if not isinstance(raw_cascade, dict):
            raise ValueError("cascade must be an object")
        self.cascade = dict(raw_cascade)
        streams = self.cascade.get("streams")
        self.streams_configured = streams is not None
        if streams is not None:
            if not isinstance(streams, dict):
                raise ValueError("cascade.streams must be an object")
            mode = streams.get("mode")
            if mode is not None and not isinstance(mode, str):
                raise ValueError("cascade.streams.mode must be a string")
            aliases = {"push": "upstream"}
            mode = aliases.get(mode, mode)
            if mode is None:
                has_up = streams.get("upstream", streams.get("up")) is not None
                has_down = bool(streams.get("downstream", streams.get("down", [])))
                mode = ("bidirectional" if has_up and has_down else
                        "upstream" if has_up else "downstream" if has_down else "disabled")
            if mode not in ("disabled", "upstream", "downstream", "bidirectional"):
                raise ValueError("cascade.streams.mode must be disabled, upstream, downstream or bidirectional")
            if ("upstream" in streams and "up" in streams
                    and streams["upstream"] != streams["up"]):
                raise ValueError("configure only one of cascade.streams.upstream and up")
            if ("downstream" in streams and "down" in streams
                    and streams["downstream"] != streams["down"]):
                raise ValueError("configure only one of cascade.streams.downstream and down")
            if ("listen" in streams and "listen" in self.cascade
                    and streams["listen"] != self.cascade["listen"]):
                raise ValueError("cascade.streams.listen conflicts with cascade.listen")
            upstream = streams.get("upstream", streams.get("up"))
            downstream_key = "downstream" if "downstream" in streams else "down"
            downstream = streams.get(downstream_key, [])
            if upstream is not None and not isinstance(upstream, dict):
                raise ValueError("cascade.streams.upstream must be an object")
            if not isinstance(downstream, list):
                raise ValueError("cascade.streams.downstream must be a list")
            if upstream is not None:
                self._validate_peer(upstream, upstream=True)
            seen = set()
            normalized = {}
            for item in downstream:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    raise ValueError("every cascade.streams.downstream item needs an id")
                child_id = item["id"]
                if child_id in seen:
                    raise ValueError("duplicate downstream id: " + child_id)
                seen.add(child_id)
                self._validate_peer(item, upstream=False)
                normalized[child_id] = {k: v for k, v in item.items() if k != "id"}
            if "parent" in self.cascade:
                if upstream is None:
                    raise ValueError("configure the link only once in streams.upstream")
                if self.cascade["parent"] != upstream:
                    raise ValueError("streams.upstream conflicts with parent")
            if "children" in self.cascade:
                legacy_children = self.cascade["children"]
                if legacy_children != normalized:
                    raise ValueError("configure the child links only once in streams.downstream")
            if upstream is None:
                self.cascade.pop("parent", None)
            else:
                self.cascade["parent"] = upstream
            self.cascade["children"] = normalized
            if "listen" in streams:
                self.cascade["listen"] = streams["listen"]
            if mode in ("upstream", "bidirectional") and upstream is None:
                raise ValueError("stream mode requires an upstream peer")
            if mode in ("downstream", "bidirectional") and not normalized:
                raise ValueError("stream mode requires at least one downstream peer")
            if mode in ("downstream", "bidirectional") and "listen" not in self.cascade and "listen" not in streams:
                raise ValueError("downstream stream requires cascade.listen")
            self.cascade["stream_mode"] = mode
        if "listen" in self.cascade:
            listen = self.cascade["listen"]
            if (not isinstance(listen, dict) or not isinstance(listen.get("host", ""), str)
                    or not listen.get("host", "127.0.0.1")
                    or type(listen.get("port", 8443)) is not int
                    or not 0 <= listen.get("port", 8443) <= 65535
                    or any(not isinstance(listen.get(k, ""), str) for k in ("cert", "key"))):
                raise ValueError("级联监听地址或证书配置无效")
        if type(self.cascade.get("share_catalog", False)) is not bool:
            raise ValueError("share_catalog 必须为布尔值")
        self.children = self.cascade.get("children", {})
        if not isinstance(self.children, dict):
            raise ValueError("children 应按节点 ID 配置")
        for name, item in self.children.items():
            if (not isinstance(name, str) or not ID.fullmatch(name) or name == self.node
                    or not isinstance(item, dict) or type(item.get("required", True)) is not bool
                    or type(item.get("level")) is not int or item["level"] <= self.level):
                raise ValueError("下级节点身份或层级无效")
            self._validate_peer(dict(item, id=name), upstream=False, check_level=False)
        parent = self.cascade.get("parent")
        if parent is not None and (not isinstance(parent, dict) or self.level == 1
                or not isinstance(parent.get("id"), str) or not ID.fullmatch(parent["id"])
                or not isinstance(parent.get("endpoint"), str)
                or not isinstance(parent.get("ca", ""), str)
                or parent["id"] in self.children or parent["id"] == self.node):
            raise ValueError("上级节点配置无效")
        if parent is not None:
            self._validate_peer(parent, upstream=True)
        self.upstream = parent
        self.downstream = self.children
        legacy_mode = ("bidirectional" if parent and self.children else
                       "upstream" if parent else "downstream" if self.children else "disabled")
        self.stream_mode = self.cascade.get("stream_mode", legacy_mode)
        if self.stream_mode == "push":
            self.stream_mode = "upstream"
        if self.stream_mode not in ("disabled", "upstream", "downstream", "bidirectional"):
            raise ValueError("stream_mode must be disabled, upstream, downstream or bidirectional")
        for k, default in (("interval_sec", 5), ("stale_after_sec", 30), ("timeout_sec", 5)):
            v = self.cascade.get(k, default)
            if type(v) not in (int, float) or not 0.1 <= v <= 86400:
                raise ValueError(k + " 超出范围")
        self.allowed = self.cascade.get("allow_instances", [])
        if not isinstance(self.allowed, list) or not all(isinstance(x, str) and x for x in self.allowed):
            raise ValueError("allow_instances 需要实例 ID 列表")
        self.probe_allowed = self.cascade.get("allow_probe_instances", self.allowed)
        if not isinstance(self.probe_allowed, list) or not all(
                isinstance(x, str) and x for x in self.probe_allowed):
            raise ValueError("allow_probe_instances 需要实例 ID 列表")
        if type(spec.get("execute", False)) is not bool:
            raise ValueError("execute 必须为布尔值")

    @classmethod
    def init(cls, home, node_id, level=1):
        ws = cls(home, dict(schema=1, id=node_id, level=level, identity={}, execute=False,
                            cascade=dict(interval_sec=5, stale_after_sec=30, children={})))
        if ws.home.exists() and any(ws.home.iterdir()):
            raise ValueError("请选择新的目录或空目录")
        ws.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        for folder in DIRS:
            (ws.home / folder).mkdir(parents=True, exist_ok=True)
        with (ws.home / "node.yaml").open("x", encoding="utf8") as stream:
            yaml.safe_dump(ws.spec, stream, sort_keys=False)
        with ws.framework():
            pass
        return ws

    def _validate_peer(self, peer, *, upstream, check_level=True):
        """Validate one link while leaving transport and OTA semantics replaceable."""
        if not isinstance(peer, dict):
            raise ValueError("cascade link must be an object")
        node_id = peer.get("id")
        if not isinstance(node_id, str) or not ID.fullmatch(node_id) or node_id == self.node:
            raise ValueError("cascade link id is invalid")
        if upstream:
            if check_level and self.level == 1:
                raise ValueError("a level-1 node cannot configure upstream")
            if not isinstance(peer.get("endpoint"), str) or not peer["endpoint"].strip():
                raise ValueError("upstream.endpoint must be a non-empty string")
            level = peer.get("level")
            if level is not None and (type(level) is not int or level >= self.level or level < 1):
                raise ValueError("upstream.level must be lower than the current level")
        else:
            level = peer.get("level")
            if check_level and (type(level) is not int or level <= self.level):
                raise ValueError("downstream.level must be higher than the current level")
        for key in ("token_env", "ca", "endpoint"):
            value = peer.get(key)
            if value is not None and not isinstance(value, str):
                raise ValueError("cascade link %s must be a string" % key)
        if type(peer.get("required", True)) is not bool:
            raise ValueError("downstream.required must be boolean")

    @classmethod
    def open(cls, home):
        path = Path(home).expanduser().resolve()
        try:
            spec = yaml.safe_load((path / "node.yaml").read_text(encoding="utf-8-sig"))
        except yaml.YAMLError as exc:
            raise ValueError("node.yaml 格式错误") from exc
        ws = cls(path, spec)
        if not ws.config.is_dir() or not (ws.state / "ota.db").is_file():
            raise ValueError("工作空间缺少配置目录或运行库，请检查路径或恢复备份")
        return ws

    def attach(self, fw):
        if (fw.node_id, fw.level) != (self.node, self.level):
            raise ValueError("运行时与工作空间节点身份不符")
        with fw.store.transaction():
            db = fw.store.conn
            row = db.execute("SELECT node,level FROM node_identity WHERE slot=1").fetchone()
            if row is None:
                db.execute("INSERT INTO node_identity VALUES(1,?,?)", (self.node, self.level))
            elif tuple(row) != (self.node, self.level):
                raise ValueError("node.yaml 与运行库节点身份不符")
        # serve and WebState can attach a separately constructed framework.
        # Keep explicit runtime attributes, otherwise use the same identity as framework().
        if not fw.node_attributes:
            fw.node_attributes = dict(self.identity)
        fw.workspace = self
        return fw

    def framework(self, **options):
        options.setdefault("stale_after", self.cascade.get("stale_after_sec", 30))
        options.setdefault("node_attributes", self.identity)
        fw = make_framework(self.level, self.node, state_root=str(self.state), **options)
        try:
            return self.attach(fw)
        except Exception:
            fw.close()
            raise

    def runtime(self, run, tid, inst, directory):
        root = self.home
        work = root / "work" / component(run.run_id) / component(tid)
        dirs = dict(work_dir=work, temp_dir=work / "temp", output_dir=work / "output",
                    checkpoint_dir=work / "checkpoint", log_dir=root / "logs" / component(run.run_id),
                    data_dir=root / "data" / component(inst.instance_id))
        for path in dirs.values():
            if root not in path.resolve().parents:
                raise ValueError("工作目录超出工作空间")
            path.mkdir(parents=True, exist_ok=True)
        dirs.update(workspace=root, program_dir=Path(directory).resolve() if directory else "",
                    artifact_dir=self.config / "archives" / component(inst.target_version_ptr.version_set)
                    / component(run.target_version))
        return {name: str(path) for name, path in dirs.items()}

    def daemon_status(self, fw):
        """Last observed scheduling round, independent of node.yaml and Web settings."""
        with fw.store.transaction(read_only=True):
            row = fw.store.conn.execute("SELECT * FROM daemon_heartbeat WHERE slot=1").fetchone()
        if not row:
            return dict(status="UNKNOWN", observed=None, executor=None)
        status = row["status"]
        age = fw.clock() - row["observed"]
        if status != "STOPPED" and not 0 <= age <= max(30, row["interval_sec"] * 3):
            status = "STALE"
        return dict(status=status, observed=row["observed"], executor=bool(row["executor"]))

    def inspect(self, fw, check=False):
        from .campaign import campaigns
        usage = shutil.disk_usage(self.home)
        states = fw.child_statuses()
        nodes = []
        for name, child in self.children.items():
            meta = states.get(name)
            health = "MISSING" if not meta or meta.get("missing") else "STALE" if meta["stale"] else "ONLINE"
            nodes.append(dict(id=name, level=child["level"], required=child.get("required", True),
                              health=health, last_seen=meta["last_seen"] if health != "MISSING" else None))
        with fw.store.transaction(read_only=True):
            db = fw.store.conn
            result = dict(home=str(self.home), node=self.node, level=self.level,
                          identity=self.identity, stream_mode=self.stream_mode,
                          upstream=(self.upstream or {}).get("id"),
                          parent=(self.cascade.get("parent") or {}).get("id"), children=nodes,
                          free_bytes=usage.free, total_bytes=usage.total,
                          execute=self.spec.get("execute", False), runtime=self.daemon_status(fw),
                          pending=db.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0],
                          campaigns=campaigns(fw))
            result["unmatched_count"] = db.execute("SELECT COUNT(*) FROM unmatched_receipts").fetchone()[0]
            result["unmatched"] = [
                dict(json.loads(row["data"]), child=row["child"], observed=row["observed"], reason=row["reason"])
                for row in db.execute("SELECT * FROM unmatched_receipts ORDER BY observed DESC LIMIT 20")]
            if check:
                result["sqlite"] = db.execute("PRAGMA integrity_check").fetchone()[0]
                result["audit"] = fw.audit.verify_all()
                result["missing_programs"] = [i.instance_id for i in fw.store.list_instances()
                    if i.script_ref.script_dir and not Path(i.script_ref.script_dir).is_dir()]
                result["ok"] = (result["sqlite"] == "ok" and result["audit"]["ok"]
                                and not result["missing_programs"])
        return result

    def clean(self, days=7, apply=False):
        if type(days) is not int or days < 0:
            raise ValueError("保留天数不能为负数")
        paths = []
        with self.framework() as fw, fw.store.transaction():
            held = {h["run_id"] for h in fw.store.holds()}
            for run in fw.store.list_runs():
                path = self.home / "work" / component(run.run_id)
                if not run.closed or run.status.value != "SUCCESS" or run.run_id in held:
                    continue
                if (not path.is_dir() or path.resolve() != path or
                        any(p.is_symlink() or getattr(p, "is_junction", lambda: False)()
                            for p in path.rglob("*"))):
                    continue
                latest = max([path.stat().st_mtime] + [p.stat().st_mtime for p in path.rglob("*")]
                             + [t.updated_at for t in run.tasks])
                if latest <= time.time() - days * 86400:
                    paths.append(str(path))
                    if apply:
                        shutil.rmtree(path)
        return dict(applied=apply, paths=paths)

    def backup(self, destination):
        """Offline snapshot of a quiescent workspace, published only after verification."""
        target = Path(destination).resolve()
        if target.exists() or self.home in target.parents:
            raise ValueError("备份目标必须为工作空间外的新目录")
        with self.framework() as fw:
            if not self.inspect(fw, check=True)["ok"]:
                raise ValueError("工作空间检查未通过")
        target.parent.mkdir(parents=True, exist_ok=True)
        before = _hashes(self.home)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp) / "snapshot"
            copy = stage / "home"
            shutil.copytree(self.home, copy)
            if before != _hashes(copy) or before != _hashes(self.home):
                raise ValueError("备份期间工作空间有变动，请停止所有写入后重试")
            (stage / "index.json").write_text(json.dumps(dict(source=str(self.home), files=before)),
                                              encoding="utf8")
            stage.rename(target)
        return dict(backup=str(target), files=len(before))

    @classmethod
    def restore(cls, source, destination):
        src = Path(source).resolve()
        dst = Path(destination).resolve()
        if dst.exists() or src in dst.parents:
            raise ValueError("只能恢复到备份目录之外的新目录")
        index = json.loads((src / "index.json").read_text(encoding="utf8"))
        if (src / "home").is_symlink() or _hashes(src / "home") != index["files"]:
            raise ValueError("备份摘要不符")
        dst.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
            stage = Path(tmp) / "home"
            shutil.copytree(src / "home", stage)
            if _hashes(stage) != index["files"]:
                raise ValueError("恢复副本摘要不符")
            ws = cls.open(stage)
            with ws.framework() as fw:
                with fw.store.transaction():
                    from .campaign import mark_for_recovery
                    fw.store.conn.execute("DELETE FROM daemon_heartbeat")
                    mark_for_recovery(fw)
                    for inst in fw.store.list_instances():
                        value = inst.script_ref.script_dir
                        if value and Path(value).is_relative_to(index["source"]):
                            inst.script_ref.script_dir = str(dst / Path(value).relative_to(index["source"]))
                            fw.store.save_instance(inst)
                if fw.store.conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or not fw.audit.verify_all()["ok"]:
                    raise ValueError("恢复副本运行库或审计链校验失败")
            stage.rename(dst)
        return cls.open(dst)
