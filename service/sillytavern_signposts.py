"""Dual-table Signposts & Single-Blind Sidequest service for Small Theater (`《路标台》`)."""
from __future__ import annotations

from copy import deepcopy
import json
import re

from . import director_agent, events as ev, sanxiang_cards
from .host import HostError
from .model_layer import CancelToken
from .model_roles import resolve_role
from .narrator import SIDEQUEST_TRUTH_GUIDANCE
from .sidequest_service import (
    RESOLUTION_KINDS,
    SCALES,
    _collect_secret_strings,
    _load_method_excerpts,
    _normalize_dossier,
    _safe_str_list,
)
from .sillytavern_store import identity, new_id, now
from .world_oracle import (
    EMERGENCE_KINDS,
    _EMERGENCE_SYSTEM,
    _OMEN_SYSTEM,
    _clean_context_note,
    _extract_json_dict,
)

SIGNPOST_KINDS = ("omen", "emergence", "companion")
DEFAULT_OMEN_INTENT = "感应当前场域周围的细微动静与氛围征兆"
SIGNPOST_REDACTED_MASK = "[单盲盖牌保密 · 结案翻牌后公开]"

# Ada 批准的积木式裁剪：取 narrator.SIDEQUEST_TRUTH_GUIDANCE 前 5 行原文（标题＋导语＋第 1、2、3 条一字不改，仅裁掉第 4 条 JSON 输出合同）。
SIDEQUEST_ACTOR_GUIDANCE = "\n".join(SIDEQUEST_TRUTH_GUIDANCE.splitlines()[:5])

_SIDEQUEST_SYSTEM_PREFIX = (
    "你是《路标台》的「单盲盖牌支线生成器（sidequest_gen）」。\n"
    "原则：\n"
    "1. 准备稿分为「玩家表象层（entry_hook / surface_summary，严禁剧透幕后真相）」与「幕后真相底牌 truth_dossier（给后续演员透底以防吃书，并在收束后才向玩家翻牌）」。\n"
    "2. 严格遵守以下导演支线准入与创作基准（锚点替换测试成立、玩家不知真相前眼前有可接触之人/事、不预写玩家唯一解法与固定结局）：\n\n"
)

_PUBLIC_QUEST_KEYS = (
    "quest_id",
    "title",
    "scale",
    "surface_summary",
    "entry_hook",
    "anchor_ref",
    "relation_to_main",
    "status",
    "outcome_summary",
    "revealed",
    "created_at",
    "resolved_at",
)

_SENSITIVE_DOSSIER_KEYS = (
    "theme_core",
    "real_causality",
    "npc_knowledge",
    "evidence_triggers",
    "conditional_outcomes",
    "completion_criteria",
    "divination_seed",
)

_FENCED_JSON_RE = re.compile(r"```json\s*\r?\n([\s\S]*?)\r?\n```")


def default_signposts_state():
    return {
        "items": [],
        "sidequest": {
            "standby": None,
            "active": [],
            "resolved": [],
        },
    }


def _clean_public_quest(raw_quest, *, default_status="standby"):
    q = raw_quest if isinstance(raw_quest, dict) else {}
    status = str(q.get("status") or default_status).strip()
    if status not in ("standby", "active", "resolved"):
        status = default_status
    return {
        "quest_id": str(q.get("quest_id") or q.get("line_id") or "").strip(),
        "title": str(q.get("title") or "").strip(),
        "scale": str(q.get("scale") or "small").strip() or "small",
        "surface_summary": str(q.get("surface_summary") or "").strip(),
        "entry_hook": str(q.get("entry_hook") or "").strip(),
        "anchor_ref": str(q.get("anchor_ref") or "").strip(),
        "relation_to_main": str(q.get("relation_to_main") or "").strip(),
        "status": status,
        "outcome_summary": str(q.get("outcome_summary") or "").strip(),
        "revealed": bool(q.get("revealed")) if status == "resolved" else False,
        "created_at": str(q.get("created_at") or ""),
        "resolved_at": str(q["resolved_at"]) if q.get("resolved_at") else None,
    }


def _clean_signpost_item(raw_item):
    it = raw_item if isinstance(raw_item, dict) else {}
    kind = str(it.get("kind") or "omen").strip()
    if kind not in SIGNPOST_KINDS:
        kind = "omen"
    locked = it.get("locked")
    return {
        "id": str(it.get("id") or "").strip(),
        "kind": kind,
        "label": str(it.get("label") or "").strip(),
        "title": str(it.get("title") or "").strip(),
        "summary": str(it.get("summary") or "").strip(),
        "sign": str(it.get("sign") or "").strip(),
        "hook": str(it.get("hook") or "").strip(),
        "locked": deepcopy(locked) if isinstance(locked, dict) else None,
        "symbols_fold": str(it.get("symbols_fold") or "").strip(),
        "prompt_attitude": str(it.get("prompt_attitude") or "").strip(),
        "prompt_wants": str(it.get("prompt_wants") or "").strip(),
        "pinned": bool(it.get("pinned")),
        "consumed": bool(it.get("consumed")),
        "consumed_by_job_id": str(it["consumed_by_job_id"]).strip() if it.get("consumed_by_job_id") else None,
        "created_at": str(it.get("created_at") or ""),
    }


def normalize_signposts_state(raw):
    if not isinstance(raw, dict):
        return default_signposts_state()
    items = [
        _clean_signpost_item(item)
        for item in (raw.get("items") or [])
        if isinstance(item, dict) and str(item.get("id") or "").strip()
    ]
    sq_raw = raw.get("sidequest") if isinstance(raw.get("sidequest"), dict) else {}
    standby_raw = sq_raw.get("standby")
    standby = (
        _clean_public_quest(standby_raw, default_status="standby")
        if isinstance(standby_raw, dict) and str(standby_raw.get("quest_id") or standby_raw.get("line_id") or "").strip()
        else None
    )
    active = [
        _clean_public_quest(q, default_status="active")
        for q in (sq_raw.get("active") or [])
        if isinstance(q, dict) and str(q.get("quest_id") or q.get("line_id") or "").strip()
    ]
    resolved = [
        _clean_public_quest(q, default_status="resolved")
        for q in (sq_raw.get("resolved") or [])
        if isinstance(q, dict) and str(q.get("quest_id") or q.get("line_id") or "").strip()
    ]
    return {
        "items": items,
        "sidequest": {
            "standby": standby,
            "active": active,
            "resolved": resolved,
        },
    }


def _ensure_branch_signposts(branch):
    state = normalize_signposts_state(branch.get("signposts"))
    branch["signposts"] = state
    vault = branch.get("signposts_vault")
    if not isinstance(vault, dict):
        vault = {}
    else:
        vault = deepcopy(vault)
    branch["signposts_vault"] = vault
    return state, vault


def project_public_signposts(branch):
    """Single-blind safe projection for frontend views.

    - `items`: returns only `not consumed or pinned` items.
    - `sidequest.standby` & `sidequest.active`: strictly omit `truth_dossier`.
    - `sidequest.resolved`: attaches `truth_dossier` ONLY when `revealed == True`.
    """
    if not isinstance(branch, dict):
        return default_signposts_state()
    state = normalize_signposts_state(branch.get("signposts"))
    vault = branch.get("signposts_vault") if isinstance(branch.get("signposts_vault"), dict) else {}
    visible_items = [
        deepcopy(item)
        for item in state["items"]
        if (not item.get("consumed")) or bool(item.get("pinned"))
    ]
    standby = (
        {k: deepcopy(state["sidequest"]["standby"][k]) for k in _PUBLIC_QUEST_KEYS}
        if state["sidequest"]["standby"] is not None
        else None
    )
    active = [
        {k: deepcopy(q[k]) for k in _PUBLIC_QUEST_KEYS}
        for q in state["sidequest"]["active"]
    ]
    resolved = []
    for q in state["sidequest"]["resolved"]:
        entry = {k: deepcopy(q[k]) for k in _PUBLIC_QUEST_KEYS}
        if entry.get("revealed") is True:
            dossier = vault.get(entry["quest_id"])
            entry["truth_dossier"] = deepcopy(dossier) if isinstance(dossier, dict) else {}
        resolved.append(entry)
    return {
        "items": visible_items,
        "sidequest": {
            "standby": standby,
            "active": active,
            "resolved": resolved,
        },
    }


def reconcile_signposts_for_messages(branch):
    """Restore signposts whose consuming assistant reply is not present in `branch['messages']`."""
    if not isinstance(branch, dict) or "signposts" not in branch:
        return []
    state = normalize_signposts_state(branch.get("signposts"))
    kept_jobs = {
        str(msg.get("job_id") or msg.get("request_id")).strip()
        for msg in (branch.get("messages") or [])
        if isinstance(msg, dict) and msg.get("role") == "assistant" and (msg.get("job_id") or msg.get("request_id"))
    }
    restored = []
    for item in state["items"]:
        consumed_job = item.get("consumed_by_job_id")
        if item.get("consumed") and consumed_job and consumed_job not in kept_jobs:
            item["consumed"] = False
            item["consumed_by_job_id"] = None
            restored.append(item["id"])
    branch["signposts"] = state
    return restored


