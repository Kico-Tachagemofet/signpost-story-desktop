"""Single-blind Sidequest Generator service (`sidequest_gen` -> vault + player-safe events)."""
from __future__ import annotations

from copy import deepcopy
import json
import os
import re

from atomic_io import path_lock, read_bytes, write_bytes_atomic

from . import config, director_agent, engine_ops, events as ev, memory as mem, sanxiang_cards
from .agent_materials_host import discover_skills_root
from .host import HostError
from .model_layer import CancelToken

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?(.*?)\r?\n?```$", re.DOTALL | re.IGNORECASE)
_FENCED_JSON_RE = re.compile(r"```json\s*\n([\s\S]*?)\n```")

SCALES = ("small", "medium")
RESOLUTION_KINDS = ("completed", "deferred")
REDACTED_MASK = "[单盲底牌已遮盖]"


def _scrub_sidequest_list(items, *, resolved_ids=None):
    resolved = resolved_ids or set()
    changed = False
    out = []
    for item in items:
        if isinstance(item, dict) and item.get("line_id") not in resolved and "truth_dossier" in item:
            cleaned = {k: v for k, v in item.items() if k != "truth_dossier"}
            cleaned["truth_covered"] = True
            out.append(cleaned)
            changed = True
        else:
            out.append(item)
    return out, changed


def redact_sidequest_packet(packet, *, resolved_ids=None):
    """Strip covered sidequest `truth_dossier` from audit/event copies without mutating caller."""
    if not isinstance(packet, dict):
        return packet
    sq_list = packet.get("active_sidequests")
    if not isinstance(sq_list, list) or not sq_list:
        return packet
    cleaned, changed = _scrub_sidequest_list(sq_list, resolved_ids=resolved_ids)
    if not changed:
        return packet
    out = deepcopy(packet)
    out["active_sidequests"] = cleaned
    return out


def _collect_secret_strings(vault_record):
    secrets = []
    if not isinstance(vault_record, dict):
        return secrets

    def push(val):
        text = str(val or "").strip()
        if len(text) >= 4:
            secrets.append(text)
            for ensure_ascii in (False, True):
                esc = json.dumps(text, ensure_ascii=ensure_ascii)[1:-1]
                if len(esc) >= 4 and esc != text:
                    secrets.append(esc)

    dossier = vault_record.get("truth_dossier")
    if isinstance(dossier, dict):
        for key in ("theme_core", "real_causality", "conditional_outcomes", "completion_criteria"):
            push(dossier.get(key))
        for npc in dossier.get("npc_knowledge") or []:
            if isinstance(npc, dict):
                for key in ("wants", "knows", "hides", "surface_posture"):
                    push(npc.get(key))
        for ev_item in dossier.get("evidence_triggers") or []:
            if isinstance(ev_item, dict):
                for key in ("clue", "location_or_object", "reach_condition", "reveals"):
                    push(ev_item.get(key))
    seed = vault_record.get("divination_seed")
    if isinstance(seed, dict):
        push(seed.get("symbols_fold"))
        push(seed.get("tone_hint"))
    return secrets


def _extract_json_dict(raw_text):
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("模型返回为空")
    m = _CODE_FENCE_RE.match(text)
    if m:
        text = m.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        parsed = json.loads(text[start:end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("未能解析模型输出的 JSON 对象")


def _parse_override(raw_override):
    if not isinstance(raw_override, dict) or not raw_override.get("provider_id"):
        return None
    raw_model = raw_override.get("model")
    model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
    return {"provider_id": str(raw_override["provider_id"]).strip(), "model": model}


def _load_method_excerpts():
    skills_root = discover_skills_root(config.REPO_DIR)
    chunks = []
    if skills_root is not None:
        ref_dir = skills_root / "module-director" / "references"
        for fname in ("sidequest-flow.md", "sidequest-design.md"):
            p = ref_dir / fname
            if p.is_file():
                try:
                    txt = p.read_text(encoding="utf-8").strip()
                    chunks.append(txt[:2800])
                except OSError:
                    pass
    if chunks:
        return "\n\n---\n\n".join(chunks)
    return (
        "上游准入：锚点须在因果核心（替换测试成立），玩家早期可在不知真相前接触具体人与事；"
        "下游创作：五问连成因果，新增人物/物证服务锚点与可行动条件，不预写唯一解法或结局。"
    )


def _norm_npc_list(raw):
    out = []
    if not isinstance(raw, list):
        return out
    for item in raw[:10]:
        if isinstance(item, dict):
            out.append({
                "name": str(item.get("name") or "").strip() or "未名人物",
                "role": str(item.get("role") or "").strip(),
                "wants": str(item.get("wants") or "").strip(),
                "knows": str(item.get("knows") or "").strip(),
                "hides": str(item.get("hides") or "").strip(),
                "surface_posture": str(item.get("surface_posture") or "").strip(),
            })
        elif isinstance(item, str) and item.strip():
            out.append({"name": item.strip(), "role": "", "wants": "", "knows": "", "hides": "", "surface_posture": ""})
    return out


def _norm_evidence_list(raw):
    out = []
    if not isinstance(raw, list):
        return out
    for item in raw[:10]:
        if isinstance(item, dict):
            out.append({
                "clue": str(item.get("clue") or "").strip(),
                "location_or_object": str(item.get("location_or_object") or "").strip(),
                "reach_condition": str(item.get("reach_condition") or "").strip(),
                "reveals": str(item.get("reveals") or "").strip(),
            })
        elif isinstance(item, str) and item.strip():
            out.append({"clue": item.strip(), "location_or_object": "", "reach_condition": "", "reveals": ""})
    return out


def _normalize_dossier(raw_dossier, *, fallback_theme="", fallback_causality=""):
    d = raw_dossier if isinstance(raw_dossier, dict) else {}
    return {
        "theme_core": str(d.get("theme_core") or fallback_theme or "").strip(),
        "real_causality": str(d.get("real_causality") or fallback_causality or "待补完因果链。").strip(),
        "npc_knowledge": _norm_npc_list(d.get("npc_knowledge")),
        "evidence_triggers": _norm_evidence_list(d.get("evidence_triggers")),
        "conditional_outcomes": str(d.get("conditional_outcomes") or "").strip(),
        "completion_criteria": str(d.get("completion_criteria") or "").strip(),
    }


def _safe_str_list(raw):
    if not isinstance(raw, list):
        return [str(raw).strip()] if isinstance(raw, str) and raw.strip() else []
    return [str(x).strip() for x in raw if str(x or "").strip()][:12]


class SidequestService:
    """Single-blind sidequest workflow: concealed from players until resolved, revealed to active Actor."""

    def __init__(self, host, *, adapter_override=None, transport=None, rng=None):
        self.host = host
        self.adapter_override = adapter_override
        self.transport = transport
        self.rng = rng
        host.sidequest = self

    def _vault_path(self, s):
        base = getattr(s, "path", None)
        if base is None:
            gdir = getattr(s, "gdir", None)
            base = getattr(gdir, "dir", None) if gdir is not None else None
        if base is None:
            base = os.path.join(self.host.games_root, s.game_id)
        return os.path.join(str(base), "sidequest_vault.json")

    def _load_vault(self, vpath):
        with path_lock(vpath):
            try:
                raw = read_bytes(vpath)
                data = json.loads(raw.decode("utf-8"))
                if isinstance(data, dict) and isinstance(data.get("lines"), dict):
                    return data
            except (FileNotFoundError, json.JSONDecodeError, OSError):
                pass
        return {"schema": "sidequest-vault/1", "lines": {}}

    def _save_vault(self, vpath, data):
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        with path_lock(vpath):
            write_bytes_atomic(vpath, payload)

    def _derive_states(self, s, branch_id=None):
        """Derive current standby / active / resolved / dismissed lines strictly from effective_view."""
        view = s.effective_view(branch_id) if branch_id else s.effective_view()
        lines = {}
        order = []
        for e in view:
            etype = str(e.get("type") or "")
            if not etype.startswith("sidequest."):
                continue
            p = e.get("payload") or {}
            lid = str(p.get("line_id") or "").strip()
            if not lid:
                continue
            seq = int(e.get("seq") or 0)
            if lid not in lines:
                lines[lid] = {
                    "line_id": lid,
                    "status": "standby",
                    "title": str(p.get("title") or "").strip(),
                    "scale": str(p.get("scale") or "small"),
                    "anchor_ref": str(p.get("anchor_ref") or "").strip(),
                    "entry_hook": str(p.get("entry_hook") or "").strip(),
                    "surface_summary": str(p.get("surface_summary") or "").strip(),
                    "relation_to_main": str(p.get("relation_to_main") or "").strip(),
                    "has_divination_seed": bool(p.get("has_divination_seed")),
                    "generated_seq": seq,
                    "generated_event_id": e.get("event_id"),
                    "confirmed_seq": None,
                    "resolved_seq": None,
                    "resolution_kind": None,
                    "outcome_summary": "",
                    "dismissed_reason": "",
                }
                order.append(lid)
            row = lines[lid]
            if etype == "sidequest.line_generated":
                row.update(
                    status="standby",
                    title=str(p.get("title") or row["title"]).strip(),
                    scale=str(p.get("scale") or row["scale"]),
                    anchor_ref=str(p.get("anchor_ref") or row["anchor_ref"]).strip(),
                    entry_hook=str(p.get("entry_hook") or row["entry_hook"]).strip(),
                    surface_summary=str(p.get("surface_summary") or row["surface_summary"]).strip(),
                    relation_to_main=str(p.get("relation_to_main") or row["relation_to_main"]).strip(),
                    has_divination_seed=bool(p.get("has_divination_seed")),
                    generated_seq=seq,
                    generated_event_id=e.get("event_id"),
                )
            elif etype == "sidequest.dismissed":
                row["status"] = "dismissed"
                row["dismissed_reason"] = str(p.get("reason") or "").strip()
            elif etype == "sidequest.confirmed":
                row["status"] = "active"
                row["confirmed_seq"] = seq
            elif etype == "sidequest.resolved":
                row["status"] = "resolved"
                row["resolved_seq"] = seq
                row["resolution_kind"] = str(p.get("resolution_kind") or "completed")
                row["outcome_summary"] = str(p.get("outcome_summary") or "").strip()

        ordered_rows = [lines[lid] for lid in order]
        standbys = [r for r in ordered_rows if r["status"] == "standby"]
        standby = standbys[-1] if standbys else None
        active = [r for r in ordered_rows if r["status"] == "active"]
        resolved = [r for r in ordered_rows if r["status"] == "resolved"]
        dismissed = [r for r in ordered_rows if r["status"] == "dismissed"]
        return {
            "by_id": lines,
            "ordered": ordered_rows,
            "standby": standby,
            "active": active,
            "resolved": resolved,
            "dismissed": dismissed,
        }

    def _redacted_entry(self, derived_row, vault_entry=None):
        v = vault_entry if isinstance(vault_entry, dict) else {}
        status = derived_row["status"]
        return {
            "line_id": derived_row["line_id"],
            "status": status,
            "title": derived_row.get("title") or str(v.get("title") or ""),
            "scale": derived_row.get("scale") or str(v.get("scale") or "small"),
            "anchor_ref": derived_row.get("anchor_ref") or str(v.get("anchor_ref") or ""),
            "entry_hook": derived_row.get("entry_hook") or str(v.get("entry_hook") or ""),
            "surface_summary": derived_row.get("surface_summary") or str(v.get("surface_summary") or ""),
            "relation_to_main": derived_row.get("relation_to_main") or str(v.get("relation_to_main") or ""),
            "has_divination_seed": bool(derived_row.get("has_divination_seed") or v.get("divination_seed")),
            "truth_covered": status in ("standby", "active"),
            "reveal_available": status == "resolved",
            "resolution_kind": derived_row.get("resolution_kind"),
            "outcome_summary": derived_row.get("outcome_summary") or "",
            "created_at": v.get("created_at") or "",
        }

    def models_payload(self, cfg):
        choices = director_agent.list_director_model_choices(cfg)
        has_configured = bool((cfg.get("providers") or []) or (cfg.get("roles") or {}))
        return {
            "configured": has_configured or bool(choices.get("options")),
            "model_choices": choices,
        }

    def state(self):
        """Player-safe state: STRICTLY omits `truth_dossier` while standby/active."""
        with self.host.lock:
            cfg = deepcopy(self.host.host_config)
            model_meta = self.models_payload(cfg)
            s = self.host.session
            if s is None:
                return {
                    "ok": True,
                    **model_meta,
                    "standby": None,
                    "active": [],
                    "resolved": [],
                }
            derived = self._derive_states(s)
            vpath = self._vault_path(s)
        vault = self._load_vault(vpath).get("lines") or {}
        standby = (
            self._redacted_entry(derived["standby"], vault.get(derived["standby"]["line_id"]))
            if derived["standby"]
            else None
        )
        active = [self._redacted_entry(r, vault.get(r["line_id"])) for r in derived["active"]]
        resolved = [self._redacted_entry(r, vault.get(r["line_id"])) for r in derived["resolved"]]
        return {
            "ok": True,
            **model_meta,
            "standby": standby,
            "active": active,
            "resolved": resolved,
        }

    def actor_active_payloads(self, s):
        """Returns installed sidequests WITH truth_dossier for Actor anti-book-eating injection.

        Excludes raw `divination_seed` symbol names so raw cards never leak into Actor prose.
        """
        derived = self._derive_states(s)
        if not derived["active"]:
            return []
        vault = self._load_vault(self._vault_path(s)).get("lines") or {}
        out = []
        for row in derived["active"]:
            lid = row["line_id"]
            v = vault.get(lid) if isinstance(vault.get(lid), dict) else {}
            dossier = v.get("truth_dossier") if isinstance(v.get("truth_dossier"), dict) else {}
            out.append({
                "line_id": lid,
                "title": row["title"] or str(v.get("title") or ""),
                "scale": row["scale"],
                "anchor_ref": row["anchor_ref"] or str(v.get("anchor_ref") or ""),
                "entry_hook": row["entry_hook"] or str(v.get("entry_hook") or ""),
                "surface_summary": row["surface_summary"] or str(v.get("surface_summary") or ""),
                "relation_to_main": row["relation_to_main"] or str(v.get("relation_to_main") or ""),
                "truth_dossier": deepcopy(dossier),
            })
        return out

    def director_view(self, s):
        """Full backstage view for Director tools & director_v2 state inspection."""
        derived = self._derive_states(s)
        vault = self._load_vault(self._vault_path(s)).get("lines") or {}

        def enrich(row):
            lid = row["line_id"]
            v = deepcopy(vault.get(lid) or {})
            base = self._redacted_entry(row, v)
            base["truth_dossier"] = v.get("truth_dossier") or {}
            base["divination_seed"] = v.get("divination_seed")
            base["director_check"] = v.get("director_check") or []
            return base

        return {
            "standby": enrich(derived["standby"]) if derived["standby"] else None,
            "active": [enrich(r) for r in derived["active"]],
            "resolved": [enrich(r) for r in derived["resolved"]],
        }

    def generate(self, body):
        payload = body if isinstance(body, dict) else {}
        anchor_hint = str(payload.get("anchor_hint") or "").strip()[:400]
        concern_hint = str(payload.get("concern_hint") or "").strip()[:600]
        relation_hint = str(payload.get("relation_hint") or "").strip()[:400]
        scale = str(payload.get("scale") or "small").strip()
        if scale not in SCALES:
            scale = "small"
        use_symbol_seed = True if payload.get("use_symbol_seed") is None else bool(payload.get("use_symbol_seed"))
        override = _parse_override(payload.get("model_override"))

        with self.host.lock:
            s = self.host._require_game()
            game_id, branch_id = s.game_id, s.branch_id
            vpath = self._vault_path(s)
            cfg = deepcopy(self.host.host_config)

            if self.adapter_override is not None:
                adapter = self.adapter_override
                model_info = {
                    "provider": getattr(adapter, "provider", "fake"),
                    "model": getattr(adapter, "model", None),
                    "kind": "fake",
                }
            else:
                has_configured = bool((cfg.get("providers") or []) or (cfg.get("roles") or {}))
                if override is None and not has_configured:
                    raise HostError(
                        "SIDEQUEST_MODEL_UNAVAILABLE",
                        409,
                        "还没有可用的「支线生成」或导演模型连接，请先到右上角「设置 → 模型连接」配置。",
                    )
                adapter, model_info = director_agent.resolve_director_adapter(
                    cfg,
                    secrets_lookup=self.host.secret_lookup,
                    model_override=override,
                    fallback_purpose="sidequest_gen",
                    transport=self.transport,
                )
                if model_info.get("kind") == "unavailable" or getattr(adapter, "provider", None) == "unavailable":
                    raise HostError(
                        "SIDEQUEST_MODEL_UNAVAILABLE",
                        409,
                        "还没有可用的「支线生成」或导演模型连接，请先到右上角「设置 → 模型连接」配置。",
                    )

            view = s.effective_view()
            slice_data = engine_ops.state_slice(s.state, ("presence", "party", "cast", "plot"), revision=s.revision, scene=s.scene)
            rendered = [e for e in view if e.get("type") == "narration.rendered"]
            recent_beats = [
                str((r.get("payload") or {}).get("prose") or "").strip()[:500]
                for r in rendered[-4:]
                if str((r.get("payload") or {}).get("prose") or "").strip()
            ]
            standing_rows = mem.standing(s)
            existing_titles = [r["title"] for r in self._derive_states(s)["ordered"] if r.get("title")]
            camp = s.state.get("campaign") or {}
            module_id = str(camp.get("module_id") or "")
            module_name = str(camp.get("name") or module_id or "当前冒险")

        # Draw optional single tonal seed AFTER context snapshot and BEFORE generator call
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
        scale_note = "小型支线（2-3 场，围绕 1 个核心锚点、1 次关键揭晓/转念、不破坏主线节奏）" if scale == "small" else "中型支线（5-6 场，围绕 1 条主题张力、两方真实所求、3 次逐步揭晓与 1 个两难抉择）"

        system_prompt = (
            "你是《路标台》的「单盲盖牌支线生成器（sidequest_gen）」。\n"
            "原则：\n"
            "1. 准备稿分为「玩家表象层（entry_hook / surface_summary，严禁剧透幕后真相）」与「幕后真相底牌 truth_dossier（给后续演员透底以防吃书，并在收束后才向玩家翻牌）」。\n"
            "2. 严格遵守以下导演支线准入与创作基准（锚点替换测试成立、玩家不知真相前眼前有可接触之人/事、不预写玩家唯一解法与固定结局）：\n\n"
            + method_text
        )

        context_json = json.dumps({
            "module": module_name,
            "presence": slice_data.get("presence"),
            "plot": slice_data.get("plot"),
            "party": [{"name": p.get("name"), "class": p.get("class"), "level": p.get("level")} for p in slice_data.get("party") or []],
            "cast_social": slice_data.get("cast", {}).get("social") or [],
            "standing": standing_rows[:12],
            "recent_beats": recent_beats,
            "existing_sidequests": existing_titles,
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
                    "SIDEQUEST_MODEL_UNAVAILABLE",
                    409,
                    "当前环境找不到可用的本地模型命令，请在「设置 → 模型连接」配置 HTTP API 连接。",
                )
            raise HostError("SIDEQUEST_GENERATION_FAILED", 502, detail or "支线生成未能完成，请稍后重试。")

        try:
            parsed = _extract_json_dict(result.reply_text)
        except Exception as exc:
            raise HostError("SIDEQUEST_INVALID_OUTPUT", 502, f"支线生成返回格式异常：{exc}") from exc

        title = str(parsed.get("title") or "").strip() or "未命名支线"
        anchor_ref = str(parsed.get("anchor_ref") or anchor_hint or module_name).strip()
        entry_hook = str(parsed.get("entry_hook") or "").strip() or "近旁似乎有一桩尚未说清来龙去脉的事找上了队伍。"
        surface_summary = str(parsed.get("surface_summary") or entry_hook).strip()
        relation_to_main = str(parsed.get("relation_to_main") or "").strip() or "影响当前局的人际条件或路线选择。"
        tone_hint = str(parsed.get("tone_hint") or "").strip()
        if divination_seed is not None:
            divination_seed["tone_hint"] = tone_hint
        dossier = _normalize_dossier(
            parsed.get("truth_dossier"),
            fallback_theme=tone_hint,
            fallback_causality=str(parsed.get("real_causality") or ""),
        )
        director_check = _safe_str_list(parsed.get("director_check"))

        line_id = f"sq-{ev.new_ulid()}"
        created_at = ev.now_iso()
        vault_record = {
            "line_id": line_id,
            "created_at": created_at,
            "scale": scale,
            "title": title,
            "anchor_ref": anchor_ref,
            "entry_hook": entry_hook,
            "surface_summary": surface_summary,
            "relation_to_main": relation_to_main,
            "divination_seed": divination_seed,
            "truth_dossier": dossier,
            "director_check": director_check,
        }

        with self.host.lock:
            s = self.host._require_game()
            if s.game_id != game_id or s.branch_id != branch_id:
                raise HostError("SIDEQUEST_CONTEXT_CHANGED", 409, "生成期间当前局或分支已切换，请重试。")
            derived = self._derive_states(s)
            vault = self._load_vault(vpath)
            vault.setdefault("lines", {})[line_id] = vault_record
            self._save_vault(vpath, vault)

            drafts = []
            if derived["standby"] is not None:
                prev = derived["standby"]
                drafts.append(ev.draft(
                    "sidequest.dismissed",
                    {"line_id": prev["line_id"], "title": prev["title"], "reason": "superseded"},
                    source="author",
                ))
            drafts.append(ev.draft(
                "sidequest.line_generated",
                {
                    "line_id": line_id,
                    "title": title,
                    "scale": scale,
                    "anchor_ref": anchor_ref,
                    "entry_hook": entry_hook,
                    "surface_summary": surface_summary,
                    "relation_to_main": relation_to_main,
                    "has_divination_seed": divination_seed is not None,
                    "truth_covered": True,
                },
                source="author",
            ))
            envs = self.host._commit(s, drafts, request_id=f"sqgen-{line_id}", state_changed=False)
            derived_after = self._derive_states(s)

        standby_row = derived_after["standby"]
        standby_out = (
            self._redacted_entry(standby_row, vault_record)
            if standby_row and standby_row["line_id"] == line_id
            else {
                "line_id": line_id,
                "status": "standby",
                "title": title,
                "scale": scale,
                "anchor_ref": anchor_ref,
                "entry_hook": entry_hook,
                "surface_summary": surface_summary,
                "relation_to_main": relation_to_main,
                "has_divination_seed": divination_seed is not None,
                "truth_covered": True,
                "reveal_available": False,
                "resolution_kind": None,
                "outcome_summary": "",
                "created_at": created_at,
            }
        )
        return {
            "ok": True,
            "standby": standby_out,
            "truth_covered": True,
            "divination_seed_used": divination_seed is not None,
            "seq": envs[-1]["seq"],
            "model": result.model or model_info.get("model"),
            "usage": deepcopy(result.usage),
        }

    def confirm(self, body):
        payload = body if isinstance(body, dict) else {}
        line_id = str(payload.get("line_id") or "").strip()
        if not line_id:
            raise HostError("VALIDATION", 422, "缺 line_id")
        with self.host.lock:
            s = self.host._require_game()
            derived = self._derive_states(s)
            row = derived["by_id"].get(line_id)
            if row is None:
                raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{line_id}")
            if row["status"] == "active":
                return self.state()
            if row["status"] != "standby":
                raise HostError("SIDEQUEST_INVALID_TRANSITION", 409, "当前只有待用状态的支线可以确认进入。")
            envs = self.host._commit(
                s,
                [ev.draft(
                    "sidequest.confirmed",
                    {
                        "line_id": line_id,
                        "title": row["title"],
                        "anchor_ref": row["anchor_ref"],
                        "entry_hook": row["entry_hook"],
                    },
                    source="player",
                )],
                request_id=f"sqconfirm-{line_id}",
                state_changed=False,
            )
        out = self.state()
        out["confirmed_line_id"] = line_id
        out["seq"] = envs[-1]["seq"]
        return out

    def dismiss(self, body):
        payload = body if isinstance(body, dict) else {}
        line_id = str(payload.get("line_id") or "").strip()
        reason = str(payload.get("reason") or "player_skipped").strip()[:200]
        if not line_id:
            raise HostError("VALIDATION", 422, "缺 line_id")
        with self.host.lock:
            s = self.host._require_game()
            derived = self._derive_states(s)
            row = derived["by_id"].get(line_id)
            if row is None:
                raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{line_id}")
            if row["status"] == "dismissed":
                return self.state()
            if row["status"] != "standby":
                raise HostError("SIDEQUEST_INVALID_TRANSITION", 409, "只有尚未进入的待用支线可以暂不进入。")
            self.host._commit(
                s,
                [ev.draft(
                    "sidequest.dismissed",
                    {"line_id": line_id, "title": row["title"], "reason": reason},
                    source="player",
                )],
                request_id=f"sqdismiss-{line_id}-{reason}",
                state_changed=False,
            )
        return self.state()

    def resolve(self, body):
        payload = body if isinstance(body, dict) else {}
        line_id = str(payload.get("line_id") or "").strip()
        if not line_id:
            raise HostError("VALIDATION", 422, "缺 line_id")
        resolution_kind = str(payload.get("resolution_kind") or "completed").strip()
        if resolution_kind not in RESOLUTION_KINDS:
            resolution_kind = "completed"
        outcome_summary = str(payload.get("outcome_summary") or "").strip()[:1000]
        with self.host.lock:
            s = self.host._require_game()
            derived = self._derive_states(s)
            row = derived["by_id"].get(line_id)
            if row is None:
                raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{line_id}")
            if row["status"] not in ("active", "resolved"):
                raise HostError("SIDEQUEST_INVALID_TRANSITION", 409, "只有进行中的支线才能收束翻牌。")
            if row["status"] == "active":
                self.host._commit(
                    s,
                    [ev.draft(
                        "sidequest.resolved",
                        {
                            "line_id": line_id,
                            "title": row["title"],
                            "resolution_kind": resolution_kind,
                            "outcome_summary": outcome_summary,
                        },
                        source="player",
                    )],
                    request_id=f"sqresolve-{line_id}",
                    state_changed=False,
                )
        revealed = self.reveal(line_id)
        revealed["state"] = self.state()
        return revealed

    def reveal(self, line_id):
        lid = str(line_id or "").strip()
        if not lid:
            raise HostError("VALIDATION", 422, "缺 line_id")
        with self.host.lock:
            s = self.host._require_game()
            derived = self._derive_states(s)
            row = derived["by_id"].get(lid)
            if row is None:
                raise HostError("SIDEQUEST_NOT_FOUND", 404, f"未找到支线记录：{lid}")
            if row["status"] != "resolved":
                raise HostError(
                    "SIDEQUEST_STILL_COVERED",
                    409,
                    "这条支线尚未收束，幕后底牌仍在盖住状态；收束后即可翻开对照。",
                )
            vpath = self._vault_path(s)
        vault_entry = (self._load_vault(vpath).get("lines") or {}).get(lid) or {}
        return {
            "ok": True,
            "line_id": lid,
            "title": row["title"] or str(vault_entry.get("title") or ""),
            "scale": row["scale"],
            "anchor_ref": row["anchor_ref"],
            "entry_hook": row["entry_hook"],
            "surface_summary": row["surface_summary"],
            "relation_to_main": row["relation_to_main"],
            "resolution_kind": row["resolution_kind"],
            "outcome_summary": row["outcome_summary"],
            "truth_dossier": deepcopy(vault_entry.get("truth_dossier") or {}),
            "divination_seed": deepcopy(vault_entry.get("divination_seed")),
            "director_check": deepcopy(vault_entry.get("director_check") or []),
        }

    def player_view(self, s):
        """Single-blind safe view: hides truth_dossier/divination_seed until `resolved`."""
        derived = self._derive_states(s)
        vault = self._load_vault(self._vault_path(s)).get("lines") or {}

        def resolved_entry(row):
            lid = row["line_id"]
            v = deepcopy(vault.get(lid) or {})
            base = self._redacted_entry(row, v)
            base["truth_dossier"] = v.get("truth_dossier") or {}
            base["divination_seed"] = v.get("divination_seed")
            base["director_check"] = v.get("director_check") or []
            return base

        return {
            "standby": self._redacted_entry(derived["standby"], vault.get(derived["standby"]["line_id"]))
            if derived["standby"]
            else None,
            "active": [self._redacted_entry(r, vault.get(r["line_id"])) for r in derived["active"]],
            "resolved": [resolved_entry(r) for r in derived["resolved"]],
        }

    def rehydrate_packet(self, s, packet):
        """Restore `truth_dossier` from disk vault when reusing an audited `input_packet`."""
        if s is None or not isinstance(packet, dict):
            return packet
        sq_list = packet.get("active_sidequests")
        if not isinstance(sq_list, list) or not sq_list:
            return packet
        vault = self._load_vault(self._vault_path(s)).get("lines") or {}
        if not vault:
            return packet
        out = deepcopy(packet)
        rehydrated = []
        changed = False
        for item in out.get("active_sidequests") or []:
            if not isinstance(item, dict):
                rehydrated.append(item)
                continue
            lid = item.get("line_id")
            v = vault.get(lid) if lid else None
            if "truth_dossier" not in item and isinstance(v, dict) and isinstance(v.get("truth_dossier"), dict):
                entry = dict(item)
                entry.pop("truth_covered", None)
                entry["truth_dossier"] = deepcopy(v["truth_dossier"])
                rehydrated.append(entry)
                changed = True
            else:
                rehydrated.append(item)
        if not changed:
            return packet
        out["active_sidequests"] = rehydrated
        return out

    def redact_trace_payload(self, s, payload, *, branch_id=None):
        """Redact unresolved sidequest `truth_dossier` and secret strings from trace/snapshot payloads."""
        if s is None or not isinstance(payload, dict):
            return payload
        derived = self._derive_states(s, branch_id=branch_id)
        resolved_ids = {r["line_id"] for r in derived["resolved"]}
        vault_lines = self._load_vault(self._vault_path(s)).get("lines") or {}
        covered_records = [rec for lid, rec in vault_lines.items() if lid not in resolved_ids]
        if not covered_records:
            return payload

        secrets = []
        seen_secrets = set()
        for rec in covered_records:
            for sec in _collect_secret_strings(rec):
                if sec not in seen_secrets:
                    seen_secrets.add(sec)
                    secrets.append(sec)
        secrets.sort(key=len, reverse=True)

        def scrub_nested_json(node):
            if isinstance(node, list):
                return [scrub_nested_json(x) for x in node]
            if isinstance(node, dict):
                out_node = {}
                covered_line = "line_id" in node and node.get("line_id") not in resolved_ids
                for k, v in node.items():
                    if k == "truth_dossier" and (covered_line or "line_id" not in node):
                        out_node["truth_covered"] = True
                        continue
                    if k == "divination_seed" and (covered_line or "line_id" not in node):
                        continue
                    out_node[k] = scrub_nested_json(v)
                return out_node
            return node

        def scrub_text(text):
            if not isinstance(text, str) or not text:
                return text

            def replace_fenced(match):
                raw_json = match.group(1)
                try:
                    parsed = json.loads(raw_json)
                except Exception:
                    return match.group(0)
                if isinstance(parsed, dict) and (
                    isinstance(parsed.get("active_sidequests"), list)
                    or "truth_dossier" in raw_json
                    or "divination_seed" in raw_json
                ):
                    scrubbed = scrub_nested_json(redact_sidequest_packet(parsed, resolved_ids=resolved_ids))
                    return "```json\n" + json.dumps(scrubbed, ensure_ascii=False, indent=1) + "\n```"
                return match.group(0)

            out_text = _FENCED_JSON_RE.sub(replace_fenced, text)
            stripped = out_text.lstrip()
            if stripped.startswith("{") and ("active_sidequests" in out_text or "truth_dossier" in out_text):
                try:
                    parsed = json.loads(out_text)
                    if isinstance(parsed, dict):
                        out_text = json.dumps(
                            scrub_nested_json(redact_sidequest_packet(parsed, resolved_ids=resolved_ids)),
                            ensure_ascii=False,
                            indent=1,
                        )
                except Exception:
                    pass
            for sec in secrets:
                if sec in out_text:
                    out_text = out_text.replace(sec, REDACTED_MASK)
            return out_text

        def sync_sections(sections, messages):
            if not isinstance(sections, list):
                return
            for sec in sections:
                if not isinstance(sec, dict):
                    continue
                has_text = isinstance(sec.get("text"), str)
                if has_text:
                    sec["text"] = scrub_text(sec["text"])
                    sec["character_count"] = len(sec["text"])
                idx = sec.get("message_index")
                if not (isinstance(idx, int) and not isinstance(idx, bool) and isinstance(messages, list) and 0 <= idx < len(messages)):
                    continue
                content = (messages[idx] or {}).get("content")
                if not isinstance(content, str):
                    continue
                msg_len = len(content)
                if sec.get("kind") == "input_packet":
                    sec["start"] = 0
                    sec["end"] = msg_len
                    if not has_text:
                        sec["character_count"] = msg_len
                elif isinstance(sec.get("end"), int) and isinstance(sec.get("start"), int):
                    end = min(sec["end"], msg_len)
                    start = min(max(0, sec["start"]), end)
                    sec["start"] = start
                    sec["end"] = end
                    if not has_text:
                        sec["character_count"] = end - start

        def mask_any_strings(node):
            if isinstance(node, str):
                return scrub_text(node)
            if isinstance(node, list):
                return [mask_any_strings(item) for item in node]
            if isinstance(node, dict):
                cleaned = scrub_nested_json(node)
                return {k: mask_any_strings(v) for k, v in cleaned.items()}
            return node

        def scrub_scope(obj):
            if not isinstance(obj, dict):
                return
            if isinstance(obj.get("input_packet"), dict):
                obj["input_packet"] = redact_sidequest_packet(obj["input_packet"], resolved_ids=resolved_ids)
            if isinstance(obj.get("system"), str):
                obj["system"] = scrub_text(obj["system"])
            if isinstance(obj.get("user"), str):
                obj["user"] = scrub_text(obj["user"])
            messages = obj.get("messages")
            if isinstance(messages, list):
                for msg in messages:
                    if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                        msg["content"] = scrub_text(msg["content"])
                if isinstance(obj.get("character_count"), dict):
                    counts = [
                        {
                            "message_index": i,
                            "role": (m or {}).get("role"),
                            "characters": len((m or {}).get("content") or ""),
                        }
                        for i, m in enumerate(messages)
                    ]
                    obj["character_count"]["messages"] = counts
                    if obj["character_count"].get("total") is not None:
                        obj["character_count"]["total"] = sum(row["characters"] for row in counts)
            sync_sections(obj.get("sections"), messages)
            pb = obj.get("prompt_blocks")
            if isinstance(pb, dict):
                sync_sections(pb.get("sections"), messages)

        out = deepcopy(payload)
        scrub_scope(out)
        if isinstance(out.get("prompt"), dict):
            scrub_scope(out["prompt"])
        for extra_key in ("director", "guidance"):
            if out.get(extra_key) is not None:
                out[extra_key] = mask_any_strings(out[extra_key])
        return out
