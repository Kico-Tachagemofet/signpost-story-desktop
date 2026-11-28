import React, { useEffect, useRef, useState } from 'react';
import { CharacterAssistantPanel } from './CharacterAssistantPanel.jsx';

const ABILITIES = ['力量', '敏捷', '体质', '智力', '感知', '魅力'];
const STANDARD = [15, 14, 13, 12, 10, 8];

const CONTROL_MODES = [
  ['human', '由我亲自操控'],
  ['autonomous', '作为自主同伴同行'],
  ['observe', '仅旁观（暂未开放）'],
];

const PRESET_VERSION_TAGS = ['风暴岛开局', '默认微调', '备用流派'];

const CLASS_ZH = {
  Barbarian: '野蛮人',
  Bard: '吟游诗人',
  Cleric: '牧师',
  Druid: '德鲁伊',
  Fighter: '战士',
  Monk: '武僧',
  Paladin: '圣武士',
  Ranger: '游侠',
  Rogue: '游荡者',
  Sorcerer: '术士',
  Warlock: '邪术师',
  Wizard: '法师',
};

const SUBCLASS_ZH = {
  Berserker: '狂战士',
  'Totem Warrior': '图腾武士',
  Lore: '逸闻学院',
  'College of Lore': '逸闻学院',
  Valor: '勇气学院',
  'College of Valor': '勇气学院',
  Life: '生命领域',
  'Life Domain': '生命领域',
  Light: '光明领域',
  'Light Domain': '光明领域',
  Knowledge: '知识领域',
  Trickery: '诡术领域',
  Tempest: '风暴领域',
  War: '战争领域',
  Nature: '自然领域',
  Land: '大地结社',
  'Circle of the Land': '大地结社',
  Moon: '月亮结社',
  'Circle of the Moon': '月亮结社',
  Champion: '勇士',
  'Battle Master': '战斗大师',
  'Eldritch Knight': '奥法骑士',
  'Open Hand': '散打宗',
  'Way of the Open Hand': '散打宗',
  Shadow: '暗影宗',
  'Four Elements': '四象宗',
  Devotion: '奉献之誓',
  'Oath of Devotion': '奉献之誓',
  Ancients: '古贤之誓',
  Vengeance: '复仇之誓',
  Hunter: '猎人',
  'Beast Master': '兽王',
  Thief: '盗贼',
  Assassin: '刺客',
  'Arcane Trickster': '诡术师',
  Draconic: '龙族血统',
  'Draconic Bloodline': '龙族血统',
  'Wild Magic': '狂野魔法',
  Fiend: '邪魔',
  'The Fiend': '邪魔',
  Archfey: '至高妖精',
  'The Archfey': '至高妖精',
  'Great Old One': '旧日支配者',
  'The Great Old One': '旧日支配者',
  Abjuration: '防护学派',
  Evocation: '塑能学派',
  Divination: '预言学派',
  Illusion: '幻术学派',
  Conjuration: '咒法学派',
  Enchantment: '惑控学派',
  Necromancy: '死灵学派',
  Transmutation: '变化学派',
};

const RACE_ZH = {
  Elf: '精灵',
  'High Elf': '高精灵',
  'Wood Elf': '木精灵',
  'Dark Elf': '卓尔精灵',
  Drow: '卓尔精灵',
  'Half-Elf': '半精灵',
  Human: '人类',
  'Variant Human': '人类变体',
  Dwarf: '矮人',
  'Hill Dwarf': '丘陵矮人',
  'Mountain Dwarf': '山地矮人',
  Halfling: '半身人',
  Lightfoot: '轻足半身人',
  'Lightfoot Halfling': '轻足半身人',
  Stout: '强心半身人',
  'Stout Halfling': '强心半身人',
  Dragonborn: '龙裔',
  Gnome: '侏儒',
  'Rock Gnome': '岩侏儒',
  'Forest Gnome': '森林侏儒',
  'Half-Orc': '半兽人',
  Tiefling: '提夫林',
};

const BACKGROUND_ZH = {
  Acolyte: '侍僧',
  Charlatan: '江湖骗子',
  Criminal: '罪犯',
  Entertainer: '艺人',
  'Folk Hero': '平民英雄',
  'Guild Artisan': '行会工匠',
  Hermit: '隐士',
  Noble: '贵族',
  Outlander: '化外之民',
  Sage: '学者',
  Sailor: '水手',
  Soldier: '士兵',
  Urchin: '流浪儿',
};

const MISSING_FIELD_ZH = {
  weapons: '武器',
  armor: '护甲',
  gear: '随身物品',
  spells: '法术',
  cantrips: '戏法',
  scores: '属性',
  skills: '技能',
};

export function zhClass(name) {
  return CLASS_ZH[name] || name || '';
}

export function zhSubclass(name) {
  return SUBCLASS_ZH[name] || name || '';
}

export function zhRace(name) {
  return RACE_ZH[name] || name || '';
}

export function zhBackground(name) {
  return BACKGROUND_ZH[name] || name || '';
}

function zhMissingField(field) {
  return MISSING_FIELD_ZH[field] || field;
}

function zhControlMode(mode) {
  const hit = CONTROL_MODES.find(([value]) => value === mode);
  if (hit) return hit[1];
  if (mode === 'scripted') return '按剧情同行';
  return '由我亲自操控';
}

function zhExecutionBadge(summary) {
  if (summary === 'fully_supported') return { label: '规则已完备', tone: 'ready' };
  if (summary === 'partial' || summary === 'data_only') return { label: '含叙事特性', tone: 'warm' };
  return { label: '待核对特性', tone: 'muted-pill' };
}

function zhSpellSupport(code) {
  if (code === 'fully_supported') return '规则已完备';
  if (code === 'partial' || code === 'data_only') return '叙事呈现';
  return '';
}

export function formatCharacterLine(row) {
  if (!row) return '';
  const cls = zhClass(row.class);
  const sub = zhSubclass(row.subclass);
  const classPart = [cls, sub].filter(Boolean).join(' · ');
  const lvl = row.level || row.starting_level;
  const levelPart = lvl ? `${lvl} 级` : '';
  const racePart = zhRace(row.subrace || row.race);
  return [classPart, levelPart, racePart].filter(Boolean).join(' · ');
}

function formatPartyChoiceLabel(name, tags = [], meta = '') {
  const tagPart = Array.isArray(tags) && tags.length > 0 ? ` · [${tags.join(' / ')}]` : '';
  const metaPart = meta ? `（${meta}）` : '';
  return `${name}${tagPart}${metaPart}`;
}

function defaultScores() {
  return Object.fromEntries(ABILITIES.map((ability, index) => [ability, STANDARD[index]]));
}

function emptySpec(options) {
  const firstRace = Object.keys(options?.races || {})[0] || '';
  return {
    name: '', race: firstRace, subrace: '', background: '', class: '', subclass: '',
    starting_level: 3, scores: { mode: 'standard', values: defaultScores() },
    skill_choices: [], feats: [], equipment: { weapon: '', armor: '' },
    cantrips: [], spells: [], prepared: [], spellbook: [], expertise: [], persona: { text: '' },
  };
}

function unique(values) {
  return [...new Set((values || []).map(v => (typeof v === 'string' ? v.trim() : '')).filter(Boolean))];
}

function extractTextItems(value) {
  if (typeof value === 'string') return value.trim() ? [value.trim()] : [];
  if (!Array.isArray(value)) return [];
  const out = [];
  for (const item of value) {
    if (typeof item === 'string' && item.trim()) out.push(item.trim());
    else if (item && typeof item === 'object') {
      const label = item.weapon || item.name || item.item || '';
      if (typeof label === 'string' && label.trim()) out.push(label.trim());
    }
  }
  return unique(out);
}

function downloadJson(filename, payload) {
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename || 'character.json';
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function saveJson(host, filename, payload) {
  const text = JSON.stringify(payload, null, 2);
  if (host?.character?.exportFile) {
    const result = await host.character.exportFile({ filename, text });
    if (result?.ok === false) throw new Error(result.detail || result.error || '导出未完成。');
    return result;
  }
  downloadJson(filename, payload);
  return { ok: true };
}

function readJsonFile(file) {
  return new Promise((resolve, reject) => {
    if (!file) return reject(new Error('没有选择文件。'));
    if (file.size > 2 * 1024 * 1024) return reject(new Error('文件超过 2 MB，未读取。'));
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('文件读取失败。'));
    reader.onload = () => {
      try { resolve(JSON.parse(String(reader.result || ''))); }
      catch { reject(new Error('不是有效的角色备份文件。')); }
    };
    reader.readAsText(file);
  });
}

function originBadgeLabel(row) {
  const kind = row.source_kind || row.record_kind;
  if (kind === 'custom_template') return '自建角色';
  if (kind === 'existing_builtin') return '默认标准角色';
  if (kind === 'existing_save') return '来自历史存档';
  if (kind === 'imported_record') return '已收入角色库';
  return '角色档案';
}

