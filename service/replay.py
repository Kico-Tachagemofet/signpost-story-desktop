"""录制回放（棒 6；契约 2 §5.3、契约 3 §7.4、决策 §7"录制回放排在任何新功能之前"）。

一条命令，对一局的录像重跑叙述调用，输出逐拍差异报告（Markdown）。本棒只做**回放模式**：

  events.jsonl（有效视图）→ 每个 call_id 取 model.call_recorded 的 input_packet（原样）
    → PromptBundle(指定提示词目录).render → 指定适配器调用（fake / claude_cli）→ parse_output + Validator（与服务同一套）
    → 与录下的 narration.rendered（或原录制的 raw_output 过校验器的结果）逐字段对比 → 报告

每拍独立：新输出只进报告，不喂给下一拍，也不写回游戏日志。连续模式（把新输出当作下一拍的历史继续跑）
是另一种用途——看"换了模型 / 提示词之后整局会往哪走"——留到后续；两者区别写在 README。

作废连带（record.voided 的 target_ids + cascade）里的调用不进回放；`model.call_recorded` 本身是永久记录，
它所属的 narration.rendered 被作废时，这一拍整体跳过并在报告头部计数。
报告里的场景按输入包 `state_slice.presence.scene_id` 分组（同批事件的信封 scene_id 是提交时刻的新场，棒 4 风险条）。

跑：python -m service.replay <录像路径 | golden/<名>> --adapter fake|claude_cli|anthropic|openai-compatible [--fixtures DIR] [--prompts DIR]
                             [--model NAME] [--config settings.json] [--provider ID] [--beats all|1|1,3|2-3] [--out FILE]
`--adapter claude_cli` / anthropic / openai-compatible 默认只重跑第 1 拍（--beats all 才全跑）；fake 默认全跑。
HTTP 两种（棒 BR）：`--config` 给启动包 `config` 同形的 JSON（providers / roles），`--provider` 选其中一条（省略时取第一条同 kind 的）；
密钥只从环境变量读：变量名 = 那条 provider 的 `key_ref.name`（参数里不出现密钥值）。
"""
import argparse
import copy
import difflib
import json
import os
import re
import sys
import time

from . import config
from .model_layer import (FakeAdapter, ClaudeCliAdapter, AnthropicAdapter, OpenAICompatAdapter, ModelRequest, CancelToken,
                          FIXTURES_DIR, HTTP_ADAPTER_KINDS)
from .narrator import (PromptBundle, Validator, InvalidOutput, parse_output, rendered_sha256, engine_check_pending,
                       sha256_text, REPAIR_HINT, PROMPTS_DIR)

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN_DIR = os.path.join(HERE, "fixtures", "golden")
DEFAULT_OUT_DIR = os.path.join(HERE, ".devdata", "replay")

NARRATION_PURPOSES = ("beat",)                 # 本棒回放拍模式；场模式（scene）录制出现后加进来
COMPARE_FIELDS = ("prose", "stop", "check_proposals", "time_skip_proposal", "encounter_proposal", "action_suggestions", "next_register",
                  "validation")
FIELD_LABELS = {"prose": "正文 prose", "stop": "停住 stop", "check_proposals": "检定提议 check_proposals",
                "time_skip_proposal": "跳时间提议 time_skip_proposal", "encounter_proposal": "遭遇提议 encounter_proposal",
                "action_suggestions": "行动建议 action_suggestions",
                "next_register": "下一拍 next_register", "validation": "校验器 validation"}
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?\n])(?=[^”’」』）)])")      # 句末标点后分句；紧跟的收尾引号归上一句


class ReplayError(Exception):
    """录像找不到、读不出、或没有一拍可回放；CLI 把它变成一句明确的提示与非零退出码。"""


# ══ 录像定位与读取 ══
def resolve_recording(spec):
    """`golden/<名>` / 金录像名 / 目录 / events.jsonl 路径 → events.jsonl 的绝对路径。"""
    cands = []
    s = str(spec).replace("\\", "/")
    if s.startswith("golden/"):
        cands.append(os.path.join(GOLDEN_DIR, s[len("golden/"):], "events.jsonl"))
    cands.append(os.path.join(GOLDEN_DIR, s, "events.jsonl"))
    cands.append(os.path.join(spec, "events.jsonl") if os.path.isdir(spec) else spec)
    for c in cands:
        if os.path.isfile(c):
            return os.path.abspath(c)
    names = sorted(n for n in os.listdir(GOLDEN_DIR) if os.path.isdir(os.path.join(GOLDEN_DIR, n))) if os.path.isdir(GOLDEN_DIR) else []
    raise ReplayError(f"找不到录像：{spec}（可给 events.jsonl 路径、局目录，或金录像名 golden/<名>；现有金录像：{', '.join(names) or '无'}）")


