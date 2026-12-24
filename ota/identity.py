"""Portable, bounded node identity attributes shared by config and reports."""
import math
import re

KEY = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
MAX_ATTRIBUTES = 64
MAX_VALUE_LENGTH = 256


def normalize_node_attributes(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > MAX_ATTRIBUTES:
        raise ValueError("identity must be an object with at most 64 attributes")
    out = {}
    for key, item in value.items():
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError("identity key is invalid")
        if isinstance(item, str):
            if len(item) > MAX_VALUE_LENGTH:
                raise ValueError("identity string values must be at most 256 characters")
        elif type(item) in (int, bool):
            pass
        elif type(item) is float and math.isfinite(item):
            pass
        else:
            raise ValueError("identity values must be strings, finite numbers or booleans")
        out[key] = item
    return out
