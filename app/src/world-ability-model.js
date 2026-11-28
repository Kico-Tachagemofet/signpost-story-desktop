// Presentation over Host projections. Every executable row keeps its opaque option id.
export const worldCommandKey = command => JSON.stringify(Object.fromEntries(Object.entries(command || {})
  .filter(([key]) => !['actor_id', 'expected_world_revision'].includes(key)).sort(([a], [b]) => a.localeCompare(b))));
export const worldSelectionKey = selection => JSON.stringify(selection || null);
export const isRecoveryOption = row => ['rest', 'song_of_rest', 'survival_wait'].includes(row.command?.action);
// Natural scene actions go through ordinary input. This list only exposes the
// existing, explicitly confirmable ability/item executors supplied by the Host.
const directActions = new Set(['cast', 'use_item', 'bardic_grant', 'bardic_roll', 'equip', 'end_concentration',
  'stand', 'create_identity', 'prepare_disguise', 'wear_disguise', 'forge', 'mimic', 'investigate_illusion']);
export const isDirectAbility = row => directActions.has(row?.command?.action);

const actionNames = { bardic_grant: '吟游激励', song_of_rest: '休憩曲', equip: '更换装备', bardic_roll: '检定激励',
  stand: '起身', create_identity: '建立假身份', end_concentration: '结束专注', investigate_illusion: '调查幻象' };
export function worldActionName(view, command, fallback = '') {
  if (command?.action === 'cast') return view?.public?.known_spells?.find(row => row.definition_id === command.definition_id)?.name || fallback || '施法';
  if (command?.action === 'use_item') return view?.public?.owned_items?.find(row => row.item_instance_id === command.item_instance_id)?.label || fallback || '使用物品';
  if (command?.action === 'rest') return command.kind === 'short' ? '短休' : command.kind === 'long' ? '长休' : '休息';
  return actionNames[command?.action] || fallback || '场外行动';
}
export function worldSubjectLabel(view, command) {
  const data = view?.public;
  if (!data || !command) return '';
  if (command.anchor_id) return data.anchors?.find(row => row.anchor_id === command.anchor_id)?.label || '所选已知落点';
  if (command.presence_id) return data.presences?.find(row => row.presence_id === command.presence_id)?.name || '';
  const ids = command.target_ids || (command.target_id ? [command.target_id] : command.listener_id ? [command.listener_id] : []);
  return ids.map(id => (data.targets || data.party || []).find(row => row.entity_id === id)?.name
    || data.objects?.find(row => row.object_id === id)?.label || '原公开对象').join('、');
}
export function worldCostLabel(cost, view) {
  if (cost.label || cost.name) return `${cost.label || cost.name} ×${cost.amount}`;
  if (cost.kind === 'spell_slot') return `${cost.level}环法术位 ×${cost.amount}`;
  if (cost.resource_id === 'bardic_inspiration') return `吟游激励 ×${cost.amount}`;
  if (cost.kind === 'item') {
    const item = view?.public?.owned_items?.find(row => row.item_instance_id === cost.item_instance_id);
    return `${item?.label || item?.name || '所选实物'} ×${cost.amount}`;
  }
  return `所选资源 ×${cost.amount}`;
}

export function worldActionDisplay(view, command, fallback = '') {
  return { label: worldActionName(view, command, fallback), subject: worldSubjectLabel(view, command),
    targetLabels: Object.fromEntries((view?.public?.targets || view?.public?.party || []).map(row => [row.entity_id, row.name])) };
}