def load_events(path):
    """只读地读一局日志：每行一个事件；末行不完整时略过（录像可能是崩溃后留下的），中间行坏了直接报错。"""
    events = []
    with open(path, "rb") as f:
        lines = [(i, l) for i, l in enumerate(f.read().split(b"\n")) if l.strip()]
    for n, (i, line) in enumerate(lines):
        try:
            e = json.loads(line.decode("utf-8"))
            if not isinstance(e, dict) or "seq" not in e:
                raise ValueError("不是事件")
        except Exception as exc:
            if n == len(lines) - 1:
                break
            raise ReplayError(f"{path} 第 {i + 1} 行解析失败：{exc}") from exc
        events.append(e)
    events.sort(key=lambda e: int(e.get("seq") or 0))
    return events


def effective_view(events, branch_id=None):
    """有效视图（契约 2 §6.1 的单分支版）：按 branch 过滤，剔除 record.voided 指向的事件（含 cascade）。
    返回 (视图, 作废 id 集合)。录像目录里没有 game.json 的分支谱系时，只看一个分支（默认取最后一条事件的分支）。"""
    if branch_id is None:
        branch_id = (events[-1].get("branch_id") if events else None) or "main"
    v = [e for e in events if (e.get("branch_id") or "main") == branch_id]
    voided = set()
    for e in v:
        if e.get("type") == "record.voided":
            p = e.get("payload") or {}
            voided.update(p.get("target_ids") or [])
            voided.update(p.get("cascade") or [])
    return [e for e in v if e.get("event_id") not in voided], voided


def collect_beats(events, branch_id=None):
    """按 call_id 归并每一拍：录制（所有尝试）、校验后的 narration.rendered、触发输入；分出可回放 / 作废跳过 / 缺输入包。"""
    view, voided = effective_view(events, branch_id)
    by_id = {e.get("event_id"): e for e in events}
    voided_calls = {by_id[i].get("call_id") for i in voided if i in by_id and by_id[i].get("call_id")}
    beats, order = {}, []
    for e in view:
        if e.get("type") != "model.call_recorded":
            continue
        p = e.get("payload") or {}
        if p.get("purpose") not in NARRATION_PURPOSES:
            continue
        cid = e.get("call_id") or p.get("call_id")
        if cid not in beats:
            beats[cid] = {"call_id": cid, "beat_id": e.get("beat_id"), "records": [], "rendered": None, "trigger": None}
            order.append(cid)
        beats[cid]["records"].append(e)
    for e in view:
        cid = e.get("call_id")
        if cid in beats and e.get("type") == "narration.rendered":
            beats[cid]["rendered"] = e
    replayable, skipped_voided, skipped_missing = [], [], []
    for ordinal, cid in enumerate(order, 1):
        b = beats[cid]
        last = b["records"][-1]
        pl = last.get("payload") or {}
        b["seq"] = int(last.get("seq") or 0)
        b["record"] = pl
        b["ordinal"] = ordinal                  # 在整局叙述调用里的位置（含被跳过的），假模型按它取 fixture
        if cid in voided_calls:
            skipped_voided.append(cid)
            continue
        packet = pl.get("input_packet")
        if not isinstance(packet, dict):
            skipped_missing.append(cid)
            continue
        b["packet"] = packet
        b["scene_id"] = ((packet.get("state_slice") or {}).get("presence") or {}).get("scene_id") or last.get("scene_id")
        b["trigger"] = by_id.get(last.get("causation_id"))
        b["index"] = len(replayable) + 1
        replayable.append(b)
    return {"beats": replayable, "skipped_voided": skipped_voided, "skipped_missing_packet": skipped_missing,
            "view_len": len(view), "voided_ids": voided}


# ══ 归一化与对比 ══
def _norm_proposal(pr):
    j = pr.get("justification") or {}
    return {"actor": pr.get("actor"), "key": pr.get("key"), "dc": pr.get("dc"), "context": pr.get("context"),
            "justification": {k: j.get(k) for k in ("uncertain", "consequence", "not_direct")}}


