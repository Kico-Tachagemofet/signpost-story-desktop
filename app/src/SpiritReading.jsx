import React, { useEffect, useRef, useState } from 'react';
import { requestId } from './client.js';
import { answerText, checked, formatSpiritQuestion, readingIsActive, readingUsage, sidebarError, toolLabel } from './sidebar.js';
import { reportedUsageText } from './model-outcome.js';
import { clearReadingRequest, definitiveReadingRejection, loadReadingRequest, readingRequestKey, saveReadingRequest } from './spirit-request.js';
import { SpiritCardView } from './SpiritCardView.jsx';

const SpiritCard = typeof SpiritCardView === 'function' ? SpiritCardView : null;
const cleanQuestion = typeof formatSpiritQuestion === 'function' ? formatSpiritQuestion : value => value || '自由提问';
const hasMeaningReferences = value => typeof value === 'string' ? Boolean(value.trim())
  : Boolean(value && Object.keys(value).some(key => !key.startsWith('_')));

const usageSummaryText = turns => {
  if (typeof reportedUsageText === 'function') return reportedUsageText(turns);
  const usage = readingUsage(turns);
  return usage.calls ? `已调用 ${usage.calls} 次 · 输入 ${usage.input} / 输出 ${usage.output}` : '尚未调用模型';
};

const phaseLabels = {
  phase3: '单牌属性与牌意参照',
  field_weighing: '整场重心与张力称重',
  candidates: '候选解释与取舍依据',
  narrowed_field: '收束后的核心脉络',
  cross_symbols: '跨符号交叉印证',
  miracle_check: '奇迹牌与补牌核对',
  cross_summary: '多系统综合判断',
  open_threads: '留白与待观察线索',
  postcheck: '指涉与表达复核',
  evidence: '原始材料引用核对',
};

// Note: keep 'element' unmapped to preserve spirit-ui.test.cjs Evidence shallow-key contract.
const evidenceLabels = {
  card_id: '牌面标识', card: '牌面', card_name: '牌名', position: '牌位', orientation: '正逆位',
  quote: '原文引用', source: '来源', inference: '推演', reasoning: '推演依据', support: '支持度',
  evidence: '依据', status: '结论', candidate: '候选方向', scene: '当前情境', center: '重心',
  resonance: '呼应', tension: '张力', language_boundary: '表达边界', salience: '显著度',
  gravity: '核心牵引', resonances: '彼此呼应', tensions: '内在张力', language_boundaries: '表达分寸',
  significance: '重要度', question: '对应问题', hypothesis: '候选解读', verdict: '复核判断',
  reading: '解读要点', relation: '关联', author_meaning: '作者牌意', use: '本轮作用',
  relationship: '关系', direction: '指向', system: '占卜方式', symbol: '符号', original: '原牌面',
  contribution: '补充信息', q1: '新增线索', q2: '前后一致', R1: '指涉复核', R2: '跨牌位复核',
  r1: '指涉复核', r2: '跨牌位复核', precision: '表达准确度', text: '说明', result: '结论',
  summary: '小结', scope: '适用范围', planet: '星体', sign: '星座', house: '宫位',
  hexagram: '本卦', changed_hexagram: '之卦', changing_line: '变爻', notes: '备注', reason: '原因',
};

function Evidence({ value, depth = 0 }) {
  if (value == null || value === '') return <span className="muted">本轮无此项</span>;
  if (typeof value !== 'object') return <span className="spirit-evidence-text">{String(value)}</span>;
  if (Array.isArray(value)) return <ul className="spirit-evidence-list">{value.map((item, index) => <li key={index}><Evidence value={item} depth={depth + 1} /></li>)}</ul>;
  if (depth > 3) return <pre className="spirit-evidence-json">{JSON.stringify(value, (key, item) => key.startsWith('_') ? undefined : item, 2)}</pre>;
  return <dl className="spirit-evidence-fields">{Object.entries(value).filter(([key]) => !key.startsWith('_')).map(([key, item]) => <React.Fragment key={key}><dt>{phaseLabels[key] || evidenceLabels[key] || key}</dt><dd><Evidence value={item} depth={depth + 1} /></dd></React.Fragment>)}</dl>;
}

