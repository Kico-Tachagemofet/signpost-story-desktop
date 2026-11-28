// Read-only adapters. Identity, visibility and authority belong to the Host.
export function worldActors(world) {
  const seen = new Set();
  return (Array.isArray(world?.actors) ? world.actors : []).filter(row => {
    if (!row || typeof row.actor_id !== 'string' || !row.actor_id || seen.has(row.actor_id)) return false;
    seen.add(row.actor_id); return true;
  });
}

export function actorWorld(world, actorId) {
  if (!world) return null;
  const actual = world.public_by_actor?.[actorId];
  const legacy = world.public?.observer_id === actorId ? world.public : null;
  const publicView = actual || legacy || null;
  const offered = world.options_by_actor?.[actorId];
  const options = Array.isArray(offered) ? offered : offered?.options;
  const actor = worldActors(world).find(row => row.actor_id === actorId);
  const canView = actor?.can_view === true;
  const inventory = ownedInventory(world, actorId);
  const executable = actor?.can_control === true && canView && !publicView?.unavailable;
  return { ...world, actor_id: actorId || null, actor, public: canView && (publicView || inventory) ? {
    ...publicView, ...(inventory ? { owned_items: inventory } : {}) } : null,
    options: executable ? (options || (legacy ? world.options : []) || []).filter(row =>
      (!row.actor_id || row.actor_id === actorId) && row.can_control !== false
      && (!row.route || row.route.kind === 'command' && row.route.actor_id === actorId)) : [] };
}

export function inventoryItems(value) {
  return Array.isArray(value) ? value : Array.isArray(value?.items) ? value.items : null;
}
export function ownedInventory(world, actorId) {
  const actor = worldActors(world).find(row => row.actor_id === actorId);
  if (actor && actor.can_view !== true) return null;
  if (Object.hasOwn(world?.owned_items_by_actor || {}, actorId)) return inventoryItems(world.owned_items_by_actor[actorId]);
  const data = world?.public_by_actor?.[actorId] || (world?.public?.observer_id === actorId ? world.public : null);
  return inventoryItems(data?.owned_items);
}
export function companionOptions(world, actorId) {
  const actor = worldActors(world).find(row => row.actor_id === actorId);
  if (actorId && actor?.can_view !== true) return [];
  const rows = actorId ? inventoryItems(world?.options_by_actor?.[actorId]) : null;
  return (rows || world?.companion_options || []).filter(row => row.route?.kind === 'companion_material'
    && row.route.actor_id === actorId && row.actor_id === actorId && row.can_control === false);
}
export const itemId = item => item?.item_instance_id || item?.instance_id || item?.id || null;
export const itemName = item => item?.label || item?.name || item?.display_name || (typeof item?.item === 'string' ? item.item : null) || '未命名物品';
export const itemQuantity = item => Number.isFinite(item?.quantity) ? item.quantity : Number.isFinite(item?.qty) ? item.qty : null;
export const inventoryCategories = [['all', '全部'], ['consumables', '消耗品'], ['equipment', '装备'],
  ['tools', '工具'], ['quest', '任务'], ['uncategorized', '未分类']];
const categoryKinds = {
  consumables: new Set(['consumable', 'consumables', 'potion', 'spell_scroll', 'scroll', 'food', 'ration', 'rations', 'ammunition', 'bandage', 'antidote', '消耗品', '药剂', '卷轴', '食物', '弹药']),
  equipment: new Set(['equipment', 'weapon', 'weapons', 'armor', 'armour', 'shield', 'clothing', 'accessory', '装备', '武器', '护甲', '盔甲', '盾牌', '服饰', '饰品']),
  tools: new Set(['tool', 'tools', 'tool_kit', 'instrument', 'musical_instrument', '工具', '乐器']),
  quest: new Set(['quest', 'quest_item', 'quest_items', '任务', '任务物品']),
};
export function inventoryCategory(item) {
  // Explicit category takes precedence; an unknown category may still have a
  // known kind. Names/descriptions never infer a classification or executor.
  for (const value of [item?.category, item?.kind]) {
    if (typeof value !== 'string') continue;
    const key = value.trim().toLocaleLowerCase().replace(/[ -]/g, '_');
    const found = Object.entries(categoryKinds).find(([, values]) => values.has(key));
    if (found) return found[0];
  }
  return 'uncategorized';
}
export function inventoryEquipment(world, actorId) {
  const view = actorWorld(world, actorId), data = view?.public;
  const sources = [data?.own_body?.selected_abilities?.equipment, data?.own_equipment, data?.equipment, data?.own_body?.equipment];
  const equipment = sources.find(Array.isArray);
  const owned = ownedInventory(world, actorId);
  const ownedById = new Map((owned || []).filter(item => itemId(item)).map(item => [itemId(item), item]));
  const rows = new Map();
  const add = (item, source, index) => {
    if (typeof item === 'string') item = { name: item };
    if (!item || typeof item !== 'object' || Array.isArray(item)) return;
    const id = itemId(item), held = id ? ownedById.get(id) : null;
    const record = { ...held, ...item };
    const equipped = typeof item.equipped === 'boolean' ? item.equipped : typeof held?.equipped === 'boolean' ? held.equipped : null;
    const key = id || `${source}:${index}`, previous = rows.get(key);
    const row = { id, key, name: itemName(record), kind: record.kind || record.category || null, equipped, quantity: itemQuantity(held) ?? itemQuantity(item),
      slot: item.equipment_slot || item.slot || null };
    rows.set(key, previous ? { ...row, ...previous, equipped: previous.equipped ?? row.equipped, slot: previous.slot || row.slot } : row);
  };
  equipment?.forEach((item, index) => add(item, 'equipment', index));
  (owned || []).filter(item => inventoryCategory(item) === 'equipment').forEach((item, index) => {
    if (!itemId(item) || !rows.has(itemId(item))) add(item, 'owned', index);
  });
  return { known: Boolean(equipment), items: [...rows.values()] };
}
export function publicBody(view) { return view?.public?.own_body || null; }
export function publicHP(body) {
  return Number.isFinite(body?.hp) && Number.isFinite(body?.max_hp) ? `${body.hp} / ${body.max_hp}` : '待同步';
}
export function actorControlLabel(actor) {
  if (actor?.can_view === false) return '资料未公开';
  if (actor?.can_control === true) return '可操控';
  if (['autonomous', 'autonomous_player', 'engine', 'companion'].includes(actor?.control)) return '自主行动';
  if (['player', 'view_only'].includes(actor?.control)) return '仅可查看';
  return '控制资料待同步';
}

// Local shortcut identities use stable rule/item ids, never ephemeral option ids.
export function shortcutEntry(group) {
  return { key: group.key, name: group.name, section: group.section, pinned: false };
}
