import React, { useState } from 'react';
import { speechTracks } from './speech.js';

export function SpeechCopy({ payload = {}, clipboard }) {
  const result = speechTracks(payload);
  const [copied, setCopied] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [selectedKey, setSelectedKey] = useState('narrator');
  const selected = result.tracks.find(track => track.key === selectedKey) || result.tracks[0];
  const writeText = clipboard || (typeof window !== 'undefined' ? window.host?.clipboard?.writeText : null);
  const copy = async track => {
    if (busy || !writeText) return;
    setBusy(true); setError(''); setCopied('');
    try {
      const response = await writeText(track.text);
      if (response?.ok !== true) throw new Error('copy_failed');
      setCopied(track.key);
    } catch { setError('复制未完成，请再试一次。'); }
    finally { setBusy(false); }
  };
  return <details className="speech-copy" data-speech-status={result.status}>
    <summary>复制朗读稿 <span className="muted">· 英文</span></summary>
    <div className="speech-copy-body">
      {result.status === 'unavailable' ? <p className="field-note">{result.missing
        ? '这一拍没有额外英文朗读稿。角色点播可使用原文中的英文台词。'
        : result.deferredNarration ? '这拍没有额外英文台词稿。' : '这一拍没有可用的英文朗读片段，阅读正文仍可正常查看。'}旁白开启后，在点播时单独准备英文；不会改用中文朗读。</p>
        : <>
          <p className="field-note">主持人只取英文叙述；角色只取自己的英文台词。复制时保留声音标签。</p>
          {result.deferredNarration && <p className="field-note">旁白英文按需准备：开启旁白后，点击叙述段的小喇叭即可。</p>}
          {result.status === 'partial' && <p className="speech-partial" role="status">英文朗读稿不完整，下面只复制已确认的片段；请先试听核对。</p>}
          <label className="speech-track-picker"><span className="label">朗读角色</span><select aria-label="朗读角色" value={selected?.key || ''}
            disabled={busy} onChange={event => { setSelectedKey(event.target.value); setCopied(''); setError(''); }}>
            {result.tracks.map(track => <option key={track.key} value={track.key}>{track.kind === 'narration' ? '主持人 · 英文叙述' : `${track.speaker} · 英文台词`}</option>)}
          </select></label>
          {selected && <><textarea className="speech-script-preview" aria-label="英文朗读稿预览" readOnly value={selected.text} spellCheck={false} rows={5} />
            <button type="button" className="button small" disabled={busy || !writeText} onClick={() => copy(selected)} data-speech-track={selected.key}>
              {copied === selected.key ? '已复制 · ' : '复制 · '}{selected.kind === 'narration' ? '主持人英文叙述' : `${selected.speaker} 英文台词`}
            </button></>}
          {!writeText && <p className="field-note">复制入口暂不可用，请在桌面应用中打开这一拍。</p>}
        </>}
      {error && <p className="field-error" role="alert">{error}</p>}
    </div>
  </details>;
}
