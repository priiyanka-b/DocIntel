/* DocIntel front-end — vanilla JS, no build step. */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const state = { docs: [], known: new Set(), selected: new Set(), chatId: null, tab: 'ask', mode: 'hybrid',
  config: {}, busy: false, viewer: { docId: null, page: 1, terms: [], zoom: 1, passage: '', hl: true } };

/* ------------------------------------------------------------------ helpers */
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtSize = b => b > 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1e3)) + ' KB';
const fmtNum = n => Number(n).toLocaleString();
const ago = t => { const s = (Date.now() / 1000 - t); return s < 60 ? 'just now' : s < 3600 ? Math.floor(s / 60) + 'm ago' : s < 86400 ? Math.floor(s / 3600) + 'h ago' : Math.floor(s / 86400) + 'd ago'; };
const dn = n => String(n).replace(/\.pdf$/i, '').replace(/_+/g, ' ');
const docById = id => state.docs.find(d => d.id === id);

function toast(msg, err = false) {
  const t = document.createElement('div');
  t.className = 'toast' + (err ? ' err' : ''); t.textContent = msg;
  $('#toasts').append(t); setTimeout(() => t.remove(), err ? 6000 : 3500);
}
async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  if (r.status === 401) { location.href = '/login.html'; throw new Error('Sign in to continue'); }
  if (!r.ok) { let d = r.statusText; try { d = (await r.json()).detail || d; } catch (e) {} throw new Error(d); }
  return r.headers.get('content-type')?.includes('json') ? r.json() : r.text();
}
const jsonBody = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

function hl(text, terms) {
  if (!terms?.length) return esc(text);
  const rx = new RegExp('(' + terms.map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'gi');
  return text.split(rx).map((p, i) => i % 2 ? `<mark>${esc(p)}</mark>` : esc(p)).join('');
}

/* Minimal, safe markdown: escape first, then format. Citations [n] become clickable chips. */
function md(src, nSources = 0) {
  let s = esc(src);
  s = s.replace(/```([\s\S]*?)```/g, (_, c) => `<pre><code>${c.trim()}</code></pre>`);
  s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
       .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
  const out = []; let list = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const line of s.split('\n')) {
    let m;
    if ((m = line.match(/^\s*[-*•]\s+(.*)/))) { if (list !== 'ul') { close(); out.push('<ul>'); list = 'ul'; } out.push(`<li>${m[1]}</li>`); }
    else if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== 'ol') { close(); out.push('<ol>'); list = 'ol'; } out.push(`<li>${m[1]}</li>`); }
    else if ((m = line.match(/^&gt;\s?(.*)/))) { close(); out.push(`<blockquote>${m[1]}</blockquote>`); }
    else if ((m = line.match(/^#{1,4}\s+(.*)/))) { close(); out.push(`<p><strong>${m[1]}</strong></p>`); }
    else if (line.trim() === '') close();
    else { close(); out.push(`<p>${line}</p>`); }
  }
  close();
  return out.join('').replace(/\[(\d{1,2})\]/g, (m, n) => +n >= 1 && +n <= nSources ? `<button type="button" class="cite" data-n="${n}" title="Open source ${n}">${n}</button>` : m);
}

/* ------------------------------------------------------------------ tabs */
const TAB_HOOKS = {};   // features.js registers per-tab render functions here
function setTab(tab) {
  state.tab = tab;
  $$('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
  $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + tab));
  if (tab === 'insights') renderInsights();
  if (tab === 'saved') loadSaved();
  if (tab === 'search') $('#searchInput').focus();
  if (tab === 'ask') $('#question').focus();
  (TAB_HOOKS[tab] || []).forEach(fn => fn());
  $('#app').classList.remove('menu-open');
}
$('#tabs').addEventListener('click', e => { const b = e.target.closest('.tab'); if (b) setTab(b.dataset.tab); });

/* ------------------------------------------------------------------ documents */
async function loadDocs() {
  state.docs = await api('/api/documents');
  const ids = new Set(state.docs.map(d => d.id));
  for (const d of state.docs) if (!state.known.has(d.id)) { state.known.add(d.id); state.selected.add(d.id); }
  for (const id of [...state.selected]) if (!ids.has(id)) state.selected.delete(id);
  renderDocs(); renderScope(); renderEmpty();
  if (state.tab === 'insights') renderInsights();
}

