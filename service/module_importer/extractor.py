"""DeepSeek-Flash 3-pass few-shot extractor and deterministic fake extractor."""
from __future__ import annotations

from copy import deepcopy
import json
import os
import re
from typing import Any, Callable

from service import model_layer
from service.model_layer import (
    CancelToken,
    ModelRequest,
    OpenAICompatAdapter,
    RETRYABLE_KINDS,
    can_retry,
)
from .compiler import SPOILER_CUES_RE, sanitize_slug, synthesize_srd_statblock
from .prompts import (
    build_pass1_messages,
    build_pass2_messages,
    build_pass3_messages,
    build_repair_messages,
)


_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)
_HEADING_LINE_RE = re.compile(
    r"^(?:#{1,4}\s+|(?:[A-Z]\d+|\d+(?:\.\d+)*)[.、:：\s]+|第[一二三四五六七八九十百0-9]+[章节幕节]|"
    r"(?:Chapter|Part|Act|Area|Room)\s+[A-Za-z0-9-]+)",
    re.IGNORECASE,
)

_FAKE_MONSTER_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(?:地精|goblin)", "地精"),
    (r"(?:狗头人|kobold)", "狗头人"),
    (r"(?:骷髅|skeleton)", "骷髅"),
    (r"(?:僵尸|zombie)", "僵尸"),
    (r"(?:狼|wolf)", "狼"),
    (r"(?:强盗|盗贼|bandit|thug)", "强盗"),
    (r"(?:邪教徒|cultist)", "邪教徒"),
    (r"(?:兽人|orc)", "兽人"),
    (r"(?:巨鼠|giant\s*rat)", "巨鼠"),
    (r"(?:巨蜘蛛|蜘蛛|giant\s*spider)", "巨蜘蛛"),
    (r"(?:熊地精|bugbear)", "熊地精"),
    (r"(?:食尸鬼|ghoul)", "食尸鬼"),
    (r"(?:食人魔|ogre)", "食人魔"),
    (r"(?:卫兵|guard)", "卫兵"),
)


class ModuleExtractionError(Exception):
    """Raised when model selection or 3-pass extraction fails."""

    def __init__(self, code: str, detail: str, status: int = 422):
        self.code = code
        self.detail = detail
        self.status = status
        super().__init__(detail)


class ModuleImportOpenAICompatAdapter(OpenAICompatAdapter):
    """OpenAI-compatible adapter requesting JSON object mode & thinking toggle."""

    def _body(self, req: ModelRequest, model: str) -> dict:
        body = super()._body(req, model)
        if getattr(req, "response_schema", None) is not None and not getattr(req, "_omit_response_format", False):
            body["response_format"] = dict(req.response_schema)
        if getattr(req, "_omit_thinking", False):
            for key in ("thinking", "enable_thinking", "reasoning", "reasoning_effort"):
                body.pop(key, None)
        return body


def strip_json_fences(raw_text: str) -> str:
    """Strip reasoning tags and Markdown code fences from raw model text."""
    text = str(raw_text or "").lstrip("\ufeff").strip()
    text = _THINK_BLOCK_RE.sub("", text).strip()
    m = _FENCE_RE.match(text)
    if m:
        text = m.group(1).strip()
    return text


