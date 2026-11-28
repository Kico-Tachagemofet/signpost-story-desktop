import React, { useEffect, useState, useSyncExternalStore } from 'react';
import { actorWorld, actorControlLabel, inventoryCategories, inventoryCategory, inventoryEquipment, inventoryItems,
  itemId, itemName, itemQuantity, ownedInventory, publicHP, worldActors } from './party-world.js';
import { worldAbilityGroups } from './world-ability-model.js';
import { actorPreferenceKey, setUIHidden, updateUIPreferences, useUIPreferences } from './ui-preferences.js';
import { AbilityGlyph } from './AbilityGlyph.jsx';
import { conditionName, resourceName } from './combat_v1/runtime-format.js';

const scopeKey = scope => JSON.stringify([scope?.game_id, scope?.branch_id]);
function useViewedActor(state) {
  const prefs = useUIPreferences(), actors = worldActors(state.rawView), key = scopeKey(state.scope);
  const saved = prefs.viewedActors?.[key];
  const id = actors.some(row => row.actor_id === saved) ? saved : state.controlledActorId || actors[0]?.actor_id || null;
  const select = id => { if (actors.some(row => row.actor_id === id)) updateUIPreferences(old => ({ ...old, viewedActors: { ...old.viewedActors, [key]: id } })); };
  return [id, select, actors];
}

function ActorFace({ actor, small = false }) {
  return <span className={`actor-face ${small ? 'small' : ''}`} aria-hidden="true">{Array.from(actor?.name || '？')[0]}</span>;
}
function publicPools(value, prefix) {
  const entries = Array.isArray(value) ? value.map((row, i) => [row?.name || row?.label || `${prefix} ${i + 1}`, row]) : Object.entries(value || {});
  return entries.flatMap(([key, row]) => {
    if (Number.isFinite(row)) return [{ key: `${prefix}:${key}`, label: key, remaining: row }];
    if (!Number.isFinite(row?.remaining)) return [];
    return [{ key: `${prefix}:${key}`, label: row.label || row.name || (row.resource ? resourceName(row.resource, row.kind) : key),
      remaining: row.remaining, capacity: Number.isFinite(row.capacity) ? row.capacity : null }];
  });
}
function StatusReadout({ actor, view }) {
  const body = view?.public?.own_body, resources = view?.public?.own_resources;
  const material = body?.selected_abilities;
  const equipment = Array.isArray(material?.equipment) ? material.equipment : view?.public?.own_equipment;
  const conditions = body?.conditions;
  const spells = (view?.public?.known_spells || []).map(row => row.name).filter(Boolean);
  const features = (material?.features || []).map(row => row.label || row.name || row.display_name).filter(Boolean);
  const pools = publicPools(resources?.pools, '资源池');
  return <div className="public-status-readout"><div className="status-person"><ActorFace actor={actor} /><div><h3>{actor?.name || '公开角色'}</h3><p>{actorControlLabel(actor)}</p></div></div>
    {view?.public?.unavailable?.detail && <p className="public-unavailable" role="status">{view.public.unavailable.detail}</p>}
    <p className="public-hp">生命 <strong>{publicHP(body)}</strong></p>
    <div><h4>公开状态</h4><p>{Array.isArray(conditions) ? conditions.length ? conditions.map(row => typeof row === 'string' ? conditionName(row) : row.label || row.name).filter(Boolean).join('、') : '无已记录状态' : '待同步'}</p></div>
    <div><h4>资源</h4>{material?.bardic_pool && <p>吟游激励 {material.bardic_pool.remaining ?? '待同步'} / {material.bardic_pool.capacity ?? '待同步'}</p>}
      {material?.bardic_token && <p>持有激励 d{material.bardic_token.die_sides} · {material.bardic_roll_enabled ? '下次检定使用' : '保留'}</p>}
      {resources?.slots && Object.entries(resources.slots).map(([level, count]) => <p key={level}>{level}环法术位 {count}{Number.isFinite(resources.slots_max?.[level]) ? ` / ${resources.slots_max[level]}` : ''}</p>)}
      {!material?.bardic_pool && Number.isFinite(resources?.bardic) && <p>吟游激励 {resources.bardic}</p>}
      {pools.map(row => <p key={row.key}>{row.label} {row.remaining}{row.capacity != null ? ` / ${row.capacity}` : ''}</p>)}
      {resources?.turn_budget && <p>本轮行动资源见当前战斗栏。</p>}
      {!resources?.slots && !material?.bardic_pool && !material?.bardic_token && !Number.isFinite(resources?.bardic) && !pools.length && !resources?.turn_budget && <p>待同步</p>}</div>
    <div><h4>当前装备</h4>{Array.isArray(equipment) ? <p>{equipment.filter(item => item && item.equipped !== false).map(item => typeof item === 'string' ? `${item}（状态待同步）` : `${itemName(item)}${item.equipped === true ? '' : '（状态待同步）'}`).join('、') || '无已记录持用装备'}</p> : <p>待同步</p>}</div>
    {(spells.length > 0 || features.length > 0) && <details className="public-known-abilities"><summary>公开能力资料</summary><p>{[...new Set([...spells, ...features])].join('、')}</p></details>}
  </div>;
}

