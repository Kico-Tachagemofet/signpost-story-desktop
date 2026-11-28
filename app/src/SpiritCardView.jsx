import React from 'react';

const TOOL_TITLES = {
  tarot: '塔罗牌阵',
  supplement: '奇迹补牌',
  astro: '占星骰子',
  wordcards: '字卡',
  yijing: '易经起卦',
  jiaobei: '筊杯',
  lenormand: '雷诺曼',
};

const MAJOR_ARCANA_CN = {
  fool: '愚人',
  magician: '魔术师',
  'high priestess': '女祭司',
  empress: '女皇',
  emperor: '皇帝',
  hierophant: '教皇',
  lovers: '恋人',
  chariot: '战车',
  strength: '力量',
  fortitude: '力量',
  hermit: '隐士',
  'wheel of fortune': '命运之轮',
  'wheel of fate': '命运之轮',
  justice: '正义',
  adjustment: '正义',
  'hanged man': '倒吊人',
  death: '死神',
  temperance: '节制',
  art: '节制',
  devil: '恶魔',
  tower: '高塔',
  'blasted tower': '高塔',
  star: '星星',
  moon: '月亮',
  sun: '太阳',
  judgement: '审判',
  judgment: '审判',
  aeon: '审判',
  world: '世界',
  universe: '世界',
};

const SUIT_CN = {
  wands: '权杖',
  cups: '圣杯',
  swords: '宝剑',
  pentacles: '星币',
  coins: '星币',
  disks: '星币',
  miracles: '奇迹',
};

const SUIT_RANK_CN = {
  ace: '王牌',
  '1': '王牌',
  one: '王牌',
  '2': '二',
  two: '二',
  '3': '三',
  three: '三',
  '4': '四',
  four: '四',
  '5': '五',
  five: '五',
  '6': '六',
  six: '六',
  '7': '七',
  seven: '七',
  '8': '八',
  eight: '八',
  '9': '九',
  nine: '九',
  '10': '十',
  ten: '十',
  page: '侍从',
  knight: '骑士',
  queen: '王后',
  king: '国王',
};

const MIRACLE_RANK_CN = {
  ...SUIT_RANK_CN,
  ace: '一',
  '1': '一',
  one: '一',
};

const PLANET_CN = {
  Sun: '太阳',
  Moon: '月亮',
  Mercury: '水星',
  Venus: '金星',
  Mars: '火星',
  Jupiter: '木星',
  Saturn: '土星',
  Uranus: '天王星',
  Neptune: '海王星',
  Pluto: '冥王星',
};

const SIGN_CN = {
  Aries: '白羊座',
  Taurus: '金牛座',
  Gemini: '双子座',
  Cancer: '巨蟹座',
  Leo: '狮子座',
  Virgo: '处女座',
  Libra: '天秤座',
  Scorpio: '天蝎座',
  Sagittarius: '射手座',
  Capricorn: '摩羯座',
  Aquarius: '水瓶座',
  Pisces: '双鱼座',
};

const DIGNITY_CN = {
  DOMICILE: '入庙',
  EXALTATION: '耀升',
  DETRIMENT: '失势',
  FALL: '落陷',
};

const TRIGRAM_SYMBOLS = {
  乾: '☰',
  兑: '☱',
  离: '☲',
  震: '☳',
  巽: '☴',
  坎: '☵',
  艮: '☶',
  坤: '☷',
};

const TRIGRAM_LINES = {
  乾: [1, 1, 1],
  兑: [1, 1, 0],
  离: [1, 0, 1],
  震: [1, 0, 0],
  巽: [0, 1, 1],
  坎: [0, 1, 0],
  艮: [0, 0, 1],
  坤: [0, 0, 0],
};

const LINES_TO_TRIGRAM = Object.fromEntries(
  Object.entries(TRIGRAM_LINES).map(([name, lines]) => [lines.join(''), name])
);