def extract_json_object(raw_text: str) -> dict:
    """Parse a JSON object from potentially fenced or slightly noisy LLM output."""
    cleaned = strip_json_fences(raw_text)
    if not cleaned:
        raise ValueError("模型返回为空，无法解析 JSON")
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
        raise ValueError("顶层 JSON 必须是对象")
    except json.JSONDecodeError:
        pass

    # Fallback: extract first balanced {...} object respecting string literals
    start = cleaned.find("{")
    if start < 0:
        raise ValueError("输出中找不到 JSON 对象起始符号 '{'")
    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(cleaned)):
        ch = cleaned[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                candidate = cleaned[start : idx + 1]
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
                raise ValueError("顶层 JSON 必须是对象")
    raise ValueError("JSON 对象括号未闭合，可能发生截断")


def resolve_extraction_target(
    host: Any,
    *,
    provider_id: str | None = None,
    model: str | None = None,
    adapter: Any = None,
) -> dict:
    """Resolve extraction mode/adapter from explicit arguments and host_config."""
    if adapter is not None:
        prov_name = getattr(adapter, "provider", "custom")
        return {
            "mode": "adapter",
            "adapter": adapter,
            "provider_id": prov_name,
            "kind": prov_name,
            "model": model or getattr(adapter, "model", None) or "custom",
        }

    req_pid = str(provider_id or "").strip()
    req_model = str(model or "").strip() or None
    if req_pid == "fake":
        return {
            "mode": "fake",
            "adapter": None,
            "provider_id": "fake",
            "kind": "fake",
            "model": req_model or "fake",
        }

    cfg = getattr(host, "host_config", None) or {}
    providers = [p for p in (cfg.get("providers") or []) if isinstance(p, dict)]
    roles = cfg.get("roles") if isinstance(cfg.get("roles"), dict) else {}

    chosen_prov = None
    role_model = None

    if req_pid:
        chosen_prov = next((p for p in providers if p.get("id") == req_pid), None)
        if chosen_prov is None:
            raise ModuleExtractionError("PROVIDER_NOT_FOUND", f"找不到模型连接：{req_pid}", status=422)
        for rname in ("module_import", "director_probe", "director_light", "reading", "beat"):
            r = roles.get(rname)
            if isinstance(r, dict) and r.get("provider") == req_pid and r.get("model"):
                role_model = r.get("model")
                break
        if role_model is None:
            for r in roles.values():
                if isinstance(r, dict) and r.get("provider") == req_pid and r.get("model"):
                    role_model = r.get("model")
                    break
    else:
        for rname in ("module_import", "director_probe", "director_light", "reading", "beat"):
            r = roles.get(rname)
            if isinstance(r, dict) and r.get("provider"):
                cand = next((p for p in providers if p.get("id") == r["provider"]), None)
                if cand is not None:
                    chosen_prov = cand
                    role_model = r.get("model")
                    break
        if chosen_prov is None and providers:
            chosen_prov = (
                next((p for p in providers if "deepseek" in str(p.get("id") or "").lower()
                      or "deepseek" in str(p.get("base_url") or "").lower()), None)
                or next((p for p in providers if p.get("kind") == "openai-compatible"), None)
                or next((p for p in providers if p.get("kind") == "fake"), None)
                or providers[0]
            )

    if chosen_prov is None:
        if os.environ.get("DND_APP_TESTING") == "1":
            return {
                "mode": "fake",
                "adapter": None,
                "provider_id": "fake",
                "kind": "fake",
                "model": req_model or "fake",
            }
        raise ModuleExtractionError(
            "MODULE_IMPORT_NO_PROVIDER",
            "尚未配置用于解析模组的模型连接；请在设置中保存连接配置（或测试时选用 fake）。",
            status=422,
        )

    kind = chosen_prov.get("kind")
    pid = chosen_prov.get("id") or kind
    if kind == "fake":
        return {
            "mode": "fake",
            "adapter": None,
            "provider_id": pid,
            "kind": "fake",
            "model": req_model or role_model or "fake",
        }

    chosen_model = req_model or role_model or ("deepseek-chat" if kind == "openai-compatible" else None)
    secrets_lookup = getattr(host, "secret_lookup", None)
    if kind == "openai-compatible":
        built = ModuleImportOpenAICompatAdapter(
            model=chosen_model,
            base_url=chosen_prov.get("base_url"),
            key_ref=chosen_prov.get("key_ref"),
            options=chosen_prov.get("options"),
            secrets_lookup=secrets_lookup,
        )
    else:
        built = model_layer.make_adapter(
            kind,
            model=chosen_model,
            base_url=chosen_prov.get("base_url"),
            key_ref=chosen_prov.get("key_ref"),
            options=chosen_prov.get("options"),
            secrets_lookup=secrets_lookup,
        )
    return {
        "mode": "adapter",
        "adapter": built,
        "provider_id": pid,
        "kind": kind,
        "model": chosen_model,
    }


def _supports_thinking_disable(kind: str | None) -> bool:
    return kind not in ("claude_cli", "codex_cli", "kimi_cli", None)


def _call_json_pass(
    adapter: Any,
    *,
    kind: str | None,
    model: str | None,
    system: str,
    user: str,
    idempotency_key: str,
    pass_name: str,
    schema_hint: str,
    cancel_token: CancelToken | None = None,
) -> dict:
    """Invoke model adapter for a JSON pass with parameter fallback & 1 repair retry."""
    token = cancel_token or CancelToken()
    use_thinking = _supports_thinking_disable(kind)
    use_response_format = kind not in ("claude_cli", "codex_cli", "kimi_cli")
    attempt = 1

    def _run_once(*, sys_txt: str, usr_txt: str, key_suffix: str, thinking_on: bool, rf_on: bool):
        nonlocal attempt
        req = ModelRequest(
            provider=getattr(adapter, "provider", kind or "unknown"),
            model=model or getattr(adapter, "model", "") or "",
            system=sys_txt,
            user=usr_txt,
            idempotency_key=f"{idempotency_key}:{key_suffix}",
            attempt=attempt,
            purpose="module_import",
            max_output_tokens=4096 if kind not in ("claude_cli", "codex_cli", "kimi_cli") else None,
            cancel_token=token,
            response_schema={"type": "json_object"} if rf_on else None,
            key_ref=getattr(adapter, "key_ref", None),
            thinking={"type": "disabled"} if thinking_on else None,
        )
        req._message_options_frozen = True
        if not thinking_on:
            req._omit_thinking = True
        if not rf_on:
            req._omit_response_format = True
        attempt += 1
        return adapter.call(req)

    result = _run_once(
        sys_txt=system,
        usr_txt=user,
        key_suffix="main",
        thinking_on=use_thinking,
        rf_on=use_response_format,
    )

    # Graceful fallback if provider rejects thinking or response_format
    if result.status == "failed" and (result.error or {}).get("kind") == "schema":
        detail_low = str((result.error or {}).get("detail") or "").lower()
        if use_thinking and (
            "thinking" in detail_low
            or "reasoning" in detail_low
            or "enable_thinking" in detail_low
            or "response_format" not in detail_low
        ):
            use_thinking = False
            result = _run_once(
                sys_txt=system,
                usr_txt=user,
                key_suffix="nothink",
                thinking_on=False,
                rf_on=use_response_format,
            )
        if (
            result.status == "failed"
            and (result.error or {}).get("kind") == "schema"
            and use_response_format
        ):
            detail2 = str((result.error or {}).get("detail") or "").lower()
            if "response_format" in detail2 or "json_object" in detail2 or "responsemimetype" in detail2 or not use_thinking:
                use_response_format = False
                result = _run_once(
                    sys_txt=system,
                    usr_txt=user,
                    key_suffix="norf",
                    thinking_on=False,
                    rf_on=False,
                )

    if result.status == "failed" and can_retry(result) and (result.error or {}).get("kind") in RETRYABLE_KINDS:
        result = _run_once(
            sys_txt=system,
            usr_txt=user,
            key_suffix="retry",
            thinking_on=use_thinking,
            rf_on=use_response_format,
        )

    if result.status == "cancelled":
        raise ModuleExtractionError("EXTRACTION_CANCELLED", "模组解析已取消。", status=499)

    raw_text = result.raw_text or ""
    if result.status == "ok":
        try:
            return extract_json_object(raw_text)
        except Exception as exc:
            parse_err = str(exc)
    else:
        err_kind = (result.error or {}).get("kind") or "unknown"
        err_detail = (result.error or {}).get("detail") or "模型调用失败"
        if err_kind == "output_limit" and raw_text.strip():
            parse_err = f"输出达到上限截断：{err_detail}"
        else:
            raise ModuleExtractionError(
                f"MODEL_{err_kind.upper()}",
                f"{pass_name} 模型调用失败：{err_detail}",
                status=502 if err_kind in ("transport", "server", "timeout") else 422,
            )

    # 1 repair retry
    rep_sys, rep_user = build_repair_messages(pass_name, raw_text, parse_err, schema_hint)
    rep_res = _run_once(
        sys_txt=rep_sys,
        usr_txt=rep_user,
        key_suffix="repair",
        thinking_on=use_thinking,
        rf_on=use_response_format,
    )
    if rep_res.status != "ok":
        err_detail = (rep_res.error or {}).get("detail") or parse_err
        raise ModuleExtractionError(
            "EXTRACTION_REPAIR_FAILED",
            f"{pass_name} JSON 修复重试失败：{err_detail}",
            status=422,
        )
    try:
        return extract_json_object(rep_res.raw_text or "")
    except Exception as exc:
        raise ModuleExtractionError(
            "EXTRACTION_INVALID_JSON",
            f"{pass_name} 输出无法解析为合法 JSON：{exc}",
            status=422,
        ) from exc


# ── Deterministic "fake" mode synthesizer ────────────────────────────────────

def _split_anti_spoiler(text: str, title: str = "") -> tuple[str, str]:
    """Deterministically separate player-safe sensory lines from GM secrets/DCs."""
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[。！？.!?\n])\s*", str(text or ""))
        if s.strip()
    ]
    safe_lines: list[str] = []
    secret_lines: list[str] = []
    for sent in sentences:
        if _HEADING_LINE_RE.match(sent) and len(sent) < 60:
            continue
        if SPOILER_CUES_RE.search(sent):
            secret_lines.append(sent)
        else:
            safe_lines.append(sent)
    player_desc = " ".join(safe_lines[:3]).strip()
    if not player_desc:
        clean_title = re.sub(r"^(?:[A-Z]\d+|\d+)[.、\s]*", "", str(title or "")).strip() or "这处区域"
        player_desc = f"步入{clean_title}，空气中带着沉静陌生的气息，四周陈设静候细看。"
    if len(player_desc) > 260:
        player_desc = player_desc[:257].rstrip() + "…"
    gm_notes = "\n".join(secret_lines).strip()
    return player_desc, gm_notes


