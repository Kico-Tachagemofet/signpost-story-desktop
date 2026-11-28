# 物品提案、复核与采用

本文件是尚未接入的 legacy 设计参考，保留原机制片段。当前桌面应用仍由 DND 引擎和正式事件维护机械状态；此文件不注册动作、路由或运行方法。

来源：旧物品账本抽取层。保留物品抽取字段、待审、可编辑采用、拒绝反馈与 note/desc 的区别。采集、提案与正式采用分开；实际聊天、物品来历、待审库和反馈库未附带。

## 原字段提示

```python
SCHEMA_HINT = ('[{"name":"物品名(同物沿用账本现有名)","qty":整数或null,'
               '"cat":"消耗品/法器/圣化物/材料/任务/杂项 等","status":"在手|存疑",'
               '"note":"GM 实时状态(短)","desc":"功能/出处(馆藏·长期不变)",'
               '"source":"来自哪源","gone":false}]')
```

【硬规则】
1. 只要物品。台词/吐槽/心理描写/环境/数值血条 一律不是物品, 不要抽。
2. 圣化物: 名字在【】里, 来自「圣化产出」段, desc 写它的功用, cat=圣化物。
3. 同一件东西**沿用账本里已有的名字**(见【当前账本】), 别换名开新条。
4. qty 用整数, 不确定填 null。status 默认「在手」; 拿不准填「存疑」。
5. gone=true **只在**来源明确说它被用尽/耗光/消失时给; 单纯没提到 ≠ gone(留空别动)。
6. note=此刻状态(短), desc=功能/出处(长期不变的馆藏描述)。
7. 严格只输出一个 JSON 数组, 别带解释、别带 markdown 围栏。格式: {SCHEMA_HINT}

## 待审与采用的原代码片段

代码中的 `L`、load/save 函数是未附带的旧账本接口，片段有写入语义，供设计阅读，不是运行入口。

```python
def rebuild_pending(proposed):
    """抽取一轮 → 覆盖式重建待审区(账本没变=未审条目会被等价重提, 不丢不留陈尸)。"""
    pend = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "items": diff_to_pending(proposed)}
    save_pending(pend)
    return pend


# ── apply / reject: 批准(可带编辑)落账本 · 拒绝(可带反馈) ──
def apply_change(pid, edit=None):
    pend = load_pending()
    ch = next((c for c in pend["items"] if c["id"] == pid), None)
    if not ch:
        return {"ok": False, "error": f"待审区没有 {pid}"}
    data = L.load()
    items = data.setdefault("items", {})
    new = dict(ch.get("new") or {})
    if edit:
        new.update(edit)
    name = ch["name"]
    if ch["type"] == "add":
        items[name] = {"qty": new.get("qty"), "cat": new.get("cat", "待归类"),
                       "note": new.get("note", ""), "desc": new.get("desc", ""),
                       "status": new.get("status", "在手")}
    else:   # update / retire
        items.setdefault(name, {}).update({k: v for k, v in new.items() if k in _FIELDS})
    L.save(data)
    pend["items"] = [c for c in pend["items"] if c["id"] != pid]
    save_pending(pend)
    return {"ok": True, "applied": ch["type"], "name": name, "item": items.get(name)}

def reject_change(pid, comment=""):
    pend = load_pending()
    ch = next((c for c in pend["items"] if c["id"] == pid), None)
    if not ch:
        return {"ok": False, "error": f"待审区没有 {pid}"}
    if comment:
        add_correction(ch["name"], ch.get("new"), comment, "拒绝")
    pend["items"] = [c for c in pend["items"] if c["id"] != pid]
    save_pending(pend)
    return {"ok": True, "rejected": ch["name"], "comment_logged": bool(comment)}
```

结构化数量、持有人、触发、消耗、到期与当前 DND 库存的接缝仍待实现；旧施作日志 result 与旧物品采集 stdout 字段也有历史差别。