export function StatusRows({ row }) {
  const technical = row.technical || {};
  const badge = zhExecutionBadge(row.summary);
  const missing = (row.missing_fields || []).map(zhMissingField);
  const reasons = (technical.reasons || []).filter(Boolean);
  const hasTechDetails = Boolean(row.gaps_count > 0 || (!technical.ok && reasons.length > 0));

  return (
    <div className="character-status-wrap">
      <div className="character-status" aria-label="角色状态">
        <span className={`status-pill ${badge.tone}`}>{badge.label}</span>
        {row.has_notes
          ? <span className="status-pill persona-note">已写本版微调</span>
          : row.has_persona && <span className="status-pill preserved">含角色设定</span>}
        {missing.length > 0 && (
          <span className="status-pill blocked">待补充：{missing.join('、')}</span>
        )}
        {technical.ok === false && (
          <span className="status-pill blocked">开局前需补齐资料</span>
        )}
      </div>
      {hasTechDetails && (
        <details className="character-tech-details">
          <summary>规则支持详情</summary>
          <ul>
            {row.gaps_count > 0 && (
              <li>含 {row.gaps_count} 项偏叙事或情境类的角色特性，游玩时由叙述自然承接。</li>
            )}
            {!technical.ok && reasons.map((reason, idx) => (
              <li key={idx}>{reason}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function Field({ label, children, hint }) {
  return (
    <label className="field character-field">
      <span>{label}</span>
      {children}
      {hint && <small className="field-note">{hint}</small>}
    </label>
  );
}

export function TagCapsuleEditor({ tags = [], onChange, presets = PRESET_VERSION_TAGS }) {
  const [input, setInput] = useState('');
  const cleanTags = Array.isArray(tags) ? tags : [];

  const addTag = raw => {
    const val = String(raw || '').trim().slice(0, 24);
    if (!val || cleanTags.includes(val) || cleanTags.length >= 8) return;
    onChange([...cleanTags, val]);
    setInput('');
  };

  const removeTag = target => {
    onChange(cleanTags.filter(tag => tag !== target));
  };

  return (
    <div className="tag-capsule-editor">
      <div className="tag-capsule-list">
        {cleanTags.map(tag => (
          <span className="version-tag-pill editable" key={tag}>
            <span>{tag}</span>
            <button
              type="button"
              className="chip-remove"
              aria-label={`移除标签 ${tag}`}
              onClick={() => removeTag(tag)}
            >
              ×
            </button>
          </span>
        ))}
        {cleanTags.length === 0 && <span className="muted chip-empty">未加标签（推荐给不同剧本或微调方向加个版本标签）</span>}
      </div>
      <div className="tag-input-row">
        <input
          value={input}
          maxLength={24}
          placeholder="输入版本标签后按回车添加，例如：风暴岛开局"
          onChange={event => setInput(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.nativeEvent?.isComposing && !event.isComposing) {
              event.preventDefault();
              addTag(input);
            }
          }}
        />
        <button
          type="button"
          className="button small"
          disabled={!input.trim() || cleanTags.length >= 8}
          onClick={() => addTag(input)}
        >
          添加标签
        </button>
      </div>
      {presets?.length > 0 && (
        <div className="tag-preset-row">
          <span className="muted">快捷推荐：</span>
          {presets.map(preset => {
            const exists = cleanTags.includes(preset);
            return (
              <button
                type="button"
                key={preset}
                className={`tag-preset-btn ${exists ? 'added' : ''}`}
                disabled={exists || cleanTags.length >= 8}
                onClick={() => addTag(preset)}
              >
                + {preset}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function ChipPickerField({ label, items = [], onChange, candidates = [], selectPlaceholder, inputPlaceholder }) {
  const [draft, setDraft] = useState('');
  const list = Array.isArray(items) ? items : [];
  const available = (candidates || []).filter(item => item && item !== '名称' && !list.includes(item));

  const addItem = raw => {
    const val = String(raw || '').trim();
    if (!val || list.includes(val)) return;
    onChange([...list, val]);
  };

  const removeItem = target => {
    onChange(list.filter(item => item !== target));
  };

  return (
    <div className="chip-picker-field">
      <div className="chip-picker-label">{label}</div>
      <div className="chip-picker-selected">
        {list.map(item => (
          <span className="equip-chip" key={item}>
            <span>{item}</span>
            <button
              type="button"
              className="chip-remove"
              aria-label={`移除${label} ${item}`}
              onClick={() => removeItem(item)}
            >
              ×
            </button>
          </span>
        ))}
        {list.length === 0 && <span className="muted chip-empty">暂未选择</span>}
      </div>
      <div className="chip-picker-controls">
        {candidates.length > 0 && (
          <select
            aria-label={`点选${label}`}
            value=""
            onChange={event => {
              if (event.target.value) addItem(event.target.value);
            }}
          >
            <option value="">{selectPlaceholder || `从常用${label}中点选…`}</option>
            {available.map(name => (
              <option key={name} value={name}>{name}</option>
            ))}
          </select>
        )}
        <div className="chip-custom-input">
          <input
            value={draft}
            placeholder={inputPlaceholder || `自定义添加${label}…`}
            onChange={event => setDraft(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter' && !event.nativeEvent?.isComposing && !event.isComposing) {
                event.preventDefault();
                addItem(draft);
                setDraft('');
              }
            }}
          />
          <button
            type="button"
            className="button small"
            disabled={!draft.trim()}
            onClick={() => {
              addItem(draft);
              setDraft('');
            }}
          >
            添加
          </button>
        </div>
      </div>
    </div>
  );
}

function MultiPick({ options, selected, onChange, max, label }) {
  const chosen = new Set(selected || []);
  const toggle = name => {
    if (chosen.has(name)) onChange((selected || []).filter(item => item !== name));
    else if (!max || chosen.size < max) onChange([...(selected || []), name]);
  };
  return (
    <div className="multi-pick" aria-label={label}>
      <div className="multi-pick-head">
        <strong>{label}</strong>
        <span className="muted">{chosen.size}{max ? ` / ${max}` : ''}</span>
      </div>
      <div className="spell-grid">
        {(options || []).map(option => {
          const supportText = zhSpellSupport(option.support?.mechanical_execution);
          return (
            <button
              type="button"
              key={option.name}
              title={option.reason || ''}
              className={`spell-choice ${chosen.has(option.name) ? 'selected' : ''} ${option.core_priority ? 'core' : ''}`}
              onClick={() => toggle(option.name)}
            >
              <span>{option.name}</span>
              <small>{option.level === 0 ? '戏法' : `${option.level} 环`}{option.core_priority ? ' · 推荐常用' : ''}</small>
              {supportText && <em>{supportText}</em>}
            </button>
          );
        })}
        {(!options || options.length === 0) && <span className="muted">当前等级没有可选条目。</span>}
      </div>
    </div>
  );
}

function RaceAsiEditor({ schema, value, onChange }) {
  const variants = schema?.variants || (schema ? [schema] : []);
  const [variantIndex, setVariantIndex] = useState(0);
  const variant = variants[variantIndex] || variants[0];
  if (!schema || schema.kind === 'fixed' || !variant) return schema?.text ? <p className="field-note">{schema.text}</p> : null;
  const fixed = variant.fixed || {};
  const exclude = new Set([...Object.keys(fixed), ...(variant.exclude || [])]);
  const count = Number(variant.n || 0);
  const selected = Object.keys(value || {}).filter(key => !(key in fixed)).slice(0, count);
  const apply = names => {
    const values = variant.multiset ? [...variant.multiset].sort((a, b) => b - a) : Array(count).fill(Number(variant.each || 1));
    const next = { ...fixed };
    names.slice(0, count).forEach((name, index) => { next[name] = values[index] ?? values[0] ?? 1; });
    onChange(next);
  };
  const toggle = ability => {
    const next = selected.includes(ability) ? selected.filter(name => name !== ability) : [...selected, ability];
    apply(next);
  };
  return (
    <div className="race-asi">
      {schema.text && <p className="field-note">{schema.text}</p>}
      {variants.length > 1 && (
        <select
          aria-label="种族加值方案"
          value={variantIndex}
          onChange={event => { setVariantIndex(Number(event.target.value)); onChange({ ...fixed }); }}
        >
          {variants.map((row, index) => (
            <option key={index} value={index}>方案 {index + 1}{row.multiset ? `：+${row.multiset.join('/+')}` : ''}</option>
          ))}
        </select>
      )}
      <div className="row wrap">
        {ABILITIES.filter(ability => !exclude.has(ability)).map(ability => (
          <button
            type="button"
            key={ability}
            className={`spell-choice ${selected.includes(ability) ? 'selected' : ''}`}
            onClick={() => toggle(ability)}
          >
            {ability}
          </button>
        ))}
      </div>
    </div>
  );
}

export function ClassGuide({ options, currentClass, onChoose, Modal, onClose }) {
  const names = Object.keys(options?.classes || {});
  const [chosen, setChosen] = useState(currentClass || names[0] || '');
  const info = options?.classes?.[chosen];
  const guide = info?.guide || {};
  const features = Object.entries(info?.features || {}).filter(([level]) => Number(level) <= 3);
  const subclasses = Array.isArray(info?.subclasses) ? info.subclasses : Object.keys(info?.subclasses || {});
  return (
    <Modal title="职业介绍" subtitle="先看定位和 1–3 级能做什么，再决定要不要选它。" onClose={onClose} wide>
      <div className="class-guide">
        <div className="class-guide-list" aria-label="职业列表">
          {names.map(name => (
            <button type="button" key={name} className={name === chosen ? 'active' : ''} onClick={() => setChosen(name)}>
              <strong>{zhClass(name)}</strong>
              <small>{options.classes[name]?.guide?.role || ''}</small>
            </button>
          ))}
        </div>
        <div className="class-guide-detail">
          {!info ? <p className="muted">没有读到这个职业的资料。</p> : <>
            <div className="row wrap">
              <h3>{zhClass(chosen)}</h3>
              <span className="tag">{guide.role || '职业'}</span>
            </div>
            <p className="class-guide-summary">{guide.summary || '这个职业暂时没有导览文字；可以看下面的实际特性。'}</p>
            {guide.low_level && <p className="muted">{guide.low_level}</p>}
            <dl className="class-facts">
              <dt>生命骰</dt><dd>d{info.hit_die ?? '—'}</dd>
              <dt>施法属性</dt><dd>{info.casting_ability || '—'}</dd>
              <dt>豁免熟练</dt><dd>{(info.start_prof?.save_prof || []).join('、') || '—'}</dd>
              <dt>护甲/武器</dt><dd>{info.start_prof?.armor || '—'} · {info.start_prof?.weapons || '—'}</dd>
            </dl>
            <h4>1–3 级特性</h4>
            {features.length ? features.map(([level, rows]) => (
              <p className="class-feature-line" key={level}><strong>{level} 级</strong> {rows.join('、')}</p>
            )) : <p className="muted">没有读到 1–3 级特性。</p>}
            <h4>可选子职方向</h4>
            {subclasses.length ? subclasses.map(name => (
              <div className="subclass-line" key={name}>
                <strong>{zhSubclass(name)}</strong>
                <span>{guide.subclasses?.[name] || '子职说明见上方特性。'}</span>
              </div>
            )) : <p className="muted">这个等级还没有子职。</p>}
            <div className="dialog-actions wrap">
              <button className="button" onClick={onClose}>先不选</button>
              <button className="button primary" onClick={() => { onChoose(chosen); onClose(); }}>选用这个职业</button>
            </div>
          </>}
        </div>
      </div>
    </Modal>
  );
}

export function CharacterBuilder({ state, client, Modal, onClose, notify }) {
  const options = state.characterOptions;
  const [spec, setSpec] = useState(() => emptySpec(options));
  const [tags, setTags] = useState([]);
  const [persona, setPersona] = useState('');
  const [personaNotes, setPersonaNotes] = useState('');
  const [preview, setPreview] = useState(null);
  const [guideOpen, setGuideOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { setPreview(null); setError(''); }, [spec]);

  const ready = Boolean(options);
  const classInfo = options?.classes?.[spec.class];
  const raceInfo = options?.races?.[spec.race];
  const subraceInfo = raceInfo?.subraces?.[spec.subrace];
  const backgroundInfo = options?.backgrounds?.[spec.background];
  const level = Number(spec.starting_level || 1);
  const caps = classInfo?.level_caps?.[String(level)] || {};
  const subclassLevel = classInfo?.subclass_level || 3;
  const classSkills = classInfo?.start_prof?.skills?.from || [];
  const backgroundSkills = backgroundInfo?.skills || [];
  const skillNeed = Number(classInfo?.start_prof?.skills?.n || 0);
  const skillPool = classSkills.filter(skill => !backgroundSkills.includes(skill));
  const skillProf = unique([...backgroundSkills, ...(spec.skill_choices || [])]);
  const expertiseNeed = Number(classInfo?.expertise_required || 0);
  const asiSchema = subraceInfo?.asi_schema || raceInfo?.asi_schema;
  const variantHuman = spec.race === '人类' && spec.subrace === '人类变体';
  const spellChoices = classInfo?.spell_choices || {};
  const maxSpellLevel = Number(caps.max_spell_level || 0);
  const spellRows = levelIndex => (spellChoices[String(levelIndex)] || []).filter(row => row.level <= maxSpellLevel);
  const cantripRows = spellRows(0).filter(row => row.level === 0);
  const leveledRows = Object.values(spellChoices).flat().filter(row => row.level >= 1 && row.level <= maxSpellLevel);
  const spellbookRows = leveledRows;
  const preparedRows = caps.spellbook_max ? spellbookRows.filter(row => (spec.spellbook || []).includes(row.name)) : leveledRows;
  const extraChoice = (options?.extra_grants || []).find(grant => grant.class === spec.class
    && grant.subclass === spec.subclass && grant.requires_choice);
  const subclassOptions = classInfo?.subclasses || [];

  const patch = values => setSpec(current => ({ ...current, ...values }));
  const patchScores = (ability, value) => setSpec(current => ({
    ...current, scores: { ...current.scores, values: { ...current.scores.values, [ability]: Number(value) } },
  }));
  const chooseClass = name => {
    const info = options?.classes?.[name];
    const sub = level >= (info?.subclass_level || 3) ? (info?.subclasses || [])[0] || '' : '';
    setSpec(current => ({
      ...current, class: name, subclass: sub, skill_choices: [], expertise: [],
      cantrips: [], spells: [], prepared: [], spellbook: [],
    }));
  };
  const chooseRace = name => {
    const info = options?.races?.[name];
    const firstSub = info?.requires_subrace ? Object.keys(info.subraces || {})[0] || '' : '';
    setSpec(current => ({ ...current, race: name, subrace: firstSub, race_asi_choice: undefined, feats: [] }));
  };
  const chooseLevel = value => {
    const next = Number(value);
    setSpec(current => ({
      ...current,
      starting_level: next,
      subclass: next >= subclassLevel ? (current.subclass || subclassOptions[0] || '') : '',
    }));
  };
  const toggleArray = (key, name, max) => setSpec(current => {
    const values = current[key] || [];
    return {
      ...current,
      [key]: values.includes(name)
        ? values.filter(item => item !== name)
        : (!max || values.length < max ? [...values, name] : values),
    };
  });

  const buildPersonaPayload = () => {
    const text = persona.trim();
    const notes = personaNotes.trim();
    if (!text && !notes) return {};
    return { text, ...(notes ? { notes } : {}) };
  };

  const previewCharacter = async () => {
    setBusy(true); setError('');
    const personaPayload = buildPersonaPayload();
    const payload = { ...spec, persona: personaPayload };
    if (!payload.race_asi_choice || Object.keys(payload.race_asi_choice).length === 0) delete payload.race_asi_choice;
    const result = await client.previewCharacter(payload);
    setPreview(result); setBusy(false);
    if (!result) setError('预览请求没有返回结果。');
    else if (!result.ok) setError((result.fields || []).join('；') || result.error || '预览未通过。');
  };

  const create = async () => {
    setBusy(true); setError('');
    const personaPayload = buildPersonaPayload();
    const payload = { ...spec, persona: personaPayload };
    if (!payload.race_asi_choice || Object.keys(payload.race_asi_choice).length === 0) delete payload.race_asi_choice;
    try {
      const result = await client.createCharacter({ spec: payload, persona: personaPayload, tags });
      notify?.('新角色已保存到我的角色库。');
      onClose?.(result);
    } catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  };

  return (
    <Modal title="新建自定义角色" subtitle="1–3 级建卡（默认 3 级）；填好属性、装备与角色设定后先预览再保存。" onClose={onClose} wide>
      {!ready ? <p className="notice">正在读取建卡选项…{state.characterOptionsError ? ` ${state.characterOptionsError}` : ''}</p> : <>
        <div className="character-form">
          <section className="form-section">
            <h3>身份与等级</h3>
            <div className="form-grid">
              <Field label="角色名称">
                <input value={spec.name} onChange={event => patch({ name: event.target.value })} placeholder="输入角色名字" />
              </Field>
              <Field label="起始等级">
                <select value={spec.starting_level} onChange={event => chooseLevel(event.target.value)}>
                  <option value={1}>1 级</option>
                  <option value={2}>2 级</option>
                  <option value={3}>3 级（推荐）</option>
                </select>
              </Field>
              <Field label="种族">
                <select value={spec.race} onChange={event => chooseRace(event.target.value)}>
                  {Object.keys(options.races || {}).map(name => <option key={name} value={name}>{zhRace(name)}</option>)}
                </select>
              </Field>
              <Field label="亚种">
                <select
                  value={spec.subrace}
                  onChange={event => patch({ subrace: event.target.value, feats: event.target.value === '人类变体' ? (spec.feats || []) : [] })}
                  disabled={!raceInfo?.subraces}
                >
                  <option value="">—</option>
                  {Object.keys(raceInfo?.subraces || {}).map(name => <option key={name} value={name}>{zhRace(name)}</option>)}
                </select>
              </Field>
              <Field label="背景">
                <select value={spec.background} onChange={event => patch({ background: event.target.value, skill_choices: [], expertise: [] })}>
                  <option value="">选择背景</option>
                  {Object.keys(options.backgrounds || {}).map(name => (
                    <option key={name} value={name} disabled={options.backgrounds[name].supported === false}>
                      {zhBackground(name)}{options.backgrounds[name].supported === false ? '（暂未开放）' : ''}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="职业">
                <select value={spec.class} onChange={event => chooseClass(event.target.value)}>
                  <option value="">选择职业</option>
                  {Object.keys(options.classes || {}).map(name => <option key={name} value={name}>{zhClass(name)}</option>)}
                </select>
              </Field>
              <Field label="子职" hint={classInfo && level < subclassLevel ? `该职业 ${subclassLevel} 级获得子职` : ''}>
                <select value={spec.subclass} onChange={event => patch({ subclass: event.target.value })} disabled={!classInfo || level < subclassLevel}>
                  <option value="">—</option>
                  {subclassOptions.map(name => <option key={name} value={name}>{zhSubclass(name)}</option>)}
                </select>
              </Field>
              {extraChoice && (
                <Field label={extraChoice.requires_choice}>
                  <select value={spec.subclass_choice || ''} onChange={event => patch({ subclass_choice: event.target.value })}>
                    <option value="">选择</option>
                    {Object.keys(extraChoice.choices || {}).map(name => <option key={name} value={name}>{name}</option>)}
                  </select>
                </Field>
              )}
            </div>
            <button type="button" className="text-button class-guide-open" onClick={() => setGuideOpen(true)}>
              浏览职业介绍：定位、1–3 级特性和子职
            </button>
          </section>

          <section className="form-section">
            <h3>版本标签</h3>
            <TagCapsuleEditor tags={tags} onChange={setTags} />
          </section>

          <section className="form-section">
            <h3>属性与熟练</h3>
            <div className="row wrap">
              <Field label="属性分配方式">
                <select value={spec.scores.mode} onChange={event => patch({ scores: { ...spec.scores, mode: event.target.value } })}>
                  <option value="standard">标准数组</option>
                  <option value="pointbuy">点数购买</option>
                  <option value="free">自由填写</option>
                </select>
              </Field>
              <button type="button" className="button small" onClick={() => patch({ scores: { ...spec.scores, values: defaultScores() } })}>
                套用标准数组
              </button>
            </div>
            <div className="score-grid">
              {ABILITIES.map(ability => (
                <label key={ability}>
                  <span>{ability}</span>
                  <input type="number" min="1" max="30" value={spec.scores.values[ability] ?? 10} onChange={event => patchScores(ability, event.target.value)} />
                </label>
              ))}
            </div>
            <RaceAsiEditor schema={asiSchema} value={spec.race_asi_choice} onChange={value => patch({ race_asi_choice: value })} />
            <Field label={`职业技能（选 ${skillNeed} 个）`} hint={backgroundSkills.length ? `背景已包含：${backgroundSkills.join('、')}` : ''}>
              <div className="row wrap">
                {skillPool.map(skill => (
                  <button type="button" key={skill} className={`spell-choice ${(spec.skill_choices || []).includes(skill) ? 'selected' : ''}`} onClick={() => toggleArray('skill_choices', skill, skillNeed)}>
                    {skill}
                  </button>
                ))}
              </div>
            </Field>
            {expertiseNeed > 0 && (
              <Field label={`技能专精（选 ${expertiseNeed} 个）`} hint="从已熟练技能中选择。">
                <div className="row wrap">
                  {skillProf.map(skill => (
                    <button type="button" key={skill} className={`spell-choice ${(spec.expertise || []).includes(skill) ? 'selected' : ''}`} onClick={() => toggleArray('expertise', skill, expertiseNeed)}>
                      {skill}
                    </button>
                  ))}
                </div>
              </Field>
            )}
          </section>

          <section className="form-section">
            <h3>装备、专长与魔法</h3>
            <div className="form-grid">
              <Field label="武器">
                <select value={spec.equipment.weapon} onChange={event => patch({ equipment: { ...spec.equipment, weapon: event.target.value } })}>
                  <option value="">选择武器</option>
                  {Object.keys(options.equipment?.weapons || {}).map(name => <option key={name}>{name}</option>)}
                </select>
              </Field>
              <Field label="护甲">
                <select value={spec.equipment.armor} onChange={event => patch({ equipment: { ...spec.equipment, armor: event.target.value } })}>
                  <option value="">无</option>
                  {Object.keys(options.equipment?.armor || {}).map(name => <option key={name}>{name}</option>)}
                </select>
              </Field>
              <Field label="变体人类专长" hint={variantHuman ? '人类变体可在 1 级自选 1 项专长。' : '1–3 级仅人类变体可在 1 级选择专长。'}>
                <select value={(spec.feats || [])[0] || ''} disabled={!variantHuman} onChange={event => patch({ feats: event.target.value ? [event.target.value] : [] })}>
                  <option value="">—</option>
                  {Object.keys(options.feats || {}).map(name => <option key={name}>{name}</option>)}
                </select>
              </Field>
            </div>
            {caps.cantrips_known > 0 && (
              <MultiPick
                label={`戏法（${caps.cantrips_known}）`}
                options={cantripRows.map(row => ({ ...row, support: options.support?.spells?.[row.name] }))}
                selected={spec.cantrips}
                max={caps.cantrips_known}
                onChange={value => patch({ cantrips: value })}
              />
            )}
            {classInfo?.spell_mode === 'known' && caps.spells_known > 0 && (
              <MultiPick
                label={`已知法术（${caps.spells_known}）`}
                options={leveledRows.map(row => ({ ...row, support: options.support?.spells?.[row.name] }))}
                selected={spec.spells}
                max={caps.spells_known}
                onChange={value => patch({ spells: value })}
              />
            )}
            {classInfo?.spell_mode === 'prepared' && caps.prepared_max > 0 && <>
              {caps.spellbook_max > 0 && (
                <MultiPick
                  label={`法术书（最多 ${caps.spellbook_max}）`}
                  options={spellbookRows.map(row => ({ ...row, support: options.support?.spells?.[row.name] }))}
                  selected={spec.spellbook}
                  max={caps.spellbook_max}
                  onChange={value => patch({ spellbook: value, prepared: (spec.prepared || []).filter(name => value.includes(name)) })}
                />
              )}
              <MultiPick
                label={`准备法术（${caps.prepared_max}）`}
                options={preparedRows.map(row => ({ ...row, support: options.support?.spells?.[row.name] }))}
                selected={spec.prepared}
                max={caps.prepared_max}
                onChange={value => patch({ prepared: value })}
              />
            </>}
            {classInfo?.spell_mode === 'pact' && caps.spells_known > 0 && (
              <MultiPick
                label={`已知法术（${caps.spells_known}）`}
                options={leveledRows.map(row => ({ ...row, support: options.support?.spells?.[row.name] }))}
                selected={spec.spells}
                max={caps.spells_known}
                onChange={value => patch({ spells: value })}
              />
            )}
          </section>

          <section className="form-section">
            <h3>角色设定（可选）</h3>
            <Field label="基础角色设定（全文可直接修改）" hint="保存在你的本地角色库，演出时会按这份设定呈现人物语气与性格。">
              <textarea rows={6} value={persona} onChange={event => setPersona(event.target.value)} placeholder="角色的来历、性格、说话语气与队伍关系……" />
            </Field>
            <Field label="本版本补充微调（可选）" hint="写下这一版专属的关系阶段、当前心境或口癖微调，运行时会自动接在基础设定之后">
              <textarea rows={3} value={personaNotes} onChange={event => setPersonaNotes(event.target.value)} placeholder="例如：刚抵达风暴岛时的防备与默契……" />
            </Field>
          </section>
        </div>
        {error && <p className="field-error" role="alert">{error}</p>}
        {preview?.ok && (
          <section className="preview-panel">
            <h3>角色预览 · {preview.sheet?.name}</h3>
            <p>生命值 {preview.sheet?.hp} / 护甲等级 {preview.sheet?.ac} · {preview.sheet?.level} 级</p>
            <p className="muted">法术：{(preview.sheet?.spells || []).join('、') || '无'}</p>
            {preview.sheet?.extra_grants?.length > 0 && (
              <p className="muted">额外职业能力：{preview.sheet.extra_grants.map(row => `${zhSubclass(row.subclass) || zhClass(row.class)}（${row.count}）`).join('、')}</p>
            )}
            {(preview.warnings?.length > 0 || preview.required_choices?.length > 0) && (
              <details className="character-tech-details">
                <summary>查看建卡补充说明</summary>
                <ul>
                  {(preview.warnings || []).map((w, idx) => <li key={`w-${idx}`}>{typeof w === 'string' ? w : (w?.message || w?.reason || '存在待留意的特性说明')}</li>)}
                  {(preview.required_choices || []).map((c, idx) => <li key={`c-${idx}`}>{typeof c === 'string' ? c : (c?.label || '含可在局内决定的选项')}</li>)}
                </ul>
              </details>
            )}
          </section>
        )}
        {preview && !preview.ok && <p className="field-error">预览未通过：{preview.error}</p>}
        {guideOpen && <ClassGuide options={options} currentClass={spec.class} onChoose={chooseClass} Modal={Modal} onClose={() => setGuideOpen(false)} />}
        <div className="dialog-actions wrap">
          <button className="button" onClick={onClose} disabled={busy}>取消</button>
          <button className="button" onClick={previewCharacter} disabled={busy || !ready}>预览</button>
          <button className="button primary" onClick={create} disabled={busy || !ready || !preview?.ok}>保存到角色库</button>
        </div>
      </>}
    </Modal>
  );
}

function collectCantripSet(options, seedDefaults) {
  const names = new Set(seedDefaults?.cantrips || []);
  for (const info of Object.values(options?.classes || {})) {
    for (const row of info?.spell_choices?.['0'] || []) {
      if (row?.name) names.add(row.name);
    }
  }
  return names;
}

function hydrateEditState(result, record, options) {
  const char = result?.character || {};
  const seed = result?.seed_defaults || null;
  const rawPersona = typeof char.persona === 'string' ? { text: char.persona } : (char.persona || {});
  const buildClass = char.build?.classes?.[0]?.class || char.spec?.class || record?.class || '';
  const spellMode = options?.classes?.[buildClass]?.spell_mode || 'none';
  const cantripSet = collectCantripSet(options, seed);

  const weapons = extractTextItems(char.mechanics?.weapons ?? (char.spec?.equipment?.weapon ? [char.spec.equipment.weapon] : []));
  const armor = extractTextItems(char.mechanics?.armor ?? (char.spec?.equipment?.armor ? [char.spec.equipment.armor] : []));
  const gear = extractTextItems(char.mechanics?.gear);

  let cantrips = extractTextItems(char.mechanics?.cantrips ?? char.spec?.cantrips);
  let known = extractTextItems(char.mechanics?.known);
  let prepared = extractTextItems(char.mechanics?.prepared ?? char.spec?.prepared);
  let spellbook = extractTextItems(char.mechanics?.spellbook ?? char.spec?.spellbook);
  const rawAll = extractTextItems(char.mechanics?.spells ?? char.spec?.spells);
  let extraSpells = [];

  if (rawAll.length > 0 && cantrips.length === 0 && known.length === 0 && prepared.length === 0) {
    cantrips = rawAll.filter(name => cantripSet.has(name));
    const rest = rawAll.filter(name => !cantripSet.has(name));
    if (spellMode === 'prepared') prepared = rest;
    else if (spellMode === 'known' || spellMode === 'pact') known = rest;
    else extraSpells = rest;
  } else if (rawAll.length > 0) {
    const accounted = new Set([...cantrips, ...known, ...prepared, ...spellbook]);
    extraSpells = rawAll.filter(name => !accounted.has(name));
  }

  return {
    detail: char,
    seedDefaults: seed,
    form: {
      name: char.identity?.name || char.name || record?.name || '',
      tags: Array.isArray(char.tags) ? [...char.tags] : (Array.isArray(record?.tags) ? [...record.tags] : []),
      personaText: rawPersona.text || '',
      personaNotes: rawPersona.notes || '',
      baseSource: rawPersona.base_source || seed?.base_source || '',
      weapons,
      armor,
      gear,
      cantrips,
      known,
      prepared,
      spellbook,
      extraSpells,
    },
  };
}

export function CharacterEditModal({ record, state, client, Modal, onClose, notify, initialDetail = null }) {
  const options = state?.characterOptions;
  const targetId = record.record_id || record.character_id;
  const isTemplate = Boolean(record.character_id && !record.record_id)
    || record.record_kind === 'custom_template'
    || String(targetId || '').startsWith('char-');

  const initialHydrated = initialDetail ? hydrateEditState(initialDetail, record, options) : null;
  const [loading, setLoading] = useState(!initialDetail);
  const [loadError, setLoadError] = useState('');
  const [detail, setDetail] = useState(initialHydrated?.detail || null);
  const [seedDefaults, setSeedDefaults] = useState(initialHydrated?.seedDefaults || null);
  const [form, setForm] = useState(() => initialHydrated?.form || {
    name: record.name || '',
    tags: Array.isArray(record.tags) ? [...record.tags] : [],
    personaText: '',
    personaNotes: '',
    baseSource: '',
    weapons: [],
    armor: [],
    gear: [],
    cantrips: [],
    known: [],
    prepared: [],
    spellbook: [],
    extraSpells: [],
  });
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [showExtraSpells, setShowExtraSpells] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (initialDetail) return undefined;
    let active = true;
    setLoading(true);
    setLoadError('');
    client.getCharacter(targetId, record.revision)
      .then(result => {
        if (!active) return;
        if (!result || !result.character) {
          setLoadError('未能读到该角色的完整档案，请关闭后重试。');
          setLoading(false);
          return;
        }
        const hydrated = hydrateEditState(result, record, options);
        setDetail(hydrated.detail);
        setSeedDefaults(hydrated.seedDefaults);
        setForm(hydrated.form);
        setLoading(false);
      })
      .catch(failure => {
        if (!active) return;
        setLoadError(failure?.message || '读取角色档案失败。');
        setLoading(false);
      });
    return () => { active = false; };
  }, [targetId, record.revision]);

  const cls = detail?.build?.classes?.[0]?.class || detail?.spec?.class || record.class || '';
  const sub = detail?.build?.classes?.[0]?.subclass || detail?.spec?.subclass || record.subclass || '';
  const lvl = detail?.build?.classes?.[0]?.level || detail?.starting_level || record.level || record.starting_level || '';
  const race = detail?.build?.subrace || detail?.build?.race || detail?.spec?.subrace || detail?.spec?.race || record.subrace || record.race || '';
  const hp = detail?.mechanics?.max ?? detail?.sheet?.hp ?? record.max ?? record.hp;
  const ac = detail?.mechanics?.ac ?? detail?.sheet?.ac ?? record.ac;
  const classSummary = formatCharacterLine({ class: cls, subclass: sub, level: lvl, race });

  const classInfo = options?.classes?.[cls];
  const spellMode = classInfo?.spell_mode || 'none';
  const caps = classInfo?.level_caps?.[String(lvl)] || {};
  const hasSpellbook = cls === 'Wizard' || Number(caps.spellbook_max || 0) > 0 || form.spellbook.length > 0;

  const weaponCandidates = Object.keys(options?.equipment?.weapons || {});
  const armorCandidates = Object.keys(options?.equipment?.armor || {});
  const gearCandidates = unique([
    ...Object.keys(options?.equipment?.tools || {}),
    ...Object.keys(options?.equipment?.gear || {}).filter(k => k !== '名称'),
    ...(seedDefaults?.gear || []),
  ]);

  const classSpellChoices = classInfo?.spell_choices || {};
  const cantripCandidates = unique([
    ...(classSpellChoices['0'] || []).map(row => row.name),
    ...(options?.classes?.Wizard?.spell_choices?.['0'] || []).map(row => row.name),
    ...(seedDefaults?.cantrips || []),
  ]);
  const leveledCandidates = unique([
    ...Object.entries(classSpellChoices)
      .filter(([key]) => key !== '0')
      .flatMap(([, rows]) => (rows || []).map(row => row.name)),
    ...(seedDefaults?.known_spells || []),
  ]);
  const racialOrExtraCandidates = unique([
    ...cantripCandidates,
    ...(seedDefaults?.spells || []),
    ...leveledCandidates,
  ]);

  const equipmentEmpty = form.weapons.length === 0 && form.armor.length === 0 && form.gear.length === 0;
  const nonCasterSpells = unique([...form.cantrips, ...form.known, ...form.prepared, ...form.extraSpells]);

  const updateNonCasterSpells = nextList => {
    const cantripSet = collectCantripSet(options, seedDefaults);
    setForm(current => ({
      ...current,
      cantrips: nextList.filter(name => cantripSet.has(name)),
      known: [],
      prepared: [],
      extraSpells: nextList.filter(name => !cantripSet.has(name)),
    }));
  };

  const restoreDefaultPersona = () => {
    if (!seedDefaults?.persona_text) return;
    setForm(current => ({
      ...current,
      personaText: seedDefaults.persona_text,
      baseSource: seedDefaults.base_source || current.baseSource,
    }));
    notify?.('已恢复默认角色设定全文，确认无误后记得点「保存修改」。');
  };

  const fillDefaultEquipment = () => {
    if (!seedDefaults?.has_seed) return;
    setForm(current => ({
      ...current,
      weapons: unique(seedDefaults.weapons || []),
      armor: unique(seedDefaults.armor || []),
      gear: unique(seedDefaults.gear || []),
    }));
    notify?.('已填入默认标准装备，确认无误后记得点「保存修改」。');
  };

  const save = async () => {
    if (loading || loadError || !form.name.trim()) return;
    setBusy(true);
    setError('');
    try {
      const personaPayload = {
        text: form.personaText,
        notes: form.personaNotes,
        ...(form.baseSource ? { base_source: form.baseSource } : {}),
      };
      const edits = isTemplate
        ? {
          name: form.name.trim(),
          tags: form.tags,
          persona: personaPayload,
        }
        : (() => {
          const allSpells = unique([
            ...form.cantrips,
            ...form.known,
            ...form.prepared,
            ...form.spellbook,
            ...form.extraSpells,
          ]);
          return {
            name: form.name.trim(),
            tags: form.tags,
            persona: personaPayload,
            weapons: form.weapons,
            armor: form.armor,
            gear: form.gear,
            cantrips: form.cantrips,
            known: form.known,
            prepared: form.prepared,
            spellbook: form.spellbook,
            spells: allSpells,
          };
        })();

      await client.updateCharacter({
        record_id: targetId,
        character_id: targetId,
        expected_revision: detail?.revision ?? record.revision,
        edits,
      });
      notify?.('角色设定与装备已保存。');
      onClose?.(true);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={`编辑角色 · ${form.name || record.name}`}
      subtitle="可自由修改角色名称、版本标签、完整设定与随身配装；职业、等级与基础属性保持锁定。"
      onClose={onClose}
      wide
      className="character-edit-dialog"
    >
      <div className="character-edit-topbar">
        <div className="edit-summary-chips">
          <strong>{form.name || record.name}</strong>
          {classSummary && <span className="summary-meta">{classSummary}</span>}
          {hp != null && ac != null && <span className="summary-stat">生命 {hp} · 护甲 {ac}</span>}
        </div>
        <button
          type="button"
          className={`button small assistant-toggle-btn ${assistantOpen ? 'active' : ''}`}
          disabled={loading}
          onClick={() => setAssistantOpen(open => !open)}
        >
          {assistantOpen ? '改卡助手 · 已展开' : '改卡助手'}
        </button>
      </div>

      {loading && (
        <div className="edit-loading-banner" role="status">
          正在读取角色完整设定与装备，读取完成前已锁定保存以防误覆盖…
        </div>
      )}
      {loadError && <p className="field-error" role="alert">{loadError}</p>}

      <div className={`character-edit-layout ${assistantOpen ? 'with-assistant' : 'single-col'}`}>
        <div className="character-edit-main">
          <section className="form-section">
            <h3>名称与版本标签</h3>
            <Field label="角色名称" hint="不同版本可保留同一个角色本名（如 Leon），靠下方版本标签区分剧本或流派。">
              <input
                value={form.name}
                disabled={loading}
                onChange={event => setForm(current => ({ ...current, name: event.target.value }))}
              />
            </Field>
            <div className="character-field">
              <span>版本标签</span>
              <TagCapsuleEditor
                tags={form.tags}
                onChange={nextTags => setForm(current => ({ ...current, tags: nextTags }))}
              />
            </div>
          </section>

          <section className="form-section">
            <div className="section-head-between">
              <div className="row wrap">
                <h3>角色设定</h3>
                {seedDefaults?.has_seed && (
                  <span className="seed-inherit-badge">继承自默认角色设定</span>
                )}
              </div>
              {seedDefaults?.has_seed && seedDefaults?.persona_text && (
                <button
                  type="button"
                  className="button small"
                  disabled={loading}
                  onClick={restoreDefaultPersona}
                >
                  恢复默认设定全文
                </button>
              )}
            </div>

            <Field label="基础角色设定（全文可直接修改）">
              <textarea
                rows={10}
                value={form.personaText}
                disabled={loading}
                onChange={event => setForm(current => ({ ...current, personaText: event.target.value }))}
                placeholder="在这里填写或修改角色的性格、经历、外貌特征与说话方式……"
              />
            </Field>

            <Field
              label="本版本补充微调（可选）"
              hint="写下这一版专属的关系阶段、当前心境或口癖微调，运行时会自动接在基础设定之后"
            >
              <textarea
                rows={4}
                value={form.personaNotes}
                disabled={loading}
                onChange={event => setForm(current => ({ ...current, personaNotes: event.target.value }))}
                placeholder="例如：这一版用于风暴岛开局，两人刚下船时的默契与调侃语气……"
              />
            </Field>
          </section>

          {isTemplate ? (
            <section className="form-section">
              <h3>随身装备与法术</h3>
              <p className="field-note">
                自建角色的装备与法术由建卡规则绑定（当前配装：{[...form.weapons, ...form.armor].join('、') || '按建卡默认'}；法术：{[...form.cantrips, ...form.known, ...form.prepared].join('、') || '无'}）。名称、版本标签与角色设定可直接在上方修改。
              </p>
            </section>
          ) : (
            <>
              <section className="form-section">
                <div className="section-head-between">
                  <h3>随身装备</h3>
                  {seedDefaults?.has_seed && !equipmentEmpty && (
                    <button type="button" className="text-button" disabled={loading} onClick={fillDefaultEquipment}>
                      补齐默认标准装备
                    </button>
                  )}
                </div>

                {seedDefaults?.has_seed && equipmentEmpty && (
                  <div className="seed-fill-banner">
                    <span>这份档案当前还没有登记武器、护甲与工具，可一键补回默认标准配装。</span>
                    <button type="button" className="button small primary" disabled={loading} onClick={fillDefaultEquipment}>
                      补齐默认标准装备
                    </button>
                  </div>
                )}

                <ChipPickerField
                  label="武器"
                  items={form.weapons}
                  candidates={weaponCandidates}
                  selectPlaceholder="从武器库点选添加…"
                  inputPlaceholder="或输入武器名回车"
                  onChange={weapons => setForm(current => ({ ...current, weapons }))}
                />
                <ChipPickerField
                  label="护甲"
                  items={form.armor}
                  candidates={armorCandidates}
                  selectPlaceholder="从护甲库点选添加…"
                  inputPlaceholder="或输入护甲名回车"
                  onChange={armor => setForm(current => ({ ...current, armor }))}
                />
                <ChipPickerField
                  label="随身物品"
                  items={form.gear}
                  candidates={gearCandidates}
                  selectPlaceholder="从工具与冒险物品中点选…"
                  inputPlaceholder="或输入随身物品回车"
                  onChange={gear => setForm(current => ({ ...current, gear }))}
                />
              </section>

              <section className="form-section">
                <h3>法术与戏法</h3>
                {spellMode === 'none' ? (
                  nonCasterSpells.length > 0 || showExtraSpells ? (
                    <ChipPickerField
                      label="种族/额外法术"
                      items={nonCasterSpells}
                      candidates={racialOrExtraCandidates}
                      selectPlaceholder="点选种族戏法或额外法术…"
                      inputPlaceholder="或输入法术名称回车"
                      onChange={updateNonCasterSpells}
                    />
                  ) : (
                    <div className="noncaster-spell-toggle">
                      <span className="muted">当前职业本身不准备职业法术。</span>
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => setShowExtraSpells(true)}
                      >
                        添加种族或专长授予的法术
                      </button>
                    </div>
                  )
                ) : (spellMode === 'known' || spellMode === 'pact') ? (
                  <>
                    <ChipPickerField
                      label="戏法"
                      items={form.cantrips}
                      candidates={cantripCandidates}
                      selectPlaceholder="点选戏法…"
                      onChange={cantrips => setForm(current => ({ ...current, cantrips }))}
                    />
                    <ChipPickerField
                      label="已知法术"
                      items={form.known}
                      candidates={leveledCandidates}
                      selectPlaceholder="点选已知法术…"
                      onChange={known => setForm(current => ({ ...current, known }))}
                    />
                  </>
                ) : (
                  <>
                    {(cantripCandidates.length > 0 || form.cantrips.length > 0) && (
                      <ChipPickerField
                        label="戏法"
                        items={form.cantrips}
                        candidates={cantripCandidates}
                        selectPlaceholder="点选戏法…"
                        onChange={cantrips => setForm(current => ({ ...current, cantrips }))}
                      />
                    )}
                    {hasSpellbook && (
                      <ChipPickerField
                        label="法术书"
                        items={form.spellbook}
                        candidates={leveledCandidates}
                        selectPlaceholder="点选抄入法术书的法术…"
                        onChange={spellbook => setForm(current => ({ ...current, spellbook }))}
                      />
                    )}
                    <ChipPickerField
                      label="准备法术"
                      items={form.prepared}
                      candidates={hasSpellbook && form.spellbook.length > 0 ? form.spellbook : leveledCandidates}
                      selectPlaceholder="点选今日准备法术…"
                      onChange={prepared => setForm(current => ({ ...current, prepared }))}
                    />
                  </>
                )}
              </section>
            </>
          )}
        </div>

        {assistantOpen && (
          <CharacterAssistantPanel
            client={client}
            characterName={form.name || record.name}
            classSummary={classSummary}
            tags={form.tags}
            personaText={form.personaText}
            personaNotes={form.personaNotes}
            hasBasePersona={Boolean(form.personaText.trim())}
            hasNotes={Boolean(form.personaNotes.trim())}
            disabled={loading}
            onApplyNotes={noteText => {
              if (loading) return;
              const snippet = String(noteText || '').trim();
              if (!snippet) return;
              setForm(current => ({
                ...current,
                personaNotes: current.personaNotes.trim()
                  ? `${current.personaNotes.trim()}\n\n${snippet}`
                  : snippet,
              }));
            }}
            onCollapse={() => setAssistantOpen(false)}
          />
        )}
      </div>

      {error && <p className="field-error" role="alert">{error}</p>}
      <div className="dialog-actions wrap">
        <button className="button" onClick={() => onClose?.(false)} disabled={busy}>取消</button>
        <button
          className="button primary"
          onClick={save}
          disabled={busy || loading || Boolean(loadError) || !form.name.trim()}
        >
          {busy ? '正在保存…' : '保存修改'}
        </button>
      </div>
    </Modal>
  );
}

export function CopyCharacterModal({ record, client, Modal, onClose, notify }) {
  const targetId = record.record_id || record.character_id;
  const [name, setName] = useState(record.name || '');
  const [tags, setTags] = useState(() => (Array.isArray(record.tags) ? [...record.tags] : []));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const copy = async () => {
    setBusy(true);
    setError('');
    try {
      await client.copyCharacter({
        record_id: targetId,
        character_id: targetId,
        revision: record.revision,
        name: name.trim(),
        tags,
      });
      notify?.('已另存为独立新版本，原角色版本保持不变。');
      onClose?.(true);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="另存新版本"
      subtitle="保留原角色名称与全部设定，生成一份互不影响的新版本；推荐用标签区分不同开局或微调方向。"
      onClose={onClose}
    >
      <div className="character-form">
        <Field label="角色名称" hint="默认保留原名（无需加后缀），在编队时可通过版本标签清楚区分。">
          <input value={name} onChange={event => setName(event.target.value)} />
        </Field>
        <div className="character-field">
          <span>新版本标签</span>
          <TagCapsuleEditor tags={tags} onChange={setTags} />
        </div>
      </div>
      {error && <p className="field-error">{error}</p>}
      <div className="dialog-actions wrap">
        <button className="button" onClick={onClose} disabled={busy}>取消</button>
        <button className="button primary" onClick={copy} disabled={busy || !name.trim()}>
          {busy ? '正在创建…' : '保存为新版本'}
        </button>
      </div>
    </Modal>
  );
}

export function LibraryTab({ state, client, host, Modal, notify }) {
  const [builder, setBuilder] = useState(false);
  const [editing, setEditing] = useState(null);
  const [copying, setCopying] = useState(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState('');
  const [deletingId, setDeletingId] = useState('');
  const [importError, setImportError] = useState('');

  const templates = state.characters || [];
  const imports = state.characterImports || [];
  const allCards = [
    ...imports.map(row => ({ ...row, _id: row.record_id, _kind: 'imported_record' })),
    ...templates.map(row => ({ ...row, _id: row.character_id, _kind: 'custom_template' })),
  ];

  const exportRow = async row => {
    const source = row._kind === 'custom_template'
      ? { kind: 'custom_template', character_id: row.character_id, revision: row.revision }
      : { kind: 'imported_record', record_id: row.record_id, revision: row.revision };
    try {
      const result = await client.exportCharacter(source);
      const safeName = String(row.name || 'character').replace(/[\\/:*?"<>|]+/g, '_');
      const saved = await saveJson(host, `${safeName}.character.json`, result.import);
      if (!saved?.cancelled) notify?.('角色备份文件已导出。');
    } catch (failure) { notify?.(failure.message); }
  };

  const importFile = async event => {
    setImportError('');
    try {
      const payload = await readJsonFile(event.target.files?.[0]);
      await client.importCharacter({ importPayload: payload, usage: 'adventure_template' });
      notify?.('角色备份已导入到我的角色库。');
    } catch (failure) { setImportError(failure.message); }
    event.target.value = '';
  };

  const removeRow = async row => {
    setDeletingId(row._id);
    try {
      await client.deleteCharacter({ record_id: row._id, character_id: row._id });
      setConfirmDeleteId('');
      notify?.(`已删除「${row.name}」的这一版角色档案。`);
    } catch (failure) {
      notify?.(failure.message);
    } finally {
      setDeletingId('');
    }
  };

  return (
    <div className="character-panel">
      <div className="row between wrap library-toolbar">
        <div>
          <h3>我的角色库</h3>
          <p className="muted">统一管理你的自建角色与多版本同伴档案；不同剧本微调可用版本标签清楚区分。</p>
        </div>
        <div className="row wrap">
          <label className="button small file-button">
            导入备份文件
            <input type="file" accept=".json,application/json" onChange={importFile} />
          </label>
          <button className="button primary" onClick={() => setBuilder(true)} disabled={state.endpoint.status !== 'ready'}>
            新建自定义角色
          </button>
        </div>
      </div>

      {importError && <p className="field-error">{importError}</p>}

      <div className="character-list">
        {allCards.map(row => {
          const tags = Array.isArray(row.tags) ? row.tags : [];
          const confirming = confirmDeleteId === row._id;
          return (
            <article className="character-card" key={row._id}>
              <div>
                <div className="row wrap character-title-row">
                  <h4>{row.name}</h4>
                  {tags.map(tag => (
                    <span className="version-tag-pill" key={tag}>{tag}</span>
                  ))}
                  <span className="muted">{formatCharacterLine(row)}</span>
                  <span className="tag subtle-tag">{originBadgeLabel(row)}</span>
                </div>
                <StatusRows row={row} />
              </div>

              <div className="character-actions">
                <button className="button small" onClick={() => setEditing(row)}>
                  编辑设定与装备
                </button>
                <button className="text-button" onClick={() => setCopying(row)}>
                  另存新版本
                </button>
                <button className="text-button" onClick={() => exportRow(row)}>
                  导出备份
                </button>
                {confirming ? (
                  <span className="inline-delete-confirm">
                    <button
                      type="button"
                      className="button small danger-button"
                      disabled={deletingId === row._id}
                      onClick={() => removeRow(row)}
                    >
                      {deletingId === row._id ? '删除中…' : '确认删除'}
                    </button>
                    <button
                      type="button"
                      className="text-button"
                      disabled={deletingId === row._id}
                      onClick={() => setConfirmDeleteId('')}
                    >
                      取消
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    className="text-button danger-text"
                    onClick={() => setConfirmDeleteId(row._id)}
                  >
                    删除
                  </button>
                )}
              </div>
            </article>
          );
        })}
        {allCards.length === 0 && (
          <p className="muted">
            角色库还是空的；你可以点右上角「新建自定义角色」，或切到「从默认队伍或存档收入」一键收入常用角色。
          </p>
        )}
      </div>

      {builder && (
        <CharacterBuilder
          state={state}
          client={client}
          Modal={Modal}
          notify={notify}
          onClose={created => { setBuilder(false); if (created) void client.loadCharacters(); }}
        />
      )}
      {editing && (
        <CharacterEditModal
          record={editing}
          state={state}
          client={client}
          Modal={Modal}
          notify={notify}
          onClose={changed => { setEditing(null); if (changed) void client.loadCharacters(); }}
        />
      )}
      {copying && (
        <CopyCharacterModal
          record={copying}
          client={client}
          Modal={Modal}
          notify={notify}
          onClose={changed => { setCopying(null); if (changed) void client.loadCharacters(); }}
        />
      )}
    </div>
  );
}

function groupExistingByName(rows) {
  const groups = new Map();
  for (const row of rows || []) {
    const key = String(row.name || '').trim().toLowerCase() || `${row.source_kind}:${row.source_entity_id}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  const result = [];
  for (const [key, items] of groups.entries()) {
    const builtin = items.find(item => item.source_kind === 'existing_builtin');
    const primary = builtin || items[0];
    const snapshots = items.filter(item => item !== primary);
    result.push({ key, primary, snapshots, total: items.length });
  }
  return result;
}

export function ExistingTab({ state, client, notify, onAddToParty, onImported }) {
  const rows = state.existingCharacters || [];
  const groups = groupExistingByName(rows);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

  const adopt = async (row, usage, { toParty = false } = {}) => {
    const busyKey = `${row.source_kind}:${row.source_game_id || ''}:${row.source_entity_id}:${usage}:${toParty ? 'party' : 'lib'}`;
    setBusy(busyKey);
    setError('');
    const source = {
      source_kind: row.source_kind,
      name: row.name,
      entity_id: row.source_entity_id,
      game_id: row.source_game_id,
      usage,
    };
    try {
      const result = await client.importCharacter({ source, usage });
      if (toParty && onAddToParty) {
        notify?.(`已将「${row.name}」收入角色库并加入新局队伍。`);
        onAddToParty({
          source: { kind: 'imported_record', record_id: result.record_id, revision: result.revision || 1 },
          name: row.name,
          tags: result.import?.tags || [],
          control: { mode: 'human' },
        });
      } else {
        notify?.(`已将「${row.name}」收入我的角色库，可随时编辑设定与装备。`);
        onImported?.(result);
      }
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy('');
    }
  };

  const renderSaveMeta = row => {
    const gameLabel = row.game_label || row.source_game_id || '历史存档';
    return row.saved_at ? `${gameLabel} · 保存于 ${row.saved_at}` : gameLabel;
  };

  return (
    <div className="character-panel">
      <p className="notice">
        这里汇总了默认标准同伴与历史存档中的角色。优先推荐收入「默认标准角色」（自带完整人物设定与标准配装）；历史存档快照已按角色折叠在卡片下方。
      </p>
      {error && <p className="field-error">{error}</p>}

      <div className="character-list">
        {groups.map(({ key, primary, snapshots }) => {
          const isBuiltin = primary.source_kind === 'existing_builtin';
          const missingZh = (primary.missing_fields || []).map(zhMissingField);
          return (
            <article className="character-card existing-group-card" key={key}>
              <div className="existing-group-body">
                <div className="existing-primary-row">
                  <div>
                    <div className="row wrap character-title-row">
                      <h4>{primary.name}</h4>
                      <span className="muted">{formatCharacterLine(primary)}</span>
                      <span className={`tag ${isBuiltin ? 'builtin-badge' : ''}`}>
                        {isBuiltin ? '默认标准角色' : `存档快照 · ${renderSaveMeta(primary)}`}
                      </span>
                    </div>
                    <StatusRows row={primary} />
                    {isBuiltin ? (
                      <p className="field-note">自带完整角色设定全文与标准起始装备，收入后可在角色库中自由微调。</p>
                    ) : missingZh.length > 0 && (
                      <p className="field-note">该存档未记录：{missingZh.join('、')}（收入角色库后可在编辑页一键补齐）。</p>
                    )}
                  </div>

                  <div className="character-actions">
                    {isBuiltin ? (
                      <>
                        <button
                          className="button small primary"
                          disabled={Boolean(busy)}
                          onClick={() => adopt(primary, 'adventure_template')}
                        >
                          收入角色库
                        </button>
                        {onAddToParty && (
                          <button
                            className="text-button"
                            disabled={Boolean(busy)}
                            onClick={() => adopt(primary, 'adventure_template', { toParty: true })}
                          >
                            收入并编入队伍
                          </button>
                        )}
                      </>
                    ) : (
                      <>
                        {primary.usage_options?.includes('adventure_template') && (
                          <button
                            className="button small primary"
                            disabled={Boolean(busy)}
                            onClick={() => adopt(primary, 'adventure_template')}
                          >
                            收入为新局角色
                          </button>
                        )}
                        {primary.usage_options?.includes('save_snapshot') && (
                          <button
                            className="button small"
                            disabled={Boolean(busy)}
                            onClick={() => adopt(primary, 'save_snapshot')}
                          >
                            保留存档状态收入
                          </button>
                        )}
                      </>
                    )}
                  </div>
                </div>

                {snapshots.length > 0 && (
                  <details className="history-snapshots">
                    <summary>查看历史存档中的快照（{snapshots.length} 份）</summary>
                    <div className="snapshot-list">
                      {snapshots.map((snap, idx) => {
                        const snapMissing = (snap.missing_fields || []).map(zhMissingField);
                        return (
                          <div className="snapshot-item" key={`${snap.source_game_id || idx}:${snap.source_entity_id || idx}`}>
                            <div>
                              <div className="row wrap">
                                <strong>{renderSaveMeta(snap)}</strong>
                                <span className="muted">{formatCharacterLine(snap)} · 生命 {snap.hp}/{snap.max}</span>
                              </div>
                              {snapMissing.length > 0 && (
                                <small className="field-note">该存档未记录：{snapMissing.join('、')}</small>
                              )}
                            </div>
                            <div className="character-actions">
                              {snap.usage_options?.includes('adventure_template') && (
                                <button
                                  className="button small"
                                  disabled={Boolean(busy)}
                                  onClick={() => adopt(snap, 'adventure_template')}
                                >
                                  收入为新局角色
                                </button>
                              )}
                              {snap.usage_options?.includes('save_snapshot') && (
                                <button
                                  className="text-button"
                                  disabled={Boolean(busy)}
                                  onClick={() => adopt(snap, 'save_snapshot')}
                                >
                                  保留存档状态收入
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </details>
                )}
              </div>
            </article>
          );
        })}
        {groups.length === 0 && <p className="muted">暂时没有可收入的默认角色或历史存档记录。</p>}
      </div>
    </div>
  );
}

const MAX_PARTY_MEMBERS = 4;

export function PartyTab({ state, client, modules, notify, pendingAdd, clearPendingAdd, onStarted }) {
  const [members, setMembers] = useState([]);
  const [selectedModule, setSelectedModule] = useState('');
  const [previewResult, setPreviewResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState('');
  const [startError, setStartError] = useState('');
  const [sourceKey, setSourceKey] = useState('');
  const [control, setControl] = useState('human');
  const pendingOperation = useRef(false);

  const { status, port, token } = state.endpoint || {};
  const availableModules = (modules ?? state.modules ?? state.createOptions?.modules ?? []).filter(row => row?.id && row.valid !== false);
  const moduleId = availableModules.find(row => row.id === selectedModule)?.id || availableModules[0]?.id;
  const partySpec = {
    schema: 'dnd.party-spec/1',
    module_id: moduleId,
    members: members.map(({ source, name, control }) => ({ source, name, control })),
  };
  const hasHuman = members.some(member => member.control?.mode === 'human');
  const hasObserve = members.some(member => member.control?.mode === 'observe');
  const partyIssue = !members.length ? '请加入至少一名主控角色。'
    : members.length > MAX_PARTY_MEMBERS ? '队伍最多可以有 4 名角色。'
    : hasObserve ? '「仅旁观」暂未开放，请将该角色切换为「由我亲自操控」或「作为自主同伴同行」。'
    : !hasHuman ? '请至少将一名角色设为「由我亲自操控」。' : '';
  const previewKey = JSON.stringify(partySpec);
  const shownPreview = previewResult && previewResult.key === previewKey && previewResult.port === port && previewResult.token === token
    ? previewResult.result : null;
  const blocked = busy || starting || status !== 'ready';

  const templates = state.characters || [];
  const imports = state.characterImports || [];
  const choices = [
    ...imports.map(row => ({
      key: `imported_record:${row.record_id}:${row.revision}`,
      name: row.name,
      tags: Array.isArray(row.tags) ? row.tags : [],
      meta: formatCharacterLine(row),
      source: { kind: 'imported_record', record_id: row.record_id, revision: row.revision },
    })),
    ...templates.map(row => ({
      key: `custom_template:${row.character_id}:${row.revision}`,
      name: row.name,
      tags: Array.isArray(row.tags) ? row.tags : [],
      meta: formatCharacterLine(row),
      source: { kind: 'custom_template', character_id: row.character_id, revision: row.revision },
    })),
  ];

  useEffect(() => {
    if (!pendingAdd) return;
    setMembers(current => current.length < MAX_PARTY_MEMBERS ? [...current, pendingAdd] : current);
    clearPendingAdd?.();
  }, [pendingAdd]);

  useEffect(() => {
    const current = client.getSnapshot?.() || state;
    if (status === 'ready' && modules == null && !(current.modules ?? current.createOptions?.modules)?.length) {
      if (client.loadModules) void client.loadModules();
      else if ((current.createOptionsStatus ?? 'idle') === 'idle') void client.loadCreateOptions?.();
    }
  }, [client, modules, status, port, token]);

  const resolveMemberTags = member => {
    if (Array.isArray(member.tags) && member.tags.length > 0) return member.tags;
    const hit = choices.find(c => (
      (c.source.kind === 'imported_record' && c.source.record_id === member.source?.record_id)
      || (c.source.kind === 'custom_template' && c.source.character_id === member.source?.character_id)
    ));
    return hit?.tags || [];
  };

  const add = () => {
    if (members.length >= MAX_PARTY_MEMBERS) { setError('队伍最多可以有 4 名角色。'); return; }
    if (control === 'observe') { setError('「仅旁观」暂未开放，请切换为「由我亲自操控」或「作为自主同伴同行」。'); return; }
    const selected = choices.find(row => row.key === sourceKey);
    if (!selected) { setError('请先从角色库中选择一名角色。'); return; }
    setError('');
    setMembers(current => current.length >= MAX_PARTY_MEMBERS ? current : [
      ...current,
      { source: selected.source, name: selected.name, tags: selected.tags, meta: selected.meta, control: { mode: control } },
    ]);
    setSourceKey('');
  };

  const move = (index, delta) => setMembers(current => {
    const next = [...current];
    const target = index + delta;
    if (target < 0 || target >= next.length) return current;
    [next[index], next[target]] = [next[target], next[index]];
    return next;
  });

  const preview = async () => {
    if (blocked || partyIssue || pendingOperation.current) return;
    pendingOperation.current = true;
    setBusy(true); setError('');
    try {
      const result = await client.previewParty(partySpec);
      const failure = result?.error || client.getSnapshot?.().partyPreviewError;
      const message = typeof failure === 'string' ? failure : failure?.detail || failure?.message;
      setPreviewResult({ key: previewKey, port, token, result: result?.ok ? result : { ok: false, error: message || '队伍预览未通过。' } });
    } catch (failure) {
      setPreviewResult({ key: previewKey, port, token, result: { ok: false, error: failure.message || '队伍预览未通过。' } });
    } finally { pendingOperation.current = false; setBusy(false); }
  };

  const start = async () => {
    if (blocked || partyIssue || pendingOperation.current) return;
    pendingOperation.current = true;
    setStarting(true); setError(''); setStartError('');
    try {
      const ok = await client.createGame({ module_id: moduleId, partySpec });
      if (ok) { notify?.('新游戏已用这支队伍开启。'); onStarted?.(); }
      else setStartError(client.getSnapshot?.().error?.message || '开局未完成，请检查所选模组和队伍资料。');
    } catch (failure) {
      setStartError(failure.message || '开局未完成，请检查所选模组和队伍资料。');
    } finally { pendingOperation.current = false; setStarting(false); }
  };

  return (
    <div className="character-panel">
      <p className="notice">
        每局可安排 1 至 4 名角色，至少一名由你亲自操控。预览只检查队伍，选择「用这个队伍开局」后才会创建存档。
      </p>

      {availableModules.length >= 1 && <label className="field">
        <span>开局模组</span>
        <select value={moduleId} disabled={blocked} onChange={event => {
          setSelectedModule(event.target.value); setPreviewResult(null); setError(''); setStartError('');
        }}>
          {availableModules.map(row => <option key={row.id} value={row.id}>{row.name_zh || row.name || row.module_name || row.title || row.id}</option>)}
        </select>
      </label>}

      <div className="party-add">
        <label className="field party-character-select">
          <span>选择角色版本</span>
          <select value={sourceKey} onChange={event => setSourceKey(event.target.value)}>
            <option value="">从我的角色库中选择…</option>
            {choices.map(row => (
              <option key={row.key} value={row.key}>
                {formatPartyChoiceLabel(row.name, row.tags, row.meta)}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>同行方式</span>
          <select value={control} onChange={event => setControl(event.target.value)}>
            {CONTROL_MODES.map(([value, label]) => <option key={value} value={value} disabled={value === 'observe'}>{label}</option>)}
          </select>
        </label>
        <button className="button" onClick={add} disabled={busy || starting || members.length >= MAX_PARTY_MEMBERS}>加入队伍</button>
      </div>

      <div className="party-list">
        {members.map((member, index) => {
          const tags = resolveMemberTags(member);
          return (
            <article className="character-card party-member" key={`${member.source?.kind || 'm'}:${index}`}>
              <div>
                <div className="row wrap character-title-row">
                  <h4>{member.name || '队员'}</h4>
                  {tags.length > 0
                    ? tags.map(tag => <span className="version-tag-pill" key={tag}>[{tag}]</span>)
                    : <span className="muted">未标版本标签</span>}
                  {member.meta && <span className="muted">{member.meta}</span>}
                </div>
                <label className="field character-field inline">
                  <span>同行方式</span>
                  <select
                    value={member.control.mode}
                    disabled={busy || starting}
                    onChange={event => setMembers(current => current.map((row, i) => i === index ? { ...row, control: { mode: event.target.value } } : row))}
                  >
                    {CONTROL_MODES.map(([value, label]) => <option key={value} value={value} disabled={value === 'observe'}>{label}</option>)}
                  </select>
                </label>
              </div>
              <div className="character-actions">
                <button className="text-button" disabled={busy || starting} onClick={() => move(index, -1)}>上移</button>
                <button className="text-button" disabled={busy || starting} onClick={() => move(index, 1)}>下移</button>
                <button className="text-button danger-text" disabled={busy || starting} onClick={() => setMembers(current => current.filter((_, i) => i !== index))}>移除</button>
              </div>
            </article>
          );
        })}
      </div>

      {error && <p className="field-error">{error}</p>}
      {startError && <p className="field-error">{startError}</p>}
      {shownPreview?.ok === false && <p className="field-error">{shownPreview.error}</p>}
      {members.length > 0 && partyIssue && <p className="field-note">{partyIssue}</p>}

      {shownPreview?.ok && (
        <section className="preview-panel">
          <h3>队伍就绪检查 · 共 {shownPreview.party?.members?.length ?? members.length} 人</h3>
          {shownPreview.support?.supported === false
            ? <p className="field-error">{shownPreview.support.reason || '当前队伍未通过所选模组的开局检查。'}</p>
            : <p className="muted">当前队伍已通过预览。</p>}
          <ul>
            {shownPreview.support?.members?.map(member => {
              const badge = zhExecutionBadge(member.summary);
              return (
                <li key={member.instance_id}>
                  {member.name} · {zhControlMode(member.control?.mode)} · {badge.label}
                  {member.technical?.ok === false ? '（待补齐开局资料）' : ''}
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <div className="dialog-actions wrap">
        <button className="button" onClick={() => setMembers([])} disabled={busy || starting}>清空</button>
        <button className="button" onClick={preview} disabled={blocked || Boolean(partyIssue)}>预览队伍</button>
        <button className="button primary" onClick={start} disabled={blocked || Boolean(partyIssue)}>
          {starting ? '正在开局…' : '用这个队伍开局'}
        </button>
      </div>
    </div>
  );
}

export function CharacterLibrary({ state, client, host, Modal, onClose, notify, modules }) {
  const [tab, setTab] = useState('library');
  const [pendingAdd, setPendingAdd] = useState(null);
  useEffect(() => {
    void client.loadCharacters();
    void client.loadCharacterOptions();
    void client.loadExistingCharacters();
  }, [state.endpoint.status, state.endpoint.port, state.endpoint.token]);

  return (
    <div className="character-library">
      <div className="character-tabs" role="tablist">
        <button className={tab === 'library' ? 'active' : ''} onClick={() => setTab('library')}>
          我的角色库
        </button>
        <button className={tab === 'existing' ? 'active' : ''} onClick={() => setTab('existing')}>
          从默认队伍或存档收入
        </button>
        <button className={tab === 'party' ? 'active' : ''} onClick={() => setTab('party')}>
          组建新局队伍
        </button>
        <span className="muted">自由管理设定、配装与多版本角色</span>
      </div>
      {state.charactersError && <p className="field-error">{state.charactersError}</p>}
      {tab === 'library' && (
        <LibraryTab state={state} client={client} host={host} Modal={Modal} notify={notify} />
      )}
      {tab === 'existing' && (
        <ExistingTab
          state={state}
          client={client}
          notify={notify}
          onImported={() => setTab('library')}
          onAddToParty={member => { setPendingAdd(member); setTab('party'); }}
        />
      )}
      {tab === 'party' && (
        <PartyTab
          state={state}
          client={client}
          modules={modules}
          notify={notify}
          pendingAdd={pendingAdd}
          clearPendingAdd={() => setPendingAdd(null)}
          onStarted={onClose}
        />
      )}
      <div className="dialog-actions">
        <button className="button primary" onClick={onClose}>回到手札</button>
      </div>
    </div>
  );
}
