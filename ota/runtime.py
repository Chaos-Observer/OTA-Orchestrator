"""Construct a file-backed runtime without starting a CLI, web server or worker."""
import os

from .auditor import AuditLog
from .engine import Framework
from .storage import Store

STATE_ROOT = ".ota-state"


def make_framework(level: int = 1, node_id: str = "",
                   stale_after: float = 0.0, state_root: str = "",
                   audit_rotate_mb: float = 0,
                   audit_rotate_events: int = 0,
                   node_attributes=None) -> Framework:
    """构造框架实例。

    `audit_rotate_mb` / `audit_rotate_events` 都为 0 表示审计不轮转，与 v2.11
    完全一致；只有常驻的 serve 默认打开（见 --audit-rotate-mb）。
    """
    root = state_root or STATE_ROOT
    os.makedirs(root, exist_ok=True)
    store = Store(os.path.join(root, "ota.db"))
    audit = AuditLog(
        os.path.join(root, "audit.wal"),
        max_bytes=int(audit_rotate_mb * 1024 * 1024) if audit_rotate_mb else 0,
        max_events=int(audit_rotate_events or 0))
    return Framework(level, store, audit, node_id=node_id, stale_after=stale_after,
                     node_attributes=node_attributes)