export function PartyRail({ controller, onParty, visible = true }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot), prefs = useUIPreferences();
  const [viewed, select, actors] = useViewedActor(state), [popover, setPopover] = useState(null);
  useEffect(() => { setPopover(null); }, [state.scope?.game_id, state.scope?.branch_id, state.scope?.session_id]);
  useEffect(() => {
    if (!popover) return;
    const escape = event => { if (event.key === 'Escape' && !document.querySelector('dialog[open]')) { event.preventDefault(); setPopover(null); } };
    document.addEventListener('keydown', escape); return () => document.removeEventListener('keydown', escape);
  }, [popover]);
  if (!visible) return null;
  const pinned = actors.filter(actor => prefs.pinnedStatus?.[actorPreferenceKey(state.scope, actor.actor_id)]);
  const hiddenPinned = pinned.filter(actor => prefs.hiddenStatus?.[actorPreferenceKey(state.scope, actor.actor_id)]);
  const showPinned = pinned.filter(actor => !prefs.hiddenStatus?.[actorPreferenceKey(state.scope, actor.actor_id)]);
  const changeStatus = (id, values) => updateUIPreferences(old => {
    const key = actorPreferenceKey(state.scope, id);
    return { ...old, pinnedStatus: { ...old.pinnedStatus, ...(Object.hasOwn(values, 'pinned') ? { [key]: values.pinned } : {}) },
      hiddenStatus: { ...old.hiddenStatus, ...(Object.hasOwn(values, 'hidden') ? { [key]: values.hidden } : {}) } };
  });
  const actor = actors.find(row => row.actor_id === popover);
  return <aside className={`party-rail-area ${prefs.hidden?.party ? 'rail-hidden' : ''} ${showPinned.length ? 'with-status' : ''}`} aria-label="同行角色与公开状态">
    {(prefs.hidden?.party || hiddenPinned.length > 0) && <div className="party-recovery-controls" aria-label="恢复隐藏的队伍与状态窗">
      {prefs.hidden?.party && <div className="ui-recovery"><button type="button" onClick={() => setUIHidden('party', false)}>显示队伍</button></div>}
      {hiddenPinned.length > 0 && <div className="ui-recovery status-recovery">{hiddenPinned.map(actor => <button type="button" key={actor.actor_id} onClick={() => changeStatus(actor.actor_id, { hidden: false })}>显示{actor.name}状态</button>)}</div>}
    </div>}
    <div className="party-rail-content">
    {!prefs.hidden?.party && <div className="party-rail">
      <div className="party-rail-heading"><span>队伍</span><button type="button" onClick={() => { setPopover(null); setUIHidden('party', true); }}>隐藏</button></div>
      <div className="party-portraits">{actors.map(actor => <button type="button" className={`party-portrait ${viewed === actor.actor_id ? 'viewed' : ''}`} key={actor.actor_id} disabled={actor.can_view !== true} aria-label={`查看${actor.name}公开状态`} aria-expanded={popover === actor.actor_id}
        onClick={() => { select(actor.actor_id); setPopover(actor.actor_id === popover ? null : actor.actor_id); }}>
        <ActorFace actor={actor} /><strong>{actor.name}</strong><small>{publicHP(actorWorld(state.rawView, actor.actor_id)?.public?.own_body)}</small>
        <span className="actor-control-tag">{actor.actor_id === state.controlledActorId ? '当前操控' : actorControlLabel(actor)}</span>
      </button>)}</div>
      {!actors.length && <p className="party-unknown">{state.loading ? '读取中' : '队伍待同步'}</p>}
      <button type="button" className="party-full" onClick={onParty}>队伍详情</button>
    </div>}
    {showPinned.map(actor => <section className="pinned-status" key={actor.actor_id} aria-label={`${actor.name}的固定状态窗`}><div className="status-window-tools">
      <button type="button" onClick={() => changeStatus(actor.actor_id, { hidden: true })}>隐藏</button><button type="button" onClick={() => changeStatus(actor.actor_id, { pinned: false })}>取消固定</button></div>
      <StatusReadout actor={actor} view={actorWorld(state.rawView, actor.actor_id)} />
    </section>)}
    </div>
    {actor && !prefs.hidden?.party && <section className="party-status-popover" aria-label={`${actor.name}的公开状态`}><div className="status-window-tools">
      <button type="button" onClick={() => { changeStatus(actor.actor_id, { pinned: true, hidden: false }); setPopover(null); }}>固定状态窗</button><button type="button" onClick={() => setPopover(null)}>收起 Esc</button></div>
      <StatusReadout actor={actor} view={actorWorld(state.rawView, actor.actor_id)} />
      {actor.can_control === true && actor.can_view === true && <button type="button" className="button small" disabled={state.pending || actor.actor_id === state.controlledActorId}
        onClick={() => controller.controlActor(actor.actor_id)}>{actor.actor_id === state.controlledActorId ? '当前操控' : `切换操控 ${actor.name}`}</button>}
    </section>}
  </aside>;
}

