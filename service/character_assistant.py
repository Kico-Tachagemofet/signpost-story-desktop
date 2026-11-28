"""Live multi-turn Character Assistant powered by the shared Director Agent core."""
from __future__ import annotations

from copy import deepcopy

from . import director_agent
from .host import HostError
from .model_layer import CancelToken

_ASSISTANT_SYSTEM = """你是「路标台」的角色卡随行顾问（改卡助手），熟悉 DND 5e 规则构筑与文学向长线角色扮演。

工作原则：
1. 与玩家围绕角色语气、过往关系、模组开局衔接、等级装备与法术搭配进行自然、犀利的讨论，不擅自替玩家修改或保存角色库原卡。
2. 全程使用自然流畅的中文 Markdown 回复；不要输出裸 JSON 代码块。
3. 仅当玩家明确希望生成一段可以直接放进「本版微调 / 补充说明」的成稿时，才调用 `propose_persona_notes` 提交一份可直接填入表单的草案；纯粹讨论、分析、给点子时只用文字回复即可。
4. 保持建议贴合角色当前基础设定与本版标签，避免脱离设定硬塞陌生剧情。"""

_ASSISTANT_TOOLS = [
    {
        "name": "propose_persona_notes",
        "description": "当玩家明确需要一段可一键填入「本版微调 / 补充说明」文本框的文字草案时调用；不会自动保存角色卡。",
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "description": "一句话说明这段微调草案的用途，例如「补强开局口吻与防备状态」。",
                },
                "notes_text": {
                    "type": "string",
                    "description": "可直接填入「本版微调 / 补充说明」的正文草案。",
                },
            },
            "required": ["notes_text"],
            "additionalProperties": False,
        },
    }
]


def _build_character_brief(character):
    info = character if isinstance(character, dict) else {}
    name = str(info.get("name") or "").strip() or "未命名角色"
    class_summary = str(info.get("class_summary") or "").strip()
    raw_tags = info.get("tags") if isinstance(info.get("tags"), list) else []
    tags = [str(t).strip() for t in raw_tags if str(t or "").strip()][:12]
    persona_text = str(info.get("persona_text") or "").strip()
    persona_notes = str(info.get("persona_notes") or "").strip()

    lines = [f"- 角色名：{name}"]
    if class_summary:
        lines.append(f"- 职业与等级：{class_summary}")
    if tags:
        lines.append(f"- 版本标签：{' · '.join(tags)}")
    if persona_text:
        snippet = persona_text[:6000] + ("…" if len(persona_text) > 6000 else "")
        lines.append(f"\n### 当前基础设定全文\n{snippet}")
    else:
        lines.append("- 当前基础设定全文：（尚未填写）")
    if persona_notes:
        notes_snip = persona_notes[:2000] + ("…" if len(persona_notes) > 2000 else "")
        lines.append(f"\n### 当前本版微调 / 补充说明\n{notes_snip}")
    else:
        lines.append("- 当前本版微调：（尚未填写）")
    return "\n".join(lines)


