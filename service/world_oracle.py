"""On-demand World Omen / Yin-Cup Downgrade & Sandbox Emergence Verdict Packet service."""
from __future__ import annotations

from copy import deepcopy
import json
import re

from . import director_agent, events as ev, sanxiang_cards
from .host import HostError
from .model_layer import CancelToken

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?(.*?)\r?\n?```$", re.DOTALL | re.IGNORECASE)

EMERGENCE_KINDS = ("遭遇定性", "行动结算", "NPC初遇")

_OMEN_SYSTEM = (
    "你是桌面文游「世界外应与环境氛围层」的渲染器。"
    "这不是某位角色开口说话，而是周围世界对玩家此刻投来意念的一记轻量环境外应（一阵风、一道光影、物件微动、空气温度或无意听见的声响）。"
    "要求克制、具象、可被下一拍正文自然承接，绝不写神棍解释或说教。"
)

_EMERGENCE_SYSTEM = (
    "你是跑团文游「沙盒涌现判定包」的极简译象器。"
    "后端真随机已锁死事件类型/成败/态度，你只负责把抽取符号在当前场景上下文里嚼成朴素、具体、画面感强的大白话素材。"
    "严禁写长篇散文，严禁在结果文本中出现任何牌名、卦名、星象术语，也不要对锁定结果翻案。"
)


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


def _clean_context_note(raw):
    text = str(raw or "").strip()
    return text[:2000]


class WorldOracleService:
    """Provides on-demand ambient world omens and emergence verdict packets."""

    def __init__(self, host, *, adapter_override=None, transport=None, rng=None):
        self.host = host
        self.adapter_override = adapter_override
        self.transport = transport
        self.rng = rng
        host.world_oracle = self

    def models(self):
        with self.host.lock:
            cfg = deepcopy(self.host.host_config)
        choices = director_agent.list_director_model_choices(cfg)
        has_configured = bool((cfg.get("providers") or []) or (cfg.get("roles") or {}))
        return {
            "ok": True,
            "configured": has_configured or bool(choices.get("options")),
            "model_choices": choices,
        }

    def _resolve_and_call(self, model_override, system_prompt, user_prompt, *, fallback_purpose="director_light"):
        with self.host.lock:
            cfg = deepcopy(self.host.host_config)
        override = _parse_override(model_override)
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
                    "WORLD_ORACLE_MODEL_UNAVAILABLE",
                    409,
                    "还没有可用的导演或叙述模型连接，请先到右上角「设置 → 模型连接」配置。",
                )
            adapter, model_info = director_agent.resolve_director_adapter(
                cfg,
                secrets_lookup=self.host.secret_lookup,
                model_override=override,
                fallback_purpose=fallback_purpose,
                transport=self.transport,
            )
            if model_info.get("kind") == "unavailable" or getattr(adapter, "provider", None) == "unavailable":
                raise HostError(
                    "WORLD_ORACLE_MODEL_UNAVAILABLE",
                    409,
                    "还没有可用的导演或叙述模型连接，请先到右上角「设置 → 模型连接」配置。",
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
                    "WORLD_ORACLE_MODEL_UNAVAILABLE",
                    409,
                    "当前环境找不到可用的本地模型命令，请在「设置 → 模型连接」配置 HTTP API 连接。",
                )
            raise HostError("WORLD_ORACLE_FAILED", 502, detail or "世界外应推演未成功完成，请稍后重试。")

        try:
            data = _extract_json_dict(result.reply_text)
        except Exception as exc:
            raise HostError("WORLD_ORACLE_INVALID_OUTPUT", 502, f"世界外应返回格式异常：{exc}") from exc

        return data, {
            "model": result.model or model_info.get("model"),
            "usage": deepcopy(result.usage),
        }

    def _scene_snippet(self):
        with self.host.lock:
            s = self.host.session
            if s is None:
                return {"open": False, "read_only": True, "summary": ""}
            view = s.effective_view()
            loc_id = (s.state.get("presence") or {}).get("location_id") or ""
            rendered = [e for e in view if e.get("type") == "narration.rendered"]
            last_prose = ""
            if rendered:
                last_prose = str((rendered[-1].get("payload") or {}).get("prose") or "").strip()
                if len(last_prose) > 800:
                    last_prose = last_prose[-800:]
            parts = []
            if loc_id:
                parts.append(f"当前地点：{loc_id}")
            if last_prose:
                parts.append(f"最近一拍正文节选：{last_prose}")
            return {
                "open": True,
                "read_only": bool(getattr(s, "read_only", False)) or s.storage_pending is not None,
                "summary": "\n".join(parts),
            }

    def _try_import_constraint(self, *, subject, tools, raw_symbols, question, reading_text, attitude, wants):
        with self.host.lock:
            s = self.host.session
            if s is None or bool(getattr(s, "read_only", False)) or s.storage_pending is not None:
                return None
        rid = f"wo-{ev.new_ulid()}"
        draw_id = f"dr-{ev.new_ulid()}"
        payload = {
            "import_request_id": rid,
            "into": "constraint",
            "purpose": "scene_field",
            "subject": subject,
            "sidebar_session_id": "world-oracle",
            "draw_id": draw_id,
            "tools": list(tools),
            "raw": deepcopy(raw_symbols),
            "question": question,
            "reading": {
                "reading_id": f"rd-{ev.new_ulid()}",
                "text": reading_text,
                "pipeline": "world_oracle/1",
                "call_ref": rid,
            },
            "content": {
                "attitude": attitude,
                "wants": wants,
            },
        }
        return self.host.imports(payload)

    def cast_omen(self, body):
        payload = body if isinstance(body, dict) else {}
        intent = str(payload.get("intent") or "").strip()
        if not intent:
            raise HostError("VALIDATION", 422, "请先写下想向世界投出的一念或氛围问题。")
        if len(intent) > 2000:
            raise HostError("VALIDATION", 422, "问题请控制在 2000 字以内。")
        context_note = _clean_context_note(payload.get("context_note"))
        downgraded_from = str(payload.get("downgraded_from") or "").strip() or None
        auto_import = True if payload.get("auto_import") is None else bool(payload.get("auto_import"))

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

        scene_info = self._scene_snippet()
        ctx_lines = [scene_info["summary"]]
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

        parsed, meta = self._resolve_and_call(payload.get("model_override"), _OMEN_SYSTEM, user_prompt)
        omen_text = str(parsed.get("omen") or "").strip() or "窗外风向忽然偏了一瞬，廊下的阴影也跟着挪了半寸。"
        sign_text = str(parsed.get("sign") or "").strip()
        sources_text = str(parsed.get("sources") or "").strip() or symbols_fold

        downgraded_note = (
            "由于刚才掷出阴杯，直接求问未现身，世界已代为回应一记侧面外应。"
            if downgraded_from == "spirit_yin_cup"
            else ""
        )

        receipt = None
        if auto_import:
            attitude_plain = f"世界外应：{omen_text}" + (f"（细微征兆：{sign_text}）" if sign_text else "")
            wants_plain = "将这记具体环境征兆自然融入下一拍的场景细节与氛围描写；保持第三人称克制观察，不解释吉凶，严禁提及任何占卜牌名、卦名或符号术语。"
            receipt = self._try_import_constraint(
                subject="世界外应（阴杯转置）" if downgraded_from else "世界外应",
                tools=list(raw_symbols.keys()),
                raw_symbols=raw_symbols,
                question=intent,
                reading_text=symbols_fold,
                attitude=attitude_plain,
                wants=wants_plain,
            )

        return {
            "ok": True,
            "kind": "omen",
            "intent": intent,
            "omen": omen_text,
            "sign": sign_text,
            "sources": sources_text,
            "downgraded_from": downgraded_from,
            "downgraded_note": downgraded_note,
            "symbols_fold": symbols_fold,
            "raw_symbols": raw_symbols,
            "import_receipt": receipt,
            "model": meta["model"],
            "usage": meta["usage"],
        }

    def cast_emergence(self, body):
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

        scene_info = self._scene_snippet()
        ctx_line = f"\n补充背景：{context_note}" if context_note else ""
        scene_block = f"{scene_info['summary']}{ctx_line}".strip() or "（当前自由沙盒场景）"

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
            parsed, meta = self._resolve_and_call(payload.get("model_override"), _EMERGENCE_SYSTEM, user_prompt)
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
            parsed, meta = self._resolve_and_call(payload.get("model_override"), _EMERGENCE_SYSTEM, user_prompt)
            tone = str(parsed.get("基调") or jj["verdict"]).strip()
            what = str(parsed.get("是什么") or f"这次行动按「{jj['verdict']}」当场落定。").strip()
            hook = str(parsed.get("钩子") or "—").strip()
            locked = {"类型": "—", "基调": tone, "结算": jj["verdict"], "态度": "—"}
            raw_symbols = {"jiaobei": jiao, "sanxiang": sx}
            symbols_fold = f"筊杯：{jiao['label']} · 三相牌：{sx['num']} {sx['name']}/{sx['ji']}"
            locked_plain = f"行动结果已锁定为【{jj['verdict']}】（质感：{tone}）"
        else:  # NPC初遇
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
            parsed, meta = self._resolve_and_call(payload.get("model_override"), _EMERGENCE_SYSTEM, user_prompt)
            tone = str(parsed.get("基调") or jj["attitude"]).strip()
            what = str(parsed.get("是什么") or "迎面遇上一位立场未明的当地人物。").strip()
            hook = str(parsed.get("钩子") or "他似乎正盯着眼前的某种利益或顾虑。").strip()
            locked = {"类型": "—", "基调": tone, "结算": "—", "态度": jj["attitude"]}
            raw_symbols = {"lenormand": ln2, "jiaobei": jiao}
            symbols_fold = f"雷诺曼：{ln2[0]['label']} / {ln2[1]['label']} · 筊杯：{jiao['label']}"
            locked_plain = f"初遇 NPC 初始态度已锁定为【{jj['attitude']}】（印象：{tone}）"

        # 符号原值严禁进 packet_text（只在 symbols_fold 中保留供折叠旁置核对）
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

        receipt = None
        if auto_import:
            wants_plain = f"【内容素材】{what}" + (f"；【核心张力】{hook}" if hook and hook != "—" else "") + "。严格按锁定结论写进下一拍具体场景，禁止改判、复述判定包或出现任何牌名/卦名。"
            receipt = self._try_import_constraint(
                subject=f"涌现判定·{kind}",
                tools=list(raw_symbols.keys()),
                raw_symbols=raw_symbols,
                question=trigger,
                reading_text=symbols_fold,
                attitude=locked_plain,
                wants=wants_plain,
            )

        return {
            "ok": True,
            "kind": kind,
            "trigger": trigger,
            "locked": locked,
            "content_fields": {"what": what, "hook": hook, "tone": tone},
            "packet_text": packet_text,
            "symbols_fold": symbols_fold,
            "raw_symbols": raw_symbols,
            "import_receipt": receipt,
            "model": meta["model"],
            "usage": meta["usage"],
        }
