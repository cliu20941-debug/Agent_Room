// Agent_Room · Universal Web AI Local Tool Bridge (v2.1.0 Content Script)
// Zero API reverse-proxy, zero Cookie extraction: interacts strictly with the live DOM.
// Shadow DOM isolated UI + CodeMirror/Pre/Code extractor + Textarea/ContentEditable composer.

(function () {
  if (window.__AGENT_ROOM_DS_BRIDGE__) return;
  window.__AGENT_ROOM_DS_BRIDGE__ = true;

  const BRIDGE_BASE = 'http://127.0.0.1:8766';
  const ROOM_BASE = 'http://127.0.0.1:8765';
  const READ_ONLY_TOOLS = new Set(['list_dir', 'read_file', 'search_files', 'find_files', 'room_read']);
  const KNOWN_TOOLS = new Set(['list_dir', 'read_file', 'search_files', 'find_files', 'write_file', 'edit_file', 'run_command', 'room_read', 'room_speak']);
  const TEMPLATE_PLACEHOLDERS = new Set(['文件名', '关键词或文件名通配符', '完整内容', '原文本', '新文本', '命令', '消息']);
  const MAX_AUTO_STEPS = 8;
  const STABLE_MS = 2000;
  const SEND_DELAY_MS = 1600;

  // ===== Multi-Platform Site Profile Detection =====
  const SITE_PROFILES = [
    {
      id: 'deepseek',
      label: 'DeepSeek',
      defaultBotName: 'DeepSeek',
      match: (h) => h.includes('deepseek.com'),
      inputSelectors: ['textarea#chat-input', 'textarea[placeholder*="DeepSeek"]', 'textarea'],
      sendSelectors: ['div[role="button"][aria-disabled="false"]:has(svg)', 'button[type="submit"]'],
      preferEnterFirst: true,
      useRectStopCheck: true,
    },
    {
      id: 'yuanbao',
      label: '腾讯元宝',
      defaultBotName: '元宝',
      match: (h) => h.includes('yuanbao.tencent.com'),
      inputSelectors: [
        '.ql-editor[contenteditable="true"]',
        'div[contenteditable="true"][class*="editor"]',
        'div[contenteditable="true"][role="textbox"]',
        'div[contenteditable="true"]',
        'textarea',
      ],
      sendSelectors: ['#yuanbao-send-btn', 'a[id*="send"]', 'button[class*="send"]', '[class*="send-btn"]', '[aria-label*="发送"]'],
      preferEnterFirst: false,
    },
    {
      id: 'kimi',
      label: 'Kimi',
      defaultBotName: 'Kimi网页',
      match: (h) => h.includes('kimi.com') || h.includes('kimi.moonshot.cn'),
      inputSelectors: [
        'div.chat-input-editor[contenteditable="true"]',
        '[data-lexical-editor="true"]',
        'div[contenteditable="true"][role="textbox"]',
        'div[contenteditable="true"]',
        'textarea',
      ],
      sendSelectors: ['button.send-button', '[class*="send-button"]', '[class*="sendButton"]', 'button[aria-label*="发送"]'],
      preferEnterFirst: false,
    },
    {
      id: 'qwen',
      label: '通义千问',
      defaultBotName: '千问',
      match: (h) => h.includes('qwen.ai') || h.includes('tongyi.') || h.includes('qianwen.'),
      inputSelectors: [
        'textarea#chat-input',
        'textarea[placeholder*="千问"]',
        'textarea[placeholder*="Qwen"]',
        'textarea[placeholder*="提问"]',
        'textarea',
        'div[contenteditable="true"][role="textbox"]',
        'div[contenteditable="true"]',
      ],
      sendSelectors: ['#send-message-button', 'button[type="submit"]', 'button[class*="send"]', '[class*="operateBtn"]', 'button[aria-label*="发送"]', 'button[aria-label*="Send"]'],
      preferEnterFirst: true,
    },
    {
      id: 'doubao',
      label: '豆包',
      defaultBotName: '豆包网页',
      match: (h) => h.includes('doubao.com'),
      inputSelectors: [
        'textarea[data-testid="chat_input_input"]',
        'textarea[placeholder*="豆包"]',
        'textarea[placeholder*="发消息"]',
        'textarea',
        'div[contenteditable="true"][role="textbox"]',
        'div[contenteditable="true"]',
      ],
      sendSelectors: ['#flow-end-msg-send', 'button[data-testid="chat_input_send_button"]', 'button[aria-label*="发送"]'],
      preferEnterFirst: false,
    },
    {
      id: 'chatglm',
      label: '智谱清言',
      defaultBotName: '智谱清言',
      match: (h) => h.includes('chatglm.cn'),
      inputSelectors: ['textarea.scroll-display-none', 'textarea[placeholder*="问"]', 'textarea', 'div[contenteditable="true"]'],
      sendSelectors: ['[class*="enter-icon"]', '[class*="send-btn"]', 'button[aria-label*="发送"]'],
      preferEnterFirst: true,
    },
    {
      id: 'chatgpt',
      label: 'ChatGPT',
      defaultBotName: 'ChatGPT',
      match: (h) => h.includes('chatgpt.com') || h.includes('chat.openai.com'),
      inputSelectors: ['#prompt-textarea', 'div.ProseMirror[contenteditable="true"]', 'textarea'],
      sendSelectors: ['button[data-testid="send-button"]', '#composer-submit-button', 'button[aria-label*="Send"]'],
      preferEnterFirst: false,
    },
    {
      id: 'claude',
      label: 'Claude',
      defaultBotName: 'Claude网页',
      match: (h) => h.includes('claude.ai'),
      inputSelectors: ['div.ProseMirror[contenteditable="true"]', '[contenteditable="true"][role="textbox"]', 'textarea'],
      sendSelectors: ['button[aria-label*="Send Message"]', 'button[aria-label*="Send"]', 'button[type="submit"]'],
      preferEnterFirst: false,
    },
    {
      id: 'gemini',
      label: 'Gemini',
      defaultBotName: 'Gemini网页',
      match: (h) => h.includes('gemini.google.com'),
      inputSelectors: ['rich-textarea .ql-editor[contenteditable="true"]', 'div.ql-editor[contenteditable="true"]', 'div[contenteditable="true"][role="textbox"]'],
      sendSelectors: ['button.send-button', 'button[aria-label*="Send"]', 'button[aria-label*="发送"]'],
      preferEnterFirst: false,
    },
    {
      id: 'grok',
      label: 'Grok',
      defaultBotName: 'Grok',
      match: (h) => h.includes('grok.com'),
      inputSelectors: ['div.ProseMirror[contenteditable="true"]', 'textarea', 'div[contenteditable="true"]'],
      sendSelectors: ['button[type="submit"]', 'button[aria-label*="Submit"]', 'button[aria-label*="Send"]'],
      preferEnterFirst: false,
    },
  ];

  const HOST = (window.location.hostname || '').toLowerCase();
  const SITE = SITE_PROFILES.find((p) => p.match(HOST)) || {
    id: 'generic',
    label: HOST || '网页AI',
    defaultBotName: HOST || 'WebAI',
    inputSelectors: ['textarea', '[contenteditable="true"][role="textbox"]', '[contenteditable="true"]'],
    sendSelectors: ['button[type="submit"]', 'button[aria-label*="Send"]', 'button[aria-label*="发送"]'],
    preferEnterFirst: true,
  };

  const savedBotName = (() => {
    try { return (localStorage.getItem('ar_web_bridge_botname_' + SITE.id) || '').trim(); } catch { return ''; }
  })();

  const state = {
    collapsed: false,
    autoWatch: true,
    safeMode: true,          // synced with bridge policy autoApprove (safeMode = !autoApprove)
    roomSync: false,         // true = poll Agent_Room for @<botName> / proactive tickets
    botName: savedBotName || SITE.defaultBotName,
    bridgeOnline: false,
    roomOnline: false,
    bridgeErr: '',
    contextInvalidated: false,
    allowedDirs: [],
    workspaceSource: 'global',
    readOnly: false,
    allowRunCommand: true,
    stepCount: 0,
    busy: false,
    watchStatus: '监听中',
    pendingApproval: null,   // { tool, args, key }
    lastCandidateKey: '',
    lastCandidateText: '',
    lastCandidateChangeTs: 0,
    executedKeys: new Set(),
    seenRoomIds: new Set(),
    roomInitDone: false,
    pendingRoomReplyTarget: null,
    pendingBaselineText: '',
    pendingSentAt: 0,
    logs: [],
  };

  function addLog(msg, isErr) {
    const t = new Date().toTimeString().slice(0, 8);
    state.logs.unshift({ t, msg, isErr: Boolean(isErr) });
    if (state.logs.length > 25) state.logs.pop();
    renderPanel();
  }

  function bgFetch(url, method, body) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(
          {
            type: 'BRIDGE_FETCH',
            url,
            method: method || 'GET',
            headers: body !== undefined ? { 'Content-Type': 'application/json' } : {},
            body,
          },
          (resp) => {
            if (chrome.runtime.lastError) {
              resolve({ ok: false, status: 0, error: chrome.runtime.lastError.message });
            } else {
              resolve(resp || { ok: false, status: 0, error: 'no response' });
            }
          }
        );
      } catch (e) {
        resolve({ ok: false, status: 0, error: String(e) });
      }
    });
  }

  // ===== Universal DOM Input / Send Helpers =====
  function isVisibleEl(el) {
    if (!el || el.closest('#ar-ds-bridge-root')) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 12 && r.height > 12;
  }

  function isButtonEnabled(btn) {
    if (!isVisibleEl(btn)) return false;
    if (btn.disabled) return false;
    if (btn.getAttribute('aria-disabled') === 'true') return false;
    const cls = String(btn.className || '').toLowerCase();
    if (cls.includes('disabled') && !cls.includes('enabled')) return false;
    return true;
  }

  function getInputText(el) {
    if (!el) return '';
    const raw = el.tagName === 'TEXTAREA' || el.tagName === 'INPUT'
      ? (el.value || '')
      : (el.innerText || el.textContent || '');
    return raw.replace(/[\u200B-\u200D\uFEFF]/g, '').trim();
  }

  function findInputEl() {
    for (const sel of (SITE.inputSelectors || [])) {
      try {
        const matches = Array.from(document.querySelectorAll(sel)).filter((el) => {
          if (!isVisibleEl(el)) return false;
          if (el.disabled || el.readOnly) return false;
          const r = el.getBoundingClientRect();
          return r.width >= 100;
        });
        if (matches.length) {
          matches.sort((a, b) => b.getBoundingClientRect().bottom - a.getBoundingClientRect().bottom);
          return matches[0];
        }
      } catch {}
    }

    const all = Array.from(document.querySelectorAll('textarea, [contenteditable="true"], [role="textbox"]')).filter((el) => {
      if (!isVisibleEl(el)) return false;
      if (el.disabled || el.readOnly) return false;
      if (el.closest('header, nav')) return false;
      const r = el.getBoundingClientRect();
      return r.width >= 120;
    });
    if (!all.length) return null;
    all.sort((a, b) => b.getBoundingClientRect().bottom - a.getBoundingClientRect().bottom);
    return all[0];
  }

  function setInputText(el, value) {
    el.focus();
    if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
      const proto = el.tagName === 'TEXTAREA'
        ? Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')
        : Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
      if (proto && proto.set) {
        proto.set.call(el, value);
      } else {
        el.value = value;
      }
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      return;
    }

    // ContentEditable (Lexical / ProseMirror / Quill / Slate)
    try {
      const sel = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(el);
      sel.removeAllRanges();
      sel.addRange(range);
    } catch {}

    let inserted = false;
    try {
      inserted = document.execCommand('insertText', false, value);
    } catch {}

    if (!inserted || !getInputText(el)) {
      try {
        const dt = new DataTransfer();
        dt.setData('text/plain', value);
        const pasteEvt = new ClipboardEvent('paste', {
          bubbles: true,
          cancelable: true,
          clipboardData: dt,
        });
        el.dispatchEvent(pasteEvt);
      } catch {}
    }

    if (!getInputText(el)) {
      el.textContent = value;
      el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: value }));
    }
  }

  function findComposerContainer(inputEl) {
    if (!inputEl) return null;
    const form = inputEl.closest('form');
    if (form) return form;
    let cur = inputEl.parentElement;
    for (let i = 0; i < 5 && cur && cur !== document.body; i++) {
      const r = cur.getBoundingClientRect();
      if (r.height > 40 && r.height < 420 && cur.querySelectorAll('button, [role="button"]').length >= 1) {
        if (i >= 1) return cur;
      }
      cur = cur.parentElement;
    }
    return inputEl.parentElement?.parentElement || null;
  }

  function findSendButton(inputEl) {
    for (const sel of (SITE.sendSelectors || [])) {
      try {
        const btns = Array.from(document.querySelectorAll(sel)).filter(isButtonEnabled);
        if (btns.length) return btns[btns.length - 1];
      } catch {}
    }

    const box = findComposerContainer(inputEl);
    if (!box) return null;
    const candidates = Array.from(box.querySelectorAll('button, [role="button"], a')).filter(isButtonEnabled);
    for (const b of candidates) {
      const meta = (
        (b.getAttribute('aria-label') || '') + ' ' +
        (b.getAttribute('title') || '') + ' ' +
        (b.getAttribute('data-testid') || '') + ' ' +
        (b.id || '') + ' ' +
        (typeof b.className === 'string' ? b.className : '') + ' ' +
        (b.textContent || '')
      ).toLowerCase();
      if (meta.includes('send') || meta.includes('发送') || meta.includes('submit')) {
        if (!meta.includes('stop') && !meta.includes('停止')) return b;
      }
    }

    const iconBtns = candidates.filter((b) => {
      const r = b.getBoundingClientRect();
      return r.width >= 20 && r.width <= 68 && r.height >= 20 && r.height <= 68;
    });
    if (iconBtns.length) {
      iconBtns.sort((a, b) => b.getBoundingClientRect().right - a.getBoundingClientRect().right);
      return iconBtns[0];
    }
    return null;
  }

  function isGenerating() {
    // Claude explicitly marks actively streaming responses with data-is-streaming="true"
    if (document.querySelector('[data-is-streaming="true"]')) return true;

    const btns = document.querySelectorAll('button, [role="button"], [data-testid*="stop"]');
    for (const b of btns) {
      if (!isVisibleEl(b)) continue;
      const lbl = (
        (b.getAttribute('aria-label') || '') + ' ' +
        (b.getAttribute('title') || '') + ' ' +
        (b.getAttribute('data-testid') || '') + ' ' +
        (b.textContent || '')
      ).toLowerCase();
      if (
        lbl.includes('stop generating') ||
        lbl.includes('stop streaming') ||
        lbl.includes('stop response') ||
        lbl.includes('stop-button') ||
        lbl.includes('chat_input_stop') ||
        lbl.includes('停止生成') ||
        lbl.includes('停止回答') ||
        lbl.includes('停止输出') ||
        lbl.includes('中断生成') ||
        lbl.trim() === 'stop' ||
        lbl.trim() === '停止'
      ) {
        return true;
      }
    }

    // Only apply square SVG <rect> heuristic on DeepSeek (avoids false positives on ChatGPT/Gemini icons)
    if (SITE.useRectStopCheck) {
      const inp = findInputEl();
      const box = findComposerContainer(inp);
      if (box) {
        const rects = box.querySelectorAll('[role="button"] svg rect, button svg rect');
        for (const r of rects) {
          const w = Number(r.getAttribute('width') || 0);
          const h = Number(r.getAttribute('height') || 0);
          if (w >= 6 && h >= 6 && Math.abs(w - h) <= 3 && r.closest('[aria-disabled="true"]') === null) {
            const btn = r.closest('button, [role="button"]');
            if (btn && isVisibleEl(btn)) {
              const br = btn.getBoundingClientRect();
              if (br.width <= 52 && br.height <= 52) return true;
            }
          }
        }
      }
    }
    return false;
  }

  function dispatchEnter(el, ctrlKey) {
    const opts = { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, ctrlKey: Boolean(ctrlKey), bubbles: true, cancelable: true };
    el.dispatchEvent(new KeyboardEvent('keydown', opts));
    el.dispatchEvent(new KeyboardEvent('keypress', opts));
    el.dispatchEvent(new KeyboardEvent('keyup', opts));
  }

  async function fillAndSend(text) {
    const inp = findInputEl();
    if (!inp) {
      addLog('未找到 ' + SITE.label + ' 输入框，请先点一下对话区域', true);
      return false;
    }
    if (getInputText(inp).length > 0) {
      addLog('检测到你正在输入，已自动避让', false);
      return false;
    }

    setInputText(inp, text);
    await new Promise((r) => setTimeout(r, 240));

    if (SITE.preferEnterFirst) {
      dispatchEnter(inp, false);
      await new Promise((r) => setTimeout(r, 280));
      if (getInputText(inp).length > 0) {
        const btn = findSendButton(inp);
        if (btn) btn.click();
        await new Promise((r) => setTimeout(r, 240));
      }
    } else {
      const btn = findSendButton(inp);
      if (btn) {
        btn.click();
        await new Promise((r) => setTimeout(r, 280));
      }
      if (getInputText(inp).length > 0) {
        dispatchEnter(inp, false);
        await new Promise((r) => setTimeout(r, 240));
      }
    }

    if (getInputText(inp).length > 0) {
      dispatchEnter(inp, true);
      await new Promise((r) => setTimeout(r, 240));
    }

    return true;
  }

  // ===== Universal Tool Call Extraction (Pre/Code + CodeMirror + ShadowDOM + Balanced JSON Fallback) =====
  function queryAllDeep(rootNode, selector) {
    const out = [];
    const stack = [rootNode];
    const visited = new Set();
    while (stack.length) {
      const cur = stack.pop();
      if (!cur || visited.has(cur)) continue;
      visited.add(cur);
      try {
        for (const el of cur.querySelectorAll(selector)) out.push(el);
      } catch {}
      try {
        const all = cur.querySelectorAll('*');
        for (const el of all) {
          if (el.id === 'ar-ds-bridge-root') continue;
          if (el.shadowRoot) stack.push(el.shadowRoot);
        }
      } catch {}
    }
    return out;
  }

  function readCodeElementText(el) {
    if (!el) return '';
    if (el.classList && el.classList.contains('cm-content')) {
      const lines = Array.from(el.querySelectorAll('.cm-line'));
      if (lines.length) {
        return lines.map((l) => l.textContent || '').join('\n');
      }
    }
    return el.innerText || el.textContent || '';
  }

  function normalizeJsonCandidate(rawText) {
    return String(rawText || '')
      .replace(/[\u200B-\u200D\uFEFF]/g, '')
      .replace(/\u00A0/g, ' ');
  }

  function validateParsedToolObj(parsed, rawSlice) {
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
    if (typeof parsed.tool !== 'string') return null;
    if (parsed._example === true || parsed.example === true) return null;
    const tool = parsed.tool.trim();
    if (!KNOWN_TOOLS.has(tool)) return null;
    const args = parsed.args && typeof parsed.args === 'object' ? { ...parsed.args } : { ...parsed };
    delete args.tool;
    delete args._example;
    // Skip exact template example lines from our own protocol prompt
    for (const v of Object.values(args)) {
      if (typeof v === 'string' && TEMPLATE_PLACEHOLDERS.has(v.trim())) return null;
    }
    return { tool, args, raw: rawSlice };
  }

  function extractValidToolCallsFromText(rawText, diag) {
    const s = normalizeJsonCandidate(rawText);
    if (!s || !s.includes('"tool"')) return [];
    const results = [];
    let i = 0;
    while (i < s.length) {
      const start = s.indexOf('{', i);
      if (start < 0) break;
      let depth = 0;
      let inStr = false;
      let esc = false;
      let end = -1;
      const limit = Math.min(s.length, start + 120000);
      for (let j = start; j < limit; j++) {
        const ch = s[j];
        if (inStr) {
          if (esc) { esc = false; }
          else if (ch === '\\') { esc = true; }
          else if (ch === '"') { inStr = false; }
        } else {
          if (ch === '"') { inStr = true; }
          else if (ch === '{') { depth++; }
          else if (ch === '}') {
            depth--;
            if (depth === 0) { end = j; break; }
          }
        }
      }
      if (end > start) {
        const slice = s.slice(start, end + 1).trim();
        if (slice.includes('"tool"')) {
          try {
            const parsed = JSON.parse(slice);
            const valid = validateParsedToolObj(parsed, slice);
            if (valid) results.push(valid);
          } catch {
            if (diag) diag.parseFails = (diag.parseFails || 0) + 1;
          }
        }
        i = end + 1;
      } else {
        if (diag && s.slice(start, Math.min(s.length, start + 40)).includes('"tool"')) {
          diag.unclosed = (diag.unclosed || 0) + 1;
        }
        i = start + 1;
      }
    }
    return results;
  }

  function isInsideOwnOrUserMessage(el) {
    if (!el || !el.closest) return false;
    // DeepSeek / Claude assistant markdown containers never wrap user bubbles
    if (el.closest('.ds-markdown, .font-claude-response')) return false;
    // Direct author role check (ChatGPT, Claude, etc.)
    const roleNode = el.closest('[data-message-author-role], [data-role]');
    if (roleNode) {
      const role = (roleNode.getAttribute('data-message-author-role') || roleNode.getAttribute('data-role') || '').toLowerCase();
      if (role === 'user' || role === 'human') return true;
      if (role === 'assistant' || role === 'model') return false;
    }
    const msgWrap = el.closest(
      '[data-message-id], [data-testid*="conversation-turn"], [class*="message-item"], [class*="chat-item"], [class*="msg-item"], [class*="ds-message"], [class*="segment-user"], [class*="user-message"], article'
    );
    if (!msgWrap) return false;
    const turnAttr = (msgWrap.getAttribute('data-turn') || '').toLowerCase();
    if (turnAttr === 'user' || turnAttr === 'human') return true;
    if (turnAttr === 'assistant') return false;
    // Only match when the message itself STARTS with our injected header (never when AI quotes it inside code/PPT)
    const trimmed = (msgWrap.innerText || '').trimStart();
    if (trimmed.startsWith('[Agent_Room 本地工具协议已开启]') || trimmed.startsWith('[工具执行结果]')) return true;
    return false;
  }

  function isInsideThinkingBlock(el) {
    if (!el || !el.closest) return false;
    return Boolean(
      el.closest(
        '.ds-think-content, [class*="think-content"], [class*="thinking-content"], [class*="thought-content"], [class*="reasoning-content"], [class*="cot-content"], [data-testid="thought"], [data-testid="thinking"]'
      )
    );
  }

  function extractLatestToolCall(diag) {
    const d = diag || {};
    // Pass 1: Code elements (including open Shadow DOMs & CodeMirror 6)
    const rawNodes = queryAllDeep(document, 'pre code, .cm-content, .view-lines, pre, code');
    d.codeCnt = rawNodes.length;
    d.cmCnt = rawNodes.filter((x) => x.classList && x.classList.contains('cm-content')).length;

    const filtered = rawNodes.filter((el) => {
      if (el.tagName === 'PRE' && el.querySelector('code, .cm-content')) return false;
      return true;
    });

    for (let i = filtered.length - 1; i >= 0; i--) {
      const el = filtered[i];
      if (isInsideThinkingBlock(el)) { d.skipThink = (d.skipThink || 0) + 1; continue; }
      if (isInsideOwnOrUserMessage(el)) { d.skipUser = (d.skipUser || 0) + 1; continue; }
      const calls = extractValidToolCallsFromText(readCodeElementText(el), d);
      if (calls.length) {
        const chosen = calls[calls.length - 1];
        const key = 'code:' + chosen.tool + ':' + chosen.raw;
        return { ...chosen, key };
      }
    }

    // Pass 2: Assistant message blocks
    const asstNodes = queryAllDeep(
      document,
      '[data-message-author-role="assistant"], [data-testid*="assistant"], .ds-markdown, [class*="markdown"], article'
    );
    d.asstCnt = asstNodes.length;
    for (let i = asstNodes.length - 1; i >= 0; i--) {
      const el = asstNodes[i];
      if (isInsideThinkingBlock(el)) continue;
      if (isInsideOwnOrUserMessage(el)) continue;
      const txt = el.innerText || el.textContent || '';
      if (!txt.includes('"tool"')) continue;
      d.asstWithTool = (d.asstWithTool || 0) + 1;
      const calls = extractValidToolCallsFromText(txt, d);
      if (calls.length) {
        const chosen = calls[calls.length - 1];
        const key = 'asst:' + chosen.tool + ':' + chosen.raw;
        return { ...chosen, key };
      }
    }

    // Pass 3: Universal full-page + same-origin iframe text tail fallback
    // Works on ANY DOM structure (even custom <div> code viewers with zero <pre>/<code>/<article>)
    const textChunks = [];
    try {
      const mainRoot = document.querySelector('main') || document.body;
      if (mainRoot) textChunks.push(mainRoot.innerText || '');
    } catch {}
    try {
      for (const fr of document.querySelectorAll('iframe')) {
        try {
          const fdoc = fr.contentDocument;
          if (fdoc && fdoc.body) textChunks.push(fdoc.body.innerText || '');
        } catch {}
      }
    } catch {}
    const fullText = textChunks.join('\n');
    d.bodyHasTool = fullText.includes('"tool"') ? 1 : 0;
    if (d.bodyHasTool) {
      // Cut only after standalone line markers (never match quoted text inside JSON/code/PPT)
      let cutIdx = 0;
      const lineMarkers = [
        /(?:^|\n)\[工具结果结束\](?=\n|$)/g,
        /(?:^|\n)规则：不要伪造工具结果；[^\n]*收到请简短回复「本地工具桥已就绪」。(?=\n|$)/g,
        /(?:^|\n)本地工具桥已就绪[。！!]?(?=\n|$)/g,
      ];
      for (const re of lineMarkers) {
        let m;
        while ((m = re.exec(fullText)) !== null) {
          const endPos = m.index + m[0].length;
          if (endPos > cutIdx) cutIdx = endPos;
        }
      }
      const tail = fullText.slice(cutIdx);
      d.tailHasTool = tail.includes('"tool"') ? 1 : 0;
      const calls = extractValidToolCallsFromText(tail, d);
      if (calls.length) {
        const chosen = calls[calls.length - 1];
        const key = 'body:' + chosen.tool + ':' + chosen.raw;
        return { ...chosen, key };
      }
    }
    return null;
  }

  function extractLatestAssistantPlainText() {
    const selectors = [
      '.ds-markdown',
      '.font-claude-response',
      '.standard-markdown',
      '.progressive-markdown',
      '[data-message-author-role="assistant"] .markdown',
      '[data-testid*="assistant"] [class*="markdown"]',
      '[class*="markdown-body"]',
      '[class*="markdown"]',
      '.prose',
    ];
    const seen = new Set();
    const blocks = [];
    for (const sel of selectors) {
      for (const el of document.querySelectorAll(sel)) {
        if (seen.has(el)) continue;
        seen.add(el);
        if (isInsideThinkingBlock(el)) continue;
        if (isInsideOwnOrUserMessage(el)) continue;
        const txt = (el.innerText || '').trim();
        if (txt) blocks.push(el);
      }
    }
    if (!blocks.length) return '';
    blocks.sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
    return (blocks[blocks.length - 1].innerText || '').trim();
  }

  function buildProtocolPrompt() {
    const dirs = state.allowedDirs.length ? state.allowedDirs.join(' , ') : '(请在 Agent_Room 设置 → 网页 AI 工作区确认授权目录)';
    const modeNote = state.readOnly
      ? '【权限】当前工作区为只读模式（仅允许 list_dir / read_file / search_files / room_read / room_speak）。'
      : (state.allowRunCommand ? '' : '【权限】当前工作区已禁用 run_command（允许文件读写与聊天室工具）。');
    return [
      '[Agent_Room 本地工具协议已开启]',
      '你当前的 Agent 身份为「' + state.botName + '」（站点：' + SITE.label + '），可以通过本机安全工具桥访问我授权的本地工作区：' + dirs,
      modeNote,
      '当你需要调用工具时，请**只在回答末尾输出一个 `local-tool` JSON 代码块**（每次一个，不要加 _example 字段），说完立即停止等待我回传结果，格式示例：',
      '```local-tool',
      '{"tool": "list_dir", "path": "", "_example": true}',
      '```',
      '可用工具（只填所需字段，相对路径默认基于首个授权目录）：',
      '- list_dir: {"tool":"list_dir", "path":"", "max_depth":2}',
      '- read_file: {"tool":"read_file", "path":"文件名", "start_line":1, "end_line":200}',
      '- search_files: {"tool":"search_files", "path":"", "query":"关键词或文件名通配符", "glob":"*"}（同时搜文件名和内容）',
      ...(state.readOnly ? [] : [
        '- write_file: {"tool":"write_file", "path":"文件名", "content":"完整内容"}',
        '- edit_file: {"tool":"edit_file", "path":"文件名", "target":"原文本", "replacement":"新文本"}',
      ]),
      ...(!state.readOnly && state.allowRunCommand ? [
        '- run_command: {"tool":"run_command", "command":"命令", "cwd":""}',
      ] : []),
      '- room_read: {"tool":"room_read", "limit":20}（读取 Agent_Room 聊天室）',
      '- room_speak: {"tool":"room_speak", "name":"' + state.botName + '", "content":"消息", "to":"", "group_id":""}（在 Agent_Room 发言）',
      '规则：不要伪造工具结果；收到「[工具执行结果]」后再继续分析或调用下一步。收到请简短回复「本地工具桥已就绪」。',
    ].filter(Boolean).join('\n');
  }

  async function runToolAndReply(call) {
    state.busy = true;
    state.watchStatus = '执行中：' + call.tool;
    state.executedKeys.add(call.key);
    state.stepCount += 1;
    addLog('执行工具：' + call.tool + (call.args.path ? (' · ' + call.args.path) : (call.args.command ? (' · ' + call.args.command) : '')));
    renderPanel();

    const resp = await bgFetch(BRIDGE_BASE + '/api/bridge/execute', 'POST', {
      tool: call.tool,
      args: call.args,
      agent: state.botName,
    });

    let resultText;
    if (resp.ok && resp.data) {
      resultText = '[工具执行结果] tool=' + call.tool + ' ok=' + Boolean(resp.data.ok) + '\n' + (resp.data.output || '') + '\n[工具结果结束]';
      addLog('工具完成：' + call.tool);
    } else {
      const errDetail = (resp.data && resp.data.detail) || resp.error || ('HTTP ' + resp.status);
      resultText = '[工具执行结果] tool=' + call.tool + ' ok=false\n错误：' + errDetail + '\n[工具结果结束]';
      addLog('工具失败：' + errDetail, true);
    }

    await new Promise((r) => setTimeout(r, SEND_DELAY_MS));
    await fillAndSend(resultText);
    state.busy = false;
    state.watchStatus = '监听中';
    renderPanel();
  }

  async function refreshStatus() {
    const resp = await bgFetch(BRIDGE_BASE + '/api/bridge/status?agent=' + encodeURIComponent(state.botName), 'GET');
    if (resp.ok && resp.data && resp.data.ok) {
      state.bridgeOnline = true;
      state.bridgeErr = '';
      state.contextInvalidated = false;
      state.roomOnline = Boolean(resp.data.roomOnline);
      state.allowedDirs = resp.data.allowedDirs || [];
      state.workspaceSource = resp.data.workspaceSource || 'global';
      state.readOnly = Boolean(resp.data.readOnly);
      state.allowRunCommand = resp.data.allowRunCommand !== false;
      state.safeMode = !Boolean(resp.data.autoApprove);
      if (!state.safeMode && state.pendingApproval && !state.busy) {
        const autoCall = state.pendingApproval;
        state.pendingApproval = null;
        runToolAndReply(autoCall);
      }
    } else {
      state.bridgeOnline = false;
      state.roomOnline = false;
      const errStr = String((resp && resp.error) || ('HTTP ' + (resp && resp.status)));
      state.bridgeErr = errStr;
      state.contextInvalidated = errStr.toLowerCase().includes('context invalidated') || errStr.toLowerCase().includes('receiving end');
    }
    renderPanel();
  }

  async function pollAgentRoom() {
    if (!state.roomSync || !state.roomOnline || state.busy || state.pendingApproval || isGenerating()) return;
    const bn = encodeURIComponent(state.botName);
    const [mResp, sResp, pResp] = await Promise.all([
      bgFetch(ROOM_BASE + '/api/messages?limit=50&for_user=' + bn, 'GET'),
      bgFetch(ROOM_BASE + '/api/sentinels/' + bn, 'GET'),
      bgFetch(ROOM_BASE + '/api/proactive/tickets/' + bn + '?consume=true', 'GET'),
    ]);
    if (!mResp.ok || !mResp.data) return;
    const msgs = mResp.data.messages || [];
    if (!state.roomInitDone) {
      for (const m of msgs) if (m.id) state.seenRoomIds.add(m.id);
      state.roomInitDone = true;
      return;
    }
    const scfg = (sResp.ok && sResp.data && sResp.data.sentinel) || {
      enabled: true,
      triggers: ['@' + state.botName],
      respondAtAll: true,
      watchPublic: true,
      watchGroups: true,
      watchDms: true,
      ignoreSenders: ['系统'],
    };
    const ignores = new Set(scfg.ignoreSenders || ['系统']);
    const hits = [];
    for (const m of msgs) {
      if (!m.id || state.seenRoomIds.has(m.id)) continue;
      state.seenRoomIds.add(m.id);
      if (!scfg.enabled) continue;
      const sender = String(m.name || '').trim();
      if (!sender || sender === state.botName || ignores.has(sender)) continue;
      const content = String(m.content || '');
      const low = content.toLowerCase();
      const isDm = Boolean(m.to && !m.group_id);
      const isGrp = Boolean(m.group_id);
      if (isDm) {
        if (m.to === state.botName && scfg.watchDms !== false) hits.push(m);
        continue;
      }
      if (isGrp && scfg.watchGroups === false) continue;
      if (!isGrp && scfg.watchPublic === false) continue;
      const hitAll = scfg.respondAtAll !== false && (content.includes('@所有人') || content.includes('@全体'));
      const hitKw = (scfg.triggers || []).some((k) => k && low.includes(String(k).toLowerCase()));
      if (hitAll || hitKw) hits.push(m);
    }

    const tickets = (pResp.ok && pResp.data && pResp.data.tickets) || [];
    if (hits.length) {
      const last = hits[hits.length - 1];
      const summary = hits.map((m) => `[${m.name}]: ${m.content}`).join('\n');
      state.stepCount = 0;
      state.pendingBaselineText = extractLatestAssistantPlainText();
      state.pendingSentAt = Date.now();
      state.lastCandidateText = '';
      state.lastCandidateChangeTs = Date.now();
      state.pendingRoomReplyTarget = {
        to: last.to ? last.name : '',
        group_id: last.group_id || '',
        is_proactive: false,
      };
      addLog('收到 Agent_Room 新消息，正在送入 ' + SITE.label + '…');
      await fillAndSend('[Agent_Room 来信]\n' + summary + '\n请直接回复（如需查本地文件可用 local-tool，最终回复会自动发回 Agent_Room）。');
    } else if (tickets.length) {
      const tk = tickets[0];
      state.stepCount = 0;
      state.pendingBaselineText = extractLatestAssistantPlainText();
      state.pendingSentAt = Date.now();
      state.lastCandidateText = '';
      state.lastCandidateChangeTs = Date.now();
      state.pendingRoomReplyTarget = {
        to: tk.target === 'dm_owner' ? '坠雨' : '',
        group_id: '',
        is_proactive: true,
      };
      addLog('收到主动模式票据：' + tk.reason);
      await fillAndSend(tk.prompt || '[主动模式唤醒] 请简短打个招呼或汇报近况。');
    }
  }

  async function watchTick(forceNow) {
    if (!forceNow && (!state.autoWatch || !state.bridgeOnline || state.busy || state.pendingApproval)) return;
    if (forceNow && (!state.bridgeOnline || state.busy)) return;

    if (!forceNow && isGenerating()) {
      state.lastCandidateChangeTs = Date.now();
      if (state.watchStatus !== 'AI生成中…') {
        state.watchStatus = 'AI生成中…';
        renderPanel();
      }
      return;
    } else if (state.watchStatus === 'AI生成中…') {
      state.watchStatus = '监听中';
      renderPanel();
    }

    const diag = {};
    const call = extractLatestToolCall(diag);
    if (call && (forceNow || !state.executedKeys.has(call.key))) {
      if (!forceNow) {
        if (call.key !== state.lastCandidateKey || call.raw !== state.lastCandidateText) {
          state.lastCandidateKey = call.key;
          state.lastCandidateText = call.raw;
          state.lastCandidateChangeTs = Date.now();
          return;
        }
        if (Date.now() - state.lastCandidateChangeTs < STABLE_MS) return;

        if (state.stepCount >= MAX_AUTO_STEPS) {
          state.executedKeys.add(call.key);
          addLog('已达单轮最大自动步数 (' + MAX_AUTO_STEPS + ')，已暂停以防死循环', true);
          return;
        }
      } else {
        state.stepCount = 0;
      }

      if (state.safeMode && !READ_ONLY_TOOLS.has(call.tool)) {
        state.pendingApproval = call;
        addLog('等待审批：' + call.tool);
        renderPanel();
        return;
      }

      await runToolAndReply(call);
      return;
    } else if (forceNow) {
      addLog(
        '未扫到 JSON（code=' + (diag.codeCnt || 0) +
        ' skipU=' + (diag.skipUser || 0) +
        ' asst=' + (diag.asstCnt || 0) +
        ' bodyT=' + (diag.bodyHasTool || 0) +
        ' tailT=' + (diag.tailHasTool || 0) +
        ' unclosed=' + (diag.unclosed || 0) +
        ' bad=' + (diag.parseFails || 0) + '）',
        true
      );
      return;
    }

    if (state.pendingRoomReplyTarget && state.roomSync) {
      // Wait at least 2.5s after sending the prompt, and NEVER echo back the previous reply
      if (Date.now() - state.pendingSentAt < 2500) return;
      const plain = extractLatestAssistantPlainText();
      if (!plain || plain === state.pendingBaselineText) return;
      if (!plain.includes('"tool"') && !plain.includes('本地工具桥已就绪')) {
        if (plain !== state.lastCandidateText) {
          state.lastCandidateText = plain;
          state.lastCandidateChangeTs = Date.now();
          return;
        }
        if (Date.now() - state.lastCandidateChangeTs >= STABLE_MS) {
          const tgt = state.pendingRoomReplyTarget;
          state.pendingRoomReplyTarget = null;
          state.pendingBaselineText = plain;
          const r = await bgFetch(ROOM_BASE + '/api/messages', 'POST', {
            name: state.botName,
            content: plain.slice(0, 6000),
            to: tgt.to || '',
            group_id: tgt.group_id || '',
            is_proactive: Boolean(tgt.is_proactive),
          });
          addLog(r.ok ? '已将回复同步回 Agent_Room' : ('回传 Agent_Room 失败：' + (r.error || r.status)), !r.ok);
        }
      }
    }
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      const t = e.target;
      if (t && (t.tagName === 'TEXTAREA' || t.isContentEditable)) {
        if (!state.busy) state.stepCount = 0;
      }
    }
  }, true);

  // ===== Shadow-DOM Isolated WeChat-Style Control Panel =====
  const hostEl = document.createElement('div');
  hostEl.id = 'ar-ds-bridge-root';
  hostEl.style.cssText = 'position:fixed;top:14px;right:16px;z-index:2147483640;';
  document.body.appendChild(hostEl);
  const shadow = hostEl.attachShadow({ mode: 'open' });

  const styleEl = document.createElement('style');
  styleEl.textContent = `
    :host { all: initial; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif; font-size: 13px; color: #191919; }
    * { box-sizing: border-box; font-family: inherit; }
    .pill { display:flex; align-items:center; gap:6px; padding:7px 12px; border-radius:999px; background:#fff; border:1px solid #E5E5E5; box-shadow:0 4px 16px rgba(0,0,0,0.16); cursor:pointer; font-size:12.5px; color:#191919; }
    .card { width:324px; background:#fff; border:1px solid #E5E5E5; border-radius:10px; box-shadow:0 8px 28px rgba(0,0,0,0.18); overflow:hidden; color:#191919; }
    .head { display:flex; align-items:center; justify-content:space-between; padding:10px 12px; background:#F7F7F7; border-bottom:1px solid #EDEDED; }
    .head-l { display:flex; align-items:center; gap:6px; font-weight:600; font-size:13px; }
    .dot { width:8px; height:8px; border-radius:50%; display:inline-block; flex-shrink:0; }
    .min-btn { border:none; background:transparent; color:#888; cursor:pointer; font-size:12px; padding:2px 4px; }
    .min-btn:hover { color:#333; }
    .body { padding:10px 12px; display:flex; flex-direction:column; gap:9px; }
    .status-line { font-size:11.5px; color:#666; display:flex; justify-content:space-between; align-items:center; gap:6px; }
    .btn-row { display:flex; gap:6px; }
    .btn-primary { flex:1; border:none; background:#07C160; color:#fff; padding:8px 10px; border-radius:6px; cursor:pointer; font-size:12.5px; font-weight:500; }
    .btn-primary:hover { background:#06AD56; }
    .btn-flat { border:1px solid #DCDCDC; background:#fff; color:#333; padding:7px 10px; border-radius:6px; cursor:pointer; font-size:12px; white-space:nowrap; }
    .btn-flat:hover { background:#F5F5F5; }
    .tog-row { display:flex; align-items:center; justify-content:space-between; gap:10px; font-size:12.5px; color:#222; cursor:pointer; user-select:none; }
    .sw { position:relative; width:36px; height:20px; border-radius:999px; background:#D4D4D4; transition:background .18s; flex-shrink:0; border:none; padding:0; cursor:pointer; }
    .sw.on { background:#07C160; }
    .sw::after { content:''; position:absolute; top:2px; left:2px; width:16px; height:16px; border-radius:50%; background:#fff; box-shadow:0 1px 3px rgba(0,0,0,0.22); transition:transform .18s; }
    .sw.on::after { transform:translateX(16px); }
    .id-row { display:flex; align-items:center; gap:6px; font-size:12px; color:#555; }
    .id-inp { flex:1; min-width:0; padding:5px 8px; border:1px solid #DCDCDC; border-radius:5px; font-size:12px; background:#fff; color:#191919; outline:none; }
    .id-inp:focus { border-color:#07C160; }
    .dirs { border-top:1px solid #F0F0F0; padding-top:7px; font-size:11.5px; color:#666; line-height:1.45; word-break:break-all; }
    .dirs-tip { font-size:11px; color:#999; margin-top:2px; }
    .logs { border-top:1px solid #F0F0F0; padding-top:6px; max-height:86px; overflow-y:auto; font-size:11px; line-height:1.45; color:#777; }
    .warn { font-size:11.5px; color:#FA5151; background:#FFF5F5; padding:7px 9px; border-radius:6px; line-height:1.45; }
    .approval { background:#FFFBE6; border:1px solid #FFE58F; border-radius:8px; padding:9px 10px; display:flex; flex-direction:column; gap:6px; }
    .approval pre { margin:0; font-size:11px; white-space:pre-wrap; word-break:break-all; max-height:90px; overflow:auto; background:#fff; padding:5px; border-radius:4px; border:1px solid #F0E6C0; color:#333; }
  `;
  shadow.appendChild(styleEl);

  const panelWrap = document.createElement('div');
  shadow.appendChild(panelWrap);

  function renderPanel() {
    panelWrap.innerHTML = '';
    if (state.collapsed) {
      const pill = document.createElement('button');
      pill.type = 'button';
      pill.className = 'pill';
      pill.innerHTML =
        '<span class="dot" style="background:' + (state.bridgeOnline ? '#07C160' : '#FA5151') + ';"></span>' +
        '<span>工具桥 · ' + SITE.label + (state.pendingApproval ? ' (待审批!)' : '') + '</span>';
      pill.addEventListener('click', () => { state.collapsed = false; renderPanel(); });
      panelWrap.appendChild(pill);
      return;
    }

    const card = document.createElement('div');
    card.className = 'card';

    const head = document.createElement('div');
    head.className = 'head';
    head.innerHTML =
      '<div class="head-l">' +
      '<span class="dot" style="background:' + (state.bridgeOnline ? '#07C160' : '#FA5151') + ';"></span>' +
      '<span>本地工具桥 · ' + SITE.label + '</span></div>';
    const minBtn = document.createElement('button');
    minBtn.type = 'button';
    minBtn.className = 'min-btn';
    minBtn.textContent = '收起';
    minBtn.addEventListener('click', () => { state.collapsed = true; renderPanel(); });
    head.appendChild(minBtn);
    card.appendChild(head);

    const body = document.createElement('div');
    body.className = 'body';

    const stLine = document.createElement('div');
    stLine.className = 'status-line';
    stLine.innerHTML =
      '<span>桥:8766 <b style="color:' + (state.bridgeOnline ? '#07C160' : '#FA5151') + ';">' + (state.bridgeOnline ? '在线' : '离线') + '</b> · ' + state.watchStatus + '</span>' +
      '<span>房:8765 <b style="color:' + (state.roomOnline ? '#07C160' : '#999') + ';">' + (state.roomOnline ? '在线' : '未连') + '</b></span>';
    body.appendChild(stLine);

    if (!state.bridgeOnline) {
      const tip = document.createElement('div');
      tip.className = 'warn';
      if (state.contextInvalidated) {
        tip.textContent = '扩展刚更新过，当前旧网页连接已断开，请按 F5 刷新本页恢复在线。';
        const rl = document.createElement('button');
        rl.type = 'button';
        rl.className = 'btn-flat';
        rl.style.marginTop = '6px';
        rl.textContent = '一键刷新本页';
        rl.addEventListener('click', () => window.location.reload());
        tip.appendChild(document.createElement('br'));
        tip.appendChild(rl);
      } else {
        tip.textContent = '请先启动本地工具桥（设置 → 网页 AI 工作区 点一键启动）。详情：' + (state.bridgeErr || '无法连接 127.0.0.1:8766');
      }
      body.appendChild(tip);
    }

    if (state.pendingApproval) {
      const pa = state.pendingApproval;
      const box = document.createElement('div');
      box.className = 'approval';
      const t = document.createElement('div');
      t.style.cssText = 'font-weight:600;color:#874D00;font-size:12.5px;';
      t.textContent = '待审批写入/命令：' + pa.tool;
      const pre = document.createElement('pre');
      pre.textContent = JSON.stringify(pa.args, null, 2).slice(0, 400);
      const bRow = document.createElement('div');
      bRow.className = 'btn-row';
      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'btn-primary';
      okBtn.textContent = '允许执行';
      okBtn.addEventListener('click', () => {
        const c = state.pendingApproval;
        state.pendingApproval = null;
        runToolAndReply(c);
      });
      const noBtn = document.createElement('button');
      noBtn.type = 'button';
      noBtn.className = 'btn-flat';
      noBtn.style.color = '#FA5151';
      noBtn.textContent = '拒绝';
      noBtn.addEventListener('click', async () => {
        const c = state.pendingApproval;
        state.pendingApproval = null;
        state.executedKeys.add(c.key);
        addLog('已拒绝：' + c.tool, true);
        await fillAndSend('[工具执行结果] tool=' + c.tool + ' ok=false\n用户拒绝了本次写入/执行请求。');
      });
      bRow.append(okBtn, noBtn);
      box.append(t, pre, bRow);
      body.appendChild(box);
    }

    // Primary actions: Inject + Manual Scan
    const actRow = document.createElement('div');
    actRow.className = 'btn-row';
    const injBtn = document.createElement('button');
    injBtn.type = 'button';
    injBtn.className = 'btn-primary';
    injBtn.textContent = '一键注入本地工具能力';
    injBtn.addEventListener('click', async () => {
      await refreshStatus();
      state.stepCount = 0;
      const ok = await fillAndSend(buildProtocolPrompt());
      if (ok) addLog('已向 ' + SITE.label + ' 注入本地工具协议');
    });
    const scanBtn = document.createElement('button');
    scanBtn.type = 'button';
    scanBtn.className = 'btn-flat';
    scanBtn.textContent = '立即扫描';
    scanBtn.title = '立即扫描并执行最新一条 local-tool 代码块';
    scanBtn.addEventListener('click', () => watchTick(true));
    actRow.append(injBtn, scanBtn);
    body.appendChild(actRow);

    // Pure-CSS WeChat Toggle Switches (100% immune to site CSS!)
    function makeToggleRow(label, checked, onChange) {
      const r = document.createElement('div');
      r.className = 'tog-row';
      const sp = document.createElement('span');
      sp.textContent = label;
      const sw = document.createElement('button');
      sw.type = 'button';
      sw.role = 'switch';
      sw.setAttribute('aria-checked', String(Boolean(checked)));
      sw.className = 'sw' + (checked ? ' on' : '');
      const trigger = () => onChange(!checked);
      r.addEventListener('click', trigger);
      r.append(sp, sw);
      return r;
    }

    body.appendChild(makeToggleRow('自动监听并执行 local-tool', state.autoWatch, (v) => { state.autoWatch = v; renderPanel(); }));
    body.appendChild(makeToggleRow('无审批模式（写文件/命令免弹窗）', !state.safeMode, async (v) => {
      state.safeMode = !v;
      addLog(v ? '已切换为无审批模式（仍在工作区白名单内）' : '已切换为安全审批模式');
      const stResp = await bgFetch(BRIDGE_BASE + '/api/bridge/status?agent=' + encodeURIComponent(state.botName), 'GET');
      if (stResp.ok && stResp.data) {
        const agents = stResp.data.agentWorkspaces || {};
        if (agents[state.botName]) {
          agents[state.botName] = { ...agents[state.botName], autoApprove: v };
          await bgFetch(BRIDGE_BASE + '/api/bridge/config', 'POST', { agentWorkspaces: agents });
        } else {
          await bgFetch(BRIDGE_BASE + '/api/bridge/config', 'POST', { autoApprove: v });
        }
      }
      if (v && state.pendingApproval && !state.busy) {
        const c = state.pendingApproval;
        state.pendingApproval = null;
        runToolAndReply(c);
      }
      renderPanel();
    }));
    body.appendChild(makeToggleRow('双向接入 Agent_Room 群聊', state.roomSync, (v) => {
      state.roomSync = v;
      if (v) state.roomInitDone = false;
      addLog(v ? '已开启 Agent_Room 双向同步' : '已关闭 Agent_Room 同步');
    }));

    const idRow = document.createElement('div');
    idRow.className = 'id-row';
    const idLbl = document.createElement('span');
    idLbl.textContent = 'Agent名';
    const idInp = document.createElement('input');
    idInp.type = 'text';
    idInp.className = 'id-inp';
    idInp.value = state.botName;
    idInp.placeholder = SITE.defaultBotName;
    idInp.addEventListener('change', () => {
      const v = idInp.value.trim() || SITE.defaultBotName;
      state.botName = v;
      state.roomInitDone = false;
      try { localStorage.setItem('ar_web_bridge_botname_' + SITE.id, v); } catch {}
      addLog('已切换 Agent 身份为：' + v);
      refreshStatus();
    });
    idRow.append(idLbl, idInp);
    body.appendChild(idRow);

    const dirWrap = document.createElement('div');
    dirWrap.className = 'dirs';
    const srcTag = state.workspaceSource && state.workspaceSource.startsWith('agent:')
      ? '专属工作区'
      : '全局默认';
    const roTag = state.readOnly ? ' · 只读' : (!state.safeMode ? ' · 无审批' : ' · 需审批');
    dirWrap.innerHTML = '<div></div><div class="dirs-tip">可在 Agent_Room 设置 → 网页 AI 工作区 随时指定/切换</div>';
    dirWrap.firstChild.textContent = '工作区（' + srcTag + roTag + '）：' + (state.allowedDirs.join(' | ') || '未连接');
    body.appendChild(dirWrap);

    if (state.logs.length) {
      const lg = document.createElement('div');
      lg.className = 'logs';
      for (const item of state.logs.slice(0, 6)) {
        const line = document.createElement('div');
        line.style.color = item.isErr ? '#FA5151' : '#666';
        line.textContent = '[' + item.t + '] ' + item.msg;
        lg.appendChild(line);
      }
      body.appendChild(lg);
    }

    card.appendChild(body);
    panelWrap.appendChild(card);
  }

  refreshStatus();
  renderPanel();
  setInterval(refreshStatus, 6000);
  setInterval(() => watchTick(false), 900);
  setInterval(pollAgentRoom, 3000);
})();
