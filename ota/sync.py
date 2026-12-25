"""Optional core-only cascade service. Children initiate every exchange."""
import hmac
import http.client
import json
import logging
import os
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .campaign import acknowledge, exchange, resend_receipts, submit, updates

MAX_BODY = 1024 * 1024
LOCAL = ("127.0.0.1", "localhost", "::1")
LOG = logging.getLogger(__name__)


def _token(peer):
    name = peer.get("token_env")
    token = os.environ.get(name, "") if isinstance(name, str) else ""
    if not token or not token.isascii() or not token.isprintable() or token.strip() != token:
        raise ValueError("级联节点需配置独立的 token_env 环境变量")
    return token


def _bounded_reply(reply):
    """Keep cascade replies within the shared transport frame size.

    Probe results use their own acknowledgement cursor and are replayable.
    Campaign requests and reconciliation queries are durable too, so they can
    be regenerated on the next heartbeat if an optional part has to be deferred.
    """
    def size():
        return len(json.dumps(reply).encode("utf8"))

    for field in (None, "probe_requests", "probe_acks", "queries", "requests"):
        if size() <= MAX_BODY:
            return reply
        if field is None:
            continue
        if field in ("probe_requests", "probe_acks", "requests"):
            reply[field] = []
        else:
            reply.pop(field, None)
    if size() > MAX_BODY:
        raise ValueError("cascade reply exceeds the transport limit")
    return reply


def _accept(fw, body, authorization, keys):
    if not isinstance(body, dict) or not isinstance(body.get("frame"), dict):
        raise ValueError("缺少快照")
    frame = body["frame"]
    node = frame.get("node_id")
    if (not isinstance(node, str) or node not in keys or
            not hmac.compare_digest(authorization.encode(), ("Bearer " + keys[node]).encode())):
        raise PermissionError("节点未认证")
    if (body.get("parent") != fw.node_id or frame.get("level") != fw.workspace.children[node]["level"]):
        raise ValueError("上报关系不符")
    from .cascade_probe import accept_results, pending_requests
    with fw.store.transaction():
        ack = fw.receive_report(frame)
        pending, queries, probe_acks = [], {}, []
        if ack["accepted"]:
            from .catalog import receive
            receive(fw, node, body.get("catalog", []))
            pending = exchange(fw, node, body.get("updates", []), body.get("checks") is True,
                               queries if body.get("lookup") is True else None, frame["sequence"])
            probe_acks = accept_results(fw, node, body.get("probe_results", []))
    reply = dict(parent=fw.node_id, ack=ack, requests=pending, probe_acks=probe_acks,
                 probe_requests=pending_requests(fw, node))
    if queries:
        reply["queries"] = queries
    return _bounded_reply(reply)


def _server(fw, cfg):
    keys = {node: _token(peer) for node, peer in fw.workspace.children.items()}
    if len(set(keys.values())) != len(keys):
        raise ValueError("直属节点令牌不能重复")
    addr = cfg.get("host", "127.0.0.1")
    context = None
    if cfg.get("cert") or cfg.get("key"):
        if not cfg.get("cert") or not cfg.get("key"):
            raise ValueError("需要证书及私钥")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(fw.workspace.home / cfg["cert"], fw.workspace.home / cfg["key"])
    elif addr not in LOCAL:
        raise ValueError("跨机级联监听需要 TLS")

    class Server(ThreadingHTTPServer):
        daemon_threads = False

        def get_request(self):
            conn, peer = self.socket.accept()
            conn.settimeout(5)
            if context:
                conn = context.wrap_socket(conn, server_side=True, do_handshake_on_connect=False)
            return conn, peer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/v1/sync":
                return self.send_error(404)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_BODY:
                    return self.send_error(413)
                result = _accept(fw, json.loads(self.rfile.read(size)),
                                 self.headers.get("Authorization", ""), keys)
            except PermissionError:
                return self.send_error(401)
            except (ValueError, TypeError, RecursionError):
                return self.send_error(400)
            data = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

    return Server((addr, cfg.get("port", 8443)), Handler)