def normalize_output(clean, report):
    """校验后的输出 → 对比用的八个字段。宿主分配的 proposal_id（cp-NNNN / en-NNNN）与模型回显的 id 都去掉，只比内容。
    旧录像没有 `encounter_proposal` 字段时按 null 比（棒 BH 之前的拍没有遭遇提议）。"""
    if clean is None:
        return None
    stop = clean.get("stop") or {}
    nstop = {"reason": stop.get("reason"), "awaiting": stop.get("awaiting"), "detail": stop.get("detail")}
    if stop.get("slot"):
        nstop["slot"] = {"list_item_id": stop["slot"].get("list_item_id"), "summary": stop["slot"].get("summary")}
    ts = clean.get("time_skip_proposal")
    nts = None if not ts else {"kind": ts.get("kind"), "target": ts.get("target"), "reason": ts.get("reason"), "say": ts.get("say")}
    sug = clean.get("action_suggestions") or {}
    nsug = {side: [{"text": s.get("text"), "source": {"kind": (s.get("source") or {}).get("kind"), "ref": (s.get("source") or {}).get("ref")},
                    "role": s.get("role")} for s in (sug.get(side) or [])] for side in ("ada", "leon")}
    ep = clean.get("encounter_proposal")
    nep = None if not ep else {"foe_index": ep.get("foe_index"), "label": ep.get("label"),
                               "justification": {k: (ep.get("justification") or {}).get(k) for k in ("noticed", "no_escape")}}
    nr = clean.get("next_register") or {}
    rep = report or {}
    nval = {"passed": bool(rep.get("passed")),
            "voided": [{"proposal": _norm_proposal(v.get("proposal") or {}), "reason": v.get("reason")} for v in rep.get("voided") or []],
            "encounter_voided": [{"foe_index": (v.get("proposal") or {}).get("foe_index"), "reason": v.get("reason")}
                                 for v in rep.get("encounter_voided") or []],
            "dropped": [{"what": d.get("what"), "reason": d.get("reason")} for d in rep.get("dropped") or []],
            "fixed": [{"what": f.get("what"), "detail": f.get("detail")} for f in rep.get("fixed") or []],
            "errors": list(rep.get("errors") or [])}
    return {"prose": clean.get("prose") or "", "stop": nstop,
            "check_proposals": [_norm_proposal(p) for p in clean.get("check_proposals") or []],
            "time_skip_proposal": nts, "encounter_proposal": nep, "action_suggestions": nsug,
            "next_register": {"occasion": nr.get("occasion"), "length": nr.get("length"), "mood": nr.get("mood")},
            "validation": nval}


def original_output(beat):
    """原录像这一拍的校验后输出：优先 narration.rendered（有效视图里的那条）；没有就把录下的 raw_output 再过一遍校验器。"""
    rec = beat["record"]
    if beat.get("rendered") is not None:
        return normalize_output(beat["rendered"].get("payload") or {}, rec.get("validation")), "narration.rendered"
    if rec.get("status") == "ok" and rec.get("raw_output"):
        try:
            v = Validator(copy.deepcopy(beat["packet"]), engine_check_pending=engine_check_pending(beat["packet"]))
            clean = v.run(parse_output(rec["raw_output"]))
            return normalize_output(clean, v.report), "raw_output 重过校验器"
        except InvalidOutput as exc:
            return None, f"raw_output 过不了校验器：{exc}"
    return None, f"原录制 status={rec.get('status')}，没有可比的输出"


def split_sentences(text):
    return [s for s in (p.strip() for p in _SENTENCE_SPLIT.split(text or "")) if s]


def render_field(field, norm):
    """一个字段 → 人读的行（diff 用）。"""
    if norm is None:
        return ["（无输出）"]
    v = norm.get(field)
    if field == "prose":
        return split_sentences(v)
    if field == "stop":
        lines = [f"reason: {v.get('reason')}", f"awaiting: {v.get('awaiting')}", f"detail: {v.get('detail')}"]
        if v.get("slot"):
            lines.append(f"slot: {v['slot'].get('list_item_id')} · {v['slot'].get('summary')}")
        return lines
    if field == "check_proposals":
        if not v:
            return ["（无提议）"]
        lines = []
        for p in v:
            lines.append(f"{p.get('actor')} {p.get('key')} DC {p.get('dc')}" + (f" · context {p.get('context')}" if p.get("context") else ""))
            j = p.get("justification") or {}
            lines += [f"  不确定：{j.get('uncertain')}", f"  后果：{j.get('consequence')}", f"  没法直接做到：{j.get('not_direct')}"]
        return lines
    if field == "time_skip_proposal":
        if not v:
            return ["（无）"]
        return [f"kind: {v.get('kind')}", f"target: {v.get('target')}", f"reason: {v.get('reason')}", f"say: {v.get('say')}"]
    if field == "encounter_proposal":
        if not v:
            return ["（无）"]
        j = v.get("justification") or {}
        return [f"foe_index: {v.get('foe_index')} · {v.get('label')}", f"  怎么到了跟前：{j.get('noticed')}", f"  为什么躲不开：{j.get('no_escape')}"]
    if field == "action_suggestions":
        lines = []
        for side in ("ada", "leon"):
            for s in v.get(side) or []:
                src = s.get("source") or {}
                lines.append(f"[{side}] {s.get('text')} ← {src.get('kind')} {src.get('ref') or ''}".rstrip()
                             + (f" · {s.get('role')}" if s.get("role") else ""))
        return lines or ["（无建议）"]
    if field == "next_register":
        return [f"occasion: {v.get('occasion')}", f"length: {v.get('length')}", f"mood: {v.get('mood')}"]
    if field == "validation":
        lines = [f"passed: {v.get('passed')}"]
        for x in v.get("voided") or []:
            p = x.get("proposal") or {}
            lines.append(f"作废：{p.get('actor')} {p.get('key')} DC {p.get('dc')} ← {x.get('reason')}")
        for x in v.get("encounter_voided") or []:
            lines.append(f"遭遇提议作废：第 {x.get('foe_index')} 组 ← {x.get('reason')}")
        for x in v.get("dropped") or []:
            lines.append(f"丢弃：{x.get('what')} ← {x.get('reason')}")
        for x in v.get("fixed") or []:
            lines.append(f"校正：{x.get('what')} ← {x.get('detail')}")
        for x in v.get("errors") or []:
            lines.append(f"错误：{x}")
        return lines
    return [json.dumps(v, ensure_ascii=False)]


