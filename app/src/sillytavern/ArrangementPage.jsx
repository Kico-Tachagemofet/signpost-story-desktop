import React, { useEffect, useMemo, useRef, useState } from 'react';
import { MODES } from './labels.js';
import { ApplicationPreview, SourceSelect, markedPrivate } from './shared.jsx';
import { groupPresetRecords, presetEnabledIds, sourceKey, sourceLabel, togglePresetPrompt } from './model.js';
import { PresetEditor } from './PresetEditor.jsx';

const HARD_RULES_TEMPLATE = `【本分支硬规则 · 高于角色卡/世界书/预设/旧文】
1. 当前模式：灵体（未显化）。Leon 没有实体，不能移动/拿起/扫落任何现实物体，不能实际抱起或搬运 Ada。
2. 所有接触都是幻触：可以有温度、压力、重量感、呼吸感、拥抱/被环住的感觉，但现实物体和 Ada 的身体不被实际位移。若本场明确写“显化”，才允许实体接触；显化时体温偏热。
3. 幻触的温度是温热的，接近或高于正常体温；禁止冷/凉/冰/尸体般的手、唇、皮肤、胸口。预设里的“温差”按“他比她热”执行；cold/cool 只形容态度，不形容体温。
4. Ada 是凡人，不是吸血鬼新娘/衍体；BG3 转化线是另一条时间线，不适用于本分支。
5. 本体论细节可以模糊；但物理边界、体温、身份这三条不可模糊。预设里的“器物交互”在本分支只用于声音/感知/能量/语言，不移动实物；“写影不写形”不改变物理边界。旧文/记忆/预设若冲突，以本条为准。
6. 年龄与认知边界：Leon 的真实年龄比万年更老，具体数字是黑箱；目前阶段他并没有告知 Ada，所以 Ada 的认知里他是理所应当的“二百来岁”——这是 Ada 的有限认知，不是叙述者事实。游戏写的 200 余岁只是 Larian/BG3 版本，不是他的完整年龄。不要写“for two hundred years…”作为他的总年龄、全部创伤、全部等待或全部经验；“两百年”只能在明确限定为 Cazador 手下那段衍体时期时使用，默认少用/不用。不要改写成“正好一万岁/十万岁”这种精确数字。年龄被问到时，他不主动交出真实数字，Ada 可以继续以为他二百来岁；叙述者不要替 Ada 确认这个数字。`;

const ROLE_LABELS = { system: '系统', user: '用户', assistant: '演员' };

function parseGlossaryBatchLines(raw) {
  const out = [];
  for (const rawLine of String(raw || '').split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    const match = line.match(/^([^=\t]+?)(?:\s*(?:=|->|\t)\s*(.*))?$/);
    if (!match) continue;
    const source = match[1].trim();
    const target = (match[2] ?? '').trim();
    if (source) out.push({ source, target });
  }
  return out;
}