function renderDocs() {
  const f = $('#docFilter').value.trim().toLowerCase();
  const list = state.docs.filter(d => !f || d.name.toLowerCase().includes(f));
  $('#docCount').textContent = state.docs.length;
  $('#docList').innerHTML = list.length ? list.map(d => `
    <div class="doc ${state.selected.has(d.id) ? 'on' : ''}" data-id="${d.id}">
      <input type="checkbox" ${state.selected.has(d.id) ? 'checked' : ''} aria-label="Include ${esc(d.name)}">
      <div><div class="doc-name">${esc(dn(d.name))}</div>
        <div class="doc-meta">${d.pages} pages · ${fmtNum(d.words)} words · ${fmtSize(d.size)}${d.scanned_pages ? ' · ⚠ ' + d.scanned_pages + ' scanned' : ''}</div></div>
      <div class="doc-actions">
        <button class="icon-btn sm" data-act="view" title="Open">↗</button>
        <button class="icon-btn sm" data-act="del" title="Delete">🗑</button>
      </div>
    </div>`).join('') : `<div class="muted-note">${state.docs.length ? 'No matches.' : 'No documents yet. Upload some PDFs to begin.'}</div>`;
}

$('#docList').addEventListener('click', async e => {
  const row = e.target.closest('.doc'); if (!row) return;
  const id = +row.dataset.id, act = e.target.closest('[data-act]')?.dataset.act;
  if (act === 'view') return openViewer(id, 1);
  if (act === 'del') {
    if (!confirm(`Delete “${docById(id).name}”? This removes it and its index.`)) return;
    try { await api(`/api/documents/${id}`, { method: 'DELETE' }); toast('Document deleted'); await loadDocs(); loadStats(); } catch (err) { toast(err.message, true); }
    return;
  }
  state.selected.has(id) ? state.selected.delete(id) : state.selected.add(id);
  renderDocs(); renderScope(); renderEmpty();
});
$('#selAll').onclick = () => { state.docs.forEach(d => state.selected.add(d.id)); renderDocs(); renderScope(); renderEmpty(); };
$('#selNone').onclick = () => { state.selected.clear(); renderDocs(); renderScope(); renderEmpty(); };
$('#docFilter').oninput = renderDocs;

function renderScope() {
  const n = state.selected.size, t = state.docs.length;
  $('#scopeChip').textContent = !t ? 'No documents' : n === t ? `All ${t} document${t > 1 ? 's' : ''}` : n ? `${n} of ${t} documents` : 'No documents selected';
}

/* ------------------------------------------------------------------ upload */
async function upload(fileList) {
  const files = [...fileList].filter(f => /\.pdf$/i.test(f.name) || f.type === 'application/pdf');
  if (!files.length) return toast('Please choose PDF files', true);
  const fd = new FormData(); files.forEach(f => fd.append('files', f));
  $('#uploadProgress').hidden = false;
  try {
    const { results } = await api('/api/documents', { method: 'POST', body: fd });
    reportUpload(results);
  } catch (e) { toast('Upload failed: ' + e.message, true); }
  $('#uploadProgress').hidden = true; $('#fileInput').value = '';
  await loadDocs(); loadStats();
}
function reportUpload(results) {
  for (const r of results) {
    if (r.status === 'ok') toast(`Indexed “${r.name}” — ${r.pages} pages, ${r.chunks} passages`);
    else if (r.status === 'duplicate') toast(`${r.name}: ${r.detail}`);
    else toast(`${r.name}: ${r.detail}`, true);
  }
}
const dz = $('#dropzone');
$('#fileInput').onchange = e => upload(e.target.files);
['dragenter', 'dragover'].forEach(ev => window.addEventListener(ev, e => { e.preventDefault(); dz.classList.add('drag'); }));
['dragleave', 'drop'].forEach(ev => window.addEventListener(ev, e => { e.preventDefault(); if (ev === 'drop' || e.target === document.documentElement) dz.classList.remove('drag'); }));
window.addEventListener('drop', e => { if (e.dataTransfer?.files?.length) upload(e.dataTransfer.files); });
dz.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('#fileInput').click(); } });

