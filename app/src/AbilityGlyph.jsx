import React from 'react';

// Display symbols only. They never imply an executor or an item that is not in a projection.
export function AbilityGlyph({ action, section = 'skills', kind }) {
  const itemPaths = {
    weapon: 'M9 32L32 3l-3 12L13 35M5 28l15 12M10 36l-5 7',
    armor: 'M16 5l8 6 8-6 11 10-8 9v18H13V24l-8-9ZM16 5l8 6 8-6',
    armour: 'M16 5l8 6 8-6 11 10-8 9v18H13V24l-8-9ZM16 5l8 6 8-6',
    shield: 'M24 4l15 6v15q-2 11-15 18Q11 36 9 25V10ZM24 10v26',
    potion: 'M15 3h12v5h-3v7l9 15q6 11-3 11H13q-9 0-3-11l9-15V8h-4ZM12 29h20',
    spell_scroll: 'M12 5h22v30H17q-8 0-8 7h20q8 0 8-7M12 5q-7 0-7 7h7ZM18 14h10M18 21h10',
    instrument: 'M10 8v25m17-29v24M10 8l17-4M10 14l17-4M10 33c-11-6-11 9 0 4m17-9c-11-6-11 9 0 4',
  };
  const itemPath = Object.hasOwn(itemPaths, kind) ? itemPaths[kind] : null;
  const path = action === 'bardic_grant' || action === 'bardic_roll'
    ? 'M10 8v25m17-29v24M10 8l17-4M10 14l17-4M10 33c-11-6-11 9 0 4m17-9c-11-6-11 9 0 4'
    : itemPath || (action === 'equip' || section === 'equipment'
      ? 'M9 32L32 3l-3 12L13 35M5 28l15 12M10 36l-5 7'
      : action === 'use_item'
        ? 'M15 3h12v5h-3v7l9 15q6 11-3 11H13q-9 0-3-11l9-15V8h-4ZM12 29h20'
        : section === 'items'
          ? 'M10 14h27l3 27H7ZM16 14V5h15v9M17 23h13'
          : 'M24 3l5 14 14 5-14 5-5 15-5-15-14-5 14-5ZM5 4v8m-4-4h8m31 24v9m-4-4h8');
  return <svg className="ability-glyph" viewBox="0 0 48 48" aria-hidden="true"><path d={path} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}
