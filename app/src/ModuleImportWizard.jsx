import React, { useEffect, useMemo, useRef, useState } from 'react';

const useMemoSafe = typeof useMemo === 'function' ? useMemo : fn => fn();
const useRefSafe = typeof useRef === 'function' ? useRef : val => ({ current: val });

const STAGE_LABELS = {
  ingest: '正在读取文档结构与分栏文本',
  pass1_map: '第 1 轮：梳理模组概览、地图与开场钩子',
  pass2_scenes: '第 2 轮：拆分场景描述与防剧透守则',
  pass3_statblocks: '第 3 轮：提取怪物数值与行动配置',
  compile: '正在校验并自动修补模组包结构',
  ready: '解析完成，待你审阅微调',
  installed: '已写入模组库',
  failed: '解析未能完成',
};

function deepClone(value) {
  if (typeof structuredClone === 'function') return structuredClone(value);
  if (Array.isArray(value)) return value.map(deepClone);
  if (value && typeof value === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(value)) out[k] = deepClone(v);
    return out;
  }
  return value;
}

function cloneDraft(raw) {
  const source = raw && typeof raw === 'object' ? deepClone(raw) : {};
  const manifest = source.manifest && typeof source.manifest === 'object' ? source.manifest : {};
  const start = manifest.start && typeof manifest.start === 'object' ? manifest.start : {};
  const map = source.map && typeof source.map === 'object' ? source.map : {};
  const locations = map.locations && typeof map.locations === 'object' ? map.locations : {};
  const encounters = source.encounters && typeof source.encounters === 'object' ? source.encounters : {};
  const statblocks = source.statblocks && typeof source.statblocks === 'object' ? source.statblocks : {};
  const hooks = source.hooks && typeof source.hooks === 'object' ? source.hooks : {};
  const hasAssets = Array.isArray(source.assets);
  const assets = hasAssets
    ? source.assets.map(row => (row && typeof row === 'object' ? { ...row, included: row.included !== false } : null)).filter(Boolean)
    : undefined;
  return {
    ...source,
    manifest: {
      id: '',
      name: '',
      name_zh: '',
      level_range: '1-3',
      ...manifest,
      start: {
        location: '',
        objective: '',
        ...start,
      },
    },
    map: {
      start: map.start || start.location || Object.keys(locations)[0] || '',
      ...map,
      locations,
    },
    encounters,
    statblocks,
    hooks,
    ...(hasAssets ? { assets } : {}),
  };
}