def _detect_monsters_in_text(text: str) -> list[str]:
    found: list[str] = []
    seen = set()
    low = str(text or "").lower()
    for pattern, canonical in _FAKE_MONSTER_PATTERNS:
        if re.search(pattern, low, re.IGNORECASE) and canonical not in seen:
            seen.add(canonical)
            found.append(canonical)
    return found


def _parse_inline_statblock(name: str, chunks: list[dict]) -> dict:
    """Extract inline AC/HP/CR/attack near monster mentions, falling back to SRD."""
    base = synthesize_srd_statblock(name)
    blob = "\n".join(str(c.get("text") or "") for c in chunks)
    idx = blob.lower().find(name.lower())
    window = blob[max(0, idx - 80) : idx + 320] if idx >= 0 else blob[:400]

    m_ac = re.search(r"(?:AC|护甲等级)\s*[:：]?\s*(\d+)", window, re.IGNORECASE)
    if m_ac:
        base["ac"] = max(1, int(m_ac.group(1)))
    m_hp = re.search(r"(?:HP|生命值)\s*[:：]?\s*(\d+)", window, re.IGNORECASE)
    if m_hp:
        base["hp"] = max(1, int(m_hp.group(1)))
    m_cr = re.search(r"(?:CR|挑战等级)\s*[:：]?\s*([0-9]+(?:/[0-9]+)?)", window, re.IGNORECASE)
    if m_cr:
        base["cr"] = m_cr.group(1)
    m_atk = re.search(r"\+(\d+)\s*(?:to\s*hit|命中)[^;\n]*?(\d*d\d+(?:\s*[+-]\s*\d+)?)", window, re.IGNORECASE)
    if m_atk:
        base["attack"]["bonus"] = int(m_atk.group(1))
        base["attack"]["weapon"] = re.sub(r"\s+", "", m_atk.group(2))
    return base


