# 进度与压力双时钟

本文件是尚未接入的 legacy 设计参考，保留原机制片段。当前桌面应用仍由 DND 引擎和正式事件维护机械状态；此文件不注册动作、路由或运行方法。

来源：双时钟算法，2026-06-11 版。进度条与逐角色压力分开，钟值取全队最大值；时钟分桶只决定突发打断时机，遭遇类型仍由独立抽取决定。迁入意向默认 **OFF**。原代码的 seed 默认曾为 clock，本轮未迁入或改写该运行入口。

下面保留 CONFIG、分桶、增减、结算、打断及状态行的原算法片段。`L` 是未附带的旧账本接口，`_rng` 是旧真随机对象；包括 `L.save` 的方法具有副作用，代码块供阅读，不作为可启动脚本。

```python
CONFIG = {
    # kind: {clean: 污染Δ, messy: 污染Δ, progress: 进度Δ}
    "deltas": {
        "fight": {"clean": 7,  "messy": 15, "progress": 1.0},
        "event": {"clean": 3,  "messy": 8,  "progress": 0.5},
        "trap":  {"clean": 5,  "messy": 12, "progress": 0.5},
    },
    "time_tick": 5,          # GM 宣告"耗了一段时间"
    "spike_default": 15,     # 神格接触/区域穿越/六爻跳关代价
    "cleanse_default": 10,   # 药物/静室/向导净化
    "oasis": 30,             # 绿洲/篝火
    # (下限, 桶名, 打断率%) —— 桶名对齐 full-rules 既有虚构阈值(60幻觉/85重症)
    "buckets": [(0, "静默", 0), (40, "杂音", 15), (60, "幻觉带", 30), (85, "重症带", 50)],
    "log_cap": 60,
}
def clock_value(data=None):
    """钟值 = 全队污染 max(握得最差的那颗脑子定副本攥多紧)。"""
    d = data or L.load()
    vals = [int(u.get("污染", 0)) for u in d.get("party", {}).values()]
    return max(vals) if vals else 0

def bucket_of(value):
    name, rate = CONFIG["buckets"][0][1], CONFIG["buckets"][0][2]
    for lo, n, r in CONFIG["buckets"]:
        if value >= lo:
            name, rate = n, r
    return name, rate

def _log(d, entry):
    lg = d["dungeon"].setdefault("log", [])
    entry["t"] = __import__("time").strftime("%m-%d %H:%M")
    lg.append(entry)
    del lg[:-CONFIG["log_cap"]]


def _apply_contamination(d, delta, who=None, zone=True):
    """delta>0 时乘 zone_mult; 降不乘(恢复不被区域削弱, v1 简化)。clamp 0-100, 回报 collapsed。"""
    mult = float(d["dungeon"].get("zone_mult", 1.0)) if (zone and delta > 0) else 1.0
    names = who or list(d["party"].keys())
    changed, collapsed = {}, []
    for n in names:
        u = d["party"].get(n)
        if u is None:
            continue
        old = int(u.get("污染", 0))
        new = max(0, min(100, old + round(delta * mult)))
        u["污染"] = new
        changed[n] = f"{old}→{new}"
        if new >= 100:
            collapsed.append(n)
    if collapsed and not d["dungeon"].get("collapsed"):
        d["dungeon"]["collapsed"] = ",".join(collapsed)
    return changed, collapsed

def resolve(kind, clean, who=None):
    if kind not in CONFIG["deltas"]:
        raise ValueError(f"kind 须是 {list(CONFIG['deltas'])}")
    d = L.load()
    cfg = CONFIG["deltas"][kind]
    delta = cfg["clean"] if clean else cfg["messy"]
    changed, collapsed = _apply_contamination(d, delta, who)
    if d["dungeon"].get("active"):
        d["dungeon"]["progress"] = round(d["dungeon"]["progress"] + cfg["progress"], 1)
    _log(d, {"ev": f"resolve:{kind}", "clean": clean, "Δ": delta, "changed": changed})
    L.save(d)
    return {"kind": kind, "clean": clean, "delta": delta, "changed": changed,
            "collapsed": collapsed, "progress": d["dungeon"]["progress"],
            "clock": clock_value(d), "bucket": bucket_of(clock_value(d))[0]}

def adjust(delta, reason="", who=None, zone=None):
    """spike(+) / cleanse(-) 通用。zone 默认: 涨乘区域、降不乘。"""
    d = L.load()
    changed, collapsed = _apply_contamination(d, delta, who, zone=(delta > 0 if zone is None else zone))
    _log(d, {"ev": "spike" if delta > 0 else "cleanse", "Δ": delta,
             "reason": reason, "changed": changed})
    L.save(d)
    return {"delta": delta, "reason": reason, "changed": changed, "collapsed": collapsed,
            "clock": clock_value(d), "bucket": bucket_of(clock_value(d))[0]}

def maybe_interrupt(roll=None):
    """遭遇转场时掷打断。只在 mode=clock & active & 未崩 时合格; 世俗 d100, 非神谕。
    返回 {eligible, triggered?, roll?, rate?, bucket?, clock?}——引擎拿 triggered 决定包里加不加打断行。"""
    if not L.exists():
        return {"eligible": False, "reason": "无账本"}
    d = L.load()
    dg = d["dungeon"]
    if not dg.get("active"):
        return {"eligible": False, "reason": "无激活副本"}
    if dg.get("mode") != "clock":
        return {"eligible": False, "reason": f"mode={dg.get('mode')}"}
    if dg.get("collapsed"):
        return {"eligible": False, "reason": f"意识崩临界({dg['collapsed']})·打断停掷"}
    cv = clock_value(d)
    bucket, rate = bucket_of(cv)
    r = roll if roll is not None else _rng.randint(1, 100)
    trig = r <= rate
    _log(d, {"ev": "interrupt-check", "clock": cv, "bucket": bucket,
             "rate": rate, "roll": r, "triggered": trig})
    L.save(d)
    return {"eligible": True, "triggered": trig, "roll": r, "rate": rate,
            "bucket": bucket, "clock": cv}
def packet_env_line():
    """给 packet_engine 的 环境/污染 行(uid23 词汇·GM 可见)。无激活副本时返回 None 保持占位符。"""
    if not L.exists():
        return None
    d = L.load()
    dg = d["dungeon"]
    if not dg.get("active"):
        return None
    cv = clock_value(d)
    bucket, _ = bucket_of(cv)
    line = f"精神污染 {cv}%（{bucket}） · 探索度 {dg['progress']}/{dg['target']}"
    if bucket in ("幻觉带", "重症带"):
        line += " —— 按此渲染异象色调"
    if dg.get("collapsed"):
        line += f" · ⚠{dg['collapsed']} 意识崩临界"
    return line
```

100 阈值只标记 collapsed 和停止打断，后果仍未定义。未来接入时需与当前引擎的一份状态权威协调。