function StGlossarySection({ state, controller, params, onOpenSettings }) {
  const theaterId = state.view?.scope?.theater_id || null;
  const hasTheater = Boolean(theaterId);
  const translationMode = state.translationMode === 'bilingual' || state.translationMode === 'zh_only' ? state.translationMode : 'off';
  const [isOpen, setIsOpen] = useState(() => Boolean(params?.openGlossary));
  const [glossaryScope, setGlossaryScope] = useState(() => (hasTheater ? 'theater' : 'global'));
  const [batchText, setBatchText] = useState('');
  const [savingGlossary, setSavingGlossary] = useState(false);
  const [saveNote, setSaveNote] = useState('');
  const [saveError, setSaveError] = useState('');

  useEffect(() => {
    if (params?.openGlossary) setIsOpen(true);
  }, [params?.openGlossary]);

  useEffect(() => {
    if (!hasTheater && glossaryScope === 'theater') setGlossaryScope('global');
  }, [hasTheater, glossaryScope]);

  useEffect(() => {
    if (!isOpen && !state.translationStatus) return;
    void controller.loadTranslationStatus?.(theaterId);
  }, [isOpen, theaterId]);

  const savedEntries = glossaryScope === 'theater' && hasTheater
    ? (state.translationStatus?.theater_glossary || [])
    : (state.translationStatus?.global_glossary || []);
  const scopeIdentity = JSON.stringify([glossaryScope, theaterId || '']);
  const savedSig = JSON.stringify([glossaryScope, theaterId || '', savedEntries]);
  const [rows, setRows] = useState(() => savedEntries.map(item => ({ source: item.source || '', target: item.target || '' })));
  const [rowsDirty, setRowsDirty] = useState(false);
  const lastSigRef = useRef(savedSig);
  const lastScopeRef = useRef(scopeIdentity);

  useEffect(() => {
    const scopeSwitched = lastScopeRef.current !== scopeIdentity;
    if (scopeSwitched || (lastSigRef.current !== savedSig && !rowsDirty)) {
      lastScopeRef.current = scopeIdentity;
      lastSigRef.current = savedSig;
      setRows(savedEntries.map(item => ({ source: item.source || '', target: item.target || '' })));
      setRowsDirty(false);
    }
  }, [scopeIdentity, savedSig, rowsDirty]);

  const theaterCount = (state.translationStatus?.theater_glossary || []).length;
  const globalCount = (state.translationStatus?.global_glossary || []).length;
  const modeLabel = translationMode === 'bilingual' ? '逐段对照' : translationMode === 'zh_only' ? '仅看译文' : '已关闭';
  const statusObj = state.translationStatus;
  const quotaText = statusObj
    ? `${statusObj.configured ? '密钥已就绪' : '未配置密钥'} · 本月已用 ${Number(statusObj.used_chars || 0).toLocaleString('en-US')}${(Number.isInteger(statusObj.monthly_char_limit) ? statusObj.monthly_char_limit : 450000) > 0 ? ` / ${(Number.isInteger(statusObj.monthly_char_limit) ? statusObj.monthly_char_limit : 450000).toLocaleString('en-US')}` : '（不限）'} 字符`
    : '展开后自动读取本月额度与词表';

  const updateRow = (idx, field, value) => {
    setRowsDirty(true);
    setSaveNote('');
    setSaveError('');
    setRows(prev => prev.map((row, i) => (i === idx ? { ...row, [field]: value } : row)));
  };

  const removeRow = idx => {
    setRowsDirty(true);
    setSaveNote('');
    setSaveError('');
    setRows(prev => prev.filter((_, i) => i !== idx));
  };

  const addRow = () => {
    setRowsDirty(true);
    setSaveNote('');
    setSaveError('');
    setRows(prev => [...prev, { source: '', target: '' }]);
  };

  const applyBatchPaste = () => {
    const parsed = parseGlossaryBatchLines(batchText);
    if (!parsed.length) return;
    setRowsDirty(true);
    setSaveError('');
    setRows(prev => {
      const next = [...prev];
      for (const item of parsed) {
        const key = item.source.toLowerCase();
        const found = next.findIndex(r => (r.source || '').trim().toLowerCase() === key);
        if (found >= 0) next[found] = { source: item.source, target: item.target };
        else next.push({ source: item.source, target: item.target });
      }
      return next;
    });
    setBatchText('');
    setSaveNote(`已解析追加 ${parsed.length} 条词条，点击「保存词表」即可生效。`);
  };

  const saveGlossary = async () => {
    if (savingGlossary || typeof controller.saveTranslationGlossary !== 'function') return;
    setSavingGlossary(true);
    setSaveNote('');
    setSaveError('');
    try {
      const cleaned = rows
        .map(row => ({ source: String(row.source || '').trim(), target: String(row.target || '').trim() }))
        .filter(row => row.source.length > 0);
      await controller.saveTranslationGlossary(glossaryScope, cleaned, theaterId);
      setRows(cleaned);
      setRowsDirty(false);
      setSaveNote(`词表已保存（共 ${cleaned.length} 条）${translationMode !== 'off' ? '，当前页译文已触发更新。' : '。'}`);
    } catch (err) {
      setSaveError(err?.message || '词表保存未成功，请稍后重试。');
    } finally {
      setSavingGlossary(false);
    }
  };

  return <details className="st-block st-glossary-panel" open={isOpen}
    onToggle={event => { if (event?.currentTarget) setIsOpen(Boolean(event.currentTarget.open)); }}>
    <summary>
      <span>中英对照与专有名词表</span>
      <small>{modeLabel} · {hasTheater ? `本剧场 ${theaterCount} / 全局 ${globalCount} 条` : `全局 ${globalCount} 条`}</small>
    </summary>
    <div className="st-glossary-body">
      <div className="st-glossary-bar">
        <div className="st-segmented" role="group" aria-label="中英对照模式">
          <button type="button" aria-pressed={translationMode === 'off'} onClick={() => controller.setTranslationMode?.('off')}>关闭</button>
          <button type="button" aria-pressed={translationMode === 'bilingual'} onClick={() => controller.setTranslationMode?.('bilingual')}>逐段对照</button>
          <button type="button" aria-pressed={translationMode === 'zh_only'} onClick={() => controller.setTranslationMode?.('zh_only')}>仅看译文</button>
        </div>
        {onOpenSettings && <button type="button" className="button small" onClick={() => onOpenSettings('translation')}>配置翻译 Key</button>}
      </div>
      <p className="st-glossary-quota">{quotaText}</p>
      <div className="st-glossary-scopes" role="group" aria-label="专有名词作用域">
        <button type="button" className="st-wb-filter-pill" aria-pressed={glossaryScope === 'theater'} disabled={!hasTheater}
          onClick={() => { setGlossaryScope('theater'); setSaveNote(''); setSaveError(''); }}>
          本剧场专属{hasTheater ? `（${theaterCount}）` : '（未打开剧场）'}
        </button>
        <button type="button" className="st-wb-filter-pill" aria-pressed={glossaryScope === 'global'}
          onClick={() => { setGlossaryScope('global'); setSaveNote(''); setSaveError(''); }}>
          全局通用（{globalCount}）
        </button>
      </div>
      <p className="st-note">指定专有名词固定译法；右侧译名留空则翻译时保留原英文不译（本剧场词条优先于全局词条）。</p>
      <div className="st-glossary-rows">
        {rows.map((row, idx) => <div className="st-fields-two st-glossary-row" key={idx}>
          <label className="st-field">
            <span>原词</span>
            <input
              aria-label={`英文原词 ${idx + 1}`}
              value={row.source}
              placeholder="英文原词，如 Waterdeep"
              onChange={event => updateRow(idx, 'source', event.target.value)}
            />
          </label>
          <div className="st-glossary-target-cell">
            <label className="st-field">
              <span>指定译名（留空保留原英文）</span>
              <input
                aria-label={`指定译名 ${idx + 1}`}
                value={row.target}
                placeholder="指定译名（留空则保留原英文），如 深水城"
                onChange={event => updateRow(idx, 'target', event.target.value)}
              />
            </label>
            <button type="button" className="text-button danger st-glossary-remove" onClick={() => removeRow(idx)}>删除</button>
          </div>
        </div>)}
        {!rows.length && <p className="st-note">当前范围还没有词条，可点下方「+ 添加词条」或批量粘贴。</p>}
      </div>
      <div className="st-actions">
        <button type="button" className="button small" onClick={addRow}>+ 添加词条</button>
        <button type="button" className="button small primary" disabled={savingGlossary} onClick={saveGlossary}>
          {savingGlossary ? '正在保存…' : '保存词表'}
        </button>
      </div>
      {saveError && <p className="st-error-text" role="alert">{saveError}</p>}
      {saveNote && <p className="st-note" role="status">{saveNote}</p>}
      <details className="st-glossary-batch">
        <summary>批量粘贴（每行：原词 = 译名）</summary>
        <div className="st-glossary-batch-body">
          <label className="st-field">
            <span>每行一条；留空等号右侧表示保留原英文</span>
            <textarea
              rows="4"
              aria-label="批量粘贴专有名词"
              value={batchText}
              placeholder={'Waterdeep = 深水城\nCandlekeep = 烛堡\nObserver_One ='}
              onChange={event => setBatchText(event.target.value)}
            />
          </label>
          <div className="st-actions">
            <button type="button" className="button small" disabled={!batchText.trim()} onClick={applyBatchPaste}>解析并填入词表</button>
          </div>
        </div>
      </details>
    </div>
  </details>;
}

