import React from 'react';
import { sourceUnits } from './speech.js';

export const SpeechPlaybackContext = React.createContext(null);
const idle = Object.freeze({ enabled: false, loaded: false, status: 'idle', error: '', eventId: null, span: null });
const idleSubscribe = () => () => {};
const idleSnapshot = () => idle;
function usePlayback(explicit) {
  const context = React.useContext(SpeechPlaybackContext), controller = explicit || context;
  const state = React.useSyncExternalStore(controller?.subscribe || idleSubscribe, controller?.getSnapshot || idleSnapshot);
  return { controller, state };
}
export function SpeakerIcon() {
  return <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" focusable="false"><path d="M4 9v6h4l5 4V5L8 9H4Zm12-1c2 2 2 6 0 8m3-11c4 4 4 10 0 14" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}
export function SpeechParagraph({ event, payload, paragraph, className, children }) {
  const { controller, state } = usePlayback();
  const units = sourceUnits(payload).filter(unit => unit.prose_span.start >= paragraph.start && unit.prose_span.end <= paragraph.end);
  const available = units.some(unit => state.narration || unit.kind === 'dialogue');
  const active = Boolean(event && state.eventId === event.event_id && state.span && state.span.start >= paragraph.start && state.span.end <= paragraph.end);
  const title = event?.speech_voided ? '这段正文已作废' : !state.enabled ? '在设置中启用朗读' : !available ? '旁白朗读已关闭' : active && state.status === 'playing' ? '暂停本段' : '朗读本段';
  return <p className={`${className}${active ? ' audio-current-paragraph' : ''}`} data-prose-start={paragraph.start} data-prose-end={paragraph.end}
    data-audio-active={active || undefined} aria-current={active ? 'true' : undefined}>
    {children}
    {controller && event && units.length > 0 && <button type="button" className="paragraph-speaker" aria-label={`${title} · ${paragraph.start}`} title={title}
      disabled={!state.enabled || !available || event.speech_voided} onClick={() => void controller.playParagraph(event, paragraph)}><SpeakerIcon /></button>}
  </p>;
}
export function BeatAudio({ event }) {
  const { controller, state } = usePlayback();
  if (!controller || !event) return null;
  const playable = sourceUnits(event.payload).some(unit => state.narration || unit.kind === 'dialogue');
  const active = state.eventId === event.event_id;
  return <div className="beat-audio"><button type="button" className="text-button beat-speaker" aria-label="朗读这一拍"
    title={!state.enabled ? '在设置中启用朗读' : !playable ? '本拍没有已开启的朗读内容' : '按正文顺序朗读这一拍'}
    disabled={!state.enabled || !playable || event.speech_voided} onClick={() => void controller.playBeat(event)}><SpeakerIcon />{active && state.status === 'playing' ? '正在朗读' : '朗读这一拍'}</button></div>;
}
export function SpeechNowPlaying({ controller: explicit, compact = false }) {
  const { controller, state } = usePlayback(explicit);
  if (!controller || (state.status === 'idle' && !state.error)) return null;
  const status = { preparing: '准备朗读', translating: '正在准备英文旁白', generating: '正在生成声音', playing: '正在朗读', paused: '已暂停', failed: '朗读未完成' }[state.status] || '朗读';
  return <section className={`voice-status${compact ? ' compact' : ''}`} aria-label="朗读状态" data-audio-status={state.status}>
    <div className="voice-status-heading"><strong>{status}{state.speaker ? ` · ${state.speaker === 'narrator' ? '主持人' : state.speaker}` : ''}</strong>
      {state.cached && <small>已保存音频</small>}{state.queueLength > 0 && <small>后续 {state.queueLength} 段</small>}
      <span className="spacer" />
      {['playing', 'paused'].includes(state.status) && <button type="button" className="text-button" onClick={() => void controller.togglePause()}>{state.status === 'playing' ? '暂停' : '继续播放'}</button>}
      <button type="button" className="text-button" onClick={() => controller.stop()}>停止</button>
    </div>
    {state.error && <p className={state.status === 'failed' ? 'field-error' : 'field-note'} role="status">{state.error}</p>}
    {state.status === 'failed' && state.jobId && state.retryMode === 'generation' && <button type="button" className="button small" disabled={state.retrying || !state.enabled} onClick={() => void controller.retry()}>重新生成（新请求）</button>}
    {state.status === 'failed' && ['audio', 'confirm'].includes(state.retryMode) && <button type="button" className="button small" disabled={state.retrying || !state.enabled} onClick={() => void controller.resumeExisting()}>{state.retryMode === 'audio' ? '重新读取音频' : '重新确认本次请求'}</button>}
    {state.text && !compact && <details className="playing-script"><summary>当前英文稿</summary><p lang="en">{state.text}</p></details>}
  </section>;
}