async function loadSamples() {
  try { const { results } = await api('/api/samples', { method: 'POST' }); reportUpload(results); await loadDocs(); loadStats(); }
  catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------------ Ask */
function renderEmpty() {
  const box = $('#askEmpty'); if (!box) return;
  if (!state.docs.length) {
    box.innerHTML = `<h1>Turn your PDFs into answers.</h1>
      <p>Upload contracts, reports or papers. DocIntel indexes them locally and answers with page-level citations you can click to verify.</p>
      <button class="btn primary" id="loadSamples">Try with sample documents</button>
      <div class="feature-grid">
        <div class="feature"><b>Hybrid search</b><span>BM25 + TF-IDF + fuzzy n-grams, fused with RRF.</span></div>
        <div class="feature"><b>Cited answers</b><span>Every claim links to the exact page, highlighted.</span></div>
        <div class="feature"><b>Insights</b><span>Keywords, summaries, dates, amounts and more.</span></div>
        <div class="feature"><b>Private by default</b><span>PDFs and the index stay on your machine.</span></div>
      </div>`;
    return;
  }
  const kws = state.docs.filter(d => state.selected.has(d.id)).flatMap(d => d.keywords.slice(0, 3));
  const fallback = [...new Set(kws)].slice(0, 5).map(k => `What does it say about ${k}?`);
  const picks = (window.suggestedQuestions && window.suggestedQuestions(5)) || fallback;
  box.innerHTML = `<h1>What would you like to know?</h1>
    <p>Asking across <b>${state.selected.size}</b> selected document${state.selected.size === 1 ? '' : 's'}. Answers cite their sources — click a number to jump to the page.</p>
    <div class="chips">${['Summarize the key points', ...picks].map(q => `<button class="chip" data-q="${esc(q)}">${esc(q)}</button>`).join('')}</div>`;
}
document.addEventListener('click', e => {
  if (e.target.id === 'loadSamples') loadSamples();
  const chip = e.target.closest('.chip'); if (chip) ask(chip.dataset.q);
});

function addUserMsg(text) {
  const el = document.createElement('div'); el.className = 'msg user'; el.innerHTML = `<div class="bubble">${esc(text)}</div>`;
  $('#messages').append(el); scrollDown(); return el;
}
function addBotMsg() {
  const el = document.createElement('div'); el.className = 'msg bot';
  el.innerHTML = `<div class="bubble"><div class="prose typing"></div><div class="sources"></div><div class="msg-tools"></div></div>`;
  $('#messages').append(el); scrollDown(); return el;
}
function renderSources(el, sources) {
  el._sources = sources;
  $('.sources', el).innerHTML = sources.length ? `<div class="sources-title"><span>Sources</span></div><div class="source-grid">${sources.map((s, i) => `
    <button type="button" class="source" data-i="${i}"><div class="s-top"><span class="s-n">${s.n}</span><span class="s-name">${esc(dn(s.doc_name))}</span><span class="s-page">p.${s.page}</span></div>
    <div class="s-text">${esc(s.snippet)}</div><div class="relbar"><i style="width:${Math.round(s.score * 100)}%"></i></div></button>`).join('')}</div>` : '';
}
function finishBot(el, text) {
  $('.prose', el).classList.remove('typing');
  $('.msg-tools', el).innerHTML = `<button class="btn sm" data-act="copy">Copy</button>`;
  el._text = text;
}
const scrollDown = () => { const m = $('#messages'); m.scrollTop = m.scrollHeight; };

async function ask(q) {
  q = (q || '').trim(); if (!q || state.busy) return;
  if (!state.docs.length) return toast('Upload a PDF first (or load the samples)', true);
  if (!state.selected.size) return toast('Select at least one document in the library', true);
  setTab('ask'); state.busy = true; $('#sendBtn').disabled = true;
  $('#askEmpty')?.remove(); addUserMsg(q);
  const bot = addBotMsg(); let text = '', sources = [];
  $('#question').value = ''; autosize();
  try {
    const res = await fetch('/api/chat', jsonBody('POST', { question: q, chat_id: state.chatId, doc_ids: [...state.selected], top_k: +$('#topK').value }));
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
    const reader = res.body.getReader(), dec = new TextDecoder(); let buf = '';
    for (;;) {
      const { done, value } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      const events = buf.split('\n\n'); buf = events.pop();
      for (const raw of events) {
        if (!raw.startsWith('data: ')) continue;
        const ev = JSON.parse(raw.slice(6));
        if (ev.type === 'meta') { state.chatId = ev.chat_id; sources = ev.sources; renderSources(bot, sources); }
        else if (ev.type === 'token') { text += ev.text; $('.prose', bot).innerHTML = md(text, sources.length); scrollDown(); }
      }
    }
    $('.prose', bot).innerHTML = md(text, sources.length);
    finishBot(bot, text); $('#exportChat').hidden = false; loadChats();
  } catch (e) {
    $('.prose', bot).classList.remove('typing'); $('.prose', bot).innerHTML = `<p style="color:var(--err)">Something went wrong: ${esc(e.message)}</p>`;
  }
  state.busy = false; $('#sendBtn').disabled = false; scrollDown(); loadStats();
}

$('#composer').addEventListener('submit', e => { e.preventDefault(); ask($('#question').value); });
$('#question').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); ask($('#question').value); } });
const autosize = () => { const t = $('#question'); t.style.height = 'auto'; t.style.height = Math.min(t.scrollHeight, 160) + 'px'; };
$('#question').addEventListener('input', autosize);
$('#exportChat').onclick = () => { if (state.chatId) location.href = `/api/chats/${state.chatId}/export`; };