export function SpiritAnswer({ turn }) {
  if (!turn || turn.status !== 'completed') return null;
  const hasParts = ['attitude', 'action', 'speech'].some(key => typeof turn.answer?.[key] === 'string' && turn.answer[key].trim());
  return <div className="spirit-answer" data-turn-id={turn.turn_id}>
    {turn.natural_answer && <p className="spirit-natural-answer">{turn.natural_answer}</p>}
    {hasParts ? <dl>{[['attitude', '他的态度'], ['action', '可能的行动'], ['speech', '他想说的话']].map(([key, label]) => <React.Fragment key={key}>
      <dt>{label}</dt><dd>{turn.answer[key]?.trim() || '暂未显现'}</dd>
    </React.Fragment>)}</dl> : !turn.natural_answer && <p>{answerText(turn) || '本轮暂无可直接带入的摘要。'}</p>}
  </div>;
}

export function hasYinCupDraw(items = []) {
  return Array.isArray(items) && items.some(item => item?.status === 'completed'
    && item?.tool === 'jiaobei'
    && (item?.raw?.result === 'YIN_CUP'
      || item?.raw?.code === 'YIN_CUP'
      || String(item?.raw?.result_cn || item?.formatted || '').includes('阴杯')));
}

export function SpiritReading({ initialThread = null, packet, context = null, target = null, askedAt = null, contextMode = 'free',
  initialContextNote = '', host, client = null, Modal, onClose, onChanged, onImport, notify, importAvailable = true, importReason = '', importBinding = null, onOpenBinding }) {
  const [thread, setThread] = useState(initialThread);
  const [question, setQuestion] = useState(() => {
    const raw = initialThread?.question || packet?.question || context?.human_question || context?.question || '';
    return raw ? cleanQuestion(raw) : '';
  });
  const [contextNote, setContextNote] = useState(initialContextNote);
  const [message, setMessage] = useState('');
  const [job, setJob] = useState(() => initialThread?.turns?.findLast(readingIsActive) || null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [yinBusy, setYinBusy] = useState(false);
  const [yinOmen, setYinOmen] = useState(null);
  const [yinErr, setYinErr] = useState('');
  const [pollFailed, setPollFailed] = useState(false);
  const [retryVersion, setRetryVersion] = useState(0);
  const requestKey = readingRequestKey(packet, initialThread?.thread_id);
  const [restoredRequest] = useState(() => { try { return { payload: loadReadingRequest(requestKey), error: '' }; } catch (failure) { return { payload: null, error: failure.message }; } });
  const pending = useRef(restoredRequest.payload);
  const [uncertain, setUncertain] = useState(Boolean(restoredRequest.payload));
  const running = useRef(false);
  const alive = useRef(true);
  const onChangedRef = useRef(onChanged);
  onChangedRef.current = onChanged;
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const accept = result => {
    if (!alive.current) return;
    if (result.thread) { setThread(result.thread); onChangedRef.current?.(result.thread); }
    else if (result.turn && thread) {
      const next = { ...thread, turns: [...(thread.turns || []).filter(turn => turn.turn_id !== result.turn.turn_id), result.turn] };
      setThread(next); onChangedRef.current?.(next);
    }
    setJob(result);
    if (result.error) setError(sidebarError(result));
  };
  useEffect(() => {
    if (!job?.job_id || !readingIsActive(job) || pollFailed) return;
    let cancelled = false, timer;
    const poll = async () => {
      try {
        const result = checked(await host.sidebar.readStatus(job.job_id));
        if (cancelled) return;
        accept(result);
        if (readingIsActive(result)) timer = setTimeout(poll, 750);
      } catch (failure) {
        if (!cancelled) { setError(sidebarError(failure)); setPollFailed(true); }
      }
    };
    timer = setTimeout(poll, 400);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [job?.job_id, job?.status, pollFailed, retryVersion]);

  const submit = async event => {
    event?.preventDefault();
    if (running.current || readingIsActive(job)) return;
    if (!packet.subject?.subject_id) { setError('缺少对应的占卜对象记录。'); return; }
    running.current = true; setBusy(true); setError(''); setPollFailed(false);
    if (!pending.current) pending.current = {
      subject_id: packet.subject.subject_id,
      sidebar_session_id: packet.sidebar_session_id, draw_id: packet.draw_id,
      ...(thread ? { thread_id: thread.thread_id, message: message.trim() || '请依据原问题重新完成这一轮。', context_note: contextNote.trim() }
        : { question: question.trim(), context_note: contextNote.trim(), context_mode: contextMode, ...(target || {}), asked_at: askedAt }),
      request_id: requestId(),
    };
    try {
      saveReadingRequest(requestKey, pending.current);
      const result = checked(await host.sidebar.read(pending.current));
      clearReadingRequest(requestKey);
      pending.current = null;
      setUncertain(false);
      if (!alive.current) return;
      setMessage(''); setContextNote(''); accept(result);
      if (result.job_id) accept(checked(await host.sidebar.readStatus(result.job_id)));
    } catch (failure) {
      if (definitiveReadingRejection(failure)) { clearReadingRequest(requestKey); pending.current = null; setUncertain(false); }
      else if (pending.current) setUncertain(true);
      if (alive.current) setError(sidebarError(failure));
    }
    finally { running.current = false; if (alive.current) setBusy(false); }
  };
  const cancel = async () => {
    if (running.current || !job?.job_id) return;
    running.current = true; setBusy(true); setError('');
    try { accept(checked(await host.sidebar.cancelReading(job.job_id))); setPollFailed(false); }
    catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); }
  };
  const revalidate = async turn => {
    if (running.current || !turn.can_revalidate) return;
    running.current = true; setBusy(true); setError('');
    try { accept(checked(await host.sidebar.revalidateReading(turn.job_id))); }
    catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); }
  };
  const copy = async () => {
    try {
      if (!packet.subject?.subject_id) throw new Error('缺少对应的占卜对象记录。');
      const text = checked(await host.sidebar.copy({ subject_id: packet.subject.subject_id,
        sidebar_session_id: packet.sidebar_session_id, draw_id: packet.draw_id, ...(thread ? { thread_id: thread.thread_id } : {}) }));
      checked(await host.clipboard.writeText(text)); notify('解读与牌面记录已复制');
    } catch (failure) { setError(sidebarError(failure)); }
  };
  const frozen = thread?.context;
  const preview = frozen?.visible_text || frozen?.summary || context?.prose || context?.situation || '当前为自由提问，按问题与补充语境直接解读。';
  const turns = thread?.turns || [];
  const active = readingIsActive(job);
  const latest = turns.at(-1);
  const coverage = thread?.material_coverage || latest?.analysis?.coverage || packet.coverage;
  const tarotCards = (packet.items || []).find(item => item.tool === 'tarot')?.raw?.cards || null;

  return <Modal title="AI 占卜解读" subtitle="结合本组牌面与当前语境推演回应，可继续追问或带入故事。" wide onClose={onClose}>
    <div className="spirit-reading" data-thread-id={thread?.thread_id || ''}>
      <div className="spirit-reading-head">
        <span>{turns.length ? `已解读 ${turns.length} 轮` : '准备开始解读'}</span>
        <span>{usageSummaryText(turns)}</span>
        <button type="button" className="button small" onClick={copy}>复制全文</button>
      </div>
      <details className="spirit-pinned" open={!thread}>
        <summary>{thread ? '本次提问与背景语境' : '确认提问与背景语境'}</summary>
        {thread ? <p className="spirit-question">{cleanQuestion(thread.question)}</p>
          : <label><span className="label">本次想问什么</span><textarea aria-label="解读问题" value={uncertain ? pending.current?.question || question : question} disabled={busy || active || uncertain} onChange={event => { if (!uncertain) setQuestion(event.target.value); }} /></label>}
        <div className="spirit-context-preview">{preview}</div>
        {frozen?.context_note && <p className="spirit-context-note">补充背景：{frozen.context_note}</p>}
      </details>
      <details className="spirit-pinned">
        <summary>查看本次提交的原始符号材料{coverage && typeof toolLabel === 'function' && coverage.present?.length ? `（含 ${coverage.present.map(toolLabel).join('、')}）` : ''}</summary>
        {SpiritCard && Array.isArray(packet.items) && packet.items.length > 0 ? (
          <div className="spirit-reading-cards">
            {packet.items.map((item, idx) => <SpiritCard key={`${item.tool}-${idx}`} item={item} tarotCards={tarotCards} />)}
          </div>
        ) : (
          <pre className="spirit-raw-text">{packet.formatted || packet.items?.map(item => item.formatted).join('\n\n') || '原始符号保存在本轮记录中。'}</pre>
        )}
      </details>
      {hasYinCupDraw(packet?.items) && typeof client?.castWorldOmen === 'function' && (
        <div className="spirit-yin-downgrade">
          <button type="button" className="button small" disabled={yinBusy || busy} onClick={async () => {
            if (yinBusy) return;
            setYinBusy(true); setYinErr('');
            try {
              const res = await client.castWorldOmen({
                intent: question.trim() || '刚才的求问掷出阴杯，请求周围世界给出侧面外应',
                context_note: contextNote.trim() || preview || '',
                downgraded_from: 'spirit_yin_cup',
                auto_import: true,
              });
              setYinOmen(res);
              notify?.('阴杯已转置为世界外应并带入下一拍场景');
            } catch (failure) {
              setYinErr(failure?.message || '转为世界外应失败。');
            } finally {
              setYinBusy(false);
            }
          }}>
            {yinBusy ? '感应外应中…' : '🌫️ 阴杯未现身 · 转为世界外应'}
          </button>
          {yinErr && <p className="field-error" role="alert">{yinErr}</p>}
          {yinOmen && (
            <div className="oracle-result-card">
              <p className="oracle-omen-prose">{yinOmen.omen}</p>
              {yinOmen.sign && <blockquote className="oracle-sign-quote">{yinOmen.sign}</blockquote>}
              {yinOmen.import_receipt?.constraint_id && <span className="oracle-ok-tag">✓ 已带入下一拍场景</span>}
              <details className="oracle-fold-details">
                <summary>🔮 外应符号抽取（点开核对）</summary>
                <pre className="oracle-fold-raw">{yinOmen.symbols_fold}</pre>
              </details>
            </div>
          )}
        </div>
      )}
      <div className="spirit-turns" aria-live="polite">
        {turns.map((turn, index) => <article className="spirit-turn" key={turn.turn_id}>
          <div className="spirit-turn-heading">
            <strong>{index === 0 ? '首轮解读' : `追问第 ${index} 轮`}</strong>
            <span>{turn.status === 'completed' ? '已完成' : ({ queued: '排队中', running: '正在推演…', failed: '未完成', cancelled: '已取消', interrupted: '已中断' }[turn.status] || turn.status)}</span>
          </div>
          {turn.message && <p className="spirit-user-message">{turn.message}</p>}
          {turn.context_note && <p className="spirit-context-note">补充背景：{turn.context_note}</p>}
          <SpiritAnswer turn={turn} />
          {turn.status === 'completed' && <>
            <div className="spirit-turn-actions">
              <button type="button" className="button primary" disabled={!answerText(turn) || !importAvailable} onClick={() => onImport(thread, turn, packet)}>带入答案…</button>
              {!importBinding && onOpenBinding && <button type="button" className="text-button" onClick={onOpenBinding}>关联本局角色</button>}
              <span className="spirit-turn-meta">
                {importBinding ? `将作用于：${importBinding.actor_label}` : (!importAvailable ? importReason : '')}
                {turn.latency_ms ? `${importBinding || !importAvailable ? ' · ' : ''}耗时 ${(turn.latency_ms / 1000).toFixed(1)}s` : ''}
              </span>
            </div>
            {hasMeaningReferences(turn.analysis?.meaning_use) && <details className="spirit-analysis">
              <summary>牌意引用与对照</summary>
              <Evidence value={turn.analysis.meaning_use} />
            </details>}
            <details className="spirit-analysis">
              <summary>查看推演分析细节</summary>
              {Object.entries(phaseLabels).map(([key, title]) => turn.analysis?.[key] != null && <section key={key}><h4>{title}</h4><Evidence value={turn.analysis[key]} /></section>)}
            </details>
          </>}
          {turn.error && <p className="field-error">{sidebarError(turn)}</p>}
          {turn.can_revalidate === true && <div className="spirit-revalidate-box">
            <p className="field-note">本轮模型完整回复已保存在本地，无需重跑即可直接核验恢复：</p>
            <button type="button" className="button primary small" disabled={busy || active} onClick={() => revalidate(turn)}>重新核验已有回复（不调用模型）</button>
          </div>}
        </article>)}
      </div>
      {error && <p className="field-error" role="alert">{error}</p>}
      {restoredRequest.error && <p className="field-error" role="alert">{restoredRequest.error}</p>}
      {uncertain && <p className="field-note" role="status">上次解读请求结果待确认，请先点击下方按钮找回原请求结果。</p>}
      {active && <div className="spirit-job-status" role="status"><span className="status-dot" /><span>{pollFailed ? '连接暂时中断，原解读仍在后台继续。' : '⏳ 正在后台推演这组牌面…（关闭窗口或收起侧栏均不会中断）'}</span>
        {pollFailed && <button type="button" className="button small" onClick={() => { setPollFailed(false); setError(''); setRetryVersion(value => value + 1); }}>查看进度</button>}
        <button type="button" className="button small" disabled={busy} onClick={cancel}>取消解读</button></div>}
      {!active && <form className="spirit-reading-form" onSubmit={submit}>
        {thread && <label><span className="label">继续追问（基于同一组牌面）</span><textarea aria-label="解读追问" value={uncertain ? pending.current?.message || message : message} disabled={busy || uncertain} placeholder="顺着刚才的结论继续问，或补充你想确认的细节……" onChange={event => { if (!uncertain) setMessage(event.target.value); }} /></label>}
        <label><span className="label">{thread ? '补充新背景（可选）' : '补充背景语境（可选）'}</span><textarea aria-label="解读补充语境" value={uncertain ? pending.current?.context_note || contextNote : contextNote} disabled={busy || uncertain} placeholder="故事正文里还没提到、但希望解读参考的背景……" onChange={event => { if (!uncertain) setContextNote(event.target.value); }} /></label>
        <div className="dialog-actions">
          <button type="button" className="button ghost" onClick={onClose}>关闭</button>
          <button type="submit" className="button primary" disabled={busy || Boolean(restoredRequest.error) || (!uncertain && Boolean(thread) && !message.trim() && !contextNote.trim() && latest?.status === 'completed')}>
            {busy ? '正在提交…' : pending.current ? '找回上次结果' : thread ? latest && ['failed', 'interrupted', 'cancelled'].includes(latest.status) && !message.trim() ? '重试本轮解读' : '发送追问' : '开始 AI 解读'}
          </button>
        </div>
      </form>}
      {active && <p className="field-note">可先关闭窗口继续阅读故事，解读完成后侧栏会自动通知并展示结果。</p>}
    </div>
  </Modal>;
}