class CascadeRuntime:
    """Durable requests and replies, with a single replaceable status slot per parent."""
    def __init__(self, fw):
        self.fw = fw
        self.ws = fw.workspace
        self.cfg = self.ws.cascade
        self.parent = self.cfg.get("parent")
        self.server = self.worker = self.listener = None
        self.stop = threading.Event()
        self.interval = self.cfg.get("interval_sec", 5)
        self.disabled = (getattr(self.ws, "streams_configured", False)
                         and self.ws.stream_mode == "disabled")
        if self.disabled:
            return
        if self.parent and (not getattr(self.ws, "streams_configured", False)
                            or self.ws.stream_mode in ("upstream", "bidirectional")):
            self.token = _token(self.parent)
            self.url = urlsplit(self.parent.get("endpoint", ""))
            if (not self.url.hostname or self.url.username or self.url.path not in ("", "/")
                    or self.url.query or self.url.fragment or self.url.scheme not in ("https", "http")):
                raise ValueError("上级 endpoint 需要 https://host:port")
            self.port = self.url.port
            self.context = None
            if self.url.scheme == "https":
                ca = self.parent.get("ca")
                self.context = ssl.create_default_context(cafile=self.ws.home / ca if ca else None)
            elif self.url.hostname not in LOCAL:
                raise ValueError("跨机上报需要 HTTPS")
            validate_downstream = (
                not getattr(self.ws, "streams_configured", False)
                or self.ws.stream_mode in ("downstream", "bidirectional")
            )
            if (validate_downstream and
                    any(_token(c) == self.token for c in self.ws.children.values())):
                raise ValueError("下级节点链路要使用不同令牌")

    def _post(self, payload):
        args = (self.url.hostname, self.port)
        timeout = self.cfg.get("timeout_sec", 5)
        conn = (http.client.HTTPSConnection(*args, timeout=timeout, context=self.context)
                if self.context else http.client.HTTPConnection(*args, timeout=timeout))
        try:
            conn.request("POST", "/v1/sync", json.dumps(payload).encode(),
                         {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
            r = conn.getresponse()
            if r.status != 200:
                raise ValueError("上级 HTTP %d" % r.status)
            body = r.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                raise ValueError("上级回复过大")
            return json.loads(body)
        finally:
            conn.close()

    def step(self):
        explicit = getattr(self.ws, "streams_configured", False)
        mode = getattr(self.ws, "stream_mode", "push" if self.parent else "disabled")
        if explicit and mode not in ("upstream", "bidirectional"):
            return dict(disabled=True, reason="upstream_not_enabled",
                        node_id=self.fw.node_id, stream_mode=mode)
        if not self.parent:
            return
        fw = self.fw
        target = self.parent["id"]
        with fw.store.transaction():
            frame = fw.cascade_report()
            from .cascade_probe import outgoing_results
            payload = dict(parent=target, frame=frame, updates=updates(fw), checks=True, lookup=True,
                           probe_results=outgoing_results(fw))
            if self.cfg.get("share_catalog") is True:
                from .catalog import export
                payload["catalog"] = export(fw)
            if len(json.dumps(payload)) > MAX_BODY:
                payload.pop("catalog", None)
            if len(json.dumps(payload)) > MAX_BODY:
                payload["probe_results"] = []
            if len(json.dumps(payload)) > MAX_BODY:
                raise ValueError("ordinary cascade heartbeat exceeds the transport limit")
            fw.store.conn.execute("INSERT OR REPLACE INTO sync_pending VALUES(?,?,?)",
                                  (target, frame["sequence"], json.dumps(payload)))
        # No database locks while awaiting the network. Reconnect sends the newest
        # snapshot, never a delayed heartbeat. Replies remain dirty until ACK.
        reply = self._post(payload)
        ack = reply.get("ack", {})
        if (reply.get("parent") != target or ack.get("node_id") != fw.node_id
                or ack.get("sequence") != frame["sequence"] or ack.get("accepted") is not True):
            raise ValueError("上级未接收当前报告，请检查节点身份或序号")
        for request in reply["requests"]:
            if not isinstance(request, dict) or set(request) - {"check"} != {
                    "uid", "group", "instance", "version", "expires", "route"}:
                raise ValueError("升级请求字段无效")
            submit(fw, source=target, **request)
        from .cascade_probe import accept_acks, accept_requests
        accept_acks(fw, target, reply.get("probe_acks", []))
        accept_requests(fw, reply.get("probe_requests", []), target, actor="cascade")
        with fw.store.transaction():
            acknowledge(fw, payload["updates"])
            resend_receipts(fw, target, reply.get("queries", {}))
            fw.store.conn.execute("DELETE FROM sync_pending WHERE parent=? AND seq=?",
                                  (target, frame["sequence"]))
        return ack

    def _loop(self):
        failures = 0
        while not self.stop.is_set():
            try:
                self.step()
                if failures:
                    LOG.warning("级联上报已恢复")
                failures = 0
            except Exception as exc:
                failures += 1
                if failures == 1 or failures % 10 == 0:
                    LOG.warning("级联上报失败，将自动重试 (%s)", exc)
            self.stop.wait(min(self.interval * (2 ** min(failures, 4)), max(30, self.interval)))

    def __enter__(self):
        mode = getattr(self.ws, "stream_mode", "push" if self.parent else "disabled")
        explicit = getattr(self.ws, "streams_configured", False)
        needs_upstream = mode in ("upstream", "bidirectional")
        needs_downstream = mode in ("downstream", "bidirectional")
        # New stream declarations are authoritative. Legacy parent/listen fields
        # retain their previous behavior when no streams block is present.
        if (not explicit or needs_downstream) and "listen" in self.cfg:
            self.server = _server(self.fw, self.cfg["listen"])
            self.listener = threading.Thread(target=self.server.serve_forever, args=(0.1,), daemon=True)
            self.listener.start()
            print("[cascade] listening", self.server.server_address, flush=True)
        if (not explicit or needs_upstream) and self.parent:
            self.worker = threading.Thread(target=self._loop, daemon=True)
            self.worker.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.listener.join()
        if self.worker:
            self.worker.join()