def _fake_extract(
    ingest_result: dict,
    *,
    module_id_hint: str | None = None,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> dict:
    chunks = list(ingest_result.get("chunks") or [])
    source_name = str(ingest_result.get("source_name") or "imported_module")
    stem = os.path.splitext(os.path.basename(source_name))[0]
    toc = list(ingest_result.get("toc") or [])

    # Derive title
    first_title = ""
    if toc and isinstance(toc[0], dict):
        first_title = str(toc[0].get("title") or "").strip()
    if not first_title and chunks:
        first_title = str(chunks[0].get("title") or "").strip()
    if not first_title:
        first_title = stem

    name_en = first_title if re.search(r"[A-Za-z]", first_title) else stem
    name_zh = first_title if re.search(r"[\u4e00-\u9fff]", first_title) else first_title
    slug = sanitize_slug(module_id_hint or name_en or name_zh, fallback_seed=source_name)

    # Pass 1: topology & manifest
    scene_chunks = [c for c in chunks if c.get("kind_hint") in ("scene", "mixed")] or list(chunks)
    if not scene_chunks:
        scene_chunks = [{"chunk_id": "chunk-0001", "title": name_zh, "page_start": 1, "page_end": 1, "kind_hint": "scene", "text": ""}]

    loc_ids: list[str] = []
    locations: dict[str, dict] = {}
    used_lids: set[str] = set()
    chunk_to_loc: dict[str, str] = {}

    for idx, ch in enumerate(scene_chunks):
        raw_title = str(ch.get("title") or f"area_{idx + 1}").strip()
        lid = sanitize_slug(raw_title, fallback_seed=f"{slug}_{idx}", allow_stormwreck=True)
        base_lid = lid
        n = 2
        while lid in used_lids:
            lid = f"{base_lid}_{n}"
            n += 1
        used_lids.add(lid)
        loc_ids.append(lid)
        chunk_to_loc[str(ch.get("chunk_id") or idx)] = lid
        pdesc, _ = _split_anti_spoiler(ch.get("text") or "", raw_title)
        locations[lid] = {"name": raw_title or lid, "desc": pdesc, "exits": []}

    for i, lid in enumerate(loc_ids):
        exits = []
        if i > 0:
            exits.append(loc_ids[i - 1])
        if i + 1 < len(loc_ids):
            exits.append(loc_ids[i + 1])
        locations[lid]["exits"] = exits

    start_loc = loc_ids[0]
    pass1 = {
        "manifest": {
            "id": slug,
            "name": name_en,
            "name_zh": name_zh,
            "worldview_value": f"{name_en} ({slug})",
            "level_range": "1-3",
            "language": "zh-CN",
            "start": {
                "location": start_loc,
                "act": 1,
                "objective": f"调查{locations[start_loc]['name']}并解开模组谜团",
            },
        },
        "map": {"start": start_loc, "locations": locations},
        "hooks": {
            "schema": 1,
            "act_nodes": {"1": "main.act1"},
            "hooks": [
                {
                    "id": f"hook:loc.{start_loc}.start",
                    "about": f"location:{start_loc}",
                    "text": f"刚抵达{locations[start_loc]['name']}，眼前的线索正等待进一步查探",
                }
            ],
        },
        "world_setting": f"模组《{name_zh}》衍生自 {source_name}。",
    }
    if progress_callback:
        progress_callback("pass1_map", 1, 1)

    # Pass 2: scene anti-spoiler split, encounters, lore
    encounters: dict[str, list[dict]] = {}
    gm_notes: dict[str, str] = {}
    lore_entries: list[dict] = []
    all_hostiles: list[str] = []
    seen_hostiles: set[str] = set()

    for idx, ch in enumerate(scene_chunks):
        lid = chunk_to_loc[str(ch.get("chunk_id") or idx)]
        title = str(ch.get("title") or lid)
        text = str(ch.get("text") or "")
        pdesc, gnote = _split_anti_spoiler(text, title)
        locations[lid]["desc"] = pdesc
        if gnote:
            gm_notes[lid] = gnote

        monsters = _detect_monsters_in_text(text)
        for mname in monsters:
            encounters.setdefault(lid, []).append({
                "name": mname,
                "disposition": "敌对",
                "count": 2 if re.search(r"\b(?:2|3|two|three|两|三)\b", text, re.IGNORECASE) else 1,
                "mode": "可避",
                "label": f"{title} · {mname}",
                "flag": "根据玩家潜行或先手策略决定是否触发战斗",
            })
            if mname not in seen_hostiles:
                seen_hostiles.add(mname)
                all_hostiles.append(mname)

        lore_body = "\n".join(part for part in (f"[公开场景] {pdesc}", f"[GM 机密]\n{gnote}" if gnote else "") if part)
        lore_entries.append({
            "title": f"{title} 场景档案",
            "lore_keywords_zh": [title] + monsters + [name_zh],
            "lore_keywords_en": [lid, slug, "scene"],
            "content": lore_body,
        })
        if progress_callback:
            progress_callback("pass2_scenes", idx + 1, len(scene_chunks))

    # Pass 3: statblocks for all hostiles + any monsters mentioned in statblock chunks
    stat_chunks = [c for c in chunks if c.get("kind_hint") in ("statblock", "mixed")] or chunks
    for ch in stat_chunks:
        for mname in _detect_monsters_in_text(ch.get("text") or ""):
            if mname not in seen_hostiles:
                seen_hostiles.add(mname)
                all_hostiles.append(mname)

    statblocks: dict[str, dict] = {}
    for mname in all_hostiles:
        statblocks[mname] = _parse_inline_statblock(mname, stat_chunks)
    if progress_callback:
        progress_callback("pass3_statblocks", 1, 1)

    return _assemble_draft(pass1, locations, encounters, gm_notes, lore_entries, statblocks)


def _assemble_draft(
    pass1: dict,
    locations: dict[str, dict],
    encounters: dict[str, list[dict]],
    gm_notes: dict[str, str],
    lore_entries: list[dict],
    statblocks: dict[str, dict],
) -> dict:
    manifest = deepcopy(pass1.get("manifest") if isinstance(pass1.get("manifest"), dict) else {})
    raw_map = deepcopy(pass1.get("map") if isinstance(pass1.get("map"), dict) else {})
    hooks = deepcopy(pass1.get("hooks") if isinstance(pass1.get("hooks"), dict) else {})
    world_setting = str(pass1.get("world_setting") or "").strip()
    if not locations and isinstance(raw_map.get("locations"), dict):
        locations = deepcopy(raw_map["locations"])

    return {
        "manifest": manifest,
        "map": {
            "start": raw_map.get("start") or (manifest.get("start") or {}).get("location") or next(iter(locations), ""),
            "locations": locations,
        },
        "encounters": encounters,
        "statblocks": statblocks,
        "hooks": hooks,
        "gm_notes": gm_notes,
        "lore_entries": lore_entries,
        "world_setting": world_setting,
    }


def extract_module(
    ingest_result: dict,
    *,
    host: Any = None,
    provider_id: str | None = None,
    model: str | None = None,
    module_id_hint: str | None = None,
    adapter: Any = None,
    cancel_token: CancelToken | None = None,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> dict:
    """Run the 3-pass DeepSeek-Flash extractor (or fake mode) on ingested chunks."""
    target = resolve_extraction_target(
        host,
        provider_id=provider_id,
        model=model,
        adapter=adapter,
    )
    if target["mode"] == "fake":
        return _fake_extract(
            ingest_result,
            module_id_hint=module_id_hint,
            progress_callback=progress_callback,
        )

    active_adapter = target["adapter"]
    kind = target["kind"]
    active_model = target["model"]
    source_name = str(ingest_result.get("source_name") or "module")
    toc = list(ingest_result.get("toc") or [])
    chunks = list(ingest_result.get("chunks") or [])
    if not chunks:
        raise ModuleExtractionError("EMPTY_CHUNKS", "文档切分后没有可解析的内容片段。", status=422)

    # Pass 1: overview / TOC chunks -> manifest + map topology + hooks
    overview_chunks = [c for c in chunks if c.get("kind_hint") == "overview"]
    if not overview_chunks:
        overview_chunks = chunks[: min(2, len(chunks))]

    p1_sys, p1_usr = build_pass1_messages(
        overview_chunks,
        source_name=source_name,
        toc=toc,
        module_id_hint=module_id_hint,
    )
    pass1 = _call_json_pass(
        active_adapter,
        kind=kind,
        model=active_model,
        system=p1_sys,
        user=p1_usr,
        idempotency_key=f"imp:{sanitize_slug(source_name)}:pass1",
        pass_name="第 1 轮（概览与地图拓扑）",
        schema_hint="{manifest, map, hooks, world_setting}",
        cancel_token=cancel_token,
    )
    if progress_callback:
        progress_callback("pass1_map", 1, 1)

    p1_manifest = pass1.get("manifest") if isinstance(pass1.get("manifest"), dict) else {}
    p1_map = pass1.get("map") if isinstance(pass1.get("map"), dict) else {}
    locations = deepcopy(p1_map.get("locations") if isinstance(p1_map.get("locations"), dict) else {})
    module_title = str(p1_manifest.get("name_zh") or p1_manifest.get("name") or source_name)

    # Pass 2: scene / mixed chunks -> player_desc vs gm_notes + encounters + lore keywords
    scene_chunks = [c for c in chunks if c.get("kind_hint") in ("scene", "mixed")]
    if not scene_chunks:
        scene_chunks = chunks

    encounters: dict[str, list[dict]] = {}
    gm_notes: dict[str, str] = {}
    lore_entries: list[dict] = []
    required_hostiles: list[str] = []
    seen_hostiles: set[str] = set()

    for idx, ch in enumerate(scene_chunks):
        p2_sys, p2_usr = build_pass2_messages(
            ch,
            known_locations=locations,
            module_title=module_title,
        )
        p2_res = _call_json_pass(
            active_adapter,
            kind=kind,
            model=active_model,
            system=p2_sys,
            user=p2_usr,
            idempotency_key=f"imp:{sanitize_slug(source_name)}:pass2:{idx + 1}",
            pass_name=f"第 2 轮（场景 {idx + 1}/{len(scene_chunks)}）",
            schema_hint="{locations, encounters, lore_entries, lore_keywords_zh, lore_keywords_en}",
            cancel_token=cancel_token,
        )

        # Merge Pass 2 locations & strict anti-spoiler split
        p2_locs = p2_res.get("locations")
        if isinstance(p2_locs, list):
            for loc_obj in p2_locs:
                if not isinstance(loc_obj, dict):
                    continue
                lid = str(loc_obj.get("id") or "").strip()
                if not lid:
                    lid = sanitize_slug(loc_obj.get("name") or f"loc_{idx + 1}", fallback_seed=f"p2_{idx}", allow_stormwreck=True)
                existing = locations.get(lid) if isinstance(locations.get(lid), dict) else {}
                name = str(loc_obj.get("name") or existing.get("name") or lid).strip()
                player_desc = str(loc_obj.get("player_desc") or loc_obj.get("desc") or existing.get("desc") or "").strip()
                p2_exits = loc_obj.get("exits") if isinstance(loc_obj.get("exits"), list) else []
                ex_list = list(existing.get("exits") or [])
                merged_exits = list(dict.fromkeys([*ex_list, *p2_exits])) if p2_exits or ex_list else []
                locations[lid] = {"name": name, "desc": player_desc, "exits": merged_exits}
                gnote = str(loc_obj.get("gm_notes") or "").strip()
                if gnote:
                    prev = gm_notes.get(lid, "")
                    gm_notes[lid] = (prev + "\n" + gnote).strip() if prev else gnote
        elif isinstance(p2_res.get("player_desc"), str) or isinstance(p2_res.get("gm_notes"), str):
            lid = str(p2_res.get("location_id") or next(iter(locations), f"scene_{idx + 1}"))
            if lid not in locations:
                locations[lid] = {"name": str(ch.get("title") or lid), "desc": "", "exits": []}
            if isinstance(p2_res.get("player_desc"), str) and p2_res["player_desc"].strip():
                locations[lid]["desc"] = p2_res["player_desc"].strip()
            if isinstance(p2_res.get("gm_notes"), str) and p2_res["gm_notes"].strip():
                prev = gm_notes.get(lid, "")
                gm_notes[lid] = (prev + "\n" + p2_res["gm_notes"].strip()).strip() if prev else p2_res["gm_notes"].strip()

        # Merge encounters and gather 敌对 creature names
        p2_enc = p2_res.get("encounters")
        if isinstance(p2_enc, dict):
            for loc_key, rows in p2_enc.items():
                if not isinstance(rows, list):
                    continue
                bucket = encounters.setdefault(str(loc_key), [])
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    bucket.append(deepcopy(row))
                    disp = str(row.get("disposition") or "敌对").strip()
                    if disp in ("敌对", "hostile", "enemy"):
                        for foe in (row.get("foes") or row.get("怪") or []):
                            if isinstance(foe, dict) and foe.get("name"):
                                fn = str(foe["name"]).strip()
                                if fn and fn not in seen_hostiles:
                                    seen_hostiles.add(fn)
                                    required_hostiles.append(fn)
                        if not (row.get("foes") or row.get("怪")) and row.get("name"):
                            rn = str(row["name"]).strip()
                            if rn and rn not in seen_hostiles:
                                seen_hostiles.add(rn)
                                required_hostiles.append(rn)

        # Merge lore entries + chunk keywords
        chunk_zh = [str(x).strip() for x in (p2_res.get("lore_keywords_zh") or []) if str(x).strip()]
        chunk_en = [str(x).strip() for x in (p2_res.get("lore_keywords_en") or []) if str(x).strip()]
        p2_lore = p2_res.get("lore_entries")
        added_lore = False
        if isinstance(p2_lore, list):
            for item in p2_lore:
                if not isinstance(item, dict) or not str(item.get("content") or "").strip():
                    continue
                entry = deepcopy(item)
                entry["lore_keywords_zh"] = list(entry.get("lore_keywords_zh") or []) + chunk_zh
                entry["lore_keywords_en"] = list(entry.get("lore_keywords_en") or []) + chunk_en
                lore_entries.append(entry)
                added_lore = True
        if not added_lore and (chunk_zh or chunk_en):
            summary_text = str(p2_res.get("gm_notes") or p2_res.get("player_desc") or ch.get("title") or "").strip()
            if summary_text:
                lore_entries.append({
                    "title": str(ch.get("title") or f"场景 {idx + 1}"),
                    "lore_keywords_zh": chunk_zh,
                    "lore_keywords_en": chunk_en,
                    "content": summary_text,
                })

        if progress_callback:
            progress_callback("pass2_scenes", idx + 1, len(scene_chunks))

    # Pass 3: statblock / mixed chunks + all 敌对 names from Pass 2
    stat_chunks = [c for c in chunks if c.get("kind_hint") in ("statblock", "mixed")]
    if not stat_chunks and required_hostiles:
        stat_chunks = chunks

    statblocks: dict[str, dict] = {}
    if stat_chunks or required_hostiles:
        p3_sys, p3_usr = build_pass3_messages(
            stat_chunks,
            required_hostiles=required_hostiles,
            module_title=module_title,
        )
        p3_res = _call_json_pass(
            active_adapter,
            kind=kind,
            model=active_model,
            system=p3_sys,
            user=p3_usr,
            idempotency_key=f"imp:{sanitize_slug(source_name)}:pass3",
            pass_name="第 3 轮（怪物数值提取）",
            schema_hint="{statblocks: {monster_name: {ac, hp, init, cr, behavior, ai, attack}}}",
            cancel_token=cancel_token,
        )
        raw_sb = p3_res.get("statblocks") if isinstance(p3_res.get("statblocks"), dict) else p3_res
        if isinstance(raw_sb, dict):
            for k, v in raw_sb.items():
                if not str(k).startswith("_") and isinstance(v, dict):
                    statblocks[str(k)] = v
    if progress_callback:
        progress_callback("pass3_statblocks", 1, 1)

    return _assemble_draft(pass1, locations, encounters, gm_notes, lore_entries, statblocks)