export function worldAbilityGroups(view) {
  if (!view) return [];
  const offered = view.options || [], candidates = new Map(), data = view.public?.options || {};
  const add = (row, id) => {
    const executable = offered.find(option => option.option_id === id)
      || (row.command && offered.find(option => worldCommandKey(option.command) === worldCommandKey(row.command)));
    const command = executable?.command || row.command || (row.option_id ? { action: 'check', option_id: row.option_id } : null);
    if (!command || !isDirectAbility({ command })) return;
    const key = executable?.option_id || id;
    if (!key || candidates.has(key)) return;
    candidates.set(key, { id: key, command, offered: Boolean(executable), label: executable?.label || row.label || worldActionName(view, command),
      preview: row.preview || null, inputSchema: executable?.input_schema || row.input_schema,
      reason: row.preview?.reasons?.map(reason => reason.detail).filter(Boolean).join('；')
        || (!executable ? '当前规则未提供这个执行选项。' : '') });
  };
  for (const row of data.casts || []) add(row, row.key || row.option_id);
  for (const row of data.abilities || []) add(row, row.key || row.option_id);
  for (const row of data.actions || []) add(row, row.key || row.option_id);
  for (const row of data.checks || []) add(row, row.option_id);
  if (data.stand) add(data.stand, 'action.stand');
  for (const row of offered) add(row, row.option_id);
  const groups = new Map();
  for (const row of candidates.values()) {
    const command = row.command;
    const key = command.action === 'cast' ? `spell:${command.definition_id}`
      : command.action === 'use_item' ? `item:${command.item_instance_id}`
      : `action:${command.action}:${command.identity_id || command.disguise_id || command.effect_id || command.sample_id || ''}`.replace(/:$/, '');
    if (!groups.has(key)) groups.set(key, { key, name: worldActionName(view, command, row.label),
      section: command.action === 'use_item' ? 'items' : command.action === 'equip' ? 'equipment' : 'skills',
      category: command.action === 'cast' ? 'spells' : command.action === 'use_item' || command.action === 'equip' ? 'items'
        : ['bardic_grant', 'bardic_roll'].includes(command.action) ? 'class' : 'other', rows: [] });
    groups.get(key).rows.push(row);
  }
  for (const spell of view.public?.known_spells || []) {
    if (spell.definition_id && !groups.has(`spell:${spell.definition_id}`)) groups.set(`spell:${spell.definition_id}`, {
      key: `spell:${spell.definition_id}`, name: spell.name || '已知法术', section: 'skills', category: 'spells', rows: [],
      reason: spell.reason || '当前规则未提供可执行的目标或资源选项。' });
  }
  return [...groups.values()].map(group => ({ ...group, available: group.rows.some(row => row.offered),
    reason: group.rows.find(row => row.reason)?.reason || group.reason || '',
    levels: [...new Set(group.rows.map(row => row.command.slot_level).filter(Number.isInteger))].sort((a, b) => a - b) }));
}

export function abilitySelection(group) {
  const row = group.rows.length === 1 && !worldTargetKey(group.rows[0].command) ? group.rows[0] : null;
  return { groupKey: group.key, optionId: row?.offered ? row.id : '', command: row?.offered ? row.command : null,
    slotLevel: group.levels[0] ?? null, inputs: {} };
}
export function worldTargetKey(command) {
  if (command?.anchor_id) return `anchor:${command.anchor_id}`;
  if (command?.target_ids?.length) return `entities:${[...command.target_ids].sort().join('|')}`;
  if (command?.target_id) return `entities:${command.target_id}`;
  return '';
}
export function worldVariantLabel(view, row) {
  if (row.command.action === 'equip') {
    const equipment = view?.public?.own_body?.selected_abilities?.equipment || [];
    return (row.command.weapon_instance_ids || []).map(id => equipment.find(item => item.instance_id === id)?.name || '原持有装备').join('、') || row.label;
  }
  return worldSubjectLabel(view, row.command) || row.label;
}
export function worldGroupResource(view, group) {
  const command = group.rows[0]?.command, data = view?.public;
  if (command?.action === 'bardic_grant' && data?.own_body?.selected_abilities?.bardic_pool) {
    const pool = data.own_body.selected_abilities.bardic_pool;
    return `余量 ${pool.remaining ?? '待同步'} / ${pool.capacity ?? '待同步'}`;
  }
  if (command?.action === 'cast') return group.levels.length ? group.levels.map(level => `${level}环 ${data?.own_resources?.slots?.[level] ?? '待核对'}`).join(' · ') : '费用随本次预览核对';
  if (command?.action === 'use_item') {
    const item = data?.owned_items?.find(row => row.item_instance_id === command.item_instance_id);
    if (item?.quantity != null) return `持有 ${item.quantity}`;
  }
  const costs = group.rows.filter(row => row.offered).map(row => row.preview?.costs);
  if (costs.length && costs.every(row => row && JSON.stringify(row) === JSON.stringify(costs[0]))) {
    return costs[0].length ? costs[0].map(cost => worldCostLabel(cost, view)).join('、') : '本次预览无资源费用';
  }
  return '选择后核对费用';
}
