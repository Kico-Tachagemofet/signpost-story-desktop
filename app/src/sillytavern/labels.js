// All user-facing wording for 小剧场 lives here so the rest of the UI stays copy-light.
export const KINDS = { chat: '聊天记录', character: '角色卡', worldbook: '世界书', preset: '预设' };
export const BOOK_KINDS = { character: '角色卡内嵌', worldbook: '独立世界书' };
export const WORLDBOOK_FILTERS = [
  { id: 'all', label: '全部' },
  { id: 'enabled', label: '已启用' },
  { id: 'active', label: '常驻 / 命中' },
  { id: 'disabled', label: '未启用' },
  { id: 'conflict', label: '重名冲突' },
];
export const MODES = { preset: '酒馆预设', literary: '文游文风' };
export const AUDIENCES = { author: '只给导演', actor: '演员可用', public: '公开设定' };
export const STATUS = { queued: '排队中', accepted: '已发送', pending: '处理中', running: '正在写',
  succeeded: '已完成', completed: '已完成', save_pending: '回复已收到，等待保存', failed: '失败', interrupted: '已中断', cancelled: '已中断', unknown: '结果还没确认' };
export const BOOK_POSITIONS = ['人物定义前', '人物定义后', '作者注顶部', '作者注底部', '按消息深度', '示例消息前', '示例消息后'];

export const OPERATION_LABELS = {
  send: '续写正文',
  discuss: '导演讨论',
  reroll: '重 Roll',
  adopt: '接续设置',
  apply: '文风编排',
  adopt_arrangement: '采用导演建议',
  branch: '创建分支',
  delete_branch: '删除分支',
  save_source_defaults: '存为全局默认',
  accept_partial: '保留局部正文',
  cancel_request: '停止生成',
  sort_messages: '按原始行号整理',
  speech_script: '朗读稿开关',
};

export const WORLDBOOK_REASONS = {
  constant: '常驻，每次都发',
  primary_match: '主关键词命中',
  primary_and_secondary_rule: '主/次关键词规则通过',
  recursion_match: '递归关键词命中',
  no_primary_match: '没有主关键词命中',
  disabled_or_unsupported: '未启用或设置不支持',
  unsupported_scan_depth: '扫描深度不支持',
  unsupported_keys: '关键词格式不支持',
  unsupported_secondary_logic: '次关键词逻辑不支持',
  group_not_chosen: '同分组其余条目胜出',
  delay_until_recursion: '等待递归触发（仅递归扫描生效）',
  exclude_recursion: '已设排除递归扫描',
  author_only: '只给导演，不会发给演员',
  unsupported: '设置不支持',
};

function formatDynamicReason(reason) {
  const raw = String(reason || '');
  let match = raw.match(/^probability_ready\((\d+)%\)$/);
  if (match) return `预览概率 ${match[1]}%（${Number(match[1]) >= 50 ? '≥50% 预览命中' : '<50% 预览未中'}）`;
  match = raw.match(/^probability_hit\((\d+)%\)$/);
  if (match) return `按 ${match[1]}% 概率抽样命中`;
  match = raw.match(/^probability_missed\((\d+)%\)$/);
  if (match) return `按 ${match[1]}% 概率抽样未中`;
  return WORLDBOOK_REASONS[raw] || '';
}

export function worldbookStatusBadge(record, debugRow, isSelected, bookAudience) {
  if (!isSelected) {
    return { code: 'disabled', label: '未启用', tone: 'muted', detail: '当前未勾选启用' };
  }
  const effectiveAudience = bookAudience || debugRow?.audience || 'public';
  if (effectiveAudience === 'author' || debugRow?.reason === 'author_only') {
    return { code: 'author', label: '仅导演', tone: 'author', detail: '只给导演看，不会发给演员' };
  }
  if (debugRow) {
    if (debugRow.executed) {
      if (debugRow.reason === 'constant' || debugRow.trigger?.constant) {
        return { code: 'constant', label: '常驻生效', tone: 'green', detail: WORLDBOOK_REASONS.constant };
      }
      return { code: 'hit', label: '关键词命中', tone: 'green', detail: formatDynamicReason(debugRow.reason) || '本次会带入请求' };
    }
    return { code: 'idle', label: '未触发', tone: 'muted', detail: formatDynamicReason(debugRow.reason) || '当前上下文未触发' };
  }
  if (record?.source_settings?.constant === true) {
    return { code: 'constant', label: '常驻生效', tone: 'green', detail: '原设为常驻；点击保存采用后实时生效' };
  }
  return { code: 'idle', label: '未触发', tone: 'muted', detail: '保存采用后将按当前对话实时检测' };
}

const ERRORS = {
  ST_PREVIEW_EXPIRED: '这份文件放太久没操作，请重新选择一次。',
  ST_CHAT_RANGE_REQUIRED: '请填好从第几行接到第几行。',
  ST_SELECTION_REQUIRED: '还没有选择要接续的资料。',
  ST_SOURCE_KIND_CONFLICT: '所选资料类型和它的用途对不上。',
  ST_MAPPING_INVALID: '名字和“你的设定”需要是文字。',
  ST_CONTEXT_COUNT: '前文条数要在 0 到 2000 之间。',
  ST_CHAT_HIDDEN_CONFIRMATION: '隐藏消息需要先勾选才能带过去。',
  ST_REQUEST_NOT_FOUND: '服务端没有这条请求的记录。',
  ST_OPERATION_UNSUPPORTED: '这个操作当前不可用。',
  SIDEBAR_CONTEXT_REQUIRED: '这个入口只在对应的小剧场打开时可用。',
};

export const errorText = error => {
  const code = error?.code || error?.error?.code;
  const detail = error?.detail || error?.error?.detail || error?.message || String(error || '');
  return ERRORS[code] || detail || '这次操作没有完成。';
};

const FIELD_LABELS = [['message_count', '条消息'], ['hidden_count', '条隐藏'], ['message_with_swipes_count', '条含备选'],
  ['entry_count', '条设定'], ['embedded_entry_count', '条内嵌世界书'], ['prompt_count', '个预设条目'],
  ['enabled_count', '个原文件里开着'], ['text_characters', '字正文'], ['memory_extension_count', '处记忆扩展']];

/** One-line summary shown on the import result card. */
export const importSummary = (kind, summary = {}) => {
  const parts = FIELD_LABELS.filter(([key]) => summary[key] != null && summary[key] !== 0)
    .map(([key, label]) => `${summary[key]} ${label}`);
  if (summary.names?.length) parts.unshift(summary.names.join('、'));
  return parts.join(' · ') || '已读取，未提供条目计数';
};

export const resultTitle = result => {
  if (!result) return '';
  if (result.status === 'error') return `没能导入：${KINDS[result.kind] || '文件'}`;
  const version = result.source?.version;
  if (result.reused) return `这份文件以前存过，直接用了${version != null ? ` v${version}` : ''}`;
  return `已保存：${KINDS[result.kind] || '文件'}${version != null ? ` v${version}` : ''}`;
};