export function ArrangementPage({ state, controller, blocked, params, onOpenSettings }) {
  const current = state.view?.arrangement;
  const [arrangement, setArrangement] = useState(() => ({
    mode: 'preset', preset: null, enabled_prompt_ids: [], private_prompt_ids: [], package_ids: [], direction: '', hard_rules: '',
    ...current,
  }));
  const [busy, setBusy] = useState(false);
  const [presetEditorOpen, setPresetEditorOpen] = useState(false);
  const [presetQuery, setPresetQuery] = useState('');
  const [openSections, setOpenSections] = useState({});
  const [allowMultiSections, setAllowMultiSections] = useState({});
  const openedPresetEditor = useRef(null);
  const signature = JSON.stringify([state.view?.scope?.theater_id, state.view?.scope?.branch_id, current]);
  useEffect(() => { setArrangement({ mode: 'preset', preset: null, enabled_prompt_ids: [], private_prompt_ids: [], package_ids: [], direction: '', hard_rules: '', ...current }); }, [signature]);
  const update = values => { controller.clearApplyPreview(); setArrangement(previous => ({ ...previous, ...values })); };
  const entry = arrangement.preset ? state.directories[sourceKey(arrangement.preset)] : null;
  const records = (entry?.data?.records || []).filter(record => record.record_type === 'preset_prompt');
  const privateIds = records.filter(markedPrivate).map(record => record.identifier).filter(Boolean);
  const sections = useMemo(() => groupPresetRecords(records), [records]);
  const needle = presetQuery.trim().toLowerCase();
  const visibleSections = useMemo(() => {
    if (!needle) return sections.map(section => ({ ...section, matchedItems: section.items }));
    return sections.map(section => ({
      ...section,
      matchedItems: section.items.filter(record =>
        `${record.name || ''} ${record.identifier || ''} ${record.text || ''}`.toLowerCase().includes(needle)
        || section.title.toLowerCase().includes(needle)),
    })).filter(section => section.matchedItems.length > 0);
  }, [sections, needle]);

  useEffect(() => {
    if (!arrangement.preset) return;
    if (state.directories[sourceKey(arrangement.preset)]) return;
    void controller.loadDirectory(arrangement.preset.source_id, arrangement.preset.version);
  }, [arrangement.preset?.source_id, arrangement.preset?.version]);

  // Selecting a preset inherits saved defaults or the switches already on in the source file, once per preset.
  const inherited = useRef('');
  useEffect(() => {
    if (!arrangement.preset || entry?.status !== 'ready') return;
    const key = sourceKey(arrangement.preset);
    if (inherited.current === key) return;
    inherited.current = key;
    if ((arrangement.enabled_prompt_ids || []).length) return;
    const catSource = state.catalog?.sources?.find(item => item.source_id === arrangement.preset.source_id);
    const defaults = catSource?.defaults || {};
    const validIds = new Set(records.filter(r => r.is_divider !== true).map(r => r.identifier || r.record_id));
    const defaultIds = Array.isArray(defaults.enabled_prompt_ids)
      ? defaults.enabled_prompt_ids.filter(id => validIds.has(id))
      : [];
    const ids = defaultIds.length ? defaultIds : presetEnabledIds(records);
    const nextPatch = {};
    if (ids.length) {
      nextPatch.enabled_prompt_ids = ids;
      nextPatch.private_prompt_ids = privateIds;
    }
    if (!arrangement.direction && defaults.direction) nextPatch.direction = defaults.direction;
    if (!arrangement.hard_rules && defaults.hard_rules) nextPatch.hard_rules = defaults.hard_rules;
    if (Object.keys(nextPatch).length) update(nextPatch);
  }, [entry?.status, arrangement.preset?.source_id, arrangement.preset?.version]);

  useEffect(() => {
    const request = params?.presetEditor || params?.workbench;
    if (!request || openedPresetEditor.current === request) return;
    if (!arrangement.preset || entry?.status !== 'ready' || !records.length) return;
    openedPresetEditor.current = request;
    setPresetEditorOpen(true);
  }, [params?.presetEditor, params?.workbench, entry?.status, records.length, arrangement.preset?.source_id, arrangement.preset?.version]);

  if (!state.view) return <div className="st-page">
    <StGlossarySection state={state} controller={controller} params={params} onOpenSettings={onOpenSettings} />
    <p className="st-note">还没有打开小剧场。</p>
  </div>;

  const payload = { ...arrangement,
    preset: arrangement.mode === 'preset' ? arrangement.preset : null,
    private_prompt_ids: arrangement.mode === 'preset' ? (records.length ? privateIds : arrangement.private_prompt_ids) : [],
    enabled_prompt_ids: arrangement.mode === 'preset' ? (arrangement.enabled_prompt_ids || []) : [],
    package_ids: arrangement.mode === 'literary' ? arrangement.package_ids : [] };
  const canApply = arrangement.mode === 'literary' || Boolean(arrangement.preset);
  const selectedPresetName = sourceLabel(state.catalog, arrangement.preset, '已选预设');
  const currentPresetName = sourceLabel(state.catalog, current?.preset, '当前预设');
  const presetPending = arrangement.mode === 'preset' && arrangement.preset
    && (!current?.preset || sourceKey(arrangement.preset) !== sourceKey(current.preset));
  const directorPreview = state.applyPreview?.director_request_id ? state.applyPreview : null;
  const selectedSet = new Set(arrangement.enabled_prompt_ids || []);

  const apply = async () => {
    if (!canApply || blocked) return;
    setBusy(true);
    try { await controller.adoptArrangement(payload); } finally { setBusy(false); }
  };

  return <div className="st-page">
    <StGlossarySection state={state} controller={controller} params={params} onOpenSettings={onOpenSettings} />
    {directorPreview && <div className="st-director-preview-banner" role="status">
      <div>
        <strong>正在检查导演建议的完整预览</strong>
        <p className="st-note">预览不会改动当前剧场已生效的设置；你可以直接应用这份建议，或查看下方详细差异。</p>
      </div>
      <div className="st-actions">
        <button type="button" className="button primary small" disabled={blocked || busy}
          onClick={() => controller.adoptDirectorCandidate(directorPreview.director_request_id, { persistDefaults: false })}>
          仅应用到本剧场
        </button>
        <button type="button" className="button small" disabled={blocked || busy}
          onClick={() => controller.adoptDirectorCandidate(directorPreview.director_request_id, { persistDefaults: true })}>
          应用并存为全局默认
        </button>
        <button type="button" className="text-button" onClick={() => controller.clearApplyPreview()}>关闭预览</button>
      </div>
    </div>}
    <p className="st-note">现在生效：{MODES[current?.mode] || '还没设文风'}{current?.preset ? ` · ${currentPresetName} · v${current.preset.version}` : ''}。换了之后只影响以后发出去的内容；已有正文和原文件不变。</p>
    <div className="st-segmented" role="group" aria-label="文风来源">
      {Object.entries(MODES).map(([id, label]) => <button type="button" key={id} aria-pressed={arrangement.mode === id} onClick={() => update({ mode: id })}>{label}</button>)}
    </div>
    {arrangement.mode === 'preset' ? <>
      <SourceSelect catalog={state.catalog} kinds={['preset']} label="已保存的预设" value={arrangement.preset} onChange={source => { update({ preset: source, enabled_prompt_ids: [], private_prompt_ids: [] }); if (source) void controller.loadDirectory(source.source_id, source.version); }} />
      {arrangement.preset && <button type="button" className="button small" onClick={() => controller.loadDirectory(arrangement.preset.source_id, arrangement.preset.version, { force: true })}>读取条目</button>}
      {presetPending && <p className="st-warning" role="status">已选「{selectedPresetName} · v{arrangement.preset.version}」，但还没应用。点下面的「用这个文风」才生效。</p>}
      {entry?.status === 'loading' && <p className="st-note" role="status">正在读取…</p>}
      {records.length > 0 && <>
        <div className="st-preset-toolbar">
          <label className="st-field st-preset-search">搜索预设条目
            <input value={presetQuery} onChange={event => setPresetQuery(event.target.value)} placeholder="搜索分组、条目名或正文…" />
          </label>
          <div className="st-actions">
            <button type="button" className="text-button" onClick={() => setOpenSections(Object.fromEntries(sections.map(s => [s.id, true])))}>全部展开</button>
            <button type="button" className="text-button" onClick={() => setOpenSections(Object.fromEntries(sections.map(s => [s.id, false])))}>全部收起</button>
            <button type="button" className="text-button" onClick={() => { const ids = presetEnabledIds(records); update({ enabled_prompt_ids: ids, private_prompt_ids: privateIds }); }}>恢复原文件勾选</button>
            <button type="button" className="button small" disabled={blocked} onClick={() => setPresetEditorOpen(true)}>编辑条目 / 正文</button>
          </div>
        </div>
        <div className="st-preset-sections">
          {visibleSections.map(section => {
            const selectedInSection = section.items.filter(item => selectedSet.has(item.identifier || item.record_id)).length;
            const allowMulti = allowMultiSections[section.id] === true;
            const isOpen = needle ? true : Boolean(openSections[section.id]);
            return <details className="st-preset-section" key={section.id} open={isOpen}
              onToggle={event => {
                if (needle) return;
                const nextOpen = event.currentTarget.open;
                setOpenSections(prev => prev[section.id] === nextOpen ? prev : { ...prev, [section.id]: nextOpen });
              }}>
              <summary className="st-preset-section-head">
                <span className="st-preset-section-title">
                  {section.title}
                  {section.exclusive && !/选一|单选|互斥/.test(section.title) ? '（选一）' : ''}
                </span>
                <small className="st-preset-section-count">· 已选 {selectedInSection}/{section.items.length}</small>
              </summary>
              <div className="st-preset-section-body">
                {section.exclusive && <label className="st-check st-section-multi">
                  <input type="checkbox" checked={allowMulti} onChange={event => setAllowMultiSections(prev => ({ ...prev, [section.id]: event.target.checked }))} />
                  <span>允许同组多选（默认互斥单选）</span>
                </label>}
                <ul className="st-preset-item-list">
                  {section.matchedItems.map((record, idx) => {
                    const id = record.identifier || record.record_id;
                    const checked = selectedSet.has(id);
                    return <li key={id || idx} className={`st-preset-item${checked ? ' is-selected' : ''}`}>
                      <label className="st-preset-item-row">
                        <input type="checkbox" aria-label={`选择 ${record.name || id}`} checked={checked}
                          onChange={() => update({
                            enabled_prompt_ids: togglePresetPrompt(records, arrangement.enabled_prompt_ids, id, { allowMulti }),
                          })} />
                        <span className="st-preset-item-name">{record.name || record.comment || id}</span>
                        <small className="st-preset-item-meta">
                          {ROLE_LABELS[record.role] || record.role || ''}
                          {record.order != null ? ` · 顺 ${record.order}` : ''}
                          {markedPrivate(record) ? ' · 私人' : ''}
                        </small>
                      </label>
                      {record.text && <details className="st-preset-item-text"><summary>看正文</summary><pre>{record.text}</pre></details>}
                    </li>;
                  })}
                </ul>
              </div>
            </details>;
          })}
          {!visibleSections.length && <p className="st-note">没有匹配的预设条目。</p>}
        </div>
      </>}
    </> : <>
      <p className="st-note">用完整的文风原文和选中的文风包，按原顺序；不会叠加酒馆预设或 DND 规则。</p>
      <div className="st-style-packages">{(state.catalog?.style_packages || []).map(item => <label className="st-check" key={item.id}>
        <input type="checkbox" checked={arrangement.package_ids.includes(item.id)} onChange={() => update({ package_ids: arrangement.package_ids.includes(item.id) ? arrangement.package_ids.filter(id => id !== item.id) : [...arrangement.package_ids, item.id] })} />
        <span>{item.name}<small>v{item.version}</small></span></label>)}
        {!state.catalog?.style_packages?.length && <p className="st-note">文风库里还没有可用的包。</p>}</div>
    </>}
    <label className="st-field">这次想怎么写<textarea rows="3" value={arrangement.direction || ''} onChange={event => update({ direction: event.target.value })} placeholder="选填：一句话说明氛围、节奏或视角。" /></label>
    <label className="st-field">最后发送的硬规则<textarea rows="8" value={arrangement.hard_rules || ''} onChange={event => update({ hard_rules: event.target.value })} placeholder="这段会拼在最终交接之后发送，优先级最高。写“必须/禁止”的短句，别写长篇设定。" /></label>
    <div className="st-actions">
      <button type="button" className="button small" onClick={() => update({ hard_rules: HARD_RULES_TEMPLATE })}>填入灵体/体温推荐规则</button>
    </div>
    <p className="st-note">硬规则会出现在这次请求的最后一条；如果它和世界书、记忆或预设冲突，以它为准。</p>
    <ApplicationPreview state={state} controller={controller} blocked={blocked || busy} title="换文风会变成这样" />
    <div className="st-apply-bar">
      <span className="st-apply-reason">{busy ? '正在应用…' : canApply ? '' : '先选一份预设或一个文风包'}</span>
      <div className="st-actions">
        {arrangement.mode === 'preset' && arrangement.preset && <button type="button" className="button" disabled={blocked || busy}
          onClick={() => controller.saveSourceDefaults({
            source_id: arrangement.preset.source_id,
            kind: 'preset',
            defaults: {
              enabled_prompt_ids: arrangement.enabled_prompt_ids || [],
              direction: arrangement.direction || '',
              hard_rules: arrangement.hard_rules || '',
            },
          })}>存为该预设默认</button>}
        <button type="button" className="button primary" disabled={blocked || busy || !canApply} onClick={apply}>用这个文风</button>
      </div>
    </div>
    {presetEditorOpen && arrangement.preset && <PresetEditor
      records={records}
      selected={arrangement.enabled_prompt_ids || []}
      source={{ ...arrangement.preset, filename: selectedPresetName }}
      onClose={() => setPresetEditorOpen(false)}
      onApplySelection={ids => { update({ enabled_prompt_ids: ids }); setPresetEditorOpen(false); }}
      onSave={async entries => {
        const result = await controller.savePresetCopy({
          source_id: arrangement.preset.source_id,
          base_version: arrangement.preset.version,
          entries,
        });
        if (!result) return null;
        const checked = entries.filter(item => item.enabled && !item.is_divider).map(item => item.identifier);
        update({ preset: result.source, enabled_prompt_ids: checked, private_prompt_ids: [] });
        return result;
      }}
      onSaveAndApply={async entries => {
        const result = await controller.savePresetCopy({
          source_id: arrangement.preset.source_id,
          base_version: arrangement.preset.version,
          entries,
        });
        if (!result) return null;
        const checked = entries.filter(item => item.enabled && !item.is_divider).map(item => item.identifier);
        const nextArrangement = {
          ...payload,
          mode: 'preset',
          preset: result.source,
          enabled_prompt_ids: checked,
          private_prompt_ids: [],
        };
        update({ preset: result.source, enabled_prompt_ids: checked, private_prompt_ids: [] });
        await controller.adoptArrangement(nextArrangement);
        return result;
      }} />}
  </div>;
}
