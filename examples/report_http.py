"""Send one subtree snapshot to a parent. Schedule this separately from script execution."""
import argparse
import http.client
import json
import os
import sys
from urllib.parse import urlsplit

from ota import make_framework


def post(parent, frame, token="", timeout=5):
    url = urlsplit(parent)
    if (not url.hostname or url.username is not None or url.path not in ("", "/")
            or url.query or url.fragment):
        raise ValueError("上级地址应为 https://host[:port]")
    if url.scheme == "https":
        connection = http.client.HTTPSConnection
    elif url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"):
        connection = http.client.HTTPConnection
    else:
        raise ValueError("跨机传输请使用 HTTPS")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    client = connection(url.hostname, url.port, timeout=timeout)
    try:
        client.request("POST", "/api/ota/cascade", json.dumps(frame).encode(), headers)
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("上级接收失败 HTTP %d" % response.status)
        body = json.loads(response.read(65536))
    finally:
        client.close()
    ack = body.get("data") if isinstance(body, dict) and body.get("ok") is True else None
    if (not isinstance(ack, dict) or ack.get("node_id") != frame["node_id"]
            or ack.get("sequence") != frame["sequence"] or type(ack.get("accepted")) is not bool):
        raise ValueError("上级回执与本次报告不匹配")
    return ack


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", required=True, help="上级地址，令牌取自 OTA_PARENT_TOKEN")
    parser.add_argument("--state-root", required=True)
    parser.add_argument("--level", required=True, type=int)
    parser.add_argument("--node", required=True)
    parser.add_argument("--stale-after", type=float, default=0)
    args = parser.parse_args()
    if args.level <= 1 or not args.node.strip():
        parser.error("请指定有效的下级节点 ID 和层级")
    if not os.path.isfile(os.path.join(args.state_root, "ota.db")):
        parser.error("请指向本级已有状态目录")
    try:
        with make_framework(args.level, args.node, stale_after=args.stale_after,
                            state_root=args.state_root) as fw:
            frame = fw.cascade_report()
        ack = post(args.parent, frame, os.environ.get("OTA_PARENT_TOKEN", ""))
        print(json.dumps(ack, ensure_ascii=False))
        return 0 if ack["accepted"] else 1
    except (OSError, ValueError, http.client.HTTPException) as exc:
        print("上报失败", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