def diff_lines(old, new):
    """两组行 → 带 `-` / `+` / 空格前缀的行（全量，带所有未变行作上下文）。"""
    out = []
    sm = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out += ["  " + l for l in old[i1:i2]]
        else:
            out += ["- " + l for l in old[i1:i2]]
            out += ["+ " + l for l in new[j1:j2]]
    return out


def field_summary(field, norm):
    """未变字段的一句话摘要。"""
    if norm is None:
        return "（无输出）"
    v = norm.get(field)
    if field == "prose":
        return f"{len(split_sentences(v))} 句"
    if field == "stop":
        return f"{v.get('reason')} · 等 {v.get('awaiting')}" + (f" · {v['slot'].get('list_item_id')}" if v.get("slot") else "")
    if field == "check_proposals":
        return f"{len(v)} 条" + ("（" + "；".join(f"{p.get('actor')} {p.get('key')} DC {p.get('dc')}" for p in v) + "）" if v else "")
    if field == "time_skip_proposal":
        return "无" if not v else f"{v.get('kind')} → {v.get('target')}"
    if field == "encounter_proposal":
        return "无" if not v else f"第 {v.get('foe_index')} 组 · {v.get('label')}"
    if field == "action_suggestions":
        return f"ada {len(v.get('ada') or [])} 条 · leon {len(v.get('leon') or [])} 条"
    if field == "next_register":
        return f"{v.get('occasion')}/{v.get('length')}"
    if field == "validation":
        return f"作废 {len(v.get('voided') or [])} · 丢弃 {len(v.get('dropped') or [])} · 校正 {len(v.get('fixed') or [])}"
    return ""


def compare(orig, new):
    """两份归一化输出 → 变了的字段列表与每个字段的 diff 行。任一方为 None 时所有字段都算变。"""
    changed, diffs = [], {}
    for f in COMPARE_FIELDS:
        same = orig is not None and new is not None and orig.get(f) == new.get(f)
        if not same:
            changed.append(f)
            diffs[f] = diff_lines(render_field(f, orig), render_field(f, new))
    return changed, diffs