def _normalize_history(raw_history):
    if not isinstance(raw_history, list):
        return []
    out = []
    for item in raw_history[-16:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if role not in ("user", "assistant"):
            continue
        content = str(item.get("content") or item.get("text") or "").strip()
        if content:
            out.append({"role": role, "content": content[:8000]})
    return out


def assistant_models(host_config):
    cfg = host_config if isinstance(host_config, dict) else {}
    choices = director_agent.list_director_model_choices(cfg)
    has_configured = bool((cfg.get("providers") or []) or (cfg.get("roles") or {}))
    return {"ok": True, "configured": has_configured or bool(choices.get("options")), "model_choices": choices}


def assistant_chat(
    host_config,
    body,
    *,
    secrets_lookup=None,
    adapter_override=None,
    transport=None,
):
    payload = body if isinstance(body, dict) else {}
    text = str(payload.get("text") or "").strip()
    if not text:
        raise HostError("VALIDATION", 422, "请先写下想和改卡助手讨论的内容。")
    if len(text) > 8000:
        raise HostError("VALIDATION", 422, "单条消息请控制在 8000 字以内。")

    cfg = host_config if isinstance(host_config, dict) else {}
    model_override = None
    raw_override = payload.get("model_override")
    if isinstance(raw_override, dict) and raw_override.get("provider_id"):
        model_override = {
            "provider_id": str(raw_override["provider_id"]).strip(),
            "model": str(raw_override["model"]).strip() if isinstance(raw_override.get("model"), str) and raw_override["model"].strip() else None,
        }

    if adapter_override is not None:
        adapter = adapter_override
        model_info = {
            "provider": getattr(adapter, "provider", "fake"),
            "model": getattr(adapter, "model", None),
        }
    else:
        has_configured = bool((cfg.get("providers") or []) or (cfg.get("roles") or {}))
        if model_override is None and not has_configured:
            raise HostError(
                "CHARACTER_ASSISTANT_MODEL_UNAVAILABLE",
                409,
                "还没有可用的导演或叙述模型连接，请先到右上角「设置 → 模型连接」配置。",
            )
        adapter, model_info = director_agent.resolve_director_adapter(
            cfg,
            secrets_lookup=secrets_lookup,
            model_override=model_override,
            fallback_purpose="director",
            transport=transport,
        )
        if model_info.get("kind") == "unavailable" or getattr(adapter, "provider", None) == "unavailable":
            raise HostError(
                "CHARACTER_ASSISTANT_MODEL_UNAVAILABLE",
                409,
                "还没有可用的导演或叙述模型连接，请先到右上角「设置 → 模型连接」配置。",
            )

    brief = _build_character_brief(payload.get("character"))
    history = _normalize_history(payload.get("history"))
    proposal_holder = {}

    def execute_tool(name, arguments):
        if name != "propose_persona_notes":
            return {"status": "error", "result": {"ok": False, "detail": f"未知工具：{name}"}, "label": f"未知工具 {name}", "summary": ""}
        args = arguments if isinstance(arguments, dict) else {}
        notes_text = str(args.get("notes_text") or "").strip()
        summary = str(args.get("summary") or "").strip() or "本版微调草案"
        if not notes_text:
            return {"status": "error", "result": {"ok": False, "detail": "notes_text 不能为空。"}, "label": "草案为空", "summary": ""}
        proposal_holder["summary"] = summary
        proposal_holder["notes_text"] = notes_text
        return {
            "result": {"ok": True, "summary": summary, "note": "已整理为可一键填入「本版微调」的草案（未保存原卡）。"},
            "label": "整理本版微调草案",
            "summary": summary,
        }

    result = director_agent.run_director_agent(
        adapter,
        model_info,
        _ASSISTANT_SYSTEM,
        brief,
        history,
        text,
        _ASSISTANT_TOOLS,
        execute_tool,
        CancelToken(),
        max_steps=4,
    )
    if result.status != "ok":
        err_kind = (result.error or {}).get("kind") if isinstance(result.error, dict) else None
        detail = (result.error or {}).get("detail") if isinstance(result.error, dict) else None
        if err_kind in ("not_installed", "missing_binary") or (isinstance(detail, str) and ("未安装" in detail or "找不到" in detail)):
            raise HostError(
                "CHARACTER_ASSISTANT_MODEL_UNAVAILABLE",
                409,
                "还没有可用的导演或叙述模型连接，请先到右上角「设置 → 模型连接」配置。",
            )
        raise HostError("CHARACTER_ASSISTANT_FAILED", 502, detail or "改卡助手未能完成本次回复，请稍后重试。")

    return {
        "ok": True,
        "reply_text": result.reply_text,
        "model": result.model or model_info.get("model"),
        "suggested_summary": proposal_holder.get("summary") or "",
        "suggested_notes": proposal_holder.get("notes_text") or "",
        "usage": deepcopy(result.usage),
    }
