"""One persisted profile gate for every runtime spatial judgment."""
from .common import require

LAYERED = "layered_2d.v1"


def layered(state):
    value = (state.get("map_runtime") or {}).get("profile_id")
    require(value in (None, LAYERED), "SPATIAL_PROFILE", "Unknown saved spatial profile")
    return value == LAYERED


def same_layer(a, b):
    return a["layer_id"] == b["layer_id"]


def require_same_layer(state, a, b):
    require(not layered(state) or same_layer(a, b), "LAYER_CONNECTION_REQUIRED", "不同楼层之间请先使用已知连接点；普通移动和效果不能穿层")
