import React, { useEffect, useRef, useState } from 'react';
import { buildVoiceSettingsPatch, isCliProvider, loadVoicePages, normalizedSpeech, providerSupportsPurpose, readVoiceCatalog, saveVoiceCatalog } from './settings.js';
import { voiceError } from './audio-controller.js';
import { SpeechNowPlaying } from './SpeechPlayer.jsx';
import { keyDisplayName } from './key-manager.js';

export function VoiceSettings({ settings, host, client, controller, onSaved, disabled = false, onManageKeys, keyMetadata, onDirtyChange, onBusy }) {
  const catalogStorage = typeof window !== 'undefined' ? window.localStorage : null;
  const [speech, setSpeech] = useState(() => normalizedSpeech(settings));
  const [performance, setPerformance] = useState(settings?.rules?.voice_performance === true);
  const [translationProvider, setTranslationProvider] = useState(settings?.roles?.speech_translation?.provider || '');
  const [translationModel, setTranslationModel] = useState(settings?.roles?.speech_translation?.model || '');
  const [translationKind, setTranslationKind] = useState('openai-compatible');
  const [translationId, setTranslationId] = useState('speech-translation');
  const [translationUrl, setTranslationUrl] = useState('');
  const [translationKeyRef, setTranslationKeyRef] = useState(null);
  const [voices, setVoices] = useState(() => readVoiceCatalog(settings, catalogStorage));
  const [connection, setConnection] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const alive = useRef(true), loading = useRef(null);
  const draftBaseline = useRef(settings);
  const dirty = JSON.stringify(speech) !== JSON.stringify(normalizedSpeech(draftBaseline.current))
    || performance !== (draftBaseline.current?.rules?.voice_performance === true)
    || translationProvider !== (draftBaseline.current?.roles?.speech_translation?.provider || '')
    || translationModel !== (draftBaseline.current?.roles?.speech_translation?.model || '');
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange?.(false), []);
  useEffect(() => () => { alive.current = false; loading.current?.abort(); }, []);
  useEffect(() => {
    if (dirty) return;
    draftBaseline.current = settings;
    setSpeech(normalizedSpeech(settings)); setPerformance(settings?.rules?.voice_performance === true);
    setTranslationProvider(settings?.roles?.speech_translation?.provider || ''); setTranslationModel(settings?.roles?.speech_translation?.model || '');
    setTranslationKeyRef(null);
    setVoices(readVoiceCatalog(settings, catalogStorage));
  }, [settings]);
  const changeSpeech = patch => {
    if (patch.enabled === false) controller?.stop();
    setSpeech(value => ({ ...value, ...patch })); setMessage('');
  };
  const saveDraft = async () => {
    const current = await host.settings.get();
    const generationSettings = value => JSON.stringify({ ...value, playback_rate: undefined, autoplay: undefined });
    const priorTranslation = current.roles?.speech_translation;
    if (generationSettings(speech) !== generationSettings(normalizedSpeech(current))
        || translationProvider !== (priorTranslation?.provider || '') || translationModel.trim() !== (priorTranslation?.model || '')) controller?.stop();
    const keyRef = speech.key_ref;
    const patch = buildVoiceSettingsPatch(current, { speech: { ...speech, key_ref: keyRef }, voicePerformance: performance,
      translationProvider, translationModel, translationKind, translationId, translationUrl, translationKeyRef });
    const result = await host.settings.set(patch);
    if (result?.ok !== true) throw new Error((result?.errors || []).map(item => item.reason).join('；') || '朗读设置尚未保存。');
    const saved = result.settings || await host.settings.get();
    draftBaseline.current = saved;
    client.applySettings?.(saved); controller?.configure(saved, { credentialsChanged: JSON.stringify(current.speech?.key_ref) !== JSON.stringify(saved.speech?.key_ref) || Boolean(translationKeyRef) }); onSaved?.(saved);
    if (alive.current) { setSpeech(normalizedSpeech(saved)); setPerformance(saved.rules?.voice_performance === true); setTranslationProvider(saved.roles?.speech_translation?.provider || ''); setTranslationModel(saved.roles?.speech_translation?.model || '');
      setMessage(result.synced === false ? '设置已保存，引擎恢复后会同步。' : '朗读设置已保存。'); }
    if (result.synced === false) throw new Error('引擎尚未连接，设置已保存；连接恢复后再读取声音或试听。');
    return saved;
  };
  const action = async operation => {
    if (busy || disabled) return;
    setBusy(true); onBusy?.(true); setError(''); setMessage('');
    try { await operation(); } catch (failure) { if (alive.current && failure?.name !== 'AbortError') setError(failure?.code ? voiceError(failure) : failure?.message || '操作暂未完成。'); }
    finally { if (alive.current) { setBusy(false); onBusy?.(false); } }
  };
  const connect = () => action(async () => {
    const saved = await saveDraft();
    if (!saved.speech?.enabled) throw new Error('先勾选“启用朗读”，再连接声音库。');
    if (!saved.speech?.key_ref?.name) throw new Error('请先填入并保存 ElevenLabs API 密钥。');
    loading.current?.abort(); const pending = new AbortController(); loading.current = pending;
    const result = await loadVoicePages(client.request.bind(client), { signal: pending.signal });
    if (alive.current && loading.current === pending) { saveVoiceCatalog(saved, result.voices, catalogStorage); setVoices(result.voices); setConnection(result.modelAvailable ? `已连接 · ${result.voices.length} 个声音 · Eleven v4 可用` : '已读取声音，但当前账户未报告 Eleven v4 可用。'); }
  });
  const audition = voice => action(async () => {
    const saved = await saveDraft();
    if (!saved.speech.enabled || !voice) throw new Error('请启用朗读并选择一个声音后试听。');
    await controller?.preview(voice);
  });
  const options = new Map(voices.map(voice => [voice.voice_id, voice.name]));
  for (const value of Object.values(speech.voices)) if (value && !options.has(value)) options.set(value, '已保存的声音（读取声音库后显示名称）');
  const assigned = [...new Set(['default', 'narrator', 'Leon', 'Ada', ...Object.keys(speech.voices)])];
  const locked = busy || disabled || !settings;
  const translationIsCli = isCliProvider(translationProvider === '__new__' ? translationKind : settings?.providers?.find(provider => provider.id === translationProvider)?.kind);
  return <details className="voice-settings"><summary>朗读 · ElevenLabs v4 <span className="muted">{speech.enabled ? '已启用' : '默认关闭'}</span></summary>
    <div className="voice-settings-body">
      <div className="voice-switches">
        <label className="row"><input type="checkbox" aria-label="启用朗读" checked={speech.enabled} disabled={locked} onChange={event => changeSpeech({ enabled: event.target.checked })} />启用朗读</label>
        <label className="row"><input type="checkbox" aria-label="自动播放新一拍" checked={speech.autoplay} disabled={locked} onChange={event => changeSpeech({ autoplay: event.target.checked })} />自动播放新一拍</label>
        <label className="row"><input type="checkbox" aria-label="启用旁白" checked={speech.narration} disabled={locked} onChange={event => changeSpeech({ narration: event.target.checked })} />启用旁白</label>
      </div>
      <p className="field-note">台词只读英文。旁白默认关闭；开启后，缺少英文的叙述会在点播时交给独立翻译模型。新一拍自动播放不包含历史回看或重开时载入的旧记录。</p>
      <details className="voice-connection"><summary>连接与声音</summary><div className="voice-settings-grid">
        <div className="compact-key-summary full"><span>ElevenLabs Key · {keyDisplayName(keyMetadata, speech.key_ref?.name) || '未选择'}</span><button type="button" className="text-button" disabled={locked || !onManageKeys} onClick={() => onManageKeys({ selectedId: speech.key_ref?.name, onSelect: keyId => { changeSpeech({ key_ref: { store: 'os_keychain', name: keyId } }); setVoices([]); setConnection(''); } })}>选择／管理Key</button></div>
        <div className="full row wrap"><button type="button" className="button small" disabled={locked} onClick={connect}>保存并读取声音</button>{connection && <span className="field-note" role="status">{connection}</span>}</div>
        {assigned.map(speaker => <label key={speaker} className="voice-assignment"><span className="label">{speaker === 'default' ? '默认声音 · 其他角色' : speaker === 'narrator' ? '主持人' : speaker}</span>
          <div className="row"><select aria-label={`${speaker} 声音`} value={speech.voices[speaker] || ''} disabled={locked} onChange={event => changeSpeech({ voices: { ...speech.voices, [speaker]: event.target.value } })}>
            <option value="">{speaker === 'default' ? '选择默认声音' : '沿用默认声音'}</option>{[...options].map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select><button type="button" className="text-button" disabled={locked || !(speech.voices[speaker] || speech.voices.default)} onClick={() => audition(speech.voices[speaker] || speech.voices.default)}>试听</button></div>
        </label>)}
      </div></details>
      <details className="voice-translation"><summary>旁白翻译模型 <span className="muted">· 独立于正文演员</span></summary><div className="voice-settings-grid">
        <label><span className="label">翻译连接</span><select aria-label="翻译连接" value={translationProvider} disabled={locked} onChange={event => setTranslationProvider(event.target.value)}>
          <option value="">稍后设置</option>{(settings?.providers || []).filter(provider => providerSupportsPurpose(provider.kind, 'speech_translation')).map(provider => <option key={provider.id} value={provider.id}>{provider.id} · {provider.kind}</option>)}<option value="__new__">添加翻译连接</option>
        </select></label>
        <label><span className="label">翻译模型</span><input aria-label="翻译模型" value={translationModel} disabled={locked || !translationProvider} placeholder={translationIsCli ? '留空沿用 CLI 默认模型' : '明确填写要使用的小模型名称'} onChange={event => setTranslationModel(event.target.value)} />{translationIsCli && <small>留空沿用所选 CLI 的默认模型。</small>}</label>
        {translationProvider === '__new__' && <>
          <label><span className="label">连接名称</span><input aria-label="翻译连接名称" value={translationId} disabled={locked} onChange={event => setTranslationId(event.target.value)} /></label>
          <label><span className="label">连接类型</span><select aria-label="翻译连接类型" value={translationKind} disabled={locked} onChange={event => setTranslationKind(event.target.value)}><option value="openai-compatible">OpenAI 兼容接口</option><option value="anthropic">Anthropic</option><option value="claude_cli">Claude CLI · 本机配置</option><option value="codex_cli">Codex CLI</option><option value="kimi_cli">Kimi CLI</option></select></label>
          {translationKind === 'claude_cli' && <p className="field-note full">沿用本机 Claude CLI 配置（登录或自定义服务）。</p>}
          {!isCliProvider(translationKind) && <><label className="full"><span className="label">接口地址</span><input aria-label="翻译接口地址" value={translationUrl} disabled={locked} placeholder="https://…/v1" onChange={event => setTranslationUrl(event.target.value)} /></label>
            <div className="compact-key-summary full"><span>翻译Key · {keyDisplayName(keyMetadata, translationKeyRef?.name) || '未附加'}</span><button type="button" className="text-button" disabled={locked || !onManageKeys} onClick={() => onManageKeys({ selectedId: translationKeyRef?.name, onSelect: keyId => setTranslationKeyRef({ store: 'os_keychain', name: keyId }) })}>选择／管理Key</button></div></>}
        </>}
        <p className="field-note full">只在需要英文旁白时调用这个模型；没有配置时会提示，不会改用正文演员。</p>
      </div></details>
      <details className="voice-advanced"><summary>高级声音设置</summary><div className="voice-settings-grid">
        <label><span className="label">稳定度 · {Math.round(speech.stability * 100)}%</span><input aria-label="声音稳定度" type="range" min="0" max="1" step="0.05" value={speech.stability} disabled={locked} onChange={event => changeSpeech({ stability: Number(event.target.value) })} /></label>
        <label><span className="label">相似度 · {Math.round(speech.similarity_boost * 100)}%</span><input aria-label="声音相似度" type="range" min="0" max="1" step="0.05" value={speech.similarity_boost} disabled={locked} onChange={event => changeSpeech({ similarity_boost: Number(event.target.value) })} /></label>
        <label><span className="label">播放倍速 · {speech.playback_rate}×</span><input aria-label="播放倍速" type="range" min="0.5" max="2" step="0.05" value={speech.playback_rate} disabled={locked} onChange={event => changeSpeech({ playback_rate: Number(event.target.value) })} /><small className="field-note">本地播放速度，不重新合成。</small></label>
        <p className="field-note">Key的显示名与真实引用在软件Key管理中查看；保存朗读设置不会新建Key。</p>
        <label className="row full"><input type="checkbox" aria-label="语音表演" checked={performance} disabled={locked} onChange={event => setPerformance(event.target.checked)} />演员为英文台词附加声音标签</label>
      </div></details>
      {error && <p className="field-error" role="alert">{error}</p>}{message && <p className="field-note" role="status">{message}</p>}
      <div className="row wrap"><button type="button" className="button small" disabled={locked} onClick={() => action(saveDraft)}>保存朗读设置</button><button type="button" className="text-button" onClick={() => controller?.stop()}>停止朗读</button></div>
      {controller && <SpeechNowPlaying controller={controller} compact />}
    </div>
  </details>;
}