# ══ 调用 ══
def load_provider_config(config_path, kind, provider_id=None):
    """`--config` 的 JSON（启动包 `config` 同形）→ (provider 条目, roles.beat.model)。`--provider` 没给就取第一条同 kind 的。"""
    if not config_path:
        raise ReplayError(f"--adapter {kind} 需要 --config <settings.json>（providers / roles 同启动包 config 形状）")
    with open(config_path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg = cfg.get("config") if isinstance(cfg, dict) and isinstance(cfg.get("config"), dict) else cfg
    providers = [p for p in ((cfg or {}).get("providers") or []) if isinstance(p, dict)]
    if provider_id:
        prov = next((p for p in providers if p.get("id") == provider_id), None)
        if prov is None:
            raise ReplayError(f"--config 里没有 id={provider_id!r} 的 provider")
        if prov.get("kind") != kind:
            raise ReplayError(f"provider {provider_id!r} 的 kind 是 {prov.get('kind')!r}，与 --adapter {kind} 不符")
    else:
        prov = next((p for p in providers if p.get("kind") == kind), None)
        if prov is None:
            raise ReplayError(f"--config 里没有 kind={kind!r} 的 provider")
    roles = (cfg or {}).get("roles") if isinstance((cfg or {}).get("roles"), dict) else {}
    beat = roles.get("beat") if isinstance(roles.get("beat"), dict) else {}
    role_model = beat.get("model") if beat.get("provider") == prov.get("id") else None
    return prov, role_model


def _env_secret_lookup(name):
    """回放里密钥只从环境变量读：变量名就是 key_ref.name（钥匙串是主进程的，这里读不到）。"""
    return os.environ.get(str(name)) if name else None


def make_replay_adapter(name, fixtures_dir=None, model=None, config_path=None, provider_id=None):
    if name == "fake":
        return FakeAdapter(fixtures_dir=fixtures_dir or FIXTURES_DIR)
    if name == "claude_cli":
        return ClaudeCliAdapter(model=model)
    if name in HTTP_ADAPTER_KINDS:
        prov, role_model = load_provider_config(config_path, name, provider_id)
        cls = AnthropicAdapter if name == "anthropic" else OpenAICompatAdapter
        ad = cls(model=model or role_model, base_url=prov.get("base_url"), key_ref=prov.get("key_ref"), secrets_lookup=_env_secret_lookup)
        if not ad.model:
            raise ReplayError(f"--adapter {name} 需要模型名：--model，或 --config 的 roles.beat 选用这条 provider 并填 model")
        return ad
    raise ReplayError(f"未知适配器：{name}（可选 fake / claude_cli / anthropic / openai-compatible）")


def replay_beat(beat, adapter, prompts, repair_retries=None):
    """一拍：同一份输入包 → 渲染 → 调用（结构不合时按服务同样的次数修复重试）→ 校验。不碰引擎、不写日志。"""
    packet = copy.deepcopy(beat["packet"])
    system_text, user_text, blocks = prompts.render(packet)
    prompt_sha = rendered_sha256(system_text, user_text)
    pending = engine_check_pending(packet)
    repair_left = config.MODEL_REPAIR_RETRIES if repair_retries is None else repair_retries
    if isinstance(adapter, FakeAdapter):
        # 假模型按这一拍在整局叙述调用里的位置取固定回复（第 k 次调用 → 第 k 个没带 idempotency_key 的 fixture，
        # 被跳过的拍也占位）；带 idempotency_key 的 fixture 按键匹配优先
        adapter.cursor = beat.get("ordinal", beat["index"]) - 1
    user_now, attempt = user_text, 0
    attempts, clean, report, res = [], None, None, None
    while True:
        attempt += 1
        req = ModelRequest(provider=adapter.provider, model=getattr(adapter, "model", None) or "", system=system_text,
                           user=user_now, idempotency_key=packet["idempotency_key"], attempt=attempt, cancel_token=CancelToken(),
                           key_ref=getattr(adapter, "key_ref", None), system_stable_len=blocks.get("stable_prefix_chars"))
        res = adapter.call(req)
        att = {"attempt": attempt, "status": res.status, "model": res.model, "latency_ms": res.latency_ms,
               "usage": res.usage, "error": res.error, "raw_output": res.raw_text}
        attempts.append(att)
        if res.status == "ok":
            try:
                v = Validator(packet, engine_check_pending=pending)
                clean = v.run(parse_output(res.raw_text))
                report = v.report
                att["validation"] = report
                break
            except InvalidOutput as exc:
                att["status"] = "invalid_output"
                att["error"] = {"kind": "schema", "detail": str(exc)}
                if repair_left > 0:
                    repair_left -= 1
                    user_now = user_text + "\n\n" + REPAIR_HINT.format(exc=exc)
                    continue
                break
        break
    last = attempts[-1]
    return {"status": "ok" if clean is not None else last["status"], "clean": clean, "report": report,
            "norm": normalize_output(clean, report), "blocks": blocks, "prompt_sha": prompt_sha,
            "model": last.get("model") or getattr(adapter, "model", None) or "", "provider": adapter.provider,
            "latency_ms": sum(a["latency_ms"] or 0 for a in attempts), "attempts": attempts, "error": last.get("error"),
            "raw_output": last.get("raw_output")}


# ══ 选拍 ══
def parse_beats_arg(spec, total):
    if spec in (None, "", "all"):
        return list(range(1, total + 1))
    picked = set()
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            picked.update(range(int(a), int(b) + 1))
        else:
            picked.add(int(part))
    return [i for i in sorted(picked) if 1 <= i <= total]


# ══ 报告 ══
def _short(sha):
    return (sha or "")[:12] + "…" if sha else "（无）"


def prompt_comparison(beats, prompts):
    """原录像各拍 prompt_blocks 里的块哈希 vs 本次提示词目录的块哈希 → 对照表与变了的块名。"""
    orig_base = {}
    orig_occ = {}
    for b in beats:
        pb = (b["record"].get("prompt_blocks") or {})
        if pb.get("base"):
            orig_base[pb["base"]] = orig_base.get(pb["base"], 0) + 1
        if pb.get("occasion") and pb.get("occasion_sha256"):
            orig_occ.setdefault(pb["occasion"], {})
            orig_occ[pb["occasion"]][pb["occasion_sha256"]] = orig_occ[pb["occasion"]].get(pb["occasion_sha256"], 0) + 1
    rows, changed = [], []
    new_base = sha256_text(prompts.base)
    obase = sorted(orig_base)
    same = obase == [new_base] or not obase
    rows.append({"block": "base", "orig": obase, "new": new_base, "same": same})
    if not same:
        changed.append("base")
    for occ in ("exploration", "dialogue", "combat"):
        new_sha = sha256_text(prompts.occasions[occ])
        o = sorted(orig_occ.get(occ, {}))
        if not o:
            rows.append({"block": f"occasion_{occ}", "orig": [], "new": new_sha, "same": True, "unused": True})
            continue
        same = o == [new_sha]
        rows.append({"block": f"occasion_{occ}", "orig": o, "new": new_sha, "same": same})
        if not same:
            changed.append(f"occasion_{occ}")
    return rows, changed


def write_report(path, ctx):
    L = []
    beats, results = ctx["beats"], ctx["results"]
    L.append(f"# 回放报告 · {ctx['game_id']}")
    L.append("")
    L.append(f"- 录像：`{ctx['recording']}`")
    L.append(f"- 本次：{ctx['started_at']} · 适配器 `{ctx['adapter']}` · 提示词目录 `{ctx['prompts_dir']}`"
             + (f" · fixtures `{ctx['fixtures_dir']}`" if ctx.get("fixtures_dir") else ""))
    L.append(f"- 拍数：有效视图里 {len(beats)} 拍可回放，本次重跑 {len(results)} 拍"
             f"（--beats {ctx['beats_arg']}）；作废跳过 {len(ctx['skipped_voided'])} 拍"
             + (f"（{', '.join(ctx['skipped_voided'])}）" if ctx["skipped_voided"] else "")
             + f"；缺 input_packet 跳过 {len(ctx['skipped_missing_packet'])} 拍"
             + (f"（{', '.join(ctx['skipped_missing_packet'])}，旧录像没有录输入包，没法重跑）" if ctx["skipped_missing_packet"] else ""))
    orig_models = sorted({f"{b['record'].get('provider')} / {b['record'].get('model')}" for b in beats})
    new_models = sorted({f"{r['new']['provider']} / {r['new']['model']}" for r in results}) or [ctx["adapter"]]
    L.append(f"- 适配器 / 模型：原 {'、'.join(orig_models) or '（无）'} → 本次 {'、'.join(new_models)}")
    L.append("- 提示词块哈希对照（原录像 → 本次目录）：")
    for row in ctx["prompt_rows"]:
        if row.get("unused"):
            L.append(f"  - `{row['block']}`：原录像没用到 · 本次 {_short(row['new'])}")
        else:
            L.append(f"  - `{row['block']}`：原 {'、'.join(_short(s) for s in row['orig'])} → 本次 {_short(row['new'])}"
                     + ("（一致）" if row["same"] else "（**变了**）"))
    L.append(f"- 变了的提示词块：{'、'.join(f'`{c}`' for c in ctx['prompt_changes']) if ctx['prompt_changes'] else '无'}")
    scenes = {}
    for b in beats:
        scenes.setdefault(b.get("scene_id") or "（无场景）", []).append(f"拍 {b['index']}")
    L.append("- 按场景分组（取输入包 `state_slice.presence.scene_id`）：" + "；".join(f"`{k}`：{'、'.join(v)}" for k, v in scenes.items()))
    L.append("")
    changed_beats = []
    field_counts = {f: 0 for f in COMPARE_FIELDS}
    tot = {"voided": [0, 0], "dropped": [0, 0], "fixed": [0, 0]}
    failed_new = []
    for r in results:
        b = r["beat"]
        reg = (b["packet"].get("register") or {})
        trig = ((b.get("trigger") or {}).get("payload") or {})
        L.append(f"## 拍 {b['index']} · {b['beat_id']} · {b['call_id']} · seq {b['seq']} · 场景 {b.get('scene_id')} · "
                 f"场合 {reg.get('occasion')}/{reg.get('length')}（{reg.get('decided_by')}）")
        L.append("")
        inp = (b["packet"].get("input") or {})
        if inp.get("text"):
            L.append(f"- 输入：「{inp['text']}」" + (f"（{inp.get('input_kind')}）" if inp.get("input_kind") else ""))
        elif inp.get("confirms"):
            L.append(f"- 输入：确认提议 {json.dumps(inp['confirms'], ensure_ascii=False)}")
        elif trig.get("text"):
            L.append(f"- 输入：「{trig['text']}」")
        rec = b["record"]
        u0, u1 = rec.get("usage") or {}, {}
        for a in r["new"]["attempts"]:
            for k, v in (a.get("usage") or {}).items():
                u1[k] = u1.get(k, 0) + int(v or 0)
        L.append(f"- 原：{rec.get('provider')} / {rec.get('model')} · {rec.get('status')} · {len(b['records'])} 次尝试 · "
                 f"{rec.get('latency_ms')} ms · {u0.get('input_tokens', 0)}→{u0.get('output_tokens', 0)} tokens；"
                 f"本次：{r['new']['provider']} / {r['new']['model']} · {r['new']['status']} · {len(r['new']['attempts'])} 次尝试 · "
                 f"{r['new']['latency_ms']} ms · {u1.get('input_tokens', 0)}→{u1.get('output_tokens', 0)} tokens")
        osha, nsha = rec.get("prompt_rendered_sha256"), r["new"]["prompt_sha"]
        L.append(f"- prompt_rendered_sha256：原 {_short(osha)} → 本次 {_short(nsha)}" + ("（一致）" if osha == nsha else "（**变了**）"))
        L.append(f"- 原输出来源：{r['orig_source']}")
        if r["new"]["status"] != "ok":
            failed_new.append(b["index"])
            L.append(f"- 本次调用没有可用输出：{r['new']['status']} · {json.dumps(r['new'].get('error'), ensure_ascii=False)}")
        changed = r["changed"]
        if changed:
            changed_beats.append(b["index"])
        L.append(f"- 变化字段：{'、'.join(f'`{c}`' for c in changed) if changed else f'无（{len(COMPARE_FIELDS)} 个字段全部一致）'}")
        L.append("")
        for f in COMPARE_FIELDS:
            field_counts[f] += 1 if f in changed else 0
            if f in changed:
                L.append(f"### {FIELD_LABELS[f]}：变了")
                L.append("")
                L.append("```diff")
                L += r["diffs"][f]
                L.append("```")
            else:
                L.append(f"### {FIELD_LABELS[f]}：一致 · {field_summary(f, r['new']['norm'])}")
            L.append("")
        ov, nv = (r["orig"] or {}).get("validation") or {}, (r["new"]["norm"] or {}).get("validation") or {}
        for k in tot:
            tot[k][0] += len(ov.get(k) or [])
            tot[k][1] += len(nv.get(k) or [])
    L.append("## 统计")
    L.append("")
    L.append(f"- 变了的拍：{len(changed_beats)} / {len(results)}" + (f"（拍 {'、'.join(map(str, changed_beats))}）" if changed_beats else "")
             + ("" if results else "（本次没有重跑任何一拍）"))
    L.append("- 字段变化次数：" + " · ".join(f"{f} {field_counts[f]}" for f in COMPARE_FIELDS))
    top = [f for f in COMPARE_FIELDS if field_counts[f] == max(field_counts.values())] if changed_beats else []
    L.append(f"- 最常变的字段：{'、'.join(top) if top else '无'}")
    L.append(f"- 校验器：丢弃 原 {tot['dropped'][0]} → 本次 {tot['dropped'][1]}；作废 原 {tot['voided'][0]} → 本次 {tot['voided'][1]}；"
             f"校正 原 {tot['fixed'][0]} → 本次 {tot['fixed'][1]}")
    L.append(f"- 本次调用失败 / 无输出的拍：{len(failed_new)}" + (f"（拍 {'、'.join(map(str, failed_new))}）" if failed_new else ""))
    L.append("")
    L.append("说明：真模型重跑同一份输入包，正文每次都会不同；报告的价值在结构字段（stop、提议、建议来源、next_register）"
             "与校验器行为（作废 / 丢弃 / 校正）的对比。报告只是文件，回放不写回游戏日志。")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(L) + "\n")
    return {"changed_beats": changed_beats, "field_counts": field_counts, "validation_totals": tot, "failed_new": failed_new}