def restore_signposts_for_job(branch, job_id=None):
    """Restore signposts consumed by `job_id` (or the latest consumed batch) prior to reroll."""
    if not isinstance(branch, dict) or "signposts" not in branch:
        return []
    state = normalize_signposts_state(branch.get("signposts"))
    target_job = str(job_id or "").strip() or None
    if target_job is None:
        for item in reversed(state["items"]):
            if item.get("consumed") and item.get("consumed_by_job_id"):
                target_job = item["consumed_by_job_id"]
                break
    if not target_job:
        return []
    restored = []
    for item in state["items"]:
        if item.get("consumed") and item.get("consumed_by_job_id") == target_job:
            item["consumed"] = False
            item["consumed_by_job_id"] = None
            restored.append(item["id"])
    branch["signposts"] = state
    return restored


def consume_signposts_for_job(branch, job_id, active_signpost_ids):
    """Mark non-pinned signposts carried in `job` as consumed once Actor prose commits."""
    if not isinstance(branch, dict) or "signposts" not in branch:
        return []
    ids = {str(x).strip() for x in (active_signpost_ids or []) if str(x or "").strip()}
    if not ids:
        return []
    state = normalize_signposts_state(branch.get("signposts"))
    consumed = []
    jid = str(job_id or "").strip() or None
    for item in state["items"]:
        if item["id"] in ids and not item.get("pinned"):
            item["consumed"] = True
            item["consumed_by_job_id"] = jid
            consumed.append(item["id"])
    branch["signposts"] = state
    return consumed


def build_actor_signpost_messages(branch):
    """Build `(signpost_msg, active_unpinned_ids, sidequest_msg)` for Actor `_assemble`."""
    if not isinstance(branch, dict):
        return None, [], None
    state = normalize_signposts_state(branch.get("signposts"))
    vault = branch.get("signposts_vault") if isinstance(branch.get("signposts_vault"), dict) else {}

    effective_items = [
        item for item in state["items"]
        if (not item.get("consumed")) or bool(item.get("pinned"))
    ]
    active_unpinned_ids = [item["id"] for item in effective_items if not item.get("pinned")]

    signpost_msg = None
    if effective_items:
        lines = [
            "## 当前路标与场面演进约束",
            "以下为当前场域生效的外应、抽签或同伴路标，请自然化入本拍正文，严禁复述后台条目格式，严禁提及任何占卜牌名、卦名、星象或木杯术语：",
        ]
        for idx, item in enumerate(effective_items, 1):
            attitude = item.get("prompt_attitude") or item.get("summary") or ""
            wants = item.get("prompt_wants") or ""
            block = f"{idx}. {attitude}"
            if wants:
                block += f"\n   演进要求：{wants}"
            lines.append(block)
        signpost_msg = {
            "role": "system",
            "content": "\n".join(lines),
            "sources": [{"kind": "theater_signposts"}],
            "slot": "theater_signposts",
            "depth": 0,
        }

    sidequest_msg = None
    active_quests = state["sidequest"]["active"]
    if active_quests:
        actor_quests = []
        quest_ids = []
        for q in active_quests:
            qid = q["quest_id"]
            quest_ids.append(qid)
            raw_vault = vault.get(qid) if isinstance(vault.get(qid), dict) else {}
            # Strip raw divination_seed card names so Actor never leaks card names into prose.
            actor_dossier = {
                k: deepcopy(v)
                for k, v in raw_vault.items()
                if k != "divination_seed"
            }
            actor_quests.append({
                "quest_id": qid,
                "title": q["title"],
                "scale": q["scale"],
                "anchor_ref": q["anchor_ref"],
                "entry_hook": q["entry_hook"],
                "surface_summary": q["surface_summary"],
                "relation_to_main": q["relation_to_main"],
                "truth_dossier": actor_dossier,
            })
        payload_json = json.dumps({"active_sidequests": actor_quests}, ensure_ascii=False, indent=2)
        sidequest_msg = {
            "role": "system",
            "content": f"{SIDEQUEST_ACTOR_GUIDANCE}\n\n```json\n{payload_json}\n```",
            "sources": [{"kind": "theater_sidequest_truth", "quest_ids": quest_ids}],
            "slot": "theater_sidequest_truth",
            "depth": 0,
        }

    return signpost_msg, active_unpinned_ids, sidequest_msg


def build_director_signpost_summary(branch):
    """Read-only public signpost summary for manual Director discussion context brief."""
    pub = project_public_signposts(branch)
    items = pub.get("items") or []
    sq = pub.get("sidequest") or {}
    standby = sq.get("standby")
    active = sq.get("active") or []
    resolved = sq.get("resolved") or []
    if not items and not standby and not active and not resolved:
        return []
    lines = []
    if items:
        item_summaries = [
            f"[{it['label']}{'·常驻' if it.get('pinned') else ''}] {it['summary'][:80]}"
            for it in items[:6]
        ]
        lines.append(f"桌前路标（{len(items)} 条生效）：" + "；".join(item_summaries))
    if standby or active or resolved:
        parts = []
        if standby:
            parts.append(f"待投入候选「{standby['title']}」")
        if active:
            parts.append("进行中暗线：" + "、".join(f"「{q['title']}」（盖牌中）" for q in active))
        if resolved:
            parts.append("已结案：" + "、".join(
                f"「{q['title']}」（{'已翻牌' if q.get('revealed') else '未翻牌'}）" for q in resolved[:4]
            ))
        lines.append("暗线路标（公开层）：" + " | ".join(parts))
    return lines


def _redact_quest_obj(q_obj, revealed_ids):
    if not isinstance(q_obj, dict):
        return q_obj
    qid = str(q_obj.get("quest_id") or q_obj.get("line_id") or "").strip()
    if qid and qid in revealed_ids:
        return q_obj
    out = deepcopy(q_obj)
    out["truth_covered"] = True
    if isinstance(out.get("truth_dossier"), dict):
        redacted_dossier = {}
        for k, v in out["truth_dossier"].items():
            redacted_dossier[k] = SIGNPOST_REDACTED_MASK if k in _SENSITIVE_DOSSIER_KEYS else v
        for k in ("theme_core", "real_causality", "npc_knowledge", "evidence_triggers", "conditional_outcomes", "divination_seed"):
            redacted_dossier.setdefault(k, SIGNPOST_REDACTED_MASK)
        out["truth_dossier"] = redacted_dossier
    for k in _SENSITIVE_DOSSIER_KEYS:
        if k in out:
            out[k] = SIGNPOST_REDACTED_MASK
    return out


def redact_trace_payload(branch, payload):
    """Redact unrevealed single-blind sidequest secrets from `assembly` or `request(detail=True)` copies."""
    if not isinstance(payload, dict):
        return payload
    state = normalize_signposts_state((branch or {}).get("signposts")) if isinstance(branch, dict) else default_signposts_state()
    vault = (branch.get("signposts_vault") if isinstance(branch, dict) and isinstance(branch.get("signposts_vault"), dict) else {})
    revealed_ids = {
        q["quest_id"]
        for q in state["sidequest"]["resolved"]
        if q.get("quest_id") and q.get("revealed") is True
    }

    secrets = []
    seen_secrets = set()
    for qid, dossier_rec in vault.items():
        if qid in revealed_ids or not isinstance(dossier_rec, dict):
            continue
        wrapped = {"truth_dossier": dossier_rec, "divination_seed": dossier_rec.get("divination_seed")}
        for sec in _collect_secret_strings(wrapped):
            if sec not in seen_secrets:
                seen_secrets.add(sec)
                secrets.append(sec)
    secrets.sort(key=len, reverse=True)

    def scrub_content_text(text):
        if not isinstance(text, str) or not text:
            return text

        def replace_fenced(match):
            raw_json = match.group(1)
            try:
                parsed = json.loads(raw_json)
            except Exception:
                return match.group(0)
            if isinstance(parsed, dict) and isinstance(parsed.get("active_sidequests"), list):
                parsed = dict(parsed)
                parsed["active_sidequests"] = [
                    _redact_quest_obj(item, revealed_ids)
                    for item in parsed["active_sidequests"]
                ]
                return "```json\n" + json.dumps(parsed, ensure_ascii=False, indent=2) + "\n```"
            return match.group(0)

        out_text = _FENCED_JSON_RE.sub(replace_fenced, text)
        for sec in secrets:
            if sec in out_text:
                out_text = out_text.replace(sec, SIGNPOST_REDACTED_MASK)
        return out_text

    def scrub_assembly(asm):
        if not isinstance(asm, dict):
            return asm
        messages = asm.get("messages")
        if not isinstance(messages, list):
            return asm
        changed = False
        new_messages = []
        for msg in messages:
            if not isinstance(msg, dict):
                new_messages.append(msg)
                continue
            sources = msg.get("sources") if isinstance(msg.get("sources"), list) else []
            truth_sources = [s for s in sources if isinstance(s, dict) and s.get("kind") == "theater_sidequest_truth"]
            needs_scrub = False
            if truth_sources:
                for ts in truth_sources:
                    qids = ts.get("quest_ids") or []
                    if not qids or any(str(qid) not in revealed_ids for qid in qids):
                        needs_scrub = True
                        break
            elif secrets and isinstance(msg.get("content"), str) and any(sec in msg["content"] for sec in secrets):
                needs_scrub = True
            if needs_scrub and isinstance(msg.get("content"), str):
                scrubbed = scrub_content_text(msg["content"])
                if scrubbed != msg["content"]:
                    msg_copy = deepcopy(msg)
                    msg_copy["content"] = scrubbed
                    new_messages.append(msg_copy)
                    changed = True
                    continue
            new_messages.append(deepcopy(msg))
        if not changed:
            return deepcopy(asm)
        out_asm = deepcopy(asm)
        out_asm["messages"] = new_messages
        if "character_count" in out_asm:
            out_asm["character_count"] = sum(
                len((m or {}).get("content") or "")
                for m in new_messages
                if isinstance(m, dict)
            )
        return out_asm

    if "messages" in payload and payload.get("schema", "").startswith("sillytavern-"):
        return scrub_assembly(payload)
    out = deepcopy(payload)
    if isinstance(out.get("assembly"), dict):
        out["assembly"] = scrub_assembly(out["assembly"])
    return out