function ActorSelector({ actors, viewed, onSelect, controlled }) {
  return <div className="party-member-tabs" aria-label="查看角色">{actors.map(actor => <button type="button" key={actor.actor_id} disabled={actor.can_view !== true} aria-pressed={viewed === actor.actor_id} onClick={() => onSelect(actor.actor_id)}>
    <ActorFace actor={actor} small /><span>{actor.name}<small>{actor.actor_id === controlled ? '当前操控' : actorControlLabel(actor)}</small></span></button>)}</div>;
}

export function PartyDetail({ controller }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const [viewed, select, actors] = useViewedActor(state), actor = actors.find(row => row.actor_id === viewed);
  useEffect(() => { void controller.refresh(); }, [controller]);
  return <div className="party-detail"><ActorSelector actors={actors} viewed={viewed} controlled={state.controlledActorId} onSelect={select} />
    {actor ? <><StatusReadout actor={actor} view={actorWorld(state.rawView, viewed)} />
      {actor.can_control === true && actor.can_view === true && <button type="button" className="button" disabled={state.pending || actor.actor_id === state.controlledActorId} onClick={() => controller.controlActor(viewed)}>{actor.actor_id === state.controlledActorId ? '当前操控' : `切换操控 ${actor.name}`}</button>}</>
      : <p>{state.loading ? '正在读取队伍…' : '尚未取得真实队伍资料。'}</p>}
  </div>;
}

export function QuickInventoryPopover({ controller, visible, onClose, onFull, onUse, blocked = false }) {
  useEffect(() => {
    if (!visible) return;
    const escape = event => { if (event.key === 'Escape' && !document.querySelector('dialog[open]')) { event.preventDefault(); onClose(); } };
    document.addEventListener('keydown', escape); return () => document.removeEventListener('keydown', escape);
  }, [visible, onClose]);
  if (!visible) return null;
  return <section className="quick-inventory-popover" aria-label="随身物品选择"><header><h2>随身物品</h2><button type="button" onClick={onClose}>收起 Esc</button></header>
    <InventoryPanel controller={controller} onUse={onUse} compact blocked={blocked} />
    <button type="button" className="text-button" onClick={onFull}>打开完整背包 ↗</button>
  </section>;
}

const equipmentSlotLabels = {
  main_hand: '主手', off_hand: '副手', head: '头部', body: '躯干', armor: '护甲',
  back: '背部', hands: '手部', feet: '足部', neck: '颈部', ring: '戒指',
};
const equipmentSlotLabel = slot => Object.hasOwn(equipmentSlotLabels, slot) ? equipmentSlotLabels[slot] : slot.replace(/[_-]+/g, ' ');