function parseSourcePaths(rawText) {
  const seen = new Set();
  const out = [];
  for (const line of String(rawText || '').split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

function shouldAutoInspect(paths, mode) {
  if (mode === 'directory') return true;
  if (!Array.isArray(paths) || paths.length === 0) return false;
  if (paths.length >= 2) return true;
  return paths.some(item => String(item || '').trim().toLowerCase().endsWith('.zip'));
}

function formatBytes(bytes) {
  const num = Number(bytes);
  if (!Number.isFinite(num) || num < 0) return '';
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(1)} MB`;
}

function parseIntField(value, fallback) {
  if (typeof value === 'number' && Number.isFinite(value)) return Math.trunc(value);
  const parsed = Number.parseInt(String(value ?? '').trim(), 10);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function normalizeDraftForSubmit(draft) {
  const next = cloneDraft(draft);
  const nextStatblocks = {};
  for (const [key, entry] of Object.entries(next.statblocks || {})) {
    if (key.startsWith('_') || !entry || typeof entry !== 'object') {
      nextStatblocks[key] = entry;
      continue;
    }
    const attack = entry.attack && typeof entry.attack === 'object' ? entry.attack : {};
    nextStatblocks[key] = {
      ...entry,
      hp: Math.max(1, parseIntField(entry.hp, 1)),
      ac: Math.max(1, parseIntField(entry.ac, 10)),
      attack: {
        ...attack,
        bonus: parseIntField(attack.bonus, 0),
        weapon: String(attack.weapon ?? '1d6').trim() || '1d6',
      },
    };
  }
  next.statblocks = nextStatblocks;
  if (!next.map.start && next.manifest?.start?.location) {
    next.map.start = next.manifest.start.location;
  }
  return next;
}

function isDeepSeekProvider(provider) {
  if (!provider || typeof provider !== 'object') return false;
  const preset = String(provider.options?.preset || '').toLowerCase();
  const baseUrl = String(provider.base_url || '').toLowerCase();
  const id = String(provider.id || '').toLowerCase();
  return preset === 'deepseek' || baseUrl.includes('deepseek') || id.includes('deepseek');
}

function providerDisplayLabel(provider) {
  if (!provider || typeof provider !== 'object') return '默认服务';
  const kindNames = {
    claude_cli: 'Claude Code CLI',
    codex_cli: 'Codex CLI',
    kimi_cli: 'Kimi Code CLI',
    anthropic: 'Anthropic 兼容',
    'openai-compatible': isDeepSeekProvider(provider) ? 'DeepSeek · 推荐' : 'OpenAI 兼容',
    google_vertex: 'Google Vertex AI',
    google_gemini: 'Google Gemini API',
    openai_responses: 'OpenAI Responses',
    azure_openai: 'Azure OpenAI',
    fake: '本地测试桩',
  };
  let hostLabel = '';
  try {
    if (provider.base_url) hostLabel = new URL(provider.base_url).host;
  } catch { /* Ignore invalid or empty URL. */ }
  const detail = kindNames[provider.kind] || provider.kind || '';
  return [provider.id, detail, hostLabel].filter(Boolean).join(' · ');
}

function resolveDefaults(settings) {
  const providers = Array.isArray(settings?.providers) ? settings.providers : [];
  const roles = settings?.roles && typeof settings.roles === 'object' ? settings.roles : {};
  const moduleImportRole = roles.module_import;
  const moduleImportProvider = moduleImportRole?.provider
    ? providers.find(row => row?.id === moduleImportRole.provider)
    : null;
  const deepseekProvider = providers.find(isDeepSeekProvider);
  const roleProviderId = roles.director_probe?.provider || roles.director_light?.provider || roles.director?.provider || roles.beat?.provider || '';
  const roleProvider = providers.find(row => row?.id === roleProviderId);
  const chosenProvider = moduleImportProvider || deepseekProvider || roleProvider || providers[0] || null;
  const providerId = chosenProvider?.id || '';
  let model = 'deepseek-chat';
  if (moduleImportProvider && chosenProvider === moduleImportProvider) {
    if (typeof moduleImportRole?.model === 'string' && moduleImportRole.model.trim()) {
      model = moduleImportRole.model.trim();
    } else if (isDeepSeekProvider(chosenProvider) || chosenProvider.kind === 'fake') {
      model = 'deepseek-chat';
    } else {
      model = '';
    }
  } else if (chosenProvider && !isDeepSeekProvider(chosenProvider)) {
    const preferredOrder = ['module_import', 'director_probe', 'director_light', 'reading', 'director', 'beat'];
    const matchedRole = preferredOrder
      .map(name => roles[name])
      .concat(Object.values(roles))
      .find(role => role?.provider === chosenProvider.id && role?.model);
    if (chosenProvider.kind === 'fake') model = matchedRole?.model || 'deepseek-chat';
    else model = matchedRole?.model || '';
  }
  return { providerId, model };
}

function collectRoleModels(settings) {
  const roles = settings?.roles && typeof settings.roles === 'object' ? settings.roles : {};
  const found = [];
  for (const role of Object.values(roles)) {
    const name = typeof role?.model === 'string' ? role.model.trim() : '';
    if (name && !found.includes(name)) found.push(name);
  }
  return found;
}

function errorMessage(err, fallback) {
  if (!err) return fallback;
  if (typeof err === 'string') return err;
  return err.detail || err.message || fallback;
}

function formatEncounterSummary(rows) {
  if (!Array.isArray(rows) || rows.length === 0) return '';
  return rows.map(row => {
    if (!row || typeof row !== 'object') return '';
    if (Array.isArray(row.foes) && row.foes.length) {
      const foesText = row.foes.map(f => `${f.name || '未知'}×${f.count || 1}`).join('、');
      return `${row.label ? `${row.label}：` : ''}${foesText}（${row.disposition || '敌对'}·${row.mode || '可避'}）`;
    }
    const countText = row.count ? `×${row.count}` : '';
    return `${row.name || row.label || '未知实体'}${countText}（${row.disposition || '中立'}${row.mode ? `·${row.mode}` : ''}）`;
  }).filter(Boolean).join('；');
}

function formatGmNotes(rawNotes) {
  if (!rawNotes) return [];
  if (Array.isArray(rawNotes)) {
    return rawNotes.map(item => {
      if (typeof item === 'string') return item;
      if (item && typeof item === 'object') {
        const prefix = item.location || item.title || item.scene || item.name || '';
        const body = item.note || item.secret || item.detail || item.text || '';
        return [prefix, body].filter(Boolean).join('：');
      }
      return '';
    }).filter(Boolean);
  }
  if (typeof rawNotes === 'object') {
    return Object.entries(rawNotes).map(([k, v]) => {
      const text = Array.isArray(v) ? v.filter(Boolean).join('；') : String(v || '');
      return text ? `${k}：${text}` : '';
    }).filter(Boolean);
  }
  return typeof rawNotes === 'string' && rawNotes.trim() ? [rawNotes.trim()] : [];
}

export function ModuleImportWizard({ state, client, host, onClose, onInstalled, onStarted, notify, onOpenSettings }) {
  const activeHost = host || client?.host || null;
  const [loadedSettings, setLoadedSettings] = useState(null);
  const settings = state?.settings || loadedSettings;
  const configuredProviders = useMemoSafe(
    () => (Array.isArray(settings?.providers) ? settings.providers : []),
    [settings],
  );
  const defaults = useMemoSafe(() => resolveDefaults(settings), [settings]);
  const roleModels = useMemoSafe(() => collectRoleModels(settings), [settings]);

  const [step, setStep] = useState('source');
  const [filePath, setFilePath] = useState('');
  const [pickerNotice, setPickerNotice] = useState('');
  const [inspection, setInspection] = useState(null);
  const [inspecting, setInspecting] = useState(false);
  const [extractSelection, setExtractSelection] = useState({});
  const [assetSelection, setAssetSelection] = useState({});
  const [providerId, setProviderId] = useState(defaults.providerId);
  const [model, setModel] = useState(defaults.model);
  const [customModelMode, setCustomModelMode] = useState(false);
  const [moduleIdHint, setModuleIdHint] = useState('');
  const [ocrMode, setOcrMode] = useState('auto');

  const [job, setJob] = useState(null);
  const [draft, setDraft] = useState(null);
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [pollError, setPollError] = useState('');
  const [feedback, setFeedback] = useState('');
  const [installedModuleId, setInstalledModuleId] = useState('');
  const [dirtyAfterInstall, setDirtyAfterInstall] = useState(false);

  const providerTouched = useRefSafe(false);
  const modelTouched = useRefSafe(false);
  const mountedRef = useRefSafe(true);
  const inspectRequestRef = useRefSafe(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      inspectRequestRef.current += 1;
    };
  }, []);

  useEffect(() => {
    if (state?.settings || typeof activeHost?.settings?.get !== 'function') return undefined;
    let live = true;
    activeHost.settings.get().then(saved => {
      if (live && saved && typeof saved === 'object') setLoadedSettings(saved);
    }).catch(() => {});
    return () => { live = false; };
  }, [state?.settings, activeHost]);

  useEffect(() => {
    if (!providerTouched.current) setProviderId(defaults.providerId);
    if (!modelTouched.current) setModel(defaults.model);
  }, [defaults.providerId, defaults.model]);

  useEffect(() => {
    if (!job?.job_id || job.status !== 'running') return undefined;
    let active = true;
    let inFlight = false;
    const pollOnce = async () => {
      if (!active || inFlight) return;
      inFlight = true;
      try {
        const res = await client.getModuleImportJob(job.job_id);
        if (!active) return;
        const nextJob = res?.job || res;
        if (nextJob && typeof nextJob === 'object') {
          setJob(nextJob);
          setPollError('');
          if (nextJob.status === 'ready_for_review' || nextJob.status === 'installed') {
            setDraft(cloneDraft(nextJob.draft));
            setStep('review');
          }
        }
      } catch (err) {
        if (active) setPollError(errorMessage(err, '暂时未能刷新解析进度，稍后会自动重试。'));
      } finally {
        inFlight = false;
      }
    };
    const timer = setInterval(() => { void pollOnce(); }, 900);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [client, job?.job_id, job?.status]);

  const modelChoices = useMemoSafe(() => {
    const items = [
      { value: 'deepseek-chat', label: 'DeepSeek-Flash（deepseek-chat · 推荐）' },
      { value: 'deepseek-reasoner', label: 'DeepSeek Reasoner（deepseek-reasoner）' },
    ];
    for (const extra of roleModels) {
      if (!items.some(row => row.value === extra)) {
        items.push({ value: extra, label: `${extra}（已配置模型）` });
      }
    }
    return items;
  }, [roleModels]);

  const clearInspection = () => {
    inspectRequestRef.current += 1;
    setInspecting(false);
    setInspection(null);
    setExtractSelection({});
    setAssetSelection({});
  };

  const runInspect = async paths => {
    const cleanPaths = Array.isArray(paths) ? paths.map(p => String(p || '').trim()).filter(Boolean) : [];
    const reqId = ++inspectRequestRef.current;
    if (!cleanPaths.length) {
      setInspecting(false);
      setError('请先选择或填写 PDF / ZIP / 文件夹 / 文本路径。');
      return null;
    }
    if (typeof client?.inspectModuleSources !== 'function') {
      setInspecting(false);
      setError('当前客户端暂不支持预扫描文件清单，请直接点击「开始解析模组」。');
      return null;
    }
    setInspecting(true);
    setError('');
    setInspection(null);
    setExtractSelection({});
    setAssetSelection({});
    try {
      const res = await client.inspectModuleSources({ file_paths: cleanPaths });
      if (!mountedRef.current || reqId !== inspectRequestRef.current) return null;
      const data = res?.inspection || res;
      if (data && Array.isArray(data.entries)) {
        setInspection(data);
        const nextExtract = {};
        const nextAsset = {};
        for (const entry of data.entries) {
          if (entry?.entry_id) {
            nextExtract[entry.entry_id] = Boolean(entry.extract_text);
            nextAsset[entry.entry_id] = Boolean(entry.archive_asset);
          }
        }
        setExtractSelection(nextExtract);
        setAssetSelection(nextAsset);
        return data;
      }
      return null;
    } catch (err) {
      if (!mountedRef.current || reqId !== inspectRequestRef.current) return null;
      setError(errorMessage(err, '预扫描文件清单失败，请检查路径或压缩包格式。'));
      return null;
    } finally {
      if (mountedRef.current && reqId === inspectRequestRef.current) {
        setInspecting(false);
      }
    }
  };

  const handleFilePathChange = nextValue => {
    setFilePath(nextValue);
    clearInspection();
  };

  const handlePickedResult = async (picked, fallbackMode) => {
    if (picked?.unavailable) {
      setPickerNotice('当前环境未提供系统文件选择框，请直接在下方输入模组文件或文件夹完整路径。');
      return;
    }
    if (picked?.cancelled) return;
    if (picked && picked.ok === false) {
      setError(errorMessage(picked, '打开文件选择框失败，可手动输入完整文件路径。'));
      return;
    }
    const pickedPaths = Array.isArray(picked?.paths) && picked.paths.length > 0
      ? picked.paths.map(p => String(p || '').trim()).filter(Boolean)
      : (picked?.path ? [String(picked.path).trim()] : []);
    if (!pickedPaths.length) return;
    setFilePath(pickedPaths.join('\n'));
    clearInspection();
    const mode = picked?.mode || fallbackMode;
    if (shouldAutoInspect(pickedPaths, mode) && typeof client?.inspectModuleSources === 'function') {
      await runInspect(pickedPaths);
    }
  };

  const handleChooseFile = async () => {
    if (busy) return;
    const reqId = ++inspectRequestRef.current;
    setInspecting(false);
    setError('');
    setPickerNotice('');
    try {
      const picked = typeof client?.chooseModuleSourceFile === 'function'
        ? await client.chooseModuleSourceFile({ mode: 'files' })
        : { unavailable: true, cancelled: true };
      if (!mountedRef.current || reqId !== inspectRequestRef.current) return;
      await handlePickedResult(picked, 'files');
    } catch (err) {
      if (!mountedRef.current || reqId !== inspectRequestRef.current) return;
      setError(errorMessage(err, '打开文件选择框失败，可手动输入完整文件路径。'));
    }
  };

  const handleChooseDirectory = async () => {
    if (busy) return;
    const reqId = ++inspectRequestRef.current;
    setInspecting(false);
    setError('');
    setPickerNotice('');
    try {
      const picked = typeof client?.chooseModuleSourceDirectory === 'function'
        ? await client.chooseModuleSourceDirectory()
        : (typeof client?.chooseModuleSourceFile === 'function'
          ? await client.chooseModuleSourceFile({ mode: 'directory' })
          : { unavailable: true, cancelled: true });
      if (!mountedRef.current || reqId !== inspectRequestRef.current) return;
      await handlePickedResult(picked, 'directory');
    } catch (err) {
      if (!mountedRef.current || reqId !== inspectRequestRef.current) return;
      setError(errorMessage(err, '打开文件夹选择框失败，可手动输入完整文件夹路径。'));
    }
  };

  const handleInspectClick = async () => {
    if (busy) return;
    await runInspect(parseSourcePaths(filePath));
  };

  const handleProviderChange = nextId => {
    providerTouched.current = true;
    setProviderId(nextId);
    const selected = configuredProviders.find(row => row?.id === nextId);
    if (!modelTouched.current) {
      if (!selected || isDeepSeekProvider(selected) || selected.kind === 'fake') {
        setModel('deepseek-chat');
        setCustomModelMode(false);
      } else {
        const roles = settings?.roles && typeof settings.roles === 'object' ? settings.roles : {};
        const preferredOrder = ['module_import', 'director_probe', 'director_light', 'reading', 'director', 'beat'];
        const matchedRole = preferredOrder
          .map(name => roles[name])
          .concat(Object.values(roles))
          .find(role => role?.provider === selected.id && role?.model);
        const nextModel = matchedRole?.model || '';
        setModel(nextModel);
        setCustomModelMode(Boolean(nextModel) && !modelChoices.some(item => item.value === nextModel));
      }
    }
  };

  const handleStartImport = async () => {
    if (busy) return;
    inspectRequestRef.current += 1;
    setInspecting(false);
    const paths = parseSourcePaths(filePath);
    if (paths.length === 0) {
      setError('请先选择或填写 PDF / Markdown / TXT 模组文件路径。');
      return;
    }
    const entries = Array.isArray(inspection?.entries) ? inspection.entries : [];
    let extractEntryIds = null;
    let assetEntryIds = null;
    if (entries.length > 0) {
      extractEntryIds = entries
        .filter(entry => entry.can_extract_text && extractSelection[entry.entry_id])
        .map(entry => entry.entry_id);
      assetEntryIds = entries
        .filter(entry => entry.can_archive_asset && assetSelection[entry.entry_id])
        .map(entry => entry.entry_id);
      if (extractEntryIds.length === 0) {
        setError('请至少勾选一份用于解析正文的模组文档。');
        return;
      }
    }
    setBusy(true);
    setError('');
    setPollError('');
    setFeedback('');
    setInstalledModuleId('');
    setDirtyAfterInstall(false);
    setOverwrite(false);
    try {
      const payload = {
        ...(entries.length > 0 || paths.length > 1
          ? { file_paths: paths, ...(paths.length === 1 ? { file_path: paths[0] } : {}) }
          : { file_path: paths[0] }),
        ...(extractEntryIds !== null ? { extract_entry_ids: extractEntryIds, asset_entry_ids: assetEntryIds } : {}),
        ocr_mode: ocrMode,
        ...(providerId ? { provider_id: providerId } : {}),
        ...(model.trim() ? { model: model.trim() } : {}),
        ...(moduleIdHint.trim() ? { module_id_hint: moduleIdHint.trim() } : {}),
      };
      const res = await client.startModuleImport(payload);
      const nextJob = res?.job || res;
      setJob(nextJob);
      if (nextJob?.status === 'ready_for_review' || nextJob?.status === 'installed') {
        setDraft(cloneDraft(nextJob.draft));
        setStep('review');
      } else {
        setStep('progress');
      }
    } catch (err) {
      setError(errorMessage(err, '启动模组解析任务失败，请检查路径与模型配置。'));
    } finally {
      setBusy(false);
    }
  };

  const handleManualRefresh = async () => {
    if (busy || !job?.job_id) return;
    setBusy(true);
    setPollError('');
    try {
      const res = await client.getModuleImportJob(job.job_id);
      const nextJob = res?.job || res;
      if (nextJob && typeof nextJob === 'object') {
        setJob(nextJob);
        if (nextJob.status === 'ready_for_review' || nextJob.status === 'installed') {
          setDraft(cloneDraft(nextJob.draft));
          setStep('review');
        }
      }
    } catch (err) {
      setPollError(errorMessage(err, '刷新解析状态失败。'));
    } finally {
      setBusy(false);
    }
  };

  const updateManifest = (field, value) => {
    setDirtyAfterInstall(true);
    setDraft(old => {
      const base = cloneDraft(old);
      base.manifest[field] = value;
      return base;
    });
  };

  const updateManifestStart = (field, value) => {
    setDirtyAfterInstall(true);
    setDraft(old => {
      const base = cloneDraft(old);
      base.manifest.start[field] = value;
      if (field === 'location') base.map.start = value;
      return base;
    });
  };

  const updateLocation = (locId, field, value) => {
    setDirtyAfterInstall(true);
    setDraft(old => {
      const base = cloneDraft(old);
      const existing = base.map.locations[locId] && typeof base.map.locations[locId] === 'object'
        ? base.map.locations[locId] : {};
      base.map.locations[locId] = { ...existing, [field]: value };
      return base;
    });
  };

  const updateMonster = (monsterName, field, value) => {
    setDirtyAfterInstall(true);
    setDraft(old => {
      const base = cloneDraft(old);
      const existing = base.statblocks[monsterName] && typeof base.statblocks[monsterName] === 'object'
        ? base.statblocks[monsterName] : {};
      base.statblocks[monsterName] = { ...existing, [field]: value };
      return base;
    });
  };

  const updateMonsterAttack = (monsterName, field, value) => {
    setDirtyAfterInstall(true);
    setDraft(old => {
      const base = cloneDraft(old);
      const existing = base.statblocks[monsterName] && typeof base.statblocks[monsterName] === 'object'
        ? base.statblocks[monsterName] : {};
      const attack = existing.attack && typeof existing.attack === 'object' ? existing.attack : {};
      base.statblocks[monsterName] = { ...existing, attack: { ...attack, [field]: value } };
      return base;
    });
  };

  const toggleDraftAsset = (index, checked) => {
    setDirtyAfterInstall(true);
    setDraft(old => {
      const base = cloneDraft(old);
      if (!Array.isArray(base.assets) || !base.assets[index]) return base;
      base.assets[index] = { ...base.assets[index], included: Boolean(checked) };
      return base;
    });
  };

  const isStormwreckTarget = String(draft?.manifest?.id || '').trim().toLowerCase() === 'stormwreck';
  const stormwreckOverwriteBlocked = isStormwreckTarget && overwrite;

  const handlePreview = async () => {
    if (busy || !job?.job_id || !draft) return;
    if (stormwreckOverwriteBlocked) {
      setError('内置演示模组 stormwreck 受保护不可覆盖；不勾选覆盖时会自动改名为 stormwreck_imported，或请先修改模组代号');
      return;
    }
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      const normalized = normalizeDraftForSubmit(draft);
      const res = await client.previewModuleImportJob(job.job_id, normalized, { overwrite });
      const nextJob = res?.job || res;
      if (nextJob && typeof nextJob === 'object') {
        setJob(nextJob);
        if (nextJob.draft) setDraft(cloneDraft(nextJob.draft));
      }
      setFeedback('已重新校验并应用结构微调。');
    } catch (err) {
      setError(errorMessage(err, '重新校验微调失败，请核对填写内容。'));
    } finally {
      setBusy(false);
    }
  };

  const handleInstall = async startImmediately => {
    if (busy || !job?.job_id || !draft) return;
    if (stormwreckOverwriteBlocked) {
      setError('内置演示模组 stormwreck 受保护不可覆盖；不勾选覆盖时会自动改名为 stormwreck_imported，或请先修改模组代号');
      return;
    }
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      const normalized = normalizeDraftForSubmit(draft);
      const res = await client.installModuleImportJob(job.job_id, { draft: normalized, overwrite });
      const nextJob = res?.job;
      if (nextJob && typeof nextJob === 'object') {
        setJob(nextJob);
        if (nextJob.draft) setDraft(cloneDraft(nextJob.draft));
      }
      const installedId = res?.module_id || nextJob?.installed_module_id || normalized.manifest.id;
      setInstalledModuleId(installedId);
      setDirtyAfterInstall(false);
      onInstalled?.(installedId, res);
      if (startImmediately) {
        const started = await client.createGame({ module_id: installedId });
        if (started !== false) {
          notify?.(`已安装「${normalized.manifest.name_zh || installedId}」并开启新游戏。`);
          onStarted?.(installedId);
          onClose?.();
          return;
        }
        setFeedback(`模组「${installedId}」已安装到模组库，但开启新游戏未完成，请在下方重试。`);
      } else {
        notify?.(`已安装模组「${normalized.manifest.name_zh || installedId}」。`);
        setFeedback(`模组已成功安装到模组库（代号：${installedId}）。`);
      }
    } catch (err) {
      setError(errorMessage(err, '安装模组包失败，请检查模组代号是否冲突或校验错误。'));
    } finally {
      setBusy(false);
    }
  };

  const handleStartNewGame = async targetModuleId => {
    if (busy || !targetModuleId) return;
    setBusy(true);
    setError('');
    try {
      const started = await client.createGame({ module_id: targetModuleId });
      if (started !== false) {
        notify?.(`已用模组「${targetModuleId}」开启新游戏。`);
        onStarted?.(targetModuleId);
        onClose?.();
      }
    } catch (err) {
      setError(errorMessage(err, '开启新游戏失败。'));
    } finally {
      setBusy(false);
    }
  };

  const sourcePaths = useMemoSafe(() => parseSourcePaths(filePath), [filePath]);
  const inspectionEntries = Array.isArray(inspection?.entries) ? inspection.entries : [];
  const extractCount = inspectionEntries.filter(entry => entry.can_extract_text && extractSelection[entry.entry_id]).length;
  const assetCount = inspectionEntries.filter(entry => entry.can_archive_asset && assetSelection[entry.entry_id]).length;
  const skippedCount = inspectionEntries.length - inspectionEntries.filter(
    entry => (entry.can_extract_text && extractSelection[entry.entry_id]) || (entry.can_archive_asset && assetSelection[entry.entry_id]),
  ).length;
  const draftAssets = Array.isArray(draft?.assets) ? draft.assets : [];

  const locationEntries = Object.entries(draft?.map?.locations || {});
  const monsterEntries = Object.entries(draft?.statblocks || {}).filter(
    ([key, value]) => !key.startsWith('_') && value && typeof value === 'object',
  );
  const combinedWarnings = [...new Set([
    ...(Array.isArray(job?.warnings) ? job.warnings : []),
    ...(Array.isArray(job?.validation?.warnings) ? job.validation.warnings : []),
  ].filter(Boolean))];
  const validationErrors = Array.isArray(job?.validation?.errors) ? job.validation.errors : [];
  const gmNotesList = formatGmNotes(draft?.gm_notes);
  const worldbookCount = draft?.worldbook_entry_count ?? job?.draft?.worldbook_entry_count ?? 0;

  return (
    <div className="character-panel module-import-wizard">
      <nav className="panel-tabs" aria-label="模组导入步骤">
        <button type="button" aria-pressed={step === 'source'} disabled={busy} onClick={() => setStep('source')}>1. 选择来源与模型</button>
        <button type="button" aria-pressed={step === 'progress'} disabled={busy || !job} onClick={() => job && setStep('progress')}>2. 解析与 OCR 进度</button>
        <button type="button" aria-pressed={step === 'review'} disabled={busy || !draft} onClick={() => draft && setStep('review')}>3. 中文校对与安装</button>
      </nav>

      {error && <p className="field-error" role="alert">{error}</p>}

      {step === 'source' && (
        <div className="character-form">
          <section className="form-section">
            <h3>选择模组原文文档或资源包</h3>
            <p className="muted">支持 D&amp;D 模组 PDF（含双栏排版）、.zip 资源包、整个模组文件夹、Markdown 与纯文本文件；可选中文字直接由内置 PyMuPDF 提取，纯扫描页或乱码页仅在本地已安装 <code>rapidocr-onnxruntime</code> 时执行离线识别，绝不上传 PDF 页面图片。</p>
            <div className="row wrap">
              <button type="button" className="button" disabled={busy} onClick={() => void handleChooseFile()}>
                选择 PDF / ZIP / 文本（可多选）
              </button>
              <button type="button" className="button" disabled={busy} onClick={() => void handleChooseDirectory()}>
                选择模组文件夹
              </button>
              <button type="button" className="button" disabled={busy || sourcePaths.length === 0} onClick={() => void handleInspectClick()}>
                {inspecting ? '正在扫描清单…' : '预扫描文件清单'}
              </button>
            </div>
            <span className="field-note">支持 .pdf / .zip / 文件夹 / .md / .markdown / .txt / .png / .jpg / .webp</span>
            {pickerNotice && <p className="notice">{pickerNotice}</p>}
            <label className="character-field">
              <span>模组文件路径（可换行填写多个文件或文件夹路径）</span>
              <textarea
                rows={2}
                aria-label="模组文件路径"
                value={filePath}
                disabled={busy}
                onChange={event => handleFilePathChange(event.target.value)}
                placeholder={'例如 D:\\Modules\\Sunless_Citadel.pdf\n或整包 .zip / 文件夹 / 多行路径'}
              />
            </label>

            {inspectionEntries.length > 0 && (
              <div className="form-section" aria-label="模组资产分拣清单">
                <div className="row between wrap">
                  <h4>模组资产分拣清单</h4>
                  <small className="muted">
                    {inspection?.bundle_title_hint ? `书名线索：${inspection.bundle_title_hint} · ` : ''}
                    将合并解析 {extractCount} 份正文文档 · 归档 {assetCount} 份至 assets/ · 自动跳过 {skippedCount} 份
                  </small>
                </div>
                {Array.isArray(inspection?.warnings) && inspection.warnings.length > 0 && (
                  <div className="notice">
                    <strong>分拣提示</strong>
                    <ul>
                      {inspection.warnings.map((item, idx) => <li key={idx}>{item}</li>)}
                    </ul>
                  </div>
                )}
                <div className="character-list">
                  {inspectionEntries.map(entry => {
                    const extractOn = Boolean(entry.can_extract_text && extractSelection[entry.entry_id]);
                    const assetOn = Boolean(entry.can_archive_asset && assetSelection[entry.entry_id]);
                    const metaParts = [
                      entry.rel_source && entry.rel_source !== entry.name ? entry.rel_source : '',
                      entry.page_count != null ? `${entry.page_count} 页` : '',
                      entry.size_bytes != null ? formatBytes(entry.size_bytes) : '',
                    ].filter(Boolean);
                    return (
                      <article className="character-card" key={entry.entry_id}>
                        <div>
                          <div className="row between wrap">
                            <strong>{entry.name}</strong>
                            <span className={`status-pill ${extractOn || assetOn ? 'ready' : 'muted-pill'}`}>
                              {entry.role_label || entry.role || '未知'}
                            </span>
                          </div>
                          {metaParts.length > 0 && <small className="muted">{metaParts.join(' · ')}</small>}
                          {entry.reason && <p className="field-note">{entry.reason}</p>}
                          <div className="row wrap">
                            <label className="setup-check">
                              <input
                                type="checkbox"
                                aria-label={`解析正文 · ${entry.name}`}
                                checked={extractOn}
                                disabled={busy || inspecting || !entry.can_extract_text}
                                onChange={event => setExtractSelection(old => ({
                                  ...old,
                                  [entry.entry_id]: event.target.checked,
                                }))}
                              />
                              <span>解析正文</span>
                            </label>
                            <label className="setup-check">
                              <input
                                type="checkbox"
                                aria-label={`归档至 assets/ · ${entry.name}`}
                                checked={assetOn}
                                disabled={busy || inspecting || !entry.can_archive_asset}
                                onChange={event => setAssetSelection(old => ({
                                  ...old,
                                  [entry.entry_id]: event.target.checked,
                                }))}
                              />
                              <span>归档至 assets/</span>
                            </label>
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              </div>
            )}
          </section>

          <section className="form-section">
            <h3>解析模型与识别参数</h3>
            <div className="form-grid">
              <label className="character-field">
                <span>模型服务提供方</span>
                <select
                  aria-label="解析模型服务"
                  value={providerId}
                  disabled={busy}
                  onChange={event => handleProviderChange(event.target.value)}
                >
                  {configuredProviders.map(provider => (
                    <option key={provider.id} value={provider.id}>{providerDisplayLabel(provider)}</option>
                  ))}
                  <option value="">自动匹配默认可用服务（推荐 DeepSeek-Flash）</option>
                </select>
              </label>

              <label className="character-field">
                <span>解析模型</span>
                <select
                  aria-label="解析模型"
                  value={customModelMode ? '__custom__' : (model === '' || modelChoices.some(item => item.value === model) ? model : '__custom__')}
                  disabled={busy}
                  onChange={event => {
                    modelTouched.current = true;
                    const value = event.target.value;
                    if (value === '__custom__') {
                      setCustomModelMode(true);
                    } else {
                      setCustomModelMode(false);
                      setModel(value);
                    }
                  }}
                >
                  {modelChoices.map(item => (
                    <option key={item.value} value={item.value}>{item.label}</option>
                  ))}
                  <option value="">沿用服务默认模型</option>
                  <option value="__custom__">自定义模型名称…</option>
                </select>
              </label>

              {(customModelMode || (model && !modelChoices.some(item => item.value === model))) && (
                <label className="character-field">
                  <span>自定义模型名称</span>
                  <input
                    type="text"
                    aria-label="自定义模型名称"
                    value={model}
                    disabled={busy}
                    onChange={event => {
                      modelTouched.current = true;
                      setModel(event.target.value);
                    }}
                    placeholder="例如 deepseek-chat"
                  />
                </label>
              )}

              <label className="character-field">
                <span>扫描件 OCR 模式</span>
                <select
                  aria-label="扫描件 OCR 模式"
                  value={ocrMode}
                  disabled={busy}
                  onChange={event => setOcrMode(event.target.value)}
                >
                  <option value="auto">自动检测（auto · 推荐，文字 PDF 用内置 PyMuPDF，扫描/乱码页仅用本地离线 OCR）</option>
                  <option value="force">强制全部启用本地离线 OCR（force · 需本机已安装 rapidocr-onnxruntime，不上传图片）</option>
                  <option value="off">关闭 OCR（off · 仅用内置 PyMuPDF 提取可选中文本）</option>
                </select>
              </label>

              <label className="character-field">
                <span>模组代号（选填）</span>
                <input
                  type="text"
                  aria-label="模组代号（选填）"
                  value={moduleIdHint}
                  disabled={busy}
                  onChange={event => setModuleIdHint(event.target.value)}
                  placeholder="留空则自动生成，如 sunless_citadel"
                />
              </label>
            </div>
            <p className="field-note">
              推荐选用 DeepSeek-Flash（<code>deepseek-chat</code>）执行三轮结构化提取，耗时短且成本低。
              {configuredProviders.length === 0 && typeof onOpenSettings === 'function' && (
                <> 尚未在设置中保存服务？<button type="button" className="text-button" onClick={onOpenSettings}>前往模型设置</button></>
              )}
            </p>
          </section>

          <div className="dialog-actions wrap">
            {typeof onClose === 'function' && (
              <button type="button" className="button" disabled={busy} onClick={onClose}>取消</button>
            )}
            <button type="button" className="button primary" disabled={busy} onClick={() => void handleStartImport()}>
              {busy ? '正在启动解析…' : '开始解析模组'}
            </button>
          </div>
        </div>
      )}

      {step === 'progress' && job && (
        <div className="character-form">
          <section className="form-section" aria-live="polite">
            <h3>{job.status === 'failed' ? '模组解析中断' : '正在解析模组'}</h3>
            <p>
              <strong>来源文件：</strong>{job.source_name || filePath}
              {job.page_count != null ? ` · 共 ${job.page_count} 页` : ''}
            </p>
            <p>
              <strong>当前阶段：</strong>{STAGE_LABELS[job.stage] || job.stage || '准备中'}
            </p>
            <p>
              <strong>阶段进度：</strong>{job.progress?.done ?? 0} / {job.progress?.total ?? 0}
            </p>
            <progress value={job.progress?.done ?? 0} max={Math.max(1, job.progress?.total ?? 1)} />

            {Array.isArray(job.ocr_pages) && job.ocr_pages.length > 0 && (
              <p className="field-note">已对扫描或乱码页启用离线 OCR：第 {job.ocr_pages.join('、')} 页</p>
            )}

            {combinedWarnings.length > 0 && (
              <div className="notice">
                <strong>提取提示</strong>
                <ul>
                  {combinedWarnings.map((item, idx) => <li key={idx}>{item}</li>)}
                </ul>
              </div>
            )}

            {pollError && <p className="field-note">{pollError}</p>}

            {job.status === 'failed' && (
              <div className="notice error-message" role="alert">
                <strong>解析失败：</strong>{job.error || '未能完成模组解析，请检查文件或模型配置后重试。'}
              </div>
            )}
          </section>

          <div className="dialog-actions wrap">
            <button type="button" className="button" disabled={busy} onClick={() => setStep('source')}>
              返回修改设置
            </button>
            {job.status === 'running' && (
              <button type="button" className="button" disabled={busy} onClick={() => void handleManualRefresh()}>
                刷新进度
              </button>
            )}
            {job.status === 'failed' && (
              <button type="button" className="button primary" disabled={busy} onClick={() => void handleStartImport()}>
                重新尝试解析
              </button>
            )}
            {typeof onClose === 'function' && (
              <button type="button" className="button" onClick={onClose}>关闭</button>
            )}
          </div>
        </div>
      )}

      {step === 'review' && draft && (
        <div className="character-form">
          <section className="form-section">
            <div className="row between wrap">
              <h3>模组概览与世界书隔离</h3>
              <span className="status-pill ready">
                {job?.validation?.ok === false ? '待修正校验问题' : '结构校验通过'}
              </span>
            </div>
            <p className="notice">
              GM 秘密、陷阱 DC、伏兵人数与幕后真相已单独存放在世界书与幕后笔记中（共 {worldbookCount} 条世界书词条），不会提前泄露给玩家；下方地点描述仅填写玩家可见内容。
            </p>
            {Array.isArray(job?.ocr_pages) && job.ocr_pages.length > 0 && (
              <p className="field-note">离线 OCR 已处理页码：第 {job.ocr_pages.join('、')} 页</p>
            )}
            {validationErrors.length > 0 && (
              <div className="notice error-message" role="alert">
                <strong>仍有以下校验项需调整：</strong>
                <ul>
                  {validationErrors.map((item, idx) => <li key={idx}>{item}</li>)}
                </ul>
              </div>
            )}
            {combinedWarnings.length > 0 && (
              <div className="notice">
                <strong>补充提示（{combinedWarnings.length} 条）</strong>
                <ul>
                  {combinedWarnings.map((item, idx) => <li key={idx}>{item}</li>)}
                </ul>
              </div>
            )}

            <div className="form-grid">
              <label className="character-field">
                <span>模组中文名</span>
                <input
                  type="text"
                  aria-label="模组中文名"
                  value={draft.manifest?.name_zh || ''}
                  disabled={busy}
                  onChange={event => updateManifest('name_zh', event.target.value)}
                />
              </label>

              <label className="character-field">
                <span>模组代号（英文小写 / 下划线）</span>
                <input
                  type="text"
                  aria-label="模组代号"
                  value={draft.manifest?.id || ''}
                  disabled={busy}
                  onChange={event => updateManifest('id', event.target.value)}
                />
              </label>

              <label className="character-field">
                <span>建议等级范围</span>
                <input
                  type="text"
                  aria-label="建议等级"
                  value={draft.manifest?.level_range || ''}
                  disabled={busy}
                  onChange={event => updateManifest('level_range', event.target.value)}
                />
              </label>

              <label className="character-field">
                <span>起始地点</span>
                <select
                  aria-label="起始地点"
                  value={draft.manifest?.start?.location || ''}
                  disabled={busy}
                  onChange={event => updateManifestStart('location', event.target.value)}
                >
                  {locationEntries.map(([locId, loc]) => (
                    <option key={locId} value={locId}>{loc?.name || locId} ({locId})</option>
                  ))}
                  {draft.manifest?.start?.location && !locationEntries.some(([id]) => id === draft.manifest.start.location) && (
                    <option value={draft.manifest.start.location}>{draft.manifest.start.location}</option>
                  )}
                </select>
              </label>

              <label className="character-field" style={{ gridColumn: '1 / -1' }}>
                <span>起始目标</span>
                <input
                  type="text"
                  aria-label="起始目标"
                  value={draft.manifest?.start?.objective || ''}
                  disabled={busy}
                  onChange={event => updateManifestStart('objective', event.target.value)}
                />
              </label>
            </div>
          </section>

          <section className="form-section">
            <h3>地点与玩家可见描述（{locationEntries.length} 处）</h3>
            <p className="field-note">每处仅保留对玩家安全公开的感官环境；秘密通道、陷阱 DC 与伏兵实情保留在世界书，不在开场直白剧透。</p>
            {locationEntries.length === 0 ? (
              <p className="muted">暂未提取到地点条目。</p>
            ) : (
              <div className="character-list">
                {locationEntries.map(([locId, loc]) => {
                  const encounterSummary = formatEncounterSummary(draft.encounters?.[locId]);
                  const exitsText = Array.isArray(loc?.exits) && loc.exits.length
                    ? loc.exits.map(id => draft.map.locations[id]?.name || id).join('、')
                    : '暂无邻接出口';
                  return (
                    <article className="character-card" key={locId}>
                      <div>
                        <div className="row between wrap">
                          <strong>{loc?.name || locId}</strong>
                          <small className="muted">地点代号：{locId} · 相邻：{exitsText}</small>
                        </div>
                        <div className="form-grid">
                          <label className="character-field">
                            <span>地点名称</span>
                            <input
                              type="text"
                              aria-label={`地点名称 · ${locId}`}
                              value={loc?.name || ''}
                              disabled={busy}
                              onChange={event => updateLocation(locId, 'name', event.target.value)}
                            />
                          </label>
                          <label className="character-field" style={{ gridColumn: '1 / -1' }}>
                            <span>玩家可见描述（防剧透）</span>
                            <textarea
                              aria-label={`玩家可见描述 · ${locId}`}
                              value={loc?.desc || ''}
                              disabled={busy}
                              onChange={event => updateLocation(locId, 'desc', event.target.value)}
                            />
                          </label>
                        </div>
                        {encounterSummary && (
                          <p className="field-note">名册在场实体：{encounterSummary}</p>
                        )}
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </section>

          <section className="form-section">
            <h3>敌对怪物与战斗数值（{monsterEntries.length} 种）</h3>
            {monsterEntries.length === 0 ? (
              <p className="muted">本模组暂未包含需入战的怪物数据。</p>
            ) : (
              <div className="character-list">
                {monsterEntries.map(([monsterName, sb]) => (
                  <article className="character-card" key={monsterName}>
                    <div>
                      <div className="row between wrap">
                        <strong>{monsterName}</strong>
                        <small className="muted">
                          {sb.cr ? `挑战等级 CR ${sb.cr}` : ''}
                          {sb.attack?.name ? ` · 攻击方式：${sb.attack.name}` : ''}
                        </small>
                      </div>
                      <div className="form-grid">
                        <label className="character-field">
                          <span>生命值 (HP)</span>
                          <input
                            type="number"
                            min="1"
                            aria-label={`生命值 · ${monsterName}`}
                            value={sb.hp ?? ''}
                            disabled={busy}
                            onChange={event => updateMonster(monsterName, 'hp', event.target.value)}
                          />
                        </label>
                        <label className="character-field">
                          <span>护甲等级 (AC)</span>
                          <input
                            type="number"
                            min="1"
                            aria-label={`护甲等级 · ${monsterName}`}
                            value={sb.ac ?? ''}
                            disabled={busy}
                            onChange={event => updateMonster(monsterName, 'ac', event.target.value)}
                          />
                        </label>
                        <label className="character-field">
                          <span>命中加值</span>
                          <input
                            type="number"
                            aria-label={`命中加值 · ${monsterName}`}
                            value={sb.attack?.bonus ?? ''}
                            disabled={busy}
                            onChange={event => updateMonsterAttack(monsterName, 'bonus', event.target.value)}
                          />
                        </label>
                        <label className="character-field">
                          <span>伤害骰</span>
                          <input
                            type="text"
                            aria-label={`伤害骰 · ${monsterName}`}
                            value={sb.attack?.weapon ?? ''}
                            disabled={busy}
                            onChange={event => updateMonsterAttack(monsterName, 'weapon', event.target.value)}
                          />
                        </label>
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>

          {draftAssets.length > 0 && (
            <section className="form-section">
              <h3>{`随包归档附件（packs/${draft.manifest?.id || '<id>'}/assets/）`}</h3>
              <p className="field-note">勾选后会随模组包一并写入 <code>assets/</code> 目录并登记到世界书目录；纯图地图与讲义不会塞入模型正文上下文。</p>
              <div className="character-list">
                {draftAssets.map((asset, idx) => (
                  <label className="setup-check" key={`${asset.rel_path || asset.name || idx}-${idx}`}>
                    <input
                      type="checkbox"
                      aria-label={`随包归档附件 · ${asset.name || asset.rel_path || idx}`}
                      checked={asset.included !== false}
                      disabled={busy}
                      onChange={event => toggleDraftAsset(idx, event.target.checked)}
                    />
                    <span>
                      <strong>{asset.name || asset.rel_path}</strong>
                      {asset.role_label ? `（${asset.role_label}）` : ''}
                      {asset.rel_path ? ` · ${asset.rel_path}` : ''}
                      {asset.size_bytes != null ? ` · ${formatBytes(asset.size_bytes)}` : ''}
                    </span>
                  </label>
                ))}
              </div>
            </section>
          )}

          {gmNotesList.length > 0 && (
            <details className="notice">
              <summary>查看提取到的 GM 幕后笔记（已隔离保存在世界书，共 {gmNotesList.length} 条）</summary>
              <ul>
                {gmNotesList.map((note, idx) => <li key={idx}>{note}</li>)}
              </ul>
            </details>
          )}

          {feedback && <p className="setup-message" role="status">{feedback}</p>}

          <label className="setup-check">
            <input
              type="checkbox"
              aria-label="覆盖同名模组"
              checked={overwrite}
              disabled={busy}
              onChange={event => setOverwrite(event.target.checked)}
            />
            <span>若同名模组代号已存在，覆盖原有模组包</span>
          </label>

          {stormwreckOverwriteBlocked && (
            <p className="field-error" role="alert">
              内置演示模组 stormwreck 受保护不可覆盖；不勾选覆盖时会自动改名为 stormwreck_imported，或请先修改模组代号
            </p>
          )}

          <div className="dialog-actions wrap">
            <button type="button" className="button" disabled={busy} onClick={() => setStep('source')}>
              返回重选文件
            </button>
            <button type="button" className="button" disabled={busy || stormwreckOverwriteBlocked} onClick={() => void handlePreview()}>
              重新校验微调
            </button>
            <button type="button" className="button" disabled={busy || stormwreckOverwriteBlocked} onClick={() => void handleInstall(false)}>
              安装到模组库
            </button>
            {installedModuleId && !dirtyAfterInstall ? (
              <button type="button" className="button primary" disabled={busy} onClick={() => void handleStartNewGame(installedModuleId)}>
                已安装 · 立即开启新游戏
              </button>
            ) : (
              <button type="button" className="button primary" disabled={busy || stormwreckOverwriteBlocked} onClick={() => void handleInstall(true)}>
                安装并立即开启新游戏
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