const LENORMAND_CN = {
  '1-Rider': '骑士',
  '2-Clover': '四叶草',
  '3-Ship': '船',
  '4-House': '房屋',
  '5-Tree': '树',
  '6-Clouds': '云',
  '7-Snake': '蛇',
  '8-Coffin': '棺材',
  '9-Bouquet': '花束',
  '10-Scythe': '镰刀',
  '11-Whip': '鞭子',
  '12-Birds': '飞鸟',
  '13-Child': '孩童',
  '14-Fox': '狐狸',
  '15-Bear': '熊',
  '16-Stars': '星星',
  '17-Stork': '鹳鸟',
  '18-Dog': '犬',
  '19-Tower': '高塔',
  '20-Garden': '花园',
  '21-Mountain': '山脉',
  '22-Crossroads': '十字路口',
  '23-Mice': '老鼠',
  '24-Heart': '心',
  '25-Ring': '戒指',
  '26-Book': '书本',
  '27-Letter': '信件',
  '28-Gentleman': '绅士',
  '29-Lady': '淑女',
  '30-Lily': '百合',
  '31-Sun': '太阳',
  '32-Moon': '月亮',
  '33-Key': '钥匙',
  '34-Fish': '鱼',
  '35-Anchor': '锚',
  '36-Cross': '十字架',
};

const JIAOBEI_CUP_CN = { Yin: '阴面', Yang: '阳面' };
const JIAOBEI_RESULT_CN = {
  HOLY_CUP: '圣杯 · 确认',
  LAUGHING_CUP: '笑杯 · 有保留',
  YIN_CUP: '阴杯 · 否定',
};

export function translateTarotCard(card) {
  if (typeof card !== 'string' || !card.trim()) return '';
  const trimmed = card.trim();
  const majorKey = trimmed.replace(/^the\s+/i, '').toLowerCase();
  if (MAJOR_ARCANA_CN[majorKey]) return MAJOR_ARCANA_CN[majorKey];
  const match = trimmed.match(/^(.+?)\s+of\s+([a-z]+)$/i);
  if (match) {
    const rankKey = match[1].trim().toLowerCase();
    const suitKey = match[2].trim().toLowerCase();
    const suit = SUIT_CN[suitKey];
    const rank = suitKey === 'miracles' ? MIRACLE_RANK_CN[rankKey] : SUIT_RANK_CN[rankKey];
    if (suit && rank) return `${suit}${rank}`;
  }
  return trimmed;
}

export function translateOrientation(orientation) {
  if (orientation === 'Upright') return '正位';
  if (orientation === 'Reversed') return '逆位';
  return orientation || '';
}

function formatHouse(house) {
  if (typeof house !== 'string') return '';
  const match = house.trim().match(/^(\d+)H$/i);
  return match ? `第 ${match[1]} 宫` : house;
}

function formatFlyingStar(flyingStar) {
  if (!flyingStar || flyingStar === 'N/A') return '';
  const match = String(flyingStar).trim().match(/^(.+?)\s+flies\s+to\s+(\d+)H$/i);
  if (!match) return `飞星：${flyingStar}`;
  const rulers = match[1]
    .split(/\s*&\s*/)
    .map(part => part.replace(/H$/i, '').trim())
    .filter(Boolean);
  if (!rulers.length) return '';
  return `飞星：${rulers.join('、')} 宫主飞入第 ${match[2]} 宫`;
}

function changedHexagramSymbols(upper, lower, yaoPos) {
  const upLines = TRIGRAM_LINES[upper];
  const lowLines = TRIGRAM_LINES[lower];
  if (!upLines || !lowLines || !Number.isInteger(yaoPos) || yaoPos < 1 || yaoPos > 6) return '';
  const lines = [...lowLines, ...upLines];
  lines[yaoPos - 1] = 1 - lines[yaoPos - 1];
  const nextLower = LINES_TO_TRIGRAM[lines.slice(0, 3).join('')];
  const nextUpper = LINES_TO_TRIGRAM[lines.slice(3, 6).join('')];
  return (TRIGRAM_SYMBOLS[nextUpper] || '') + (TRIGRAM_SYMBOLS[nextLower] || '');
}

function extractYaoTitle(changingLine, yaoName) {
  const rawCi = String(changingLine?.yao_ci || '').trim();
  const match = rawCi.match(/^([初九六二三四五上]{2})[。：:\s]*(.*)$/);
  if (match) {
    return {
      title: match[1],
      extraYaoCi: match[2].trim(),
    };
  }
  return { title: yaoName || '变爻', extraYaoCi: rawCi };
}