function InventoryEquipmentOverview({ world, actorId, controlledActorId, onUse, blocked }) {
  const view = actorWorld(world, actorId), actor = view?.actor, equipment = inventoryEquipment(world, actorId);
  const equipped = equipment.items.filter(item => item.equipped === true || item.equipped == null && typeof item.slot === 'string' && item.slot);
  const unknown = equipment.items.some(item => item.equipped == null);
  const equip = actorId === controlledActorId && worldAbilityGroups(view).find(group => group.available
    && group.rows.some(row => row.command.action === 'equip'));
  return <aside className="inventory-equipment-overview" aria-label="所查看角色的装备概览">
    <header><div><h3>装备概览</h3><p>{actor?.name || '角色待同步'}</p></div>{actor && <ActorFace actor={actor} />}</header>
    <div className="inventory-equipment-list">{equipped.map(item => <div className={`inventory-equipment-item ${item.quantity === 0 ? 'depleted' : ''}`} key={item.key}>
      <AbilityGlyph section="equipment" kind={item.kind} /><div><strong>{item.name}</strong>
        <small>{item.equipped === true ? '已装备' : '装备状态待同步'}{item.quantity != null ? ` · × ${item.quantity}` : ''}</small>
        {typeof item.slot === 'string' && <small>位置：{equipmentSlotLabel(item.slot)}</small>}
      </div></div>)}</div>
    {!equipped.length && <p className="field-note">{!equipment.known || unknown ? '装备状态待同步。' : '暂无公开已装备记录。'}</p>}
    {equipped.length > 0 && unknown && <p className="field-note">部分装备状态待同步；全部持有物见库存。</p>}
    {view?.public?.unavailable?.detail && <p className="field-note">{view.public.unavailable.detail}</p>}
    {equip && onUse && <button type="button" className="button" disabled={blocked} onClick={() => onUse(equip.key)}>装备选项与预览</button>}
  </aside>;
}

