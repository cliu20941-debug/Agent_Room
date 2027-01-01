#!/usr/bin/env node
// Gemini 网页版递话手：走浏览器调试口，把一句提醒写进已开着的 Gemini 对话并回车。
// 只做一件事：塞字、回车、验清空、回报成／让路／真败。不判断、不解释。
//
// 用法：
//   node gemini_reminder.mjs --check              只看状态（登录没有、输入框空不空），不发
//   node gemini_reminder.mjs --once --text "..."  发一句
//   node gemini_reminder.mjs --once --text "..." --dry-run   只验通路，不真发
//   可选：--port 9334  --page-match gemini.google.com
//
// 退出码：0 成 / 3 让路（框里有字或未登录） / 1 真败

const argv = process.argv.slice(2);
const has = (f) => argv.includes(f);
const opt = (f, d = '') => {
  const i = argv.indexOf(f);
  return i >= 0 && argv[i + 1] ? argv[i + 1] : d;
};

const PORT = opt('--port', '9334');
const PAGE_MATCH = opt('--page-match', 'gemini.google.com');
const TEXT = opt('--text', '');
const DRY = has('--dry-run');
const CHECK = has('--check');
const SEL = '.ql-editor';
const WAIT_CLEAR_MS = 15000;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function bail(code, msg, detail = {}) {
  console.log(JSON.stringify({ ok: code === 0, state: code === 0 ? 'ok' : code === 3 ? 'skip' : 'fail', msg, ...detail }));
  process.exit(code);
}

let page;
try {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
  page = (list || []).find((t) => t.type === 'page' && (t.url || '').includes(PAGE_MATCH));
} catch (e) {
  bail(1, `调试口 ${PORT} 不通（浏览器没带调试参数启动）`, { detail: String(e.message || e) });
}
if (!page) bail(1, `没找到含「${PAGE_MATCH}」的标签页`);

const ws = new WebSocket(page.webSocketDebuggerUrl);
let seq = 0;
const pending = new Map();
const send = (method, params = {}) =>
  new Promise((res, rej) => {
    const id = ++seq;
    pending.set(id, { res, rej });
    ws.send(JSON.stringify({ id, method, params }));
  });
ws.addEventListener('message', (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) {
    const { res, rej } = pending.get(m.id);
    pending.delete(m.id);
    m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
  }
});
await new Promise((r, j) => {
  ws.addEventListener('open', r, { once: true });
  ws.addEventListener('error', () => j(new Error('WebSocket 连不上')), { once: true });
});

const stateExpr = `(function(){
  var out = {};
  // 未登录的判据：页面上还摆着一个看得见的「登录」钮
  var btn = Array.prototype.find.call(document.querySelectorAll('a,button'), function(el){
    var t = (el.innerText || '').trim();
    return (t === '登录' || t === 'Sign in') && el.offsetParent !== null;
  });
  out.loggedOut = !!btn;
  var el = document.querySelector('${SEL}');
  if (!el) { out.hasComposer = false; return JSON.stringify(out); }
  var t = (el.innerText || '').trim();
  out.hasComposer = true;
  out.empty = t === '' || el.classList.contains('ql-blank');
  out.text = t.slice(0, 60);
  out.label = el.getAttribute('aria-label') || '';
  return JSON.stringify(out);
})()`;

const pageState = async () => {
  const r = await send('Runtime.evaluate', { expression: stateExpr, returnByValue: true });
  try {
    return JSON.parse(r.result.value);
  } catch {
    return { hasComposer: false, loggedOut: false };
  }
};

let st = await pageState();
if (CHECK) {
  const good = st.hasComposer && !st.loggedOut;
  console.log(JSON.stringify({ ok: good, state: good ? 'ok' : 'skip', page: page.url, ...st }, null, 2));
  ws.close();
  process.exit(good ? 0 : 3);
}
if (st.loggedOut) {
  ws.close();
  bail(3, 'Gemini 页面还停在未登录状态，先在窗口里登录 Google 账号', { page: page.url });
}
if (!st.hasComposer) {
  ws.close();
  bail(3, st.loggedOut ? 'Gemini 页面还停在登录页，先登录' : '页面上找不到输入框（可能没加载完）', { page: page.url });
}
if (!st.empty) {
  ws.close();
  bail(3, `输入框里有字（${st.text}），人在写东西，让路`, { text: st.text });
}
if (!TEXT) {
  ws.close();
  bail(1, '没给要发的文字（--text）');
}
if (DRY) {
  console.log(JSON.stringify({ ok: true, state: 'dry', msg: '通路与输入框皆在，未真发', page: page.url, label: st.label }, null, 2));
  ws.close();
  process.exit(0);
}

// 聚焦输入框，再整句写入
await send('Runtime.evaluate', {
  expression: `(function(){var el=document.querySelector('${SEL}'); if(!el) return false; el.focus(); var r=el.getBoundingClientRect(); return JSON.stringify({x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)});})()`,
  returnByValue: true,
});
await send('Input.insertText', { text: TEXT });
await sleep(200);

// 回车：按下与抬起
const key = {
  key: 'Enter',
  code: 'Enter',
  windowsVirtualKeyCode: 13,
  nativeVirtualKeyCode: 13,
  text: '\r',
};
await send('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key });
await send('Input.dispatchKeyEvent', { type: 'keyUp', ...key, text: undefined });

// 等输入框清空
const t0 = Date.now();
let last = { text: '' };
while (Date.now() - t0 < WAIT_CLEAR_MS) {
  await sleep(500);
  last = await pageState();
  if (last.empty) {
    console.log(JSON.stringify({ ok: true, state: 'ok', msg: '已发送（输入框已清空）', page: page.url }));
    ws.close();
    process.exit(0);
  }
}
console.log(JSON.stringify({ ok: false, state: 'fail', msg: `未验到清空，框里仍有：${(last.text || '').slice(0, 40)}`, page: page.url }));
ws.close();
process.exit(1);