$('#messages').addEventListener('click', e => {
  const msg = e.target.closest('.msg.bot'); if (!msg) return;
  const cite = e.target.closest('.cite'), src = e.target.closest('.source');
  if (cite || src) {
    const i = cite ? +cite.dataset.n - 1 : +src.dataset.i, s = msg._sources?.[i]; if (!s) return;
    $$('.source', msg).forEach((b, j) => b.classList.toggle('flash', j === i));
    openViewer(s.doc_id, s.page, s.terms, s.text);
  }
  if (e.target.dataset.act === 'copy') { navigator.clipboard.writeText(msg._text || ''); toast('Answer copied'); }
});

/* ------------------------------------------------------------------ chats */
async function loadChats() {
  const chats = await api('/api/chats');
  $('#chatList').innerHTML = chats.length ? chats.map(c => `
    <div class="chat-item ${c.id === state.chatId ? 'on' : ''}" data-id="${c.id}"><span title="${esc(c.title)}">${esc(c.title)}</span>
    <button class="icon-btn sm x" data-act="del" title="Delete conversation">✕</button></div>`).join('') : '<div class="muted-note">No conversations yet.</div>';
}
$('#chatList').addEventListener('click', async e => {
  const item = e.target.closest('.chat-item'); if (!item) return; const id = +item.dataset.id;
  if (e.target.closest('[data-act="del"]')) {
    await api(`/api/chats/${id}`, { method: 'DELETE' });
    if (state.chatId === id) newChat(); else loadChats(); return;
  }
  const msgs = await api(`/api/chats/${id}`);
  state.chatId = id; setTab('ask'); $('#messages').innerHTML = '';
  for (const m of msgs) {
    if (m.role === 'user') addUserMsg(m.content);
    else { const b = addBotMsg(); renderSources(b, m.sources); $('.prose', b).innerHTML = md(m.content, m.sources.length); finishBot(b, m.content); }
  }
  $('#exportChat').hidden = false; loadChats(); scrollDown();
});
function newChat() {
  state.chatId = null; $('#messages').innerHTML = '<div class="empty" id="askEmpty"></div>'; $('#exportChat').hidden = true;
  renderEmpty(); loadChats(); setTab('ask');
}
$('#newChat').onclick = newChat;

