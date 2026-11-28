# 旧机制代码选段

本文件是尚未接入的 legacy 设计参考，保留原机制片段。当前桌面应用仍由 DND 引擎和正式事件维护机械状态；此文件不注册动作、路由或运行方法。

以下片段只保存定义和数据流，未附带 CLI、抽取子进程、provider 路由、默认账本或认证配置。引用的变量/函数在原实现中有外围依赖，不能作为自包含程序执行。

## 集、命中与字段形状

```python
JI_TO_TYPE = {"满集": "战斗", "灰集": "选择", "空集": "信息"}
JIAO = {
    "HOLY_CUP":     {"hit": "圣杯命中", "mult": 1.0, "attitude": "友好", "verdict": "圣杯成功"},
    "LAUGHING_CUP": {"hit": "笑杯擦中", "mult": 0.5, "attitude": "中立", "verdict": "笑杯部分"},
    "YIN_CUP":      {"hit": "阴杯落空", "mult": 0.0, "attitude": "敌意", "verdict": "阴杯失败"},
}

def _schema(*fields):
    return {"type": "object",
            "properties": {name: {"type": "string"} for name in fields},
            "required": list(fields), "additionalProperties": False}


COMBAT_SCHEMA = _schema("效果", "这一下", "破绽")
ENCOUNTER_SCHEMA = _schema("基调", "是什么", "钩子")
```

## 包正文与符号存档分别返回

```python
    fold = f"茭杯:{jiao['label']} · 星骰:{astro} · dnd:{die}={roll['total']}"
    return {"ok": True, "type": "combat", "packet_text": text, "symbols_fold": fold,
            "raw": {"jiaobei": jiao, "astro": astro, "dice": roll},
            "provider": r.get("_provider", "local"), "model": r.get("_model", ""),
            "request_id": r.get("_provider_request_id")}
    return {"ok": True, "type": "encounter", "kind": kind,
            "packet_text": mk(locked, content, gm_extra), "symbols_fold": fold, "raw": raw,
            "provider": r.get("_provider", "local"), "model": r.get("_model", ""),
            "request_id": r.get("_provider_request_id")}
```

## 物品匹配与差异提案

```python
def _match(name, current):
    gn = L._item_norm(name)
    for n in current:
        nn = L._item_norm(n)
        if nn == gn or (len(gn) >= 2 and (gn in nn or nn in gn)) \
           or (len(L._stem(gn)) >= 2 and L._stem(gn) == L._stem(nn)):
            return n
        if any(k and k.lower() in gn.lower() for k in (current[n].get("match") or [])):
            return n
    return None

_FIELDS = ("qty", "cat", "status", "note", "desc")

def diff_to_pending(proposed, current=None):
    current = current if current is not None else L.load().get("items", {})
    out, base = [], int(time.time() * 1000) % 1000000
    for i, p in enumerate(proposed):
        name = (p.get("name") or "").strip()
        if not name:
            continue
        new = {k: p[k] for k in _FIELDS if p.get(k) not in (None, "")}
        src, hit, pid = p.get("source", ""), _match(name, current), f"p{base + i}"
        if p.get("gone") and hit:
            out.append({"id": pid, "type": "retire", "name": hit,
                        "old": {"status": current[hit].get("status")},
                        "new": {"status": "耗尽"}, "source": src})
        elif hit is None:
            out.append({"id": pid, "type": "add", "name": name, "old": None, "new": new, "source": src})
        else:
            old = current[hit]
            changed = {k: v for k, v in new.items() if str(old.get(k, "")) != str(v)}
            if changed:
                out.append({"id": pid, "type": "update", "name": hit,
                            "old": {k: old.get(k) for k in changed}, "new": changed, "source": src})
    return out
```