function parseLenormand(card) {
  const text = String(card || '').trim();
  const cn = LENORMAND_CN[text];
  const match = text.match(/^(\d+)-(.+)$/);
  if (cn && match) return { number: match[1], name: cn };
  if (match) return { number: match[1], name: match[2] };
  return { number: '', name: cn || text };
}

function RawToggle({ formatted }) {
  if (!formatted) return null;
  return (
    <details className="spirit-raw-toggle">
      <summary>查看原始文本</summary>
      <pre className="spirit-raw-text">{formatted}</pre>
    </details>
  );
}

export function SpiritCardView({ item, tarotCards = null, showHeader = true, hideSpreadName = false }) {
  if (!item) return null;
  const tool = item.tool || '';
  const title = TOOL_TITLES[tool] || tool;
  const raw = item.raw && typeof item.raw === 'object' ? item.raw : null;

  if (tool === 'supplement' && (item.status === 'skipped' || (raw && Array.isArray(raw.supplements) && raw.supplements.length === 0))) {
    return (
      <section className="spirit-card spirit-card-quiet" data-spirit-tool="supplement">
        <p className="spirit-quiet-note">本次牌面无需奇迹补牌</p>
      </section>
    );
  }

  if (item.status && item.status !== 'completed') {
    return (
      <section className="spirit-card spirit-card-error" data-spirit-tool={tool}>
        {showHeader && title && <header className="spirit-card-head"><span className="spirit-card-tag">{title}</span></header>}
        <p className="side-error">{item.formatted || item.reason || '这次抽取未完成，原记录保留。'}</p>
      </section>
    );
  }

  if (tool === 'tarot' && Array.isArray(raw?.cards) && raw.cards.length > 0) {
    const spreadName = raw.preset_snapshot?.name;
    return (
      <section className="spirit-card" data-spirit-tool="tarot">
        {showHeader && (
          <header className="spirit-card-head">
            <span className="spirit-card-tag">{title}</span>
            <small>{!hideSpreadName && spreadName ? `${spreadName} · ${raw.cards.length} 位` : `${raw.cards.length} 位牌阵`}</small>
          </header>
        )}
        <ol className="spirit-tarot-list">
          {raw.cards.map((card, index) => {
            const cnName = translateTarotCard(card.card);
            const orient = translateOrientation(card.orientation);
            const isReversed = card.orientation === 'Reversed';
            const isMiracle = Boolean(card.is_miracle || String(card.card || '').endsWith('of Miracles'));
            const posNum = card.position ?? index + 1;
            const tags = Array.isArray(card.position_tags) ? card.position_tags.filter(Boolean) : [];
            return (
              <li className="spirit-tarot-row" key={`${posNum}-${card.card}-${index}`}>
                <div className="spirit-tarot-pos">
                  <span className="spirit-pos-num">{posNum}.</span>
                  <span className="spirit-pos-label">{card.position_label || `第 ${posNum} 位`}</span>
                  {tags.length > 0 && (
                    <span className="spirit-pos-tags">
                      {tags.map(tag => <em key={tag}>{tag}</em>)}
                    </span>
                  )}
                </div>
                <div className="spirit-tarot-draw">
                  <strong className="spirit-card-name">{cnName}</strong>
                  {orient && (
                    <span className={'spirit-orient-badge ' + (isReversed ? 'is-reversed' : 'is-upright')}>
                      {orient}
                    </span>
                  )}
                  {isMiracle && <span className="spirit-miracle-badge">奇迹</span>}
                </div>
              </li>
            );
          })}
        </ol>
        <RawToggle formatted={item.formatted} />
      </section>
    );
  }

  if (tool === 'supplement' && Array.isArray(raw?.supplements) && raw.supplements.length > 0) {
    return (
      <section className="spirit-card" data-spirit-tool="supplement">
        {showHeader && (
          <header className="spirit-card-head">
            <span className="spirit-card-tag">{title}</span>
            <small>补抽 {raw.supplements.length} 张</small>
          </header>
        )}
        <ul className="spirit-tarot-list">
          {raw.supplements.map((sup, index) => {
            const origin = Array.isArray(tarotCards) ? tarotCards.find(c => c.position === sup.position) : null;
            const cnName = translateTarotCard(sup.card);
            const orient = translateOrientation(sup.orientation);
            const isReversed = sup.orientation === 'Reversed';
            return (
              <li className="spirit-tarot-row" key={`${sup.position}-${sup.card}-${index}`}>
                <div className="spirit-tarot-pos">
                  <span className="spirit-pos-num">补 {sup.position}.</span>
                  <span className="spirit-pos-label">
                    {origin?.position_label || `对应第 ${sup.position} 牌位`}
                    {origin?.card ? `（原抽${translateTarotCard(origin.card)}）` : ''}
                  </span>
                </div>
                <div className="spirit-tarot-draw">
                  <strong className="spirit-card-name">{cnName}</strong>
                  {orient && (
                    <span className={'spirit-orient-badge ' + (isReversed ? 'is-reversed' : 'is-upright')}>
                      {orient}
                    </span>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
        <RawToggle formatted={item.formatted} />
      </section>
    );
  }

  if (tool === 'astro' && raw?.planet && raw?.sign) {
    const planetCn = PLANET_CN[raw.planet] || raw.planet;
    const signCn = SIGN_CN[raw.sign] || raw.sign;
    const houseCn = formatHouse(raw.house);
    const dignityCn = DIGNITY_CN[raw.status] || '';
    const ascCn = SIGN_CN[raw.ascendant] || raw.ascendant || '';
    const flyCn = formatFlyingStar(raw.flying_star);
    return (
      <section className="spirit-card" data-spirit-tool="astro">
        {showHeader && <header className="spirit-card-head"><span className="spirit-card-tag">{title}</span></header>}
        <div className="spirit-astro-card">
          <div className="spirit-astro-main">
            <strong>{[planetCn, signCn, houseCn].filter(Boolean).join(' · ')}</strong>
            {dignityCn && (
              <span className={'spirit-dignity-badge is-' + String(raw.status).toLowerCase()}>{dignityCn}</span>
            )}
          </div>
          {ascCn && <p className="spirit-astro-sub">上升星座：{ascCn}</p>}
          {flyCn && <p className="spirit-astro-sub">{flyCn}</p>}
        </div>
        <RawToggle formatted={item.formatted} />
      </section>
    );
  }

  if (tool === 'wordcards' && Array.isArray(raw?.cards) && raw.cards.length > 0) {
    return (
      <section className="spirit-card" data-spirit-tool="wordcards">
        {showHeader && (
          <header className="spirit-card-head">
            <span className="spirit-card-tag">{title}</span>
            <small>{raw.cards.length} 句原话</small>
          </header>
        )}
        <ul className="spirit-wordcard-quotes">
          {raw.cards.map((line, index) => (
            <li key={index}>“{String(line).trim()}”</li>
          ))}
        </ul>
        <RawToggle formatted={item.formatted} />
      </section>
    );
  }

  if (tool === 'yijing' && raw?.hexagram?.name && raw?.changed_hexagram?.name) {
    const origSymbols = (TRIGRAM_SYMBOLS[raw.upper] || '') + (TRIGRAM_SYMBOLS[raw.lower] || '');
    const nextSymbols = changedHexagramSymbols(raw.upper, raw.lower, raw.yao_position);
    const { title: yaoTitle, extraYaoCi } = extractYaoTitle(raw.changing_line, raw.yao_name);
    const xiang = raw.changing_line?.xiang || '';
    const originalData = raw.original_data || {};
    const changedData = raw.changed_data || {};
    return (
      <section className="spirit-card" data-spirit-tool="yijing">
        {showHeader && <header className="spirit-card-head"><span className="spirit-card-tag">{title}</span></header>}
        <div className="spirit-yijing-card">
          <div className="spirit-yijing-banner">
            <strong className="spirit-hex-name">
              {raw.hexagram.name}{origSymbols ? ` ${origSymbols}` : ''}
            </strong>
            <span className="spirit-hex-arrow">→</span>
            <span className="spirit-yao-chip">变{raw.yao_name || '爻'}</span>
            <span className="spirit-hex-arrow">→</span>
            <strong className="spirit-hex-name">
              {raw.changed_hexagram.name}{nextSymbols ? ` ${nextSymbols}` : ''}
            </strong>
          </div>
          <div className="spirit-yijing-reading">
            {originalData.gua_baihua && (
              <div className="spirit-yijing-row">
                <span className="spirit-yijing-label">本卦直解</span>
                <p>{originalData.gua_baihua}</p>
              </div>
            )}
            {raw.changing_line && (
              <div className="spirit-yijing-row is-changing">
                <span className="spirit-yijing-label">
                  变爻（{yaoTitle}{raw.yao_name && yaoTitle !== raw.yao_name ? ` · ${raw.yao_name}` : ''}）
                </span>
                <div>
                  {raw.changing_line.baihua && <p>{raw.changing_line.baihua}</p>}
                  {(extraYaoCi || xiang) && (
                    <small className="spirit-yijing-sub">
                      {extraYaoCi ? `爻辞：${extraYaoCi}` : ''}
                      {extraYaoCi && xiang ? ' · ' : ''}
                      {xiang ? `小象：${xiang}` : ''}
                    </small>
                  )}
                </div>
              </div>
            )}
            {changedData.gua_baihua && (
              <div className="spirit-yijing-row">
                <span className="spirit-yijing-label">之卦趋向</span>
                <p>{changedData.gua_baihua}</p>
              </div>
            )}
          </div>
          {(originalData.gua_ci || changedData.gua_ci) && (
            <details className="spirit-yijing-classic">
              <summary>展开古文卦辞与大象</summary>
              <div className="spirit-yijing-classic-body">
                {originalData.gua_ci && <p><strong>本卦卦辞：</strong>{originalData.gua_ci}</p>}
                {originalData.gua_xiang && <p><strong>本卦大象：</strong>{originalData.gua_xiang}</p>}
                {changedData.gua_ci && <p><strong>之卦卦辞：</strong>{changedData.gua_ci}</p>}
                {changedData.gua_xiang && <p><strong>之卦大象：</strong>{changedData.gua_xiang}</p>}
              </div>
            </details>
          )}
        </div>
        <RawToggle formatted={item.formatted} />
      </section>
    );
  }

  if (tool === 'jiaobei' && (raw?.result || raw?.result_cn)) {
    const verdict = JIAOBEI_RESULT_CN[raw.result] || raw.result_cn || raw.result;
    const cups = [JIAOBEI_CUP_CN[raw.cup1] || raw.cup1, JIAOBEI_CUP_CN[raw.cup2] || raw.cup2].filter(Boolean).join(' · ');
    return (
      <section className="spirit-card" data-spirit-tool="jiaobei">
        {showHeader && <header className="spirit-card-head"><span className="spirit-card-tag">{title}</span></header>}
        <div className="spirit-jiaobei-card">
          <strong className={'spirit-jiaobei-verdict is-' + String(raw.result || '').toLowerCase()}>{verdict}</strong>
          {cups && <span className="spirit-jiaobei-cups">杯面：{cups}</span>}
        </div>
        <RawToggle formatted={item.formatted} />
      </section>
    );
  }

  if (tool === 'lenormand' && Array.isArray(raw?.cards) && raw.cards.length > 0) {
    return (
      <section className="spirit-card" data-spirit-tool="lenormand">
        {showHeader && (
          <header className="spirit-card-head">
            <span className="spirit-card-tag">{title}</span>
            <small>{raw.cards.length} 张牌</small>
          </header>
        )}
        <ol className="spirit-lenormand-list">
          {raw.cards.map((entry, index) => {
            const parsed = parseLenormand(entry);
            return (
              <li key={`${entry}-${index}`}>
                {parsed.number && <small>#{parsed.number}</small>}
                <strong>{parsed.name}</strong>
              </li>
            );
          })}
        </ol>
        <RawToggle formatted={item.formatted} />
      </section>
    );
  }

  return (
    <section className="spirit-card" data-spirit-tool={tool || 'raw'}>
      {showHeader && title && <header className="spirit-card-head"><span className="spirit-card-tag">{title}</span></header>}
      <pre className="spirit-raw-text">{item.formatted || ''}</pre>
    </section>
  );
}
