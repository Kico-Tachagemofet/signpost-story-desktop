import React, { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { SelectedAbilitySummary } from './combat_v1/SelectedAbilities.jsx';
import { abilitySelection, worldAbilityGroups, worldCommandKey, worldCostLabel, worldGroupResource,
  worldSelectionKey, worldTargetKey, worldVariantLabel } from './world-ability-model.js';
import { actorLayout, setUIHidden, updateActorLayout, useUIPreferences } from './ui-preferences.js';
import { itemId, itemName, itemQuantity, ownedInventory, publicHP, shortcutEntry } from './party-world.js';
import { AbilityGlyph } from './AbilityGlyph.jsx';

const categories = { spells: '法术', class: '职业能力', items: '物品与装备', other: '场外操作' };
const ownName = view => view?.actor?.name || view?.public?.party?.find(row => row.entity_id === view.public.observer_id)?.name || '当前角色';
const activeRows = (group, selection) => group?.rows.filter(row => !group.levels.length || row.command.slot_level === selection?.slotLevel) || [];

function CharacterResources({ view }) {
  const data = view?.public, pool = data?.own_body?.selected_abilities?.bardic_pool;
  return <div className="ability-character"><strong>{ownName(view)}</strong>
    <span>生命 {publicHP(data?.own_body)}</span>
    {pool && <small>吟游激励 {pool.remaining ?? '待同步'} / {pool.capacity ?? '待同步'}</small>}
  </div>;
}

export function WorldAbilityDock({ controller, onOpen, onInventory, onQuickItems, onParty, onHide, blocked = false, sourceKey }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const prefs = useUIPreferences();
  const [adding, setAdding] = useState(null);
  const groups = worldAbilityGroups(state.view);
  const actorId = state.controlledActorId;
  const layout = actorLayout(prefs, state.scope, actorId), editing = layout?.editing === true;
  const inventory = ownedInventory(state.rawView, actorId) || [];
  const sections = [['skills', '技能'], ['items', '物品'], ['equipment', '装备']];
  const entries = [...groups.map(shortcutEntry), ...inventory.filter(item => itemId(item)
    && !groups.some(group => group.key === `item:${itemId(item)}`)).map(item => ({ key: `inventory:${itemId(item)}`,
    name: itemName(item), section: 'items', itemId: itemId(item), pinned: false }))];
  const setLayout = change => updateActorLayout(state.scope, actorId, change);
  useEffect(() => {
    if (!actorId || !state.rawView) return;
    const missing = ['skills', 'items', 'equipment'].filter(section => !Object.hasOwn(layout?.sections || {}, section));
    if (!missing.length) return;
    const sections = Object.fromEntries(missing.map(section =>
      [section, [...entries.filter(row => row.section === section).slice(0, section === 'equipment' ? 2 : 3), null]]));
    setLayout(old => ({ ...old, sections: { ...sections, ...old.sections }, collapsed: old.collapsed || {} }));
  }, [actorId, state.rawView, layout]);
  useEffect(() => { setAdding(null); }, [actorId, state.scope?.game_id, state.scope?.branch_id, editing]);
  const slots = section => layout?.sections?.[section] || [];
  const changeSlot = (section, index, entry) => setLayout(old => ({ ...old, sections: { ...old.sections,
    [section]: (old.sections[section] || []).map((row, i) => i === index ? entry : row) } }));
  const move = (section, from, to) => {
    const values = slots(section);
    if (!editing || from === to || !values[from] || values[from]?.pinned || values[to]?.pinned || to < 0 || to >= values.length) return;
    setLayout(old => { const next = [...old.sections[section]]; [next[from], next[to]] = [next[to], next[from]];
      return { ...old, sections: { ...old.sections, [section]: next } }; });
  };
  const activate = entry => {
    if (editing || blocked) return;
    const iid = entry.itemId || entry.key.replace(/^(item|inventory):/, '');
    const group = groups.find(group => group.key === entry.key || group.key === `item:${iid}`);
    if (group) onOpen(group.key);
    else if (entry.itemId || /^(item|inventory):/.test(entry.key)) onInventory?.(entry.itemId || entry.key.replace(/^(item|inventory):/, ''));
    else { controller.setSelection({ groupKey: entry.key, optionId: '', command: null, slotLevel: null, inputs: {} }); onOpen(); }
  };
  useEffect(() => {
    const hotkey = event => {
      const target = event.target;
      if (event.defaultPrevented || event.repeat || event.ctrlKey || event.metaKey || event.altKey || editing || blocked || prefs.hidden?.hotbar
          || document.querySelector('dialog[open]') || target?.closest?.('input, textarea, select, [contenteditable]:not([contenteditable="false"])')) return;
      const index = '1234567890'.indexOf(event.key);
      if (index < 0) return;
      const entry = sections.filter(([section]) => !layout?.collapsed?.[section]).flatMap(([section]) => slots(section))[index];
      if (entry) { event.preventDefault(); activate(entry); }
    };
    document.addEventListener('keydown', hotkey);
    return () => document.removeEventListener('keydown', hotkey);
  }, [layout, groups, editing, blocked, prefs.hidden?.hotbar]);
  if (prefs.hidden?.hotbar) return <div className="ui-recovery hotbar-recovery"><button type="button" onClick={() => setUIHidden('hotbar', false)}>显示快捷栏</button></div>;
  let number = 0;
  return <section className={`ability-dock compact-hotbar ${editing ? 'editing' : ''}`} aria-label="当前能力与物品栏">
    <div className="hotbar-heading"><CharacterResources view={state.view} />
      <div className="hotbar-tools"><button type="button" onClick={onQuickItems}>随身物品</button><button type="button" onClick={() => onInventory?.()}>完整背包</button><button type="button" onClick={onParty}>队伍</button>
        <button type="button" disabled={!actorId || state.pending} aria-pressed={editing} onClick={() => { controller.cancelPreview(); setLayout({ editing: !editing }); }}>{editing ? '锁定布局' : '编辑布局'}</button>
        <button type="button" onClick={() => { onHide?.(); setUIHidden('hotbar', true); }}>隐藏快捷栏</button>
        <button type="button" className="ability-open" disabled={editing || blocked} onClick={() => onOpen()} aria-controls="world-ability-drawer">{state.selection ? '继续选择' : '全部能力'} ⌃</button></div>
    </div>
    <div className="hotbar-sections">{sections.map(([section, label]) => <div className={`hotbar-section ${layout?.collapsed?.[section] ? 'collapsed' : ''}`} key={section}>
      <div className="hotbar-section-heading"><button type="button" aria-expanded={!layout?.collapsed?.[section]} onClick={() => setLayout(old => ({ ...old, collapsed: { ...old.collapsed, [section]: !old.collapsed?.[section] } }))}>{label} <span aria-hidden="true">{layout?.collapsed?.[section] ? '▸' : '▾'}</span></button>
        {editing && !layout?.collapsed?.[section] && <button type="button" disabled={!actorId} onClick={() => setLayout(old => ({ ...old, sections: { ...old.sections, [section]: [...(old.sections[section] || []), null] } }))}>＋槽</button>}</div>
      {!layout?.collapsed?.[section] && <div className="hotbar-slots">{slots(section).map((entry, index) => {
        const hotkey = ++number, group = groups.find(group => group.key === entry?.key || entry?.itemId && group.key === `item:${entry.itemId}`);
        const item = inventory.find(item => itemId(item) === (entry?.itemId || entry?.key?.replace(/^(item|inventory):/, '')));
        const count = itemQuantity(item), unavailable = entry && (count === 0 || !group?.available);
        return <div key={index} className={`hotbar-slot-wrap ${entry?.pinned ? 'pinned' : ''}`} draggable={Boolean(editing && entry && !entry.pinned)}
          onDragStart={event => { if (!editing || !entry || entry.pinned) { event.preventDefault(); return; } event.dataTransfer.setData('application/x-tidemark-shortcut', JSON.stringify({ actorId, section, index })); }}
          onDragOver={event => { if (editing && !entry?.pinned) event.preventDefault(); }} onDrop={event => {
            event.preventDefault(); try { const from = JSON.parse(event.dataTransfer.getData('application/x-tidemark-shortcut'));
              if (from.actorId === actorId && from.section === section) move(section, from.index, index); } catch { /* Ignore other drag payloads. */ }
          }}>
          <button type="button" className={`hotbar-slot ${unavailable ? 'unavailable' : ''} ${entry ? '' : 'empty'}`} title={entry ? `${entry.name} · ${group ? worldGroupResource(state.view, group) : count != null ? `持有 ${count}` : '查看资料'}` : '添加快捷入口'}
            disabled={editing ? !actorId : entry ? blocked : true} onClick={() => entry && !editing ? activate(entry) : setAdding({ section, index })}>
            <span className="slot-number">{hotkey <= 10 ? hotkey % 10 : ''}</span><span aria-hidden="true" className="slot-symbol">{entry ? <AbilityGlyph action={group?.rows[0]?.command?.action} section={section} kind={item?.kind || item?.category} /> : '＋'}</span>
            <span className="slot-label">{entry?.name || ''}</span>{count != null && <span className="slot-count">{count}</span>}
            {entry?.pinned && <span className="slot-pin" aria-label="已固定">◆</span>}
          </button>
          {editing && entry && <div className="slot-edit-controls"><button type="button" aria-label={`${entry.pinned ? '取消固定' : '固定'}${entry.name}`} onClick={() => changeSlot(section, index, { ...entry, pinned: !entry.pinned })}>{entry.pinned ? '解固' : '固定'}</button>
            <button type="button" aria-label={`移除${entry.name}快捷入口`} onClick={() => changeSlot(section, index, null)}>移除</button>
            {!entry.pinned && <><button type="button" disabled={index === 0 || slots(section)[index - 1]?.pinned} aria-label={`前移${entry.name}`} onClick={() => move(section, index, index - 1)}>←</button><button type="button" disabled={index === slots(section).length - 1 || slots(section)[index + 1]?.pinned} aria-label={`后移${entry.name}`} onClick={() => move(section, index, index + 1)}>→</button></>}
          </div>}
        </div>;
      })}</div>}
    </div>)}</div>
    {!actorId && <p className="hotbar-note">{state.loading ? '正在读取角色…' : '当前可控身份尚未取得；仍可自由落笔。'}</p>}
    {editing && <p className="hotbar-note">组内拖动或用箭头排序；固定入口保留位置。移除只改快捷入口，编辑时不执行动作。</p>}
    {adding && editing && <div className="shortcut-picker" role="group" aria-label="添加快捷入口"><div><strong>添加{sections.find(([key]) => key === adding.section)?.[1]}快捷入口</strong><button type="button" onClick={() => setAdding(null)}>收起</button></div>
      <div>{entries.filter(row => row.section === adding.section && !slots(adding.section).some(slot => slot?.key === row.key)).map(entry => <button type="button" key={entry.key} onClick={() => { changeSlot(adding.section, adding.index, entry); setAdding(null); }}>{entry.name}</button>)}</div>
      {!entries.some(row => row.section === adding.section && !slots(adding.section).some(slot => slot?.key === row.key)) && <p>当前没有其它已公开的入口。</p>}</div>}
  </section>;
}

function targetCards(view, rows) {
  const cards = rows.map(row => ({ key: row.id, row, label: worldVariantLabel(view, row),
    entityId: row.command.target_id || (row.command.target_ids?.length === 1 ? row.command.target_ids[0] : null) }));
  // Missing public people can be explained, never turned into an executable command.
  if (rows.length && rows.every(row => row.command.target_id && !row.command.target_ids)) {
    const represented = new Set(cards.map(card => card.entityId));
    for (const target of view?.public?.targets || view?.public?.party || []) {
      if (represented.has(target.entity_id)) continue;
      cards.push({ key: `known:${target.entity_id}`, entityId: target.entity_id, label: target.name,
        reason: target.entity_id === view.public.observer_id ? '当前规则未提供对自己使用的选项。' : '当前规则未提供对此对象的选项。' });
    }
  }
  return cards;
}

export function WorldAbilityBrowser({ controller, visible = true, onClose, blocked = false, blockedReason = '', drawer = false }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const [search, setSearch] = useState(''), [tab, setTab] = useState('abilities'), [filter, setFilter] = useState('all');
  const [listVisible, setListVisible] = useState(false);
  const root = useRef(null);
  const groups = worldAbilityGroups(state.view), selection = state.selection;
  const selected = groups.find(group => group.key === selection?.groupKey);
  const selectionKey = worldSelectionKey(selection);
  const rows = activeRows(selected, selection);
  const offered = rows.find(row => row.offered && row.id === selection?.optionId
    && worldCommandKey(row.command) === worldCommandKey(selection?.command));
  const preview = state.preview?.selectionKey === selectionKey && state.preview?.optionId === offered?.id
    && state.preview.revision === state.revision ? state.preview : null;
  const response = preview?.response;
  const hasUnknown = state.tickets.some(row => row.kind !== 'companion_request');
  const busy = blocked || state.pending || state.loading || state.peerBlocked || Boolean(state.actionPending)
    || Boolean(state.checking) || hasUnknown || state.openings.some(row => row.status === 'waiting_turn');
  const needsLabel = Boolean(offered?.inputSchema?.label);
  const labelReady = !needsLabel || Boolean(selection?.inputs?.label?.trim());
  const hasTargets = rows.some(row => worldTargetKey(row.command));
  const cards = targetCards(state.view, rows);

  useEffect(() => { if (visible) void controller.refresh(); }, [controller, visible]);
  useEffect(() => {
    if (!visible || !drawer) return;
    root.current?.querySelector('[data-ability-focus]')?.focus();
  }, [visible, drawer]);
  useEffect(() => {
    if (!visible || !drawer || !onClose) return;
    const escape = event => {
      if (event.key === 'Escape' && !document.querySelector('dialog[open]')) { event.preventDefault(); onClose(); }
    };
    document.addEventListener('keydown', escape);
    return () => document.removeEventListener('keydown', escape);
  }, [visible, drawer, onClose]);
  useEffect(() => {
    const latest = controller.getSnapshot();
    if (!visible || blocked || !offered || !labelReady || latest.loading || latest.pending || !controller.writable()) return;
    void controller.choose(offered.id, needsLabel ? { label: selection.inputs.label } : {});
  }, [controller, visible, blocked, state.view, selectionKey]);
  useEffect(() => { setSearch(''); setTab('abilities'); setFilter('all'); setListVisible(false); }, [state.scope?.game_id, state.scope?.branch_id]);
  useEffect(() => { if (selected) setTab(selected.category === 'items' ? 'items' : 'abilities'); }, [selection?.groupKey]);
  if (!visible) return null;

  const selectGroup = group => { controller.setSelection(abilitySelection(group)); setListVisible(false); };
  const selectRow = row => {
    if (busy || !row?.offered) return;
    controller.setSelection({ ...selection, optionId: row.id, command: row.command });
  };
  const visibleGroups = groups.filter(group => (tab === 'items' ? group.category === 'items' : group.category !== 'items')
    && (filter === 'all' || filter === 'available' && group.available || group.category === filter)
    && `${group.name} ${group.rows.map(row => row.label).join(' ')}`.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  const executeLabel = response?.disposition === 'encounter' ? `确认开战并使用${selected?.name || ''}`
    : response?.coverage?.some(row => row.relation === 'party') && offered?.command.anchor_id ? '确认覆盖范围并使用'
    : preview?.subject ? `对${preview.subject}使用` : `使用${selected?.name || '所选能力'}`;
  return <section ref={root} id={drawer ? 'world-ability-drawer' : undefined} className={`world-ability-browser ${drawer ? 'ability-drawer' : ''} ${selected ? 'has-selection' : ''} ${listVisible ? 'show-list' : ''}`}
    aria-label="能力与物品选择">
    <header className="ability-drawer-head">
      {selected && <button type="button" className="button ability-back" onClick={() => setListVisible(true)}>返回能力列表</button>}
      <h2 tabIndex={-1} data-ability-focus>{selected && !listVisible ? selected.name : '能力与物品'}</h2>
      <div className="ability-tabs" aria-label="能力与物品分类">{[['abilities', '能力'], ['items', '物品']].map(([key, label]) => <button type="button" key={key}
        aria-pressed={tab === key} onClick={() => { setTab(key); setFilter('all'); setListVisible(true); }}>{label}</button>)}</div>
      <span className="ability-drawer-person">{ownName(state.view)}</span>
      {onClose && <button type="button" className="button ability-close" onClick={onClose}>收起 <kbd>Esc</kbd></button>}
    </header>
    {state.error && <p className="ability-message error ability-banner" role="alert">{state.error}</p>}
    {state.view?.public?.unavailable?.detail && <p className="ability-message ability-banner" role="status">{state.view.public.unavailable.detail}</p>}
    <div className="ability-drawer-body">
      <aside className="ability-catalog" aria-label="当前能力列表">
        <label className="sr-only" htmlFor="ability-search">查找能力或物品</label><input id="ability-search" type="search" placeholder="查找能力或物品" value={search} onChange={event => setSearch(event.target.value)} />
        <div className="ability-filters" aria-label="筛选能力">{[['all', '全部'], ['available', '只看可用'], ...(tab === 'abilities' ? [['spells', '法术'], ['class', '职业能力']] : [])].map(([key, label]) => <button type="button" key={key} aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>)}</div>
        <div className="ability-card-grid">{visibleGroups.map(group => <button type="button" key={group.key} className={`ability-card ${group.key === selected?.key ? 'selected' : ''} ${group.available ? '' : 'unavailable'}`}
          disabled={state.pending} aria-pressed={group.key === selected?.key} onClick={() => selectGroup(group)}>
          <strong>{group.name}</strong><span>{categories[group.category]}</span><small>{group.available ? worldGroupResource(state.view, group) : `暂不可用：${group.reason}`}</small>
        </button>)}</div>
        {!visibleGroups.length && <p className="ability-empty">{state.loading ? '正在读取当前选项…' : search.trim() ? '没有找到匹配的当前选项。' : '当前没有此类选项。'}</p>}
        <details className="ability-resource-details"><summary>当前角色与资源</summary><CharacterResources view={state.view} /><SelectedAbilitySummary material={state.view?.public?.own_body?.selected_abilities} />
          {Object.entries(state.view?.public?.own_resources?.slots || {}).map(([level, count]) => <p key={level}>{level}环法术位：{count}</p>)}
        </details>
        <button type="button" className="text-button" disabled={state.pending || state.loading} onClick={() => void controller.refresh()}>重新查看当前能力</button>
      </aside>
      <div className="ability-detail">
        <div className="ability-detail-scroll">
        {blocked && <p className="ability-message" role="status">{blockedReason || '当前有输入或决定待处理，请先完成原来的事项。'}</p>}
        {(state.peerBlocked || state.actionPending || hasUnknown || state.openings.some(row => row.status === 'waiting_turn')) && <p className="ability-message" role="status">原行动仍待处理。收起后可从“处理原请求”查询或继续；这里不会重新提交。</p>}
        {!selected ? <div className="ability-detail-empty"><h3>{selection ? '原选项已变化，请重新选择' : '选择一项当前能力'}</h3><p>可先阅读能力与物品；选好对象和费用后，再明确使用。</p></div> : <>
          <div className="ability-detail-heading"><h3>{selected.name}</h3><span>{categories[selected.category]}</span></div>
          <p className="ability-description">{selected.available ? '选择本次对象或选项，再核对费用与耗时。' : selected.reason}</p>
          {selected.levels.length > 0 && <label className="ability-slot">使用环位<select aria-label="本次法术环位" value={selection.slotLevel ?? ''} disabled={busy} onChange={event => {
            const level = Number(event.target.value);
            if (selected.levels.includes(level)) controller.setSelection({ ...selection, slotLevel: level, optionId: '', command: null });
          }}>{selected.levels.map(level => <option value={level} key={level}>{level}环</option>)}</select></label>}
          <div className="ability-target-heading"><strong>{hasTargets ? '选择目标或落点' : rows.length > 1 ? '选择本次选项' : '本次选项'}</strong><span>{hasTargets ? '只选择，不会立即执行' : '按当前公开选项核对'}</span></div>
          <div className="ability-target-grid" aria-label="当前能力的目标与选项">
            {cards.map(card => {
              const picked = Boolean(card.row?.offered && selection.optionId === card.row.id && offered);
              const unavailable = !card.row?.offered;
              const person = (state.view?.public?.targets || state.view?.public?.party || []).find(row => row.entity_id === card.entityId);
              return <button type="button" key={card.key} className={`ability-target ${picked ? 'selected' : ''} ${unavailable ? 'unavailable' : ''}`}
                disabled={busy || unavailable} aria-pressed={picked} onClick={() => selectRow(card.row)}>
                <span className="ability-target-name"><strong>{card.entityId === state.view?.public?.observer_id ? `自己 · ${card.label}` : card.label}</strong><small>{picked ? '已选 ✓' : unavailable ? '暂不可用' : '可选择'}</small></span>
                <span>{unavailable ? card.reason || card.row?.reason : person?.body ? `生命 ${publicHP(person.body)}` : '核对本次预览'}</span>
              </button>;
            })}
          </div>
          {needsLabel && <label className="field ability-parameter">假身份名称<input aria-label="本次假身份名称" maxLength={80} disabled={busy} value={selection.inputs?.label || ''}
            onChange={event => controller.setSelection({ ...selection, inputs: { label: event.target.value } })} /></label>}
          <div className="ability-preview" role="status" aria-live="polite">
            {state.pending ? <p>正在提交本次行动。可以收起，原请求会继续保留。</p> : state.loading || state.previewPending ? <p>正在核对本次对象、费用与耗时…</p>
              : response ? <>
                <p>{response.legal ? '本次预览已就绪，尚未执行。' : '本次暂时不能执行。'}</p>
                {(response.reasons || []).map((reason, index) => <p key={index}>{reason.detail}</p>)}
                {response.disposition === 'encounter' && <p className="ability-warning">这次行动将进入实际遭遇，再按先攻顺序继续原行动。</p>}
                {response.coverage?.length > 0 && <p className={response.coverage.some(row => row.relation === 'party') && offered?.command.anchor_id ? 'ability-warning' : ''}>已知覆盖：{response.coverage.map(row => row.name).join('、')}。</p>}
              </> : <p>{offered ? needsLabel && !labelReady ? '补齐名称后核对本次预览。' : '当前选择需要重新核对。' : '先选择本次对象或选项。'}</p>}
            {offered && labelReady && !response && !state.previewPending && !state.loading && <button type="button" className="text-button" disabled={busy} onClick={() => void controller.choose(offered.id, needsLabel ? { label: selection.inputs.label } : {})}>核对本次预览</button>}
          </div>
        </>}
        </div>
        {selected && <footer className="ability-execution">
            <div className="ability-cost"><small>本次费用</small><strong>{state.loading || state.previewPending ? '正在核对' : response?.legal ? response.costs?.length ? response.costs.map(cost => worldCostLabel(cost, state.view)).join('、') : '无资源费用' : '等待有效预览'}</strong>
              {response?.legal && response.disposition !== 'encounter' && Number.isInteger(response.duration_seconds) && <span>耗时 {response.duration_seconds} 秒</span>}
              {response?.legal && response.disposition === 'encounter' && <span>按实际战斗顺序结算</span>}
              <small>收起保留选择与故事草稿</small>
            </div>
            <button type="button" className="button" disabled={state.pending} onClick={() => controller.cancelSelection()}>取消选择</button>
            <button type="button" className="button primary ability-use" disabled={busy || state.previewPending || !response?.legal || !offered || !labelReady} onClick={() => void controller.confirm()}>{executeLabel}</button>
          </footer>}
      </div>
    </div>
  </section>;
}

export function WorldAbilityDrawer(props) { return <WorldAbilityBrowser {...props} drawer />; }