/* ------------------------------------------------------------------ Search */
$('#modeSeg').addEventListener('click', e => {
  const b = e.target.closest('.seg-btn'); if (!b) return;
  state.mode = b.dataset.mode; $$('.seg-btn').forEach(x => x.classList.toggle('active', x === b));
  if ($('#searchInput').value.trim()) runSearch($('#searchInput').value);
});
$('#searchForm').addEventListener('submit', e => { e.preventDefault(); runSearch($('#searchInput').value); });
let lastHits = [];
async function runSearch(q) {
  q = q.trim(); if (!q) return;
  if (!state.selected.size) return toast('Select at least one document', true);
  $('#searchResults').innerHTML = '<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>';
  const t0 = performance.now();
  try {
    const r = await api(`/api/search?q=${encodeURIComponent(q)}&mode=${state.mode}&k=12&docs=${[...state.selected].join(',')}`);
    lastHits = r.hits.map(h => ({ ...h, terms: r.terms }));
    $('#searchMeta').textContent = `${r.hits.length} result${r.hits.length === 1 ? '' : 's'} · ${state.mode} · ${Math.round(performance.now() - t0)} ms`;
    $('#searchResults').innerHTML = r.hits.length ? lastHits.map((h, i) => `
      <div class="result" data-i="${i}">
        <div class="result-top"><b>${esc(dn(h.doc_name))}</b><span class="tag">Page ${h.page}</span>
          <span class="rel">relevance<span class="relbar"><i style="width:${Math.round(h.score * 100)}%"></i></span></span></div>
        <p>${hl(h.snippet, r.terms)}</p>
        <div class="result-actions"><button class="btn sm" data-act="open">Open page</button><button class="btn sm" data-act="save">☆ Save</button><button class="btn sm" data-act="ask">Ask about this</button></div>
      </div>`).join('') : '<div class="blank">No matches. Try different words, or switch to <b>Semantic</b> mode.</div>';
  } catch (e) { $('#searchResults').innerHTML = `<div class="blank">${esc(e.message)}</div>`; }
}
$('#searchResults').addEventListener('click', e => {
  const card = e.target.closest('.result'); if (!card) return; const h = lastHits[+card.dataset.i], act = e.target.dataset.act;
  if (act === 'save') return saveBookmark(h.doc_id, h.page, h.text);
  if (act === 'ask') return ask(`Explain this in context: ${h.snippet.replace(/…/g, '').slice(0, 160)}`);
  openViewer(h.doc_id, h.page, h.terms, h.text);
});

/* ------------------------------------------------------------------ Insights */
async function loadStats() { try { const s = await api('/api/stats'); window._stats = s; const c = $('#savedCount'), n = (s.bookmarks || 0) + (s.annotations || 0); c.hidden = !n; c.textContent = n; if (state.tab === 'insights') renderInsights(); } catch (e) {} }

