// 探 Gemini 网页版输入框与登录态（只读，不发送）
// 用法：node probe_gemini.mjs [端口]
const port = process.argv[2] || '9334';

const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
const page = list.find((t) => t.type === 'page' && /gemini\.google\.com/.test(t.url || ''));
if (!page) {
  console.log('没找到 Gemini 标签页');
  process.exit(1);
}

const ws = new WebSocket(page.webSocketDebuggerUrl);
let id = 0;
const pending = new Map();
const send = (method, params = {}) =>
  new Promise((res, rej) => {
    const mid = ++id;
    pending.set(mid, { res, rej });
    ws.send(JSON.stringify({ id: mid, method, params }));
  });

ws.addEventListener('message', (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) {
    const { res, rej } = pending.get(m.id);
    pending.delete(m.id);
    m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
  }
});

await new Promise((r) => ws.addEventListener('open', r));

const expr = `(function(){
  var out = {};
  out.title = document.title;
  out.url = location.href;
  var sels = ['rich-textarea','.ql-editor','div[contenteditable="true"]','textarea','[role="textbox"]','.text-input-field'];
  out.counts = {};
  sels.forEach(function(s){ out.counts[s] = document.querySelectorAll(s).length; });
  var ce = document.querySelector('div[contenteditable="true"]');
  if (ce) {
    var r = ce.getBoundingClientRect();
    out.ce = { cls: ce.className, role: ce.getAttribute('role'), label: ce.getAttribute('aria-label'),
               w: Math.round(r.width), h: Math.round(r.height),
               html: ce.innerHTML.slice(0,200) };
  }
  var rt = document.querySelector('rich-textarea');
  if (rt) out.rt = { html: rt.innerHTML.slice(0,300) };
  out.body = (document.body.innerText || '').replace(/\\s+/g,' ').slice(0,300);
  return JSON.stringify(out);
})()`;

const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
console.log(r.result.value || JSON.stringify(r));
ws.close();