# ══ 入口 ══
def run_replay(recording, adapter="fake", out=None, prompts_dir=None, fixtures_dir=None, model=None, beats="all",
               adapter_obj=None, log=print, config_path=None, provider_id=None):
    """主流程；返回结果字典（测试与调用方用），报告写到 `out`。"""
    path = resolve_recording(recording)
    events = load_events(path)
    if not events:
        raise ReplayError(f"录像是空的：{path}")
    game_id = events[0].get("game_id") or os.path.basename(os.path.dirname(path))
    col = collect_beats(events)
    all_beats = col["beats"]
    if not all_beats:
        detail = []
        if col["skipped_missing_packet"]:
            detail.append(f"{len(col['skipped_missing_packet'])} 条录制缺 input_packet（{', '.join(col['skipped_missing_packet'])}）——旧录像没录输入包，这种录像没法回放")
        if col["skipped_voided"]:
            detail.append(f"{len(col['skipped_voided'])} 拍已作废")
        raise ReplayError(f"{game_id}：有效视图里没有一拍可回放。" + ("；".join(detail) if detail else "日志里没有 purpose=beat 的 model.call_recorded"))
    if beats in (None, "", "default"):
        beats = "1" if adapter in ("claude_cli",) + tuple(HTTP_ADAPTER_KINDS) else "all"     # 真模型默认只跑第 1 拍
    picked = parse_beats_arg(beats, len(all_beats))
    prompts = PromptBundle(prompts_dir or PROMPTS_DIR)
    ad = adapter_obj or make_replay_adapter(adapter, fixtures_dir=fixtures_dir, model=model, config_path=config_path, provider_id=provider_id)
    prompt_rows, prompt_changes = prompt_comparison(all_beats, prompts)
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    out = out or os.path.join(DEFAULT_OUT_DIR, f"{game_id}-{adapter}-{time.strftime('%Y%m%d-%H%M%S')}.md")
    log(f"[回放] {game_id} · {len(all_beats)} 拍可回放 · 重跑 {len(picked)} 拍 · 适配器 {adapter}"
        + (f" · 变了的提示词块 {prompt_changes}" if prompt_changes else " · 提示词块与录像一致"))
    results = []
    for b in all_beats:
        if b["index"] not in picked:
            continue
        orig, orig_source = original_output(b)
        log(f"[拍 {b['index']}] {b['call_id']} 调用中……")
        new = replay_beat(b, ad, prompts)
        changed, diffs = compare(orig, new["norm"])
        results.append({"beat": b, "orig": orig, "orig_source": orig_source, "new": new, "changed": changed, "diffs": diffs})
        log(f"[拍 {b['index']}] {new['status']} · {new['latency_ms']} ms · 变化字段 {changed or '无'}")
    stats = write_report(out, {"game_id": game_id, "recording": path, "started_at": started, "adapter": adapter,
                               "prompts_dir": os.path.abspath(prompts.dir), "fixtures_dir": getattr(ad, "fixtures_dir", None),
                               "beats": all_beats, "beats_arg": beats, "results": results, "prompt_rows": prompt_rows,
                               "prompt_changes": prompt_changes, "skipped_voided": col["skipped_voided"],
                               "skipped_missing_packet": col["skipped_missing_packet"]})
    log(f"[报告] {out} · 变了 {len(stats['changed_beats'])} / {len(results)} 拍")
    return {"game_id": game_id, "recording": path, "report_path": out, "adapter": adapter,
            "beats_total": len(all_beats), "beats_run": [r["beat"]["index"] for r in results],
            "results": [{"index": r["beat"]["index"], "call_id": r["beat"]["call_id"], "beat_id": r["beat"]["beat_id"],
                         "scene_id": r["beat"].get("scene_id"), "status": r["new"]["status"], "changed": r["changed"],
                         "prompt_sha_same": r["beat"]["record"].get("prompt_rendered_sha256") == r["new"]["prompt_sha"],
                         "orig_source": r["orig_source"]} for r in results],
            "changed_beats": stats["changed_beats"], "field_counts": stats["field_counts"],
            "validation_totals": stats["validation_totals"], "failed_new": stats["failed_new"],
            "prompt_changes": prompt_changes, "prompt_rows": prompt_rows,
            "skipped_voided": col["skipped_voided"], "skipped_missing_packet": col["skipped_missing_packet"]}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m service.replay", description="对一局录像重跑叙述调用，输出逐拍差异报告。")
    ap.add_argument("recording", help="events.jsonl 路径、局目录，或金录像名 golden/<名>（如 golden/beach_fake）")
    ap.add_argument("--adapter", default="fake", choices=["fake", "claude_cli", "anthropic", "openai-compatible"])
    ap.add_argument("--fixtures", default=None, help="fake 适配器的固定回复目录（默认 service/fixtures/narrator/）")
    ap.add_argument("--prompts", default=None, help="提示词目录（默认 service/prompts/）")
    ap.add_argument("--model", default=None, help="claude_cli 的 --model（默认命令行当前模型）；anthropic / openai-compatible 的模型名（默认取 --config 的 roles.beat.model）")
    ap.add_argument("--config", default=None, help="anthropic / openai-compatible：启动包 config 同形的 JSON（providers / roles）；密钥从环境变量 <key_ref.name> 读")
    ap.add_argument("--provider", default=None, help="--config 里选哪条 provider（默认第一条同 kind 的）")
    ap.add_argument("--beats", default="default", help="all | 1 | 1,3 | 2-3；claude_cli / anthropic / openai-compatible 默认只跑第 1 拍，fake 默认全跑")
    ap.add_argument("--out", default=None, help="报告路径（默认 service/.devdata/replay/<局>-<适配器>-<时间>.md）")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        run_replay(args.recording, adapter=args.adapter, out=args.out, prompts_dir=args.prompts, fixtures_dir=args.fixtures,
                   model=args.model, beats=args.beats, config_path=args.config, provider_id=args.provider)
    except ReplayError as exc:
        print(f"[回放] 没跑：{exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