function renderInsights() {
  const body = $('#insightsBody'), s = window._stats || {};
  const docs = state.docs.filter(d => state.selected.has(d.id));
  if (!state.docs.length) { body.innerHTML = '<div class="blank">Upload documents to see insights.</div>'; return; }
  const kwCount = {}; docs.forEach(d => d.keywords.forEach((k, i) => kwCount[k] = (kwCount[k] || 0) + (20 - i)));
  const topKw = Object.entries(kwCount).sort((a, b) => b[1] - a[1]).slice(0, 18).map(x => x[0]);
  body.innerHTML = `
    <div class="row-between"><h2 class="h2">Library insights</h2><span class="muted-note">${docs.length} of ${state.docs.length} documents</span></div>
    <div class="stat-row">
      <div class="stat"><b>${fmtNum(docs.length)}</b><span>documents</span></div>
      <div class="stat"><b>${fmtNum(docs.reduce((a, d) => a + d.pages, 0))}</b><span>pages</span></div>
      <div class="stat"><b>${fmtNum(docs.reduce((a, d) => a + d.words, 0))}</b><span>words</span></div>
      <div class="stat"><b>${fmtNum(docs.reduce((a, d) => a + d.chunk_count, 0))}</b><span>searchable passages</span></div>
      <div class="stat"><b>${fmtNum(s.questions || 0)}</b><span>questions asked</span></div>
    </div>
    ${topKw.length ? `<div class="card"><h3>Themes across your library</h3><div class="sub">Click a term to search for it.</div><div class="kw">${topKw.map(k => `<button data-kw="${esc(k)}">${esc(k)}</button>`).join('')}</div></div>` : ''}
    ${docs.map(d => docCard(d)).join('')}`;
}
function docCard(d) {
  const max = Math.max(...d.page_words, 1), ent = d.entities || {};
  const labels = { money: 'Amounts', percentages: 'Percentages', dates: 'Dates', emails: 'Emails', urls: 'Links' };
  return `<div class="card" data-id="${d.id}">
    <div class="row-between" style="margin-bottom:4px"><h3>${esc(d.title || dn(d.name))}</h3>
      <div><button class="btn sm" data-act="open">Open</button> <button class="btn sm" data-act="ask">Ask</button></div></div>
    <div class="sub">${esc(d.name)} · ${d.pages} pages · ${fmtNum(d.words)} words · ~${Math.max(1, Math.round(d.words / 200))} min read · ${fmtSize(d.size)} · added ${ago(d.uploaded_at)}${d.author ? ' · ' + esc(d.author) : ''}</div>
    ${d.scanned_pages ? `<div class="ai-box" style="background:var(--amber-soft)">⚠ ${d.scanned_pages} page(s) look scanned (image only) and aren't searchable. Run OCR on the PDF and re-upload.</div>` : ''}
    <h4>Summary</h4>
    ${d.ai_summary ? `<div class="ai-box prose">${md(d.ai_summary)}</div>` : `<div class="prose"><p>${esc(d.summary || 'No summary available.')}</p></div>`}
    ${state.config.llm ? `<button class="btn sm" data-act="aisum" style="margin-top:8px">${d.ai_summary ? '↻ Regenerate' : '✨ Generate'} AI summary</button>` : ''}
    <h4>Key terms</h4><div class="kw">${d.keywords.map(k => `<button data-kw="${esc(k)}">${esc(k)}</button>`).join('') || '<span class="muted-note">None found</span>'}</div>
    ${Object.keys(ent).length ? `<h4>Extracted facts</h4><div class="ent-grid">${Object.entries(ent).map(([k, v]) => `<div><div class="doc-meta" style="margin-bottom:4px">${labels[k] || k}</div>${v.map(x => `<span class="tag">${esc(x)}</span>`).join('')}</div>`).join('')}</div>` : ''}
    <h4>Words per page <span style="text-transform:none;letter-spacing:0;font-weight:400">(click a bar to open that page)</span></h4>
    <div class="bars">${d.page_words.map((w, i) => `<i data-page="${i + 1}" style="height:${Math.max(6, w / max * 100)}%" title="Page ${i + 1}: ${w} words"></i>`).join('')}</div>
  </div>`;
}
$('#insightsBody').addEventListener('click', async e => {
  const kw = e.target.closest('[data-kw]');
  if (kw) { setTab('search'); $('#searchInput').value = kw.dataset.kw; return runSearch(kw.dataset.kw); }
  const card = e.target.closest('.card[data-id]'); if (!card) return; const id = +card.dataset.id, act = e.target.dataset.act;
  const bar = e.target.closest('[data-page]'); if (bar) return openViewer(id, +bar.dataset.page);
  if (act === 'open') openViewer(id, 1);
  if (act === 'ask') { state.selected = new Set([id]); renderDocs(); renderScope(); setTab('ask'); $('#question').value = 'Summarize the key points of this document'; $('#question').focus(); }
  if (act === 'aisum') {
    e.target.disabled = true; e.target.textContent = 'Generating…';
    try { await api(`/api/documents/${id}/summarize`, { method: 'POST' }); await loadDocs(); } catch (err) { toast(err.message, true); e.target.disabled = false; }
  }
});

/* ------------------------------------------------------------------ Saved */
async function saveBookmark(doc_id, page, text) {
  try { await api('/api/bookmarks', jsonBody('POST', { doc_id, page, text })); toast('Saved to your collection'); loadStats(); if (state.tab === 'saved') loadSaved(); }
  catch (e) { toast(e.message, true); }
}
async function loadSaved() {
  const items = await api('/api/bookmarks'), box = $('#savedList');
  box.innerHTML = items.length ? items.map(b => `
    <div class="saved" data-id="${b.id}"><blockquote>${esc(b.text.length > 420 ? b.text.slice(0, 420) + '…' : b.text)}</blockquote>
      <div class="meta"><b>${esc(dn(b.doc_name))}</b><span>page ${b.page}</span><span>${ago(b.created_at)}</span>
        <button class="btn sm" data-act="open" data-doc="${b.doc_id}" data-page="${b.page}">Open page</button>
        <button class="btn sm" data-act="rm">Remove</button></div>
      <textarea rows="1" placeholder="Add a note…">${esc(b.note)}</textarea></div>`).join('')
    : '<div class="blank">Nothing saved yet.<br>Use <b>☆ Save</b> on a search result or the passage shown in the viewer.</div>';
}
$('#savedList').addEventListener('click', async e => {
  const card = e.target.closest('.saved'); if (!card) return; const act = e.target.dataset.act;
  if (act === 'open') openViewer(+e.target.dataset.doc, +e.target.dataset.page);
  if (act === 'rm') { await api(`/api/bookmarks/${card.dataset.id}`, { method: 'DELETE' }); loadSaved(); loadStats(); }
});
$('#savedList').addEventListener('focusout', e => {
  if (e.target.tagName === 'TEXTAREA') api(`/api/bookmarks/${e.target.closest('.saved').dataset.id}`, jsonBody('PATCH', { note: e.target.value }));
});

/* ------------------------------------------------------------------ Viewer */
function openViewer(docId, page, terms = [], passage = '') {
  Object.assign(state.viewer, { docId, page, terms, passage });
  $('#viewer').hidden = false; $('#app').classList.add('viewer-open');
  const d = docById(docId); $('#vDoc').textContent = d ? dn(d.name) : 'Document'; $('#vDoc').title = d?.name || '';
  $('#vTotal').textContent = d?.pages || 1; $('#vOpen').href = `/api/documents/${docId}/file`;
  const p = $('#vPassage');
  if (passage) {
    p.hidden = false;
    p.innerHTML = `<div class="vp-text">${hl(passage.length > 320 ? passage.slice(0, 320) + '…' : passage, terms)}</div><button class="btn sm" id="vSave" style="margin-top:7px">☆ Save passage</button>`;
  } else p.hidden = true;
  loadPage();
}
function loadPage() {
  const v = state.viewer, d = docById(v.docId); if (!d) return;
  v.page = Math.min(Math.max(1, v.page), d.pages); $('#vPage').textContent = v.page;
  const q = v.hl && v.terms.length ? '&q=' + encodeURIComponent(v.terms.join(' ')) : '';
  $('#vBody').classList.add('loading');
  const img = $('#vImg'); $('#pageWrap').style.width = (v.zoom * 100) + '%'; img.style.width = '100%';
  img.onload = img.onerror = () => $('#vBody').classList.remove('loading');
  img.src = `/api/documents/${v.docId}/page/${v.page}?zoom=2${q}`;
  if (window.onViewerPage) window.onViewerPage(v);
}
const step = n => { if (!$('#viewer').hidden) { state.viewer.page += n; loadPage(); $('#vBody').scrollTop = 0; } };
$('#vPrev').onclick = () => step(-1); $('#vNext').onclick = () => step(1);
$('#vZoomIn').onclick = () => { state.viewer.zoom = Math.min(2.5, state.viewer.zoom + .25); loadPage(); };
$('#vZoomOut').onclick = () => { state.viewer.zoom = Math.max(.5, state.viewer.zoom - .25); loadPage(); };
$('#vHl').onchange = e => { state.viewer.hl = e.target.checked; loadPage(); };
$('#vClose').onclick = closeViewer;
function closeViewer() { $('#viewer').hidden = true; $('#app').classList.remove('viewer-open'); if (window.onViewerClose) window.onViewerClose(); }
$('#vPassage').addEventListener('click', e => { if (e.target.id === 'vSave') saveBookmark(state.viewer.docId, state.viewer.page, state.viewer.passage); });

/* ------------------------------------------------------------------ chrome */
function setTheme(t) { document.documentElement.dataset.theme = t; try { localStorage.setItem('theme', t); } catch (e) {} }
const toggleTheme = () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
$('#themeBtn').onclick = toggleTheme;
$('#openSidebar').onclick = () => $('#app').classList.add('menu-open');
$('#closeSidebar').onclick = $('#scrim').onclick = () => $('#app').classList.remove('menu-open');

document.addEventListener('keydown', e => {
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if (e.key === 'Escape') closeViewer();
  if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === '/') { e.preventDefault(); $(state.tab === 'search' ? '#searchInput' : '#question').focus(); if (state.tab !== 'search') setTab('ask'); }
  else if (e.key === 't' || e.key === 'T') toggleTheme();
  else if (e.key === '[') step(-1); else if (e.key === ']') step(1);
});

/* ------------------------------------------------------------------ boot */
(async function init() {
  try {
    state.config = await api('/api/config');
    $('#maxMb').textContent = state.config.max_upload_mb;
    const b = $('#llmBadge');
    b.textContent = state.config.model;
    b.classList.toggle('ok', state.config.llm);
    b.title = (state.config.llm ? 'Answers are written by the connected LLM from retrieved passages.' : 'No LLM connected: quoting the best-matching sentences. Add a free Gemini/Groq key or use Ollama — see README.') + '\nRetrieval: ' + state.config.retrieval;
  } catch (e) { toast('Cannot reach the API: ' + e.message, true); }
  await Promise.all([loadDocs(), loadChats(), loadStats()]);
  api('/api/auth/me').then(u => { $('#logoutBtn').title = `Sign out (${u.email})`; }).catch(() => {});
  $('#logoutBtn').onclick = async () => { await fetch('/api/auth/logout', { method: 'POST' }); location.href = '/login.html'; };
  $('#question').focus();
})();