def _parse_model_override(raw_override):
    if raw_override is None:
        return None
    if isinstance(raw_override, str):
        val = raw_override.strip()
        if not val or val == "default":
            return None
        if "::" in val:
            pid, model = val.split("::", 1)
            pid = pid.strip()
            if not pid or pid == "default":
                return None
            return {"provider_id": pid, "model": model.strip() or None}
        return {"provider_id": val, "model": None}
    if not isinstance(raw_override, dict):
        raise HostError("MODEL_OVERRIDE_INVALID", 422, "model_override 需要对象或选项标识。")
    if raw_override.get("option_id") == "default":
        return None
    raw_pid = raw_override.get("provider_id")
    if raw_pid in (None, "", "default"):
        opt = str(raw_override.get("option_id") or "").strip()
        if opt and opt != "default" and "::" in opt:
            pid, model = opt.split("::", 1)
            return {"provider_id": pid.strip(), "model": model.strip() or None}
        return None
    raw_model = raw_override.get("model")
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    return {"provider_id": str(raw_pid).strip(), "model": model}


class SillyTavernSignpostService:
    """Isolated Signposts & Single-Blind Sidequest service for Small Theater branches."""

    def __init__(self, host, *, adapter_override=None, transport=None, rng=None):
        self.host = host
        self.adapter_override = adapter_override
        self.transport = transport
        self.rng = rng
        host.sillytavern_signposts = self

    @property
    def store(self):
        st = getattr(self.host, "sillytavern", None)
        if st is None:
            from .sillytavern_runtime import SillyTavernService
            st = SillyTavernService(self.host)
        return st.store

    def _host_config_copy(self):
        lock = getattr(self.host, "lock", None)
        if lock is not None:
            with lock:
                return deepcopy(getattr(self.host, "host_config", None) or {})
        return deepcopy(getattr(self.host, "host_config", None) or {})

    @staticmethod
    def _validate_ids(theater_id, branch_id):
        tid = str(theater_id or "").strip()
        bid = str(branch_id or "").strip()
        if not tid or not bid:
            raise HostError("VALIDATION", 422, "请提供有效的小剧场 theater_id 与 branch_id。")
        return identity(tid, "theater_id"), identity(bid, "branch_id")

    @staticmethod
    def _get_branch_or_404(state, theater_id, branch_id):
        theater = (state.get("theaters") or {}).get(theater_id)
        if theater is None:
            raise HostError("ST_THEATER_NOT_FOUND", 404, "找不到这个小剧场。")
        branch = (theater.get("branches") or {}).get(branch_id)
        if branch is None:
            raise HostError("ST_BRANCH_NOT_FOUND", 404, "这个小剧场分支不存在。")
        return theater, branch

    def _injected_fallback_adapter(self):
        if self.adapter_override is not None:
            return self.adapter_override
        wo = getattr(self.host, "world_oracle", None)
        if wo is not None and getattr(wo, "adapter_override", None) is not None:
            return wo.adapter_override
        st = getattr(self.host, "sillytavern", None)
        if st is not None:
            if getattr(st, "director_adapter", None) is not None:
                return st.director_adapter
            if getattr(st, "actor_adapter", None) is not None:
                return st.actor_adapter
        return None

    @staticmethod
    def _custom_role_override(cfg, role_name):
        roles = cfg.get("roles") if isinstance(cfg, dict) else None
        if not isinstance(roles, dict):
            return None
        role_cfg = roles.get(role_name)
        if not isinstance(role_cfg, dict):
            return None
        pid = str(role_cfg.get("provider") or "").strip()
        if not pid:
            return None
        raw_model = role_cfg.get("model")
        model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None
        return {"provider_id": pid, "model": model}

    def _select_default_override_or_purpose(self, cfg, *, fallback_purpose="director_light"):
        """Priority: `world_oracle` role -> `fallback_purpose`/`director`/`director_light` -> `actor`/`beat` -> first usable option."""
        wo_override = self._custom_role_override(cfg, "world_oracle")
        if wo_override is not None:
            return wo_override, None
        roles = cfg.get("roles") if isinstance(cfg.get("roles"), dict) else {}
        for purpose in (fallback_purpose, "director", "director_light"):
            if purpose in roles:
                sel = resolve_role(cfg, purpose)
                if sel.get("state") == "ready" and sel.get("mode") != "default":
                    return None, purpose
        actor_override = self._custom_role_override(cfg, "actor")
        if actor_override is not None:
            return actor_override, None
        if "beat" in roles:
            sel = resolve_role(cfg, "beat")
            if sel.get("state") == "ready":
                return None, "beat"
        choices = director_agent.list_director_model_choices(cfg)
        options = choices.get("options") or []
        if options:
            first = options[0]
            return {"provider_id": first.get("provider_id"), "model": first.get("model")}, None
        return None, None

    def _model_choices_payload(self, cfg):
        choices = deepcopy(director_agent.list_director_model_choices(cfg))
        options = list(choices.get("options") or [])

        # Include custom `world_oracle` / `actor` role entries in selectable options if configured.
        providers_by_id = {
            p["id"]: p for p in (cfg.get("providers") or [])
            if isinstance(p, dict) and isinstance(p.get("id"), str)
        }
        seen = {(opt.get("provider_id"), opt.get("model") or "") for opt in options}
        for custom_role in ("world_oracle", "actor"):
            ov = self._custom_role_override(cfg, custom_role)
            if ov and ov["provider_id"] in providers_by_id:
                prov = providers_by_id[ov["provider_id"]]
                key = (ov["provider_id"], ov["model"] or "")
                if key not in seen:
                    seen.add(key)
                    kind = prov.get("kind") or "openai-compatible"
                    label = f"{ov['model']} ({ov['provider_id']})" if ov["model"] else f"{ov['provider_id']} ({kind})"
                    options.insert(0, {
                        "option_id": f"{ov['provider_id']}::{ov['model'] or ''}",
                        "provider_id": ov["provider_id"],
                        "model": ov["model"],
                        "kind": kind,
                        "label": label,
                    })
        choices["options"] = options

        ov, purpose = self._select_default_override_or_purpose(cfg, fallback_purpose="director_light")
        injected = self._injected_fallback_adapter()
        if ov is not None and ov.get("provider_id") in providers_by_id:
            prov = providers_by_id[ov["provider_id"]]
            kind = prov.get("kind") or "openai-compatible"
            model = ov.get("model") or prov.get("model")
            label = f"{model} ({ov['provider_id']})" if model else f"{ov['provider_id']} ({kind})"
            choices["default"] = {
                "option_id": "default",
                "provider_id": ov["provider_id"],
                "model": model,
                "kind": kind,
                "label": label,
            }
            configured = True
        elif purpose is not None:
            sel = resolve_role(cfg, purpose)
            prov = sel.get("provider") or {}
            pid = None if sel.get("mode") == "default" else prov.get("id")
            kind = prov.get("kind") or "unavailable"
            model = sel.get("model")
            label = f"{model} ({pid})" if model and pid else (str(model) if model else (f"{pid} ({kind})" if pid else kind))
            choices["default"] = {
                "option_id": "default",
                "provider_id": pid,
                "model": model,
                "kind": kind,
                "label": label,
            }
            configured = kind != "unavailable"
        elif injected is not None:
            model = getattr(injected, "model", None)
            kind = getattr(injected, "provider", "fake")
            choices["default"] = {
                "option_id": "default",
                "provider_id": None,
                "model": model,
                "kind": kind,
                "label": str(model or kind),
            }
            configured = True
        else:
            choices["default"] = {
                "option_id": "default",
                "provider_id": None,
                "model": None,
                "kind": "unavailable",
                "label": "未配置可用模型",
            }
            configured = bool(options)

        return {
            "configured": configured,
            "model_choices": choices,
        }

    def _resolve_and_call(
        self,
        raw_model_override,
        system_prompt,
        user_prompt,
        *,
        fallback_purpose="director_light",
        unavailable_code="WORLD_ORACLE_MODEL_UNAVAILABLE",
        failed_code="WORLD_ORACLE_FAILED",
        invalid_code="WORLD_ORACLE_INVALID_OUTPUT",
    ):
        cfg = self._host_config_copy()
        override = _parse_model_override(raw_model_override)

        adapter = None
        model_info = None
        if self.adapter_override is not None and override is None:
            adapter = self.adapter_override
            model_info = {
                "provider": getattr(adapter, "provider", "fake"),
                "model": getattr(adapter, "model", None),
                "kind": "fake",
            }
        elif override is not None:
            adapter, model_info = director_agent.resolve_director_adapter(
                cfg,
                secrets_lookup=self.host.secret_lookup,
                model_override=override,
                fallback_purpose=fallback_purpose,
                transport=self.transport,
            )
        else:
            default_ov, default_purpose = self._select_default_override_or_purpose(
                cfg, fallback_purpose=fallback_purpose
            )
            if default_ov is not None:
                adapter, model_info = director_agent.resolve_director_adapter(
                    cfg,
                    secrets_lookup=self.host.secret_lookup,
                    model_override=default_ov,
                    fallback_purpose=fallback_purpose,
                    transport=self.transport,
                )
            elif default_purpose is not None:
                adapter, model_info = director_agent.resolve_director_adapter(
                    cfg,
                    secrets_lookup=self.host.secret_lookup,
                    model_override=None,
                    fallback_purpose=default_purpose,
                    transport=self.transport,
                )
            else:
                injected = self._injected_fallback_adapter()
                if injected is not None:
                    adapter = injected
                    model_info = {
                        "provider": getattr(injected, "provider", "fake"),
                        "model": getattr(injected, "model", None),
                        "kind": getattr(injected, "provider", "fake"),
                    }

        if adapter is None or (model_info or {}).get("kind") == "unavailable" or getattr(adapter, "provider", None) == "unavailable":
            raise HostError(
                unavailable_code,
                409,
                "还没有可用的路标推演、导演或演员模型连接，请先到右上角「设置 → 模型连接」配置。",
            )

        result = director_agent.run_director_agent(
            adapter,
            model_info,
            system_prompt,
            "",
            [],
            user_prompt,
            None,
            None,
            CancelToken(),
            max_steps=1,
        )
        if result.status != "ok":
            err_kind = (result.error or {}).get("kind") if isinstance(result.error, dict) else None
            detail = (result.error or {}).get("detail") if isinstance(result.error, dict) else None
            if err_kind in ("not_installed", "missing_binary") or (
                isinstance(detail, str) and ("未安装" in detail or "找不到" in detail)
            ):
                raise HostError(
                    unavailable_code,
                    409,
                    "当前环境找不到可用的本地模型命令，请在「设置 → 模型连接」配置 HTTP API 连接。",
                )
            raise HostError(failed_code, 502, detail or "《路标台》推演未成功完成，请稍后重试。")

        try:
            data = _extract_json_dict(result.reply_text)
        except Exception as exc:
            raise HostError(invalid_code, 502, f"《路标台》返回格式异常：{exc}") from exc

        return data, {
            "model": result.model or model_info.get("model"),
            "usage": deepcopy(result.usage),
        }

    @staticmethod
    def _extract_scene_context(theater, branch, *, include_author_books=False):
        materials = branch.get("materials") or {}
        sel = branch.get("selection") or {}
        mapping = materials.get("mapping") or sel.get("mapping") or {}
        char_fields = materials.get("character_fields") or {}

        theater_title = str((theater or {}).get("title") or "小剧场").strip()
        branch_title = str(branch.get("title") or "主线").strip()
        char_name = str(mapping.get("character_name") or char_fields.get("name") or "").strip()
        user_name = str(mapping.get("user_name") or "").strip()
        persona = str(mapping.get("persona") or "").strip()[:300]
        scenario = str(char_fields.get("scenario") or "").strip()[:600]
        description = str(char_fields.get("description") or "").strip()[:400]

        selected_chat = {item.get("message_id") for item in (materials.get("chat_messages") or []) if isinstance(item, dict)}
        include_hidden = bool((sel.get("chat") or {}).get("include_hidden", False))
        visible_msgs = []
        for msg in branch.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            if msg.get("origin") == "import" and materials and msg.get("message_id") not in selected_chat:
                continue
            if msg.get("origin") == "greeting" and not materials:
                continue
            if msg.get("hidden") and not include_hidden:
                continue
            if msg.get("role") not in ("system", "user", "assistant"):
                continue
            txt = str(msg.get("text") or "").strip()
            if not txt:
                continue
            speaker = str(msg.get("name") or ("玩家" if msg.get("role") == "user" else (char_name or "角色"))).strip()
            visible_msgs.append({"role": msg["role"], "speaker": speaker, "text": txt})

        recent_slice = visible_msgs[-6:]
        recent_text_blob = "\n".join(m["text"] for m in recent_slice).casefold()

        wb_snippets = []
        allowed_audiences = ("public", "actor", "author") if include_author_books else ("public", "actor")
        for book in materials.get("books") or []:
            if not isinstance(book, dict) or book.get("audience") not in allowed_audiences:
                continue
            for entry in book.get("entries") or []:
                rec = (entry or {}).get("record") or {}
                sem = (entry or {}).get("semantics") or {}
                if sem.get("disabled"):
                    continue
                body = str(rec.get("text") or "").strip()
                if not body:
                    continue
                is_const = bool(sem.get("constant"))
                keys = [str(k).strip() for k in (sem.get("keys") or []) if isinstance(k, str) and str(k).strip()]
                matched = is_const or any(k.casefold() in recent_text_blob for k in keys if not k.startswith("/"))
                if matched:
                    name = str(rec.get("comment") or rec.get("name") or rec.get("record_id") or "设定").strip()
                    wb_snippets.append(f"{name}：{body[:220]}")
                if len(wb_snippets) >= 4:
                    break
            if len(wb_snippets) >= 4:
                break

        mem_pages = [
            p for p in ((branch.get("memory") or {}).get("pages") or [])
            if isinstance(p, dict) and p.get("status") == "ready" and str(p.get("text") or "").strip()
        ]
        mem_notes = [f"{p.get('title') or '记忆'}：{str(p.get('text') or '').strip()[:240]}" for p in mem_pages[-3:]]

        lines = [f"剧场：{theater_title}（{branch_title}）"]
        cast_parts = []
        if char_name:
            cast_parts.append(f"角色：{char_name}")
        if user_name:
            cast_parts.append(f"互动对象：{user_name}")
        if cast_parts:
            lines.append(" · ".join(cast_parts))
        if scenario:
            lines.append(f"场景背景：{scenario}")
        elif description:
            lines.append(f"人物/场域设定：{description}")
        if wb_snippets:
            lines.append("相关世界书摘要：\n" + "\n".join(f"- {s}" for s in wb_snippets))
        if mem_notes:
            lines.append("近期记忆要点：\n" + "\n".join(f"- {m}" for m in mem_notes))
        if recent_slice:
            dialogue_lines = []
            for m in recent_slice:
                excerpt = ("…" + m["text"][-360:]) if len(m["text"]) > 360 else m["text"]
                dialogue_lines.append(f"- {m['speaker']}：{excerpt}")
            lines.append("最近对话节选：\n" + "\n".join(dialogue_lines))

        signpost_state = normalize_signposts_state(branch.get("signposts"))
        sq = signpost_state["sidequest"]
        existing_titles = []
        if sq["standby"] and sq["standby"].get("title"):
            existing_titles.append(sq["standby"]["title"])
        existing_titles.extend(q["title"] for q in sq["active"] if q.get("title"))
        existing_titles.extend(q["title"] for q in sq["resolved"] if q.get("title"))

        return {
            "theater_title": theater_title,
            "branch_title": branch_title,
            "char_name": char_name,
            "user_name": user_name,
            "persona": persona,
            "scenario": scenario,
            "description": description,
            "worldbook_snippets": wb_snippets,
            "memory_notes": mem_notes,
            "recent_beats": [f"{m['speaker']}：{m['text'][-450:]}" for m in recent_slice],
            "existing_sidequests": existing_titles,
            "scene_block": "\n".join(lines),
        }

    def list_models(self, theater_id=None, branch_id=None):
        if theater_id or branch_id:
            tid, bid = self._validate_ids(theater_id, branch_id)
            state = self.store.read_scope(
                {"theater_id": tid, "branch_id": bid},
                messages=False, memory=False, director=False,
                materials=False, receipts=False, sources=False, jobs="none",
            )
            self._get_branch_or_404(state, tid, bid)
        meta = self._model_choices_payload(self._host_config_copy())
        return {"ok": True, **meta}

    def get_state(self, theater_id, branch_id):
        tid, bid = self._validate_ids(theater_id, branch_id)
        state = self.store.read_scope(
            {"theater_id": tid, "branch_id": bid},
            messages=False, memory=False, director=False,
            materials=False, receipts=False, sources=False, jobs="none",
        )
        _theater, branch = self._get_branch_or_404(state, tid, bid)
        meta = self._model_choices_payload(self._host_config_copy())
        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "signposts": project_public_signposts(branch),
            **meta,
        }

    def cast_omen(self, theater_id, branch_id, body):
        tid, bid = self._validate_ids(theater_id, branch_id)
        payload = body if isinstance(body, dict) else {}
        raw_intent = str(payload.get("intent") or "").strip()
        intent = raw_intent or DEFAULT_OMEN_INTENT
        if len(intent) > 2000:
            raise HostError("VALIDATION", 422, "问题请控制在 2000 字以内。")
        context_note = _clean_context_note(payload.get("context_note"))
        downgraded_from = str(payload.get("downgraded_from") or "").strip() or None
        auto_import = True if payload.get("auto_import") is None else bool(payload.get("auto_import"))
        pinned = bool(payload.get("pinned", False))

        rstate = self.store.read_scope(
            {"theater_id": tid, "branch_id": bid},
            director=False, receipts=False, sources=False, jobs="none",
        )
        theater, branch = self._get_branch_or_404(rstate, tid, bid)
        scene_ctx = self._extract_scene_context(theater, branch, include_author_books=False)

        leno = sanxiang_cards.draw_lenormand(1, rng=self.rng)[0]
        yi = sanxiang_cards.draw_yijing_oracle(rng=self.rng)
        wordcards = sanxiang_cards.draw_bound_wordcards(self.host, count=3, rng=self.rng)

        raw_symbols = {
            "lenormand": leno,
            "yijing": {
                "summary": yi["summary"],
                "changing_line": yi["changing_line"],
                "raw": yi["raw"],
            },
        }
        if wordcards:
            raw_symbols["wordcards"] = wordcards

        fold_parts = [f"雷诺曼：{leno['label']}", f"易经：{yi['summary']}"]
        if wordcards:
            fold_parts.append(f"字卡：{' / '.join(wordcards)}")
        symbols_fold = " · ".join(fold_parts)

        ctx_lines = [scene_ctx["scene_block"]]
        if context_note:
            ctx_lines.append(f"玩家补充：{context_note}")
        if downgraded_from == "spirit_yin_cup":
            ctx_lines.append("注：刚才的直接求问掷出了阴杯（对象未直接现身或暂时留白），改为由周围世界给出这记侧面外应。")
        ctx_text = "\n".join(line for line in ctx_lines if line) or "（无额外场景语境，直接就地起念）"

        wordcard_line = f"\n字卡锚点（可择一取神，不可直出原文）：{' / '.join(wordcards)}" if wordcards else ""
        user_prompt = (
            f"玩家投出的一念：{intent}\n"
            f"当前场景语境：\n{ctx_text}\n\n"
            f"== 真随机外应符号（仅作内化解读，绝对不要写进返回值正文） ==\n"
            f"雷诺曼（落点与具体意象）：{leno['label']}\n"
            f"易经（形势与趋向）：{yi['summary']}\n"
            f"变爻提示：{yi['changing_line'] or '无'}"
            f"{wordcard_line}\n\n"
            "输出要求：\n"
            "- omen：1~3 句中文，写场景里真实发生的一个具体感官外应（风声、气味、光影、小物件动静或过路细节），读出此刻的方向感或宜忌。禁写某人直接开口，禁出现任何牌名/卦名/术语，禁用「不是…而是…」「空气中弥漫着…的氛围」套话。\n"
            "- sign：可选，一句极短的可复现意象/反复小征兆（如「门锁轻响了一声」「云底掠过低飞的雀影」），没有可写空字符串。\n"
            "- sources：用简短中文说明以上述符号为依据的收束点。\n"
            '只输出一行 JSON：{"omen":"...","sign":"...","sources":"..."}'
        )

        parsed, meta = self._resolve_and_call(
            payload.get("model_override"),
            _OMEN_SYSTEM,
            user_prompt,
            fallback_purpose="director_light",
            unavailable_code="WORLD_ORACLE_MODEL_UNAVAILABLE",
            failed_code="WORLD_ORACLE_FAILED",
            invalid_code="WORLD_ORACLE_INVALID_OUTPUT",
        )
        omen_text = str(parsed.get("omen") or "").strip() or "窗外风向忽然偏了一瞬，廊下的阴影也跟着挪了半寸。"
        sign_text = str(parsed.get("sign") or "").strip()
        sources_text = str(parsed.get("sources") or "").strip() or symbols_fold
        downgraded_note = (
            "由于刚才掷出阴杯，直接求问未现身，世界已代为回应一记侧面外应。"
            if downgraded_from == "spirit_yin_cup"
            else ""
        )

        attitude_plain = f"世界外应：{omen_text}" + (f"（细微征兆：{sign_text}）" if sign_text else "")
        wants_plain = "将这记具体环境征兆自然融入下一拍的场景细节与氛围描写；保持第三人称克制观察，不解释吉凶，严禁提及任何占卜牌名、卦名或符号术语。"

        saved_item = None
        if auto_import:
            saved_item = {
                "id": new_id("sp-"),
                "kind": "omen",
                "label": "本场风声·阴杯转置" if downgraded_from else "本场风声",
                "title": raw_intent or ("阴杯转置风声" if downgraded_from else "本场风声"),
                "summary": omen_text,
                "sign": sign_text,
                "hook": "",
                "locked": None,
                "symbols_fold": symbols_fold,
                "prompt_attitude": attitude_plain,
                "prompt_wants": wants_plain,
                "pinned": pinned,
                "consumed": False,
                "consumed_by_job_id": None,
                "created_at": now(),
            }
            with self.store.edit_scope(
                {"theater_id": tid, "branch_id": bid},
                messages=False, memory=False, director=False,
                materials=False, receipts=False, sources=False, jobs="none",
            ) as wstate:
                _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
                sp_state, _vault = _ensure_branch_signposts(wbranch)
                sp_state["items"].append(deepcopy(saved_item))
                wbranch["saved_at"] = now()
                public_view = project_public_signposts(wbranch)
        else:
            public_view = project_public_signposts(branch)

        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "kind": "omen",
            "intent": intent,
            "omen": omen_text,
            "sign": sign_text,
            "sources": sources_text,
            "downgraded_from": downgraded_from,
            "downgraded_note": downgraded_note,
            "symbols_fold": symbols_fold,
            "raw_symbols": raw_symbols,
            "item": deepcopy(saved_item),
            "signposts": public_view,
            "model": meta["model"],
            "usage": meta["usage"],
        }

    def cast_emergence(self, theater_id, branch_id, body):
        tid, bid = self._validate_ids(theater_id, branch_id)
        payload = body if isinstance(body, dict) else {}
        kind = str(payload.get("kind") or "遭遇定性").strip()
        if kind not in EMERGENCE_KINDS:
            raise HostError("VALIDATION", 422, f"kind 只支持 {' / '.join(EMERGENCE_KINDS)}。")
        trigger = str(payload.get("trigger") or "").strip()
        if not trigger:
            raise HostError("VALIDATION", 422, "请先写下触发这次涌现判定的动作、地点或场景。")
        if len(trigger) > 2000:
            raise HostError("VALIDATION", 422, "触发描述请控制在 2000 字以内。")
        context_note = _clean_context_note(payload.get("context_note"))
        auto_import = True if payload.get("auto_import") is None else bool(payload.get("auto_import"))
        pinned = bool(payload.get("pinned", False))

        rstate = self.store.read_scope(
            {"theater_id": tid, "branch_id": bid},
            director=False, receipts=False, sources=False, jobs="none",
        )
        theater, branch = self._get_branch_or_404(rstate, tid, bid)
        scene_ctx = self._extract_scene_context(theater, branch, include_author_books=False)
        ctx_line = f"\n补充背景：{context_note}" if context_note else ""
        scene_block = f"{scene_ctx['scene_block']}{ctx_line}".strip() or "（当前自由沙盒场景）"

        if kind == "遭遇定性":
            sx = sanxiang_cards.draw_sanxiang(1, rng=self.rng)[0]
            ln = sanxiang_cards.draw_lenormand(1, rng=self.rng)[0]
            locked_type = sanxiang_cards.JI_TO_TYPE.get(sx["ji"], "选择")
            sxs = f"{sx['num']} {sx['name']} / {sx['ji']} / 相位{sx['phases']}({sx['phase_symbols']}) / 关键词「{sx['keywords']}」"
            user_prompt = (
                "请为「遭遇定性」填写【基调】【是什么】【钩子】三栏。遭遇类型已由三相集硬锁，绝对不可改写。\n"
                f"读法：把三相牌的内核张力与雷诺曼指向的具体物件/触发点融成一个具体画面，不要并排堆砌牌意。\n"
                f"场景语境：{scene_block}\n"
                f"触发点：{trigger}\n"
                f"锁定类型：{locked_type}（{sx['ji']}）\n"
                f"三相牌：{sxs}\n"
                f"雷诺曼：{ln['label']}\n"
                '只输出一行 JSON，内容禁止出现任何牌名/卦名/术语：{"基调":"<一句危险或性质底色>","是什么":"<2-3句大白话：到底发生了什么或遭遇了什么>","钩子":"<一句核心张力或行动诱因>"}'
            )
            parsed, meta = self._resolve_and_call(
                payload.get("model_override"), _EMERGENCE_SYSTEM, user_prompt,
                fallback_purpose="director_light",
            )
            tone = str(parsed.get("基调") or "未定·需小心试探").strip()
            what = str(parsed.get("是什么") or "前方出现了一处需要当场处理的异动。").strip()
            hook = str(parsed.get("钩子") or "若不立即应对，局势很快会继续变化。").strip()
            locked = {"类型": locked_type, "基调": tone, "结算": "—", "态度": "—"}
            raw_symbols = {"sanxiang": sx, "lenormand": ln}
            symbols_fold = f"三相牌：{sx['num']} {sx['name']}/{sx['ji']} · 雷诺曼：{ln['label']}"
            locked_plain = f"涌现遭遇已锁定为【{locked_type}】（底色：{tone}）"
        elif kind == "行动结算":
            jiao = sanxiang_cards.draw_jiaobei(rng=self.rng)
            sx = sanxiang_cards.draw_sanxiang(1, rng=self.rng)[0]
            jj = sanxiang_cards.JIAO_TABLE[jiao["code"]]
            sxs = f"{sx['num']} {sx['name']} / {sx['ji']} / 关键词「{sx['keywords']}」"
            user_prompt = (
                "请为「行动结算」填写【基调】【是什么】【钩子】三栏。成败已由筊杯硬锁，绝对不可翻盘。\n"
                f"场景语境：{scene_block}\n"
                f"尝试动作：{trigger}\n"
                f"锁定结算：{jj['verdict']}\n"
                f"三相牌（定性后果走向）：{sxs}\n"
                '只输出一行 JSON，内容禁止出现任何牌名/卦名/术语：{"基调":"<一句结果质感>","是什么":"<2-3句大白话：直接写行动究竟成了没、引发什么具体后果>","钩子":"<一句余波或下一步紧接着面对什么，无则写—>"}'
            )
            parsed, meta = self._resolve_and_call(
                payload.get("model_override"), _EMERGENCE_SYSTEM, user_prompt,
                fallback_purpose="director_light",
            )
            tone = str(parsed.get("基调") or jj["verdict"]).strip()
            what = str(parsed.get("是什么") or f"这次行动按「{jj['verdict']}」当场落定。").strip()
            hook = str(parsed.get("钩子") or "—").strip()
            locked = {"类型": "—", "基调": tone, "结算": jj["verdict"], "态度": "—"}
            raw_symbols = {"jiaobei": jiao, "sanxiang": sx}
            symbols_fold = f"筊杯：{jiao['label']} · 三相牌：{sx['num']} {sx['name']}/{sx['ji']}"
            locked_plain = f"行动结果已锁定为【{jj['verdict']}】（质感：{tone}）"
        else:
            ln2 = sanxiang_cards.draw_lenormand(2, rng=self.rng)
            jiao = sanxiang_cards.draw_jiaobei(rng=self.rng)
            jj = sanxiang_cards.JIAO_TABLE[jiao["code"]]
            user_prompt = (
                "请为「NPC初遇」填写【基调】【是什么】【钩子】三栏。初始态度已由筊杯硬锁，不可篡改。\n"
                f"场景语境：{scene_block}\n"
                f"初遇触发：{trigger}\n"
                f"锁定初始态度：{jj['attitude']}\n"
                f"身份特征牌：{ln2[0]['label']} / 当前状态与动机牌：{ln2[1]['label']}\n"
                '只输出一行 JSON，内容禁止出现任何牌名/卦名/术语：{"基调":"<一句人物给人的第一印象>","是什么":"<2-3句大白话：这位NPC的表面身份、装束或正做什么>","钩子":"<一句此人当前的真实所求或动机张力>"}'
            )
            parsed, meta = self._resolve_and_call(
                payload.get("model_override"), _EMERGENCE_SYSTEM, user_prompt,
                fallback_purpose="director_light",
            )
            tone = str(parsed.get("基调") or jj["attitude"]).strip()
            what = str(parsed.get("是什么") or "迎面遇上一位立场未明的当地人物。").strip()
            hook = str(parsed.get("钩子") or "他似乎正盯着眼前的某种利益或顾虑。").strip()
            locked = {"类型": "—", "基调": tone, "结算": "—", "态度": jj["attitude"]}
            raw_symbols = {"lenormand": ln2, "jiaobei": jiao}
            symbols_fold = f"雷诺曼：{ln2[0]['label']} / {ln2[1]['label']} · 筊杯：{jiao['label']}"
            locked_plain = f"初遇 NPC 初始态度已锁定为【{jj['attitude']}】（印象：{tone}）"

        locked_lines = "\n".join(f"{k:<6}{v}" for k, v in locked.items())
        content_lines = f"是什么   {what}\n钩子     {hook}\n环境     按当前沙盒或模组实况承接"
        packet_text = (
            "━━ 遭遇判定包 / ENCOUNTER VERDICT ━━\n"
            f"#触发   {trigger}\n"
            f"#判定类  {kind}\n\n"
            "【锁定层 · 真随机硬结论 · 演员不可翻盘】\n"
            f"{locked_lines}\n\n"
            "【内容层 · 朴素中文 · 演绎素材】\n"
            f"{content_lines}\n\n"
            "【演绎要求】\n"
            "锁定层为已定事实，禁止改判或重抽；将内容层化成具体的感官细节、对话与动作，不复述本包，不解释任何符号术语。"
        )
        wants_plain = (
            f"【内容素材】{what}"
            + (f"；【核心张力】{hook}" if hook and hook != "—" else "")
            + "。严格按锁定结论写进下一拍具体场景，禁止改判、复述判定包或出现任何牌名/卦名。"
        )

        saved_item = None
        label = f"涌现判定·{kind}"
        if auto_import:
            saved_item = {
                "id": new_id("sp-"),
                "kind": "emergence",
                "label": label,
                "title": trigger,
                "summary": what,
                "sign": tone,
                "hook": "" if hook == "—" else hook,
                "locked": deepcopy(locked),
                "symbols_fold": symbols_fold,
                "prompt_attitude": locked_plain,
                "prompt_wants": wants_plain,
                "pinned": pinned,
                "consumed": False,
                "consumed_by_job_id": None,
                "created_at": now(),
            }
            with self.store.edit_scope(
                {"theater_id": tid, "branch_id": bid},
                messages=False, memory=False, director=False,
                materials=False, receipts=False, sources=False, jobs="none",
            ) as wstate:
                _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
                sp_state, _vault = _ensure_branch_signposts(wbranch)
                # Deduplicate unconsumed identical (kind, trigger) emergence item if just added.
                sp_state["items"] = [
                    it for it in sp_state["items"]
                    if not (
                        it.get("kind") == "emergence"
                        and not it.get("consumed")
                        and it.get("label") == label
                        and it.get("title") == trigger
                    )
                ]
                sp_state["items"].append(deepcopy(saved_item))
                wbranch["saved_at"] = now()
                public_view = project_public_signposts(wbranch)
        else:
            public_view = project_public_signposts(branch)

        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "kind": kind,
            "trigger": trigger,
            "locked": locked,
            "content_fields": {"what": what, "hook": hook, "tone": tone},
            "packet_text": packet_text,
            "symbols_fold": symbols_fold,
            "raw_symbols": raw_symbols,
            "item": deepcopy(saved_item),
            "signposts": public_view,
            "model": meta["model"],
            "usage": meta["usage"],
        }

    def import_companion(self, theater_id, branch_id, body):
        tid, bid = self._validate_ids(theater_id, branch_id)
        payload = body if isinstance(body, dict) else {}
        subject = str(payload.get("subject") or "在场同伴").strip()[:120] or "在场同伴"
        question = str(payload.get("question") or "").strip()[:1000]
        summary = str(payload.get("summary") or payload.get("attitude") or payload.get("text") or "").strip()[:2000]
        wants = str(payload.get("wants") or "").strip()[:2000]
        symbols_fold = str(payload.get("symbols_fold") or "").strip()[:1000]
        pinned = bool(payload.get("pinned", False))

        if not summary and not wants:
            raise HostError("VALIDATION", 422, "请提供要挂入路标的同伴回应内容。")

        att_body = summary or wants
        if question:
            prompt_attitude = f"同伴回应（{subject} · 针对「{question[:120]}」）：{att_body}"
        else:
            prompt_attitude = f"同伴回应（{subject}）：{att_body}"
        base_rule = "将此态度与反应倾向自然化入该人物下一拍的言行与神态，不直接复述后台提示，严禁提及任何占卜牌名、卦名或符号术语。"
        prompt_wants = (wants.rstrip("。；; ") + "。" + base_rule) if wants else base_rule

        saved_item = {
            "id": new_id("sp-"),
            "kind": "companion",
            "label": f"同伴回应·{subject}",
            "title": question or subject,
            "summary": summary or wants,
            "sign": subject,
            "hook": wants,
            "locked": None,
            "symbols_fold": symbols_fold,
            "prompt_attitude": prompt_attitude,
            "prompt_wants": prompt_wants,
            "pinned": pinned,
            "consumed": False,
            "consumed_by_job_id": None,
            "created_at": now(),
        }

        with self.store.edit_scope(
            {"theater_id": tid, "branch_id": bid},
            messages=False, memory=False, director=False,
            materials=False, receipts=False, sources=False, jobs="none",
        ) as wstate:
            _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
            sp_state, _vault = _ensure_branch_signposts(wbranch)
            sp_state["items"].append(deepcopy(saved_item))
            wbranch["saved_at"] = now()
            public_view = project_public_signposts(wbranch)

        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "item": deepcopy(saved_item),
            "signposts": public_view,
        }

    def toggle_pin(self, theater_id, branch_id, item_id, pinned=None):
        tid, bid = self._validate_ids(theater_id, branch_id)
        iid = str(item_id or "").strip()
        if not iid:
            raise HostError("VALIDATION", 422, "请指定路标条目 item_id。")
        with self.store.edit_scope(
            {"theater_id": tid, "branch_id": bid},
            messages=False, memory=False, director=False,
            materials=False, receipts=False, sources=False, jobs="none",
        ) as wstate:
            _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
            sp_state, _vault = _ensure_branch_signposts(wbranch)
            found = next((it for it in sp_state["items"] if it["id"] == iid), None)
            if found is None:
                raise HostError("SIGNPOST_NOT_FOUND", 404, f"未找到路标条目：{iid}")
            found["pinned"] = (not bool(found.get("pinned"))) if pinned is None else bool(pinned)
            wbranch["saved_at"] = now()
            updated = deepcopy(found)
            public_view = project_public_signposts(wbranch)
        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "item": updated,
            "signposts": public_view,
        }

    def remove_item(self, theater_id, branch_id, item_id):
        tid, bid = self._validate_ids(theater_id, branch_id)
        iid = str(item_id or "").strip()
        if not iid:
            raise HostError("VALIDATION", 422, "请指定路标条目 item_id。")
        with self.store.edit_scope(
            {"theater_id": tid, "branch_id": bid},
            messages=False, memory=False, director=False,
            materials=False, receipts=False, sources=False, jobs="none",
        ) as wstate:
            _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
            sp_state, _vault = _ensure_branch_signposts(wbranch)
            before_len = len(sp_state["items"])
            sp_state["items"] = [it for it in sp_state["items"] if it["id"] != iid]
            if len(sp_state["items"]) == before_len:
                raise HostError("SIGNPOST_NOT_FOUND", 404, f"未找到路标条目：{iid}")
            wbranch["saved_at"] = now()
            public_view = project_public_signposts(wbranch)
        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "removed_id": iid,
            "signposts": public_view,
        }

    def generate_sidequest(self, theater_id, branch_id, body):
        tid, bid = self._validate_ids(theater_id, branch_id)
        payload = body if isinstance(body, dict) else {}
        anchor_hint = str(payload.get("anchor_hint") or "").strip()[:400]
        concern_hint = str(payload.get("concern_hint") or "").strip()[:600]
        relation_hint = str(payload.get("relation_hint") or "").strip()[:400]
        scale = str(payload.get("scale") or "small").strip()
        if scale not in SCALES:
            scale = "small"
        use_symbol_seed = True if payload.get("use_symbol_seed") is None else bool(payload.get("use_symbol_seed"))

        rstate = self.store.read_scope(
            {"theater_id": tid, "branch_id": bid},
            director=False, receipts=False, sources=False, jobs="none",
        )
        theater, branch = self._get_branch_or_404(rstate, tid, bid)
        scene_ctx = self._extract_scene_context(theater, branch, include_author_books=True)

        divination_seed = None
        seed_block = "本次未使用符号定调种子。"
        if use_symbol_seed:
            sx = sanxiang_cards.draw_sanxiang(1, rng=self.rng)[0]
            ln = sanxiang_cards.draw_lenormand(1, rng=self.rng)[0]
            astro = sanxiang_cards.draw_astro_oracle(rng=self.rng)
            fold = (
                f"三相：{sx['num']} {sx['name']}/{sx['ji']}（{sx['keywords']}） · "
                f"雷诺曼：{ln['label']} · 星骰：{astro['summary']}"
            )
            divination_seed = {
                "symbols_fold": fold,
                "raw_symbols": {"sanxiang": sx, "lenormand": ln, "astro": astro["raw"]},
            }
            seed_block = (
                f"符号定调种子（已抽取一次，仅作基调、核心母题或等价张力偏转参考，不可取代既存锚点，不可在表象层暴露牌名）：\n"
                f"- 三相内核：{sx['name']}（{sx['ji']} · {sx['keywords']}）\n"
                f"- 雷诺曼具象物/切口：{ln['label']}\n"
                f"- 星骰质地与落点：{astro['summary']}"
            )

        method_text = _load_method_excerpts()
        scale_note = (
            "小型支线（2-3 场，围绕 1 个核心锚点、1 次关键揭晓/转念、不破坏主线节奏）"
            if scale == "small"
            else "中型支线（5-6 场，围绕 1 条主题张力、两方真实所求、3 次逐步揭晓与 1 个两难抉择）"
        )
        system_prompt = _SIDEQUEST_SYSTEM_PREFIX + method_text

        context_json = json.dumps({
            "theater": scene_ctx["theater_title"],
            "branch": scene_ctx["branch_title"],
            "characters": [
                x for x in (scene_ctx["char_name"], scene_ctx["user_name"]) if x
            ],
            "scenario": scene_ctx["scenario"] or scene_ctx["description"],
            "worldbook_notes": scene_ctx["worldbook_snippets"],
            "standing": scene_ctx["memory_notes"],
            "recent_beats": scene_ctx["recent_beats"],
            "existing_sidequests": scene_ctx["existing_sidequests"],
        }, ensure_ascii=False, indent=1)

        user_prompt = (
            f"请按 {scale_note} 设计一条**单盲盖牌支线候选**。\n"
            f"玩家/导演偏好提示：\n"
            f"- 锚点线索提示：{anchor_hint or '（从上方现有 NPC、地点、在场要点或最近几拍中挑选最自然的既存锚点）'}\n"
            f"- 眼前关切提示：{concern_hint or '（玩家当下能直接接触的求助、异常、欠账或线索）'}\n"
            f"- 主线回扣提示：{relation_hint or '（说明这条线收束后，对当前主目标、人际条件或后续行程有什么具体变化）'}\n\n"
            f"== 当前局上下文 ==\n{context_json}\n\n"
            f"== 占卜定调位置 ==\n{seed_block}\n\n"
            "只输出一个 JSON 对象（不要 markdown 其他废话），严格包含以下字段：\n"
            "{\n"
            '  "title": "<简短支线标题>",\n'
            '  "anchor_ref": "<绑定的既存 NPC/地点/事件锚点>",\n'
            '  "entry_hook": "<玩家确认进入前可见的 1-2 句表象钩子，严禁剧透真相>",\n'
            '  "surface_summary": "<玩家可见的当前处境概要（谁找上来了/眼前见到了什么异常），不剧透>",\n'
            '  "relation_to_main": "<这条线处理完后与主线/后续行程的具体改变>",\n'
            '  "tone_hint": "<一句氛围与色调概括（不含牌名）>",\n'
            '  "truth_dossier": {\n'
            '    "theme_core": "<主题定调与双方真实价值张力>",\n'
            '    "real_causality": "<完整幕后真实来因：谁在什么时候做了什么、为何掩饰、真实动机是什么——写清楚让前台演员绝不吃书>",\n'
            '    "npc_knowledge": [\n'
            '      {"name": "...", "role": "...", "wants": "...", "knows": "...", "hides": "...", "surface_posture": "对外表现的态度与说辞"}\n'
            "    ],\n"
            '    "evidence_triggers": [\n'
            '      {"clue": "具体物证/细节", "location_or_object": "藏在何处或谁身上", "reach_condition": "玩家做什么才会暴露", "reveals": "揭开后重释了什么"}\n'
            "    ],\n"
            '    "conditional_outcomes": "<多种可能收束条件（不预写玩家必须怎么选，只写若玩家揭发/掩护/谈判/强闯各自导致的结果）>",\n'
            '    "completion_criteria": "<何时可判定本线收束或暂放>"\n'
            "  },\n"
            '  "director_check": ["<对照准入6点的简短自检>"]\n'
            "}"
        )

        parsed, meta = self._resolve_and_call(
            payload.get("model_override"),
            system_prompt,
            user_prompt,
            fallback_purpose="sidequest_gen",
            unavailable_code="SIDEQUEST_MODEL_UNAVAILABLE",
            failed_code="SIDEQUEST_GENERATION_FAILED",
            invalid_code="SIDEQUEST_INVALID_OUTPUT",
        )

        title = str(parsed.get("title") or "").strip() or "未命名支线"
        anchor_ref = str(parsed.get("anchor_ref") or anchor_hint or scene_ctx["char_name"] or scene_ctx["theater_title"]).strip()
        entry_hook = str(parsed.get("entry_hook") or "").strip() or "近旁似乎有一桩尚未说清来龙去脉的事找上了眼前人。"
        surface_summary = str(parsed.get("surface_summary") or entry_hook).strip()
        relation_to_main = str(parsed.get("relation_to_main") or "").strip() or "影响当前互动关系或后续场面条件。"
        tone_hint = str(parsed.get("tone_hint") or "").strip()
        if divination_seed is not None:
            divination_seed["tone_hint"] = tone_hint
        dossier = _normalize_dossier(
            parsed.get("truth_dossier"),
            fallback_theme=tone_hint,
            fallback_causality=str(parsed.get("real_causality") or ""),
        )
        director_check = _safe_str_list(parsed.get("director_check"))

        quest_id = f"sq-{ev.new_ulid()}"
        created_at = now()
        standby_public = {
            "quest_id": quest_id,
            "title": title,
            "scale": scale,
            "surface_summary": surface_summary,
            "entry_hook": entry_hook,
            "anchor_ref": anchor_ref,
            "relation_to_main": relation_to_main,
            "status": "standby",
            "outcome_summary": "",
            "revealed": False,
            "created_at": created_at,
            "resolved_at": None,
        }
        vault_dossier = {
            **dossier,
            "divination_seed": divination_seed,
        }
        if director_check:
            vault_dossier["director_check"] = director_check

        with self.store.edit_scope(
            {"theater_id": tid, "branch_id": bid},
            messages=False, memory=False, director=False,
            materials=False, receipts=False, sources=False, jobs="none",
        ) as wstate:
            _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
            sp_state, vault = _ensure_branch_signposts(wbranch)
            prev_standby = sp_state["sidequest"].get("standby")
            if isinstance(prev_standby, dict) and prev_standby.get("quest_id"):
                prev_id = prev_standby["quest_id"]
                still_used = any(
                    q.get("quest_id") == prev_id
                    for q in sp_state["sidequest"]["active"] + sp_state["sidequest"]["resolved"]
                )
                if not still_used:
                    vault.pop(prev_id, None)
            sp_state["sidequest"]["standby"] = deepcopy(standby_public)
            vault[quest_id] = vault_dossier
            wbranch["saved_at"] = now()
            public_view = project_public_signposts(wbranch)

        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "standby": deepcopy(standby_public),
            "truth_covered": True,
            "divination_seed_used": divination_seed is not None,
            "signposts": public_view,
            "model": meta["model"],
            "usage": meta["usage"],
        }

    def confirm_sidequest(self, theater_id, branch_id, body=None):
        tid, bid = self._validate_ids(theater_id, branch_id)
        payload = body if isinstance(body, dict) else {}
        req_qid = str(payload.get("quest_id") or payload.get("line_id") or "").strip()

        with self.store.edit_scope(
            {"theater_id": tid, "branch_id": bid},
            messages=False, memory=False, director=False,
            materials=False, receipts=False, sources=False, jobs="none",
        ) as wstate:
            _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
            sp_state, _vault = _ensure_branch_signposts(wbranch)
            sq = sp_state["sidequest"]
            if req_qid:
                existing_active = next((q for q in sq["active"] if q["quest_id"] == req_qid), None)
                if existing_active is not None:
                    return {
                        "ok": True,
                        "theater_id": tid,
                        "branch_id": bid,
                        "confirmed_quest_id": req_qid,
                        "quest": deepcopy(existing_active),
                        "signposts": project_public_signposts(wbranch),
                    }
            standby = sq.get("standby")
            if standby is None:
                if req_qid and any(q["quest_id"] == req_qid for q in sq["resolved"]):
                    raise HostError("SIDEQUEST_INVALID_TRANSITION", 409, "当前只有待用状态的支线可以确认进入。")
                if req_qid:
                    raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{req_qid}")
                raise HostError("SIDEQUEST_INVALID_TRANSITION", 409, "当前没有待确认的候选支线。")
            if req_qid and standby["quest_id"] != req_qid:
                if any(q["quest_id"] == req_qid for q in sq["resolved"]):
                    raise HostError("SIDEQUEST_INVALID_TRANSITION", 409, "当前只有待用状态的支线可以确认进入。")
                raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{req_qid}")

            confirmed = {**deepcopy(standby), "status": "active", "revealed": False}
            sq["standby"] = None
            sq["active"].append(confirmed)
            wbranch["saved_at"] = now()
            public_view = project_public_signposts(wbranch)

        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "confirmed_quest_id": confirmed["quest_id"],
            "quest": deepcopy(confirmed),
            "signposts": public_view,
        }

    def dismiss_sidequest(self, theater_id, branch_id, body=None):
        tid, bid = self._validate_ids(theater_id, branch_id)
        payload = body if isinstance(body, dict) else {}
        req_qid = str(payload.get("quest_id") or payload.get("line_id") or "").strip()

        with self.store.edit_scope(
            {"theater_id": tid, "branch_id": bid},
            messages=False, memory=False, director=False,
            materials=False, receipts=False, sources=False, jobs="none",
        ) as wstate:
            _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
            sp_state, vault = _ensure_branch_signposts(wbranch)
            sq = sp_state["sidequest"]
            standby = sq.get("standby")
            if standby is None:
                if req_qid:
                    if any(q["quest_id"] == req_qid for q in sq["active"] + sq["resolved"]):
                        raise HostError("SIDEQUEST_INVALID_TRANSITION", 409, "只有尚未进入的待用支线可以暂不进入。")
                    raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{req_qid}")
                return {
                    "ok": True,
                    "theater_id": tid,
                    "branch_id": bid,
                    "dismissed_quest_id": None,
                    "signposts": project_public_signposts(wbranch),
                }
            if req_qid and standby["quest_id"] != req_qid:
                if any(q["quest_id"] == req_qid for q in sq["active"] + sq["resolved"]):
                    raise HostError("SIDEQUEST_INVALID_TRANSITION", 409, "只有尚未进入的待用支线可以暂不进入。")
                raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{req_qid}")

            dismissed_id = standby["quest_id"]
            sq["standby"] = None
            if not any(q["quest_id"] == dismissed_id for q in sq["active"] + sq["resolved"]):
                vault.pop(dismissed_id, None)
            wbranch["saved_at"] = now()
            public_view = project_public_signposts(wbranch)

        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "dismissed_quest_id": dismissed_id,
            "signposts": public_view,
        }

    def resolve_sidequest(self, theater_id, branch_id, body):
        tid, bid = self._validate_ids(theater_id, branch_id)
        payload = body if isinstance(body, dict) else {}
        quest_id = str(payload.get("quest_id") or payload.get("line_id") or "").strip()
        if not quest_id:
            raise HostError("VALIDATION", 422, "请指定要结案的支线 quest_id。")
        resolution_kind = str(payload.get("resolution_kind") or "completed").strip()
        if resolution_kind not in RESOLUTION_KINDS:
            resolution_kind = "completed"
        outcome_summary = str(payload.get("outcome_summary") or "").strip()[:1000]
        reveal = True if payload.get("reveal") is None else bool(payload.get("reveal"))

        with self.store.edit_scope(
            {"theater_id": tid, "branch_id": bid},
            messages=False, memory=False, director=False,
            materials=False, receipts=False, sources=False, jobs="none",
        ) as wstate:
            _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
            sp_state, vault = _ensure_branch_signposts(wbranch)
            sq = sp_state["sidequest"]
            active_idx = next((i for i, q in enumerate(sq["active"]) if q["quest_id"] == quest_id), None)
            if active_idx is not None:
                row = sq["active"].pop(active_idx)
                resolved_row = {
                    **deepcopy(row),
                    "status": "resolved",
                    "outcome_summary": outcome_summary,
                    "revealed": reveal,
                    "resolved_at": now(),
                }
                sq["resolved"].append(resolved_row)
            else:
                resolved_row = next((q for q in sq["resolved"] if q["quest_id"] == quest_id), None)
                if resolved_row is None:
                    if sq.get("standby") and sq["standby"].get("quest_id") == quest_id:
                        raise HostError("SIDEQUEST_INVALID_TRANSITION", 409, "只有进行中的支线才能收束翻牌。")
                    raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{quest_id}")
                if outcome_summary:
                    resolved_row["outcome_summary"] = outcome_summary
                if reveal:
                    resolved_row["revealed"] = True

            wbranch["saved_at"] = now()
            public_view = project_public_signposts(wbranch)
            quest_out = {k: deepcopy(resolved_row[k]) for k in _PUBLIC_QUEST_KEYS}
            quest_out["resolution_kind"] = resolution_kind
            dossier_out = None
            if resolved_row["revealed"]:
                dossier_out = deepcopy(vault.get(quest_id) or {})
                quest_out["truth_dossier"] = deepcopy(dossier_out)

        out = {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "quest_id": quest_id,
            "resolution_kind": resolution_kind,
            "revealed": bool(resolved_row["revealed"]),
            "quest": quest_out,
            "signposts": public_view,
        }
        if dossier_out is not None:
            out["truth_dossier"] = dossier_out
        return out

    def reveal_sidequest(self, theater_id, branch_id, body):
        tid, bid = self._validate_ids(theater_id, branch_id)
        if isinstance(body, str):
            quest_id = body.strip()
        elif isinstance(body, dict):
            quest_id = str(body.get("quest_id") or body.get("line_id") or "").strip()
        else:
            quest_id = ""
        if not quest_id:
            raise HostError("VALIDATION", 422, "请指定要翻牌的支线 quest_id。")

        with self.store.edit_scope(
            {"theater_id": tid, "branch_id": bid},
            messages=False, memory=False, director=False,
            materials=False, receipts=False, sources=False, jobs="none",
        ) as wstate:
            _wtheater, wbranch = self._get_branch_or_404(wstate, tid, bid)
            sp_state, vault = _ensure_branch_signposts(wbranch)
            sq = sp_state["sidequest"]
            resolved_row = next((q for q in sq["resolved"] if q["quest_id"] == quest_id), None)
            if resolved_row is None:
                in_active = any(q["quest_id"] == quest_id for q in sq["active"])
                in_standby = bool(sq.get("standby") and sq["standby"].get("quest_id") == quest_id)
                if in_active or in_standby:
                    raise HostError(
                        "SIDEQUEST_STILL_COVERED",
                        409,
                        "这条支线尚未收束，幕后底牌仍在盖住状态；收束后即可翻开对照。",
                    )
                raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{quest_id}")

            resolved_row["revealed"] = True
            wbranch["saved_at"] = now()
            dossier_out = deepcopy(vault.get(quest_id) or {})
            quest_out = {k: deepcopy(resolved_row[k]) for k in _PUBLIC_QUEST_KEYS}
            quest_out["truth_dossier"] = deepcopy(dossier_out)
            public_view = project_public_signposts(wbranch)

        return {
            "ok": True,
            "theater_id": tid,
            "branch_id": bid,
            "quest_id": quest_id,
            "revealed": True,
            "quest": quest_out,
            "truth_dossier": dossier_out,
            "signposts": public_view,
        }
