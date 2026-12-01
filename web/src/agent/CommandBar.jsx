import React, { useState, useRef, useEffect, useCallback } from 'react';

const SUGGESTIONS = [
  '持仓分析',
  '解读个股信号',
  '看看今天A股实时行情',
  '我的风险敞口',
];

function FlatIcon({ name, size = 18 }) {
  const paths = {
    mic: <><rect x="7" y="3" width="6" height="10" rx="3" /><path d="M4.5 10.5a5.5 5.5 0 0 0 11 0M10 16v3M7.5 19h5" /></>,
    send: <><path d="m3 3 18 7-18 7 3.5-7L3 3Z" /><path d="M6.5 10h14" /></>,
  };
  return <svg className="flat-icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}

function isLocalBaseUrl(url) {
  return /127\.0\.0\.1|localhost|\[::1\]/i.test(String(url || ''));
}

/** 已保存且可调用：有 Key，或本地无 Key 端点（Ollama）。 */
function isUsableProvider(provider) {
  return Boolean(provider?.hasKey || isLocalBaseUrl(provider?.baseUrl));
}

function buildModelOptions(providers) {
  return providers.flatMap((provider) => {
    const name = provider.name || provider.id;
    const rows = [];
    const fast = String(provider.modelFast || '').trim();
    const deep = String(provider.modelDeep || '').trim();
    if (fast) {
      rows.push({
        providerId: provider.id,
        model: fast,
        role: 'fast',
        label: deep && deep !== fast ? `${name} · ${fast}（快）` : `${name} · ${fast}`,
      });
    }
    if (deep && deep !== fast) {
      rows.push({
        providerId: provider.id,
        model: deep,
        role: 'deep',
        label: `${name} · ${deep}（深）`,
      });
    }
    return rows;
  });
}

function pickDefaultSelection(providers, quickThink, deepThink, current = {}) {
  const usable = providers.filter(isUsableProvider);
  if (!usable.length) return { providerId: '', model: '' };

  const byId = Object.fromEntries(usable.map((p) => [p.id, p]));
  if (current.providerId && byId[current.providerId]) {
    const provider = byId[current.providerId];
    const models = [provider.modelFast, provider.modelDeep].filter(Boolean);
    if (!current.model || models.includes(current.model)) {
      return {
        providerId: provider.id,
        model: current.model || provider.modelFast || provider.modelDeep || '',
      };
    }
  }

  const preferredId = (quickThink && byId[quickThink] && quickThink)
    || (deepThink && byId[deepThink] && deepThink)
    || usable[0].id;
  const preferred = byId[preferredId] || usable[0];
  const preferDeep = preferredId === deepThink && preferredId !== quickThink;
  return {
    providerId: preferred.id,
    model: (preferDeep ? preferred.modelDeep : preferred.modelFast)
      || preferred.modelFast
      || preferred.modelDeep
      || '',
  };
}

/**
 * 底栏 —— 桌面版对话输入区。
 * 快捷芯片 + 附件/语音/模型 + 发送，始终贴在主列底部。
 */
export default function CommandBar({
  onAsk, onAbort, running, consoleOpen, onToggleConsole,
  images = [], onPickImages, onClearImages, llmConfigured = null, onLlmMissing,
  providersVersion = 0,
}) {
  const [text, setText] = useState('');
  const [listening, setListening] = useState(false);
  const [voiceHint, setVoiceHint] = useState('');
  const inputRef = useRef(null);
  const recogRef = useRef(null);
  const fileRef = useRef(null);
  const [providers, setProviders] = useState([]);
  const [modelSelection, setModelSelection] = useState(() => {
    try { return JSON.parse(localStorage.getItem('lumavest.modelSelection')) || {}; } catch { return {}; }
  });

  const persistSelection = useCallback((next) => {
    setModelSelection(next);
    try { localStorage.setItem('lumavest.modelSelection', JSON.stringify(next)); } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/llm/providers?_=${Date.now()}`, { cache: 'no-store', signal: controller.signal })
      .then((r) => r.json())
      .then((d) => {
        const list = d.providers || [];
        setProviders(list);
        setModelSelection((current) => {
          const next = pickDefaultSelection(list, d.quickThink || '', d.deepThink || '', current);
          try { localStorage.setItem('lumavest.modelSelection', JSON.stringify(next)); } catch { /* ignore */ }
          return next;
        });
      })
      .catch((error) => {
        if (error?.name !== 'AbortError') setProviders([]);
      });
    return () => controller.abort();
  }, [providersVersion, llmConfigured]);

  const configuredProviders = providers.filter(isUsableProvider);
  const modelOptions = buildModelOptions(configuredProviders);
  const activeProvider = configuredProviders.find((p) => p.id === modelSelection.providerId);
  const activeModel = modelSelection.model
    || activeProvider?.modelFast
    || activeProvider?.modelDeep
    || '';
  const selectValue = modelOptions.some((o) => o.providerId === modelSelection.providerId && o.model === activeModel)
    ? `${modelSelection.providerId}::${activeModel}`
    : (modelOptions[0] ? `${modelOptions[0].providerId}::${modelOptions[0].model}` : '');

  const selectModel = (providerId, model = '') => {
    persistSelection({ providerId, model });
  };

  useEffect(() => {
    const onKey = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // 语音识别不是所有浏览器都有，没有就把按钮藏掉而不是给个点了没反应的假按钮
  const [speechReady] = useState(
    () => typeof window !== 'undefined'
      && Boolean(window.SpeechRecognition || window.webkitSpeechRecognition)
  );

  // textarea 随内容长高（上限由 CSS max-height 控制，超出后内部滚动）
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 140)}px`;
  }, [text]);

  const submit = () => {
    const q = text.trim();
    if (!q || running) return;
    if (llmConfigured === false) {
      onLlmMissing?.();
      return;
    }
    onAsk(q, { providerId: modelSelection.providerId, model: activeModel });
    setText('');
  };

  const toggleVoice = () => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) return;
    if (listening) {
      recogRef.current?.stop();
      setListening(false);
      return;
    }
    setVoiceHint('');
    const recog = new SR();
    recog.lang = 'zh-CN';
    recog.interimResults = true;
    recog.onresult = (e) => {
      let out = '';
      for (let i = 0; i < e.results.length; i += 1) out += e.results[i][0].transcript;
      setText(out);
    };
    recog.onerror = () => {
      setVoiceHint('语音识别不可用，请直接输入');
      setListening(false);
    };
    recog.onend = () => setListening(false);
    recogRef.current = recog;
    try {
      recog.start();
      setListening(true);
    } catch {
      setVoiceHint('语音启动失败，请直接输入');
    }
  };

  return (
    <div className="cmdbar">
      <div className="cmdbar-inner">
        <div className="cmdbar-chips">
          {SUGGESTIONS.map((s) => (
            <button
              key={s}
              type="button"
              className="chip"
              onClick={() => {
                if (running) return;
                if (llmConfigured === false) {
                  onLlmMissing?.();
                  return;
                }
                onAsk(s, { providerId: modelSelection.providerId, model: activeModel });
              }}
              disabled={running}
            >
              {s}
            </button>
          ))}
        </div>

        <div className={`cmdbar-row ${running ? 'is-running' : ''} ${listening ? 'is-listening' : ''}`}>
          {onPickImages && (
            <>
              <button
                type="button"
                className="cmdbar-icon"
                onClick={() => fileRef.current?.click()}
                title="添加持仓截图"
                aria-label="添加持仓截图"
                disabled={running}
              >
                ＋
              </button>
              <input
                ref={fileRef}
                type="file"
                accept="image/png,image/jpeg,image/gif,image/webp"
                multiple
                hidden
                onChange={(e) => {
                  const files = [...e.target.files];
                  e.target.value = '';
                  if (files.length) onPickImages(files);
                }}
              />
            </>
          )}

          {images.length > 0 && (
            <span className="cmdbar-badge" title="已附加图片">
              {images.length} 图
              {onClearImages && (
                <button type="button" onClick={onClearImages} aria-label="移除附件">×</button>
              )}
            </span>
          )}

          <textarea
            ref={inputRef}
            className="cmdbar-input"
            rows={1}
            value={text}
            placeholder={running ? '处理中…' : '输入问题，或按住麦克风说话…'}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
            disabled={running}
          />

          {speechReady && (
            <button
              type="button"
              className={`cmdbar-icon ${listening ? 'is-on' : ''}`}
              onClick={toggleVoice}
              title="语音输入"
              aria-label="语音输入"
              disabled={running}
            >
              {listening ? <span className="cmdbar-rec-dot" /> : <FlatIcon name="mic" size={17} />}
            </button>
          )}

          {modelOptions.length > 0 ? (
            <div className="cmdbar-model-wrap">
              <span className="cmdbar-model-status" aria-hidden="true" />
              <select
                className="cmdbar-model"
                value={selectValue}
                onChange={(e) => {
                  const [providerId, ...rest] = e.target.value.split('::');
                  selectModel(providerId, rest.join('::'));
                }}
                disabled={running}
                aria-label="本轮使用的模型"
                title="选项来自设置中心已保存的模型源（含该源配置的快/深模型名）。"
              >
                {modelOptions.map((option) => (
                  <option
                    key={`${option.providerId}::${option.model}::${option.role}`}
                    value={`${option.providerId}::${option.model}`}
                  >
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          ) : (
            <button
              type="button"
              className="cmdbar-model-wrap cmdbar-model-empty"
              onClick={() => onLlmMissing?.()}
              title="还没有已保存的模型源"
            >
              配置模型
            </button>
          )}

          {running ? (
            <button type="button" className="cmdbar-go is-stop" onClick={onAbort}>停止</button>
          ) : (
            <button type="button" className="cmdbar-go" onClick={submit} disabled={!text.trim()}>
              <span className="cmdbar-go-text">发送</span>
              <FlatIcon name="send" size={16} />
            </button>
          )}

          <button
            type="button"
            className={`cmdbar-icon cmdbar-console ${consoleOpen ? 'is-on' : ''}`}
            onClick={onToggleConsole}
            title="思想流"
            aria-label="切换思想流"
          >
            ⌘
          </button>
        </div>

        {voiceHint && <p className="cmdbar-hint" role="status">{voiceHint}</p>}
        <p className="cmdbar-disclaimer">部分内容由 AI 生成，不构成投资建议。数据仅保存在本地。</p>
      </div>
    </div>
  );
}