export function InventoryPanel({ controller, focusItem, onUse, compact = false, blocked = false }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const [viewed, select, actors] = useViewedActor(state);
  const inventoryActor = compact ? state.controlledActorId : viewed;
  const [tab, setTab] = useState('personal'), [search, setSearch] = useState(''), [sort, setSort] = useState('source'), [picked, setPicked] = useState(focusItem || null);
  const [categories, setCategories] = useState({ personal: 'all', shared: 'all' });
  useEffect(() => { void controller.refresh(); }, [controller]);
  useEffect(() => { setPicked(focusItem || null); }, [focusItem]);
  const rows = tab === 'shared' ? inventoryItems(state.rawView?.shared_inventory) : ownedInventory(state.rawView, inventoryActor);
  const category = compact ? 'all' : categories[tab];
  const filtered = (rows || []).map((item, index) => ({ item, index })).filter(({ item }) =>
    (category === 'all' || inventoryCategory(item) === category) && itemName(item).toLocaleLowerCase().includes(search.toLocaleLowerCase()));
  if (sort === 'name') filtered.sort((a, b) => itemName(a.item).localeCompare(itemName(b.item), 'zh-CN'));
  const readKey = (item, index) => itemId(item) || item.item_id || `row:${index}`;
  const selected = (rows || []).find((item, index) => readKey(item, index) === picked);
  const groups = inventoryActor === state.controlledActorId ? worldAbilityGroups(state.view) : [];
  const executable = tab === 'personal' && selected && groups.find(group => group.key === `item:${itemId(selected)}` && group.available);
  const owner = selected && actors.find(actor => actor.actor_id === selected.owner_id)?.name;
  const addShortcut = () => {
    if (!selected || !itemId(selected) || !inventoryActor || tab !== 'personal') return;
    const entry = executable ? { key: executable.key, name: executable.name, section: 'items', pinned: true }
      : { key: `inventory:${itemId(selected)}`, itemId: itemId(selected), name: itemName(selected), section: 'items', pinned: true };
    updateUIPreferences(old => { const key = actorPreferenceKey(state.scope, inventoryActor), layout = old.actors?.[key] || { editing: false, sections: {} }, slots = [...(layout.sections?.items || [])];
      if (slots.some(row => row?.key === entry.key)) return old;
      const empty = slots.indexOf(null); if (empty < 0) slots.push(entry); else slots[empty] = entry;
      return { ...old, actors: { ...old.actors, [key]: { ...layout, sections: { ...layout.sections, items: slots } } } };
    });
  };
  const itemGrid = <div className="inventory-grid" aria-label={tab === 'personal' ? '全部个人物品' : '全部共享物资'}>{filtered.map(({ item, index }) => <button type="button" key={readKey(item, index)} className={`inventory-object ${itemQuantity(item) === 0 ? 'depleted' : ''}`} aria-pressed={readKey(item, index) === picked && Boolean(picked)} onClick={() => {
    setPicked(readKey(item, index));
    const group = compact && !blocked && tab === 'personal' && groups.find(group => group.key === `item:${itemId(item)}` && group.available);
    if (group && onUse) onUse(group.key);
  }}>
    <AbilityGlyph section="items" kind={item.kind || item.category} action={item.kind === 'spell_scroll' || item.kind === 'potion' ? 'use_item' : null} /><strong>{itemName(item)}</strong><small>{itemQuantity(item) == null ? '数量待同步' : `× ${itemQuantity(item)}`}</small></button>)}</div>;
  return <div className={`full-inventory ${compact ? 'compact-inventory' : ''}`}>{!compact && <ActorSelector actors={actors} viewed={viewed} controlled={state.controlledActorId} onSelect={id => { select(id); setPicked(null); }} />}
    <div className="inventory-toolbar"><div className="panel-tabs">{[['personal', '个人行囊'], ['shared', '共享物资']].map(([key, label]) => <button type="button" key={key} aria-pressed={tab === key} onClick={() => { setTab(key); setPicked(null); }}>{label}</button>)}</div>
      <label><span className="sr-only">搜索全部持有物品</span><input type="search" placeholder="搜索物品" value={search} onChange={event => setSearch(event.target.value)} /></label>
      <label>排序 <select value={sort} onChange={event => setSort(event.target.value)}><option value="source">原始顺序</option><option value="name">名称</option></select></label></div>
    {tab === 'shared' && <p className="inventory-gold">共享金币：{Number.isFinite(state.rawView?.shared_inventory?.gold) ? state.rawView.shared_inventory.gold : '待同步'}</p>}
    <div className={`inventory-body ${selected ? 'has-item-detail' : ''}`}>
      {!compact && <InventoryEquipmentOverview world={state.rawView} actorId={inventoryActor} controlledActorId={state.controlledActorId} onUse={onUse} blocked={blocked} />}
      {compact ? itemGrid : <section className="inventory-content" aria-label="库存分类与物品"><nav className="inventory-category-filters" aria-label="筛选库存类别">
        {inventoryCategories.map(([key, label]) => <button type="button" key={key} aria-pressed={category === key} onClick={() => { setCategories(old => ({ ...old, [tab]: key })); setPicked(null); }}>
          {label}{rows != null && <small>{key === 'all' ? rows.length : rows.filter(item => inventoryCategory(item) === key).length}</small>}
        </button>)}
      </nav>{itemGrid}</section>}
      {(compact || selected) && <aside className="inventory-object-detail">{selected ? <><header><h3>{itemName(selected)}</h3>{!compact && <button type="button" className="text-button" onClick={() => setPicked(null)}>收起详情</button>}</header><p>{selected.public_text || selected.description || '暂无公开说明。'}</p><p>数量：{itemQuantity(selected) ?? '待同步'}</p>
        <p>{tab === 'personal' ? `所属：${owner || actors.find(actor => actor.actor_id === inventoryActor)?.name || '所查看的角色'}` : `共享物资${owner ? ` · 所属 ${owner}` : ''}`}</p>
        {selected.kind && <p>类别：{selected.kind}</p>}
        {executable && onUse && <button type="button" className="button primary" disabled={blocked} onClick={() => onUse(executable.key)}>选择目标与预览</button>}
        {!executable && <p className="field-note">当前没有可直接执行的使用选项；可在正文表达行动。</p>}
        {tab === 'personal' && itemId(selected) && <button type="button" className="button" onClick={addShortcut}>固定到此角色物品栏</button>}</> : <p>选择实物查看公开资料。</p>}</aside>}
    </div>
    {rows == null ? <p>此项库存尚未取得；未用操作列表替代库存。</p> : !filtered.length && <p>{search ? '没有匹配物品。' : category !== 'all' ? '此分类下暂无公开物品。' : '当前投影未列出物品。'}</p>}
    {!compact && <p className="field-note">显示全部已公开持有物；格子随物品数量排列，不代表背包容量。共享物资与个人物品分别保留来源。</p>}
  </div>;
}
