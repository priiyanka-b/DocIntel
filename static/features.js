/* DocIntel feature pack — annotations, compare, extract, study tools, report export.
   Loaded after app.js and uses its globals ($, $$, state, api, esc, md, dn, ago, toast, ...). */
(() => {
  const hooks = (tab, fn) => { (TAB_HOOKS[tab] = TAB_HOOKS[tab] || []).push(fn); };
  const post = (url, body) => api(url, jsonBody('POST', body));
  const typing = () => /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  const pct = n => (n * 100).toFixed(3) + '%';
  const skeletons = n => Array.from({ length: n }, () => '<div class="skeleton"></div>').join('');

  function download(blob, name) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = name; document.body.append(a); a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
  }
  async function fetchFile(url, body) {
    const r = await fetch(url, jsonBody('POST', body));
    if (!r.ok) { let d = r.statusText; try { d = (await r.json()).detail || d; } catch (e) {} throw new Error(d); }
    const m = /filename\*=UTF-8''([^;]+)/i.exec(r.headers.get('content-disposition') || '');
    return { blob: await r.blob(), name: m ? decodeURIComponent(m[1]) : 'download' };
  }
  async function busy(btn, label, fn) {
    const t = btn.textContent; btn.disabled = true; btn.textContent = label;
    try { return await fn(); } finally { btn.disabled = false; btn.textContent = t; }
  }
  function fillSelect(sel, preferId) {
    const cur = sel.value;
    sel.innerHTML = state.docs.map(d => `<option value="${d.id}">${esc(dn(d.name))}</option>`).join('');
    if (cur && state.docs.some(d => String(d.id) === cur)) sel.value = cur;
    else if (preferId != null) sel.value = String(preferId);
  }
  const askAbout = (docId, q) => {
    state.selected = new Set([docId]); renderDocs(); renderScope(); setTab('ask'); ask(q);
  };

  /* ================================================================ suggested questions */
  const SUG = {}, pendingSug = new Set();
  async function loadSug(id, refresh = false) {
    if (pendingSug.has(id)) return SUG[id];
    pendingSug.add(id);
    try { SUG[id] = await api(`/api/documents/${id}/suggestions${refresh ? '?refresh=true' : ''}`); }
    catch (e) { SUG[id] = { mode: 'local', questions: [] }; }
    pendingSug.delete(id);
    if ($('#askEmpty')) renderEmpty();
    return SUG[id];
  }
  window.suggestedQuestions = (n = 5) => {
    const lists = [];
    for (const id of state.selected) { if (SUG[id]) lists.push(SUG[id].questions); else loadSug(id); }
    if (!lists.length) return null;
    const out = [];
    for (let i = 0; i < 8 && out.length < n; i++) for (const l of lists) {
      const q = l[i];
      if (q && out.length < n && !/what is this document about/i.test(q) && !out.includes(q)) out.push(q);
    }
    return out;
  };

  /* ================================================================ annotations */
  const layer = $('#annotLayer'), wrap = $('#pageWrap'), pop = $('#annotPop');
  const A = { on: false, color: 'yellow', list: [], words: [], ratio: 1.41, key: '', wkey: '', drag: null, pop: null };

  window.onViewerPage = v => { $('#aDownload').href = `/api/documents/${v.docId}/annotated.pdf`; closePop(); loadAnnots(); loadWords(); };
  window.onViewerClose = () => closePop();

  async function loadAnnots() {
    const v = state.viewer, key = `${v.docId}:${v.page}`;
    A.key = key; A.list = []; renderHl();
    try { const list = await api(`/api/annotations?doc_id=${v.docId}&page=${v.page}`); if (A.key === key) A.list = list; } catch (e) {}
    renderHl();
  }
  async function loadWords() {
    const v = state.viewer, key = `${v.docId}:${v.page}`;
    A.wkey = key; A.words = [];
    try { const r = await api(`/api/documents/${v.docId}/page/${v.page}/words`); if (A.wkey === key) { A.words = r.words; A.ratio = r.ratio; } } catch (e) {}
  }
  function renderHl() {
    layer.innerHTML = A.list.map(a => a.rects.map(r =>
      `<div class="hl ${a.color}" data-id="${a.id}" style="left:${pct(r[0])};top:${pct(r[1])};width:${pct(r[2] - r[0])};height:${pct(r[3] - r[1])}"></div>`).join('') +
      (a.note ? `<div class="hl-note" data-id="${a.id}" title="${esc(a.note)}" style="left:${pct(Math.min(a.rects[0][2], .985))};top:${pct(a.rects[0][1])}">✎</div>` : '')).join('');
    $('#aCount').textContent = A.list.length ? `${A.list.length} on this page` : '';
  }
  function setMode(on) {
    A.on = on; layer.classList.toggle('drawing', on);
    const b = $('#aMode'); b.setAttribute('aria-pressed', on); b.classList.toggle('primary', on);
    b.textContent = on ? '🖍 Highlighting — drag over text' : '🖍 Highlight';
  }
  $('#aMode').onclick = () => setMode(!A.on);
  $('#aColors').onclick = e => {
    const b = e.target.closest('.sw'); if (!b) return;
    A.color = b.dataset.color; $$('.sw', $('#aColors')).forEach(x => x.classList.toggle('active', x === b));
  };

  const pt = e => {
    const r = wrap.getBoundingClientRect();
    return { x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)), cx: e.clientX, cy: e.clientY };
  };
  function drawBox() {
    const d = A.drag, x0 = Math.min(d.a.x, d.b.x), x1 = Math.max(d.a.x, d.b.x), y0 = Math.min(d.a.y, d.b.y), y1 = Math.max(d.a.y, d.b.y);
    Object.assign(d.box.style, { left: pct(x0), top: pct(y0), width: pct(x1 - x0), height: pct(y1 - y0) });
  }
  layer.addEventListener('pointerdown', e => {
    if (!A.on || e.button !== 0) return;
    e.preventDefault(); layer.setPointerCapture(e.pointerId); closePop();
    const box = document.createElement('div'); box.className = 'sel-box'; layer.append(box);
    A.drag = { a: pt(e), b: pt(e), box }; drawBox();
  });
  layer.addEventListener('pointermove', e => { if (A.drag) { A.drag.b = pt(e); drawBox(); } });
  layer.addEventListener('pointerup', async e => {
    if (!A.drag) return;
    const d = A.drag; A.drag = null; d.box.remove(); d.b = pt(e);
    if (Math.hypot(d.b.cx - d.a.cx, d.b.cy - d.a.cy) < 6) { openPop(hitTest(d.b.x, d.b.y)); return; }
    await createFromDrag(d);
  });
  layer.addEventListener('click', e => {
    if (A.on) return;
    const el = e.target.closest('[data-id]'); if (el) openPop(A.list.find(a => String(a.id) === el.dataset.id));
  });
  const hitTest = (x, y) => [...A.list].reverse().find(a => a.rects.some(r => x >= r[0] && x <= r[2] && y >= r[1] && y <= r[3]));

  function nearest(x, y) {
    let best = -1, bd = 1e9;
    A.words.forEach((w, i) => {
      const dx = x < w[0] ? w[0] - x : x > w[2] ? x - w[2] : 0, dy = y < w[1] ? w[1] - y : y > w[3] ? y - w[3] : 0;
      const dist = Math.hypot(dx, dy * A.ratio);
      if (dist < bd) { bd = dist; best = i; }
    });
    return { i: best, d: bd };
  }
  async function createFromDrag({ a, b }) {
    const ia = nearest(a.x, a.y), ib = nearest(b.x, b.y);
    let sel;
    if (ia.i >= 0 && ib.i >= 0 && ia.d < 0.06 && ib.d < 0.06) {           // like a normal text selection: reading order, start → end
      sel = A.words.slice(Math.min(ia.i, ib.i), Math.max(ia.i, ib.i) + 1);
    } else {                                                                 // marquee over words
      const x0 = Math.min(a.x, b.x), x1 = Math.max(a.x, b.x), y0 = Math.min(a.y, b.y), y1 = Math.max(a.y, b.y);
      sel = A.words.filter(w => { const cx = (w[0] + w[2]) / 2, cy = (w[1] + w[3]) / 2; return cx >= x0 && cx <= x1 && cy >= y0 && cy <= y1; });
    }
    let rects, text = '';
    if (sel.length) {
      const lines = new Map();
      sel.forEach(w => { (lines.get(w[5]) || lines.set(w[5], []).get(w[5])).push(w); });
      rects = [...lines.values()].map(ws => [Math.min(...ws.map(w => w[0])) - .002, Math.min(...ws.map(w => w[1])) - .001,
        Math.max(...ws.map(w => w[2])) + .002, Math.max(...ws.map(w => w[3])) + .001].map(n => Math.min(1, Math.max(0, n))));
      text = sel.map(w => w[4]).join(' ');
    } else {                                                                 // image area: no text underneath
      const r = [Math.min(a.x, b.x), Math.min(a.y, b.y), Math.max(a.x, b.x), Math.max(a.y, b.y)];
      if (r[2] - r[0] < .01 || r[3] - r[1] < .01) return;
      rects = [r];
    }
    const v = state.viewer;
    try {
      const created = await post('/api/annotations', { doc_id: v.docId, page: v.page, text, rects, color: A.color });
      if (A.key !== `${v.docId}:${v.page}`) return;
      A.list.push(created); renderHl(); loadStats(); refreshSaved(); openPop(created);
    } catch (err) { toast(err.message, true); }
  }

  /* popover for note / colour / delete */
  function markColor(c) { $$('.sw', $('#apColors')).forEach(x => x.classList.toggle('active', x.dataset.color === c)); }
  function placePop() {
    if (!A.pop) return;
    const el = layer.querySelector(`.hl[data-id="${A.pop.id}"]`), r = (el || wrap).getBoundingClientRect(), w = 300;
    const left = Math.min(innerWidth - w - 12, Math.max(12, r.left));
    let top = r.bottom + 8; if (top + 190 > innerHeight) top = Math.max(12, r.top - 198);
    Object.assign(pop.style, { left: left + 'px', top: top + 'px' });
  }
  function openPop(a) {
    if (!a) return;
    closePop(); A.pop = a; $('#apNote').value = a.note || ''; markColor(a.color);
    pop.hidden = false; placePop(); $('#apNote').focus();
  }
  async function closePop() {
    const a = A.pop; pop.hidden = true; A.pop = null;
    if (!a) return;
    const note = $('#apNote').value.trim();
    if (note !== (a.note || '')) {
      try { Object.assign(a, await api(`/api/annotations/${a.id}`, jsonBody('PATCH', { note }))); renderHl(); refreshSaved(); }
      catch (e) { toast(e.message, true); }
    }
  }
  $('#apColors').onclick = async e => {
    const b = e.target.closest('.sw'); if (!b || !A.pop) return;
    const a = A.pop; markColor(b.dataset.color);
    try { Object.assign(a, await api(`/api/annotations/${a.id}`, jsonBody('PATCH', { color: b.dataset.color }))); renderHl(); refreshSaved(); } catch (err) { toast(err.message, true); }
  };
  $('#apDel').onclick = async () => {
    const a = A.pop; if (!a) return; pop.hidden = true; A.pop = null;
    await api(`/api/annotations/${a.id}`, { method: 'DELETE' });
    A.list = A.list.filter(x => x.id !== a.id); renderHl(); loadStats(); refreshSaved(); toast('Highlight removed');
  };
  $('#apCopy').onclick = () => { if (A.pop) { navigator.clipboard.writeText(A.pop.text || ''); toast('Text copied'); } };
  $('#apDone').onclick = () => closePop();
  $('#apNote').addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) closePop(); if (e.key === 'Escape') { e.stopPropagation(); closePop(); } });
  document.addEventListener('pointerdown', e => { if (A.pop && !pop.contains(e.target) && !e.target.closest('.hl, .hl-note')) closePop(); }, true);
  $('#vBody').addEventListener('scroll', placePop, { passive: true });
  addEventListener('resize', placePop);
  document.addEventListener('keydown', e => {
    if (e.key.toLowerCase() === 'h' && !typing() && !e.ctrlKey && !e.metaKey && !$('#viewer').hidden) setMode(!A.on);
  });

  /* saved highlights list */
  const refreshSaved = () => { if (state.tab === 'saved') loadAnnotSaved(); };
  async function loadAnnotSaved() {
    const list = await api('/api/annotations'), box = $('#annotList');
    box.innerHTML = list.length ? list.map(a => `
      <div class="saved c-${a.color}" data-id="${a.id}" data-doc="${a.doc_id}" data-page="${a.page}">
        <blockquote>${esc(a.text ? (a.text.length > 420 ? a.text.slice(0, 420) + '…' : a.text) : '(area highlight)')}</blockquote>
        <div class="meta"><b>${esc(dn(a.doc_name))}</b><span>page ${a.page}</span><span>${ago(a.created_at)}</span>
          <button class="btn sm" data-act="open">Open page</button><button class="btn sm" data-act="rm">Remove</button></div>
        <textarea rows="1" placeholder="Add a note…">${esc(a.note)}</textarea></div>`).join('')
      : '<div class="blank">No highlights yet.<br>Open a page, press <b>🖍 Highlight</b>, then drag over some text.</div>';
  }
  hooks('saved', loadAnnotSaved);
  $('#annotList').addEventListener('click', async e => {
    const card = e.target.closest('.saved'); if (!card) return;
    if (e.target.dataset.act === 'open') openViewer(+card.dataset.doc, +card.dataset.page);
    if (e.target.dataset.act === 'rm') { await api(`/api/annotations/${card.dataset.id}`, { method: 'DELETE' }); loadAnnotSaved(); loadStats(); if (!$('#viewer').hidden) loadAnnots(); }
  });
  $('#annotList').addEventListener('focusout', e => {
    if (e.target.tagName === 'TEXTAREA') api(`/api/annotations/${e.target.closest('.saved').dataset.id}`, jsonBody('PATCH', { note: e.target.value }));
  });

  /* ================================================================ compare */
  const C = { res: null, show: { same: false, changed: true, only_a: true, only_b: true }, init: false };
  hooks('compare', () => {
    const docs = state.docs, a = $('#cmpA'), b = $('#cmpB');
    fillSelect(a, docs[1]?.id ?? docs[0]?.id); fillSelect(b, docs[0]?.id);
    if (!C.init && docs.length > 1) { a.value = docs[1].id; b.value = docs[0].id; C.init = true; }
    if (docs.length < 2) $('#cmpOut').innerHTML = `<div class="blank">Upload at least two PDFs to compare them.<br><button class="btn primary" style="margin-top:12px" data-sample>Load sample documents (includes two policy versions)</button></div>`;
    else if (!C.res) $('#cmpOut').innerHTML = '<div class="blank">Pick two documents — for example two versions of a policy or contract — and press <b>Compare</b>.</div>';
  });
  $('#cmpSwap').onclick = () => { const a = $('#cmpA'), b = $('#cmpB'), t = a.value; a.value = b.value; b.value = t; };
  document.addEventListener('click', e => { if (e.target.closest('[data-sample]')) loadSamples(); });
  $('#cmpForm').onsubmit = async e => {
    e.preventDefault();
    const a = +$('#cmpA').value, b = +$('#cmpB').value;
    if (!a || !b || a === b) return toast('Pick two different documents', true);
    $('#cmpOut').innerHTML = skeletons(3);
    try { C.res = await post('/api/compare', { doc_a: a, doc_b: b }); renderCompare(); }
    catch (err) { C.res = null; $('#cmpOut').innerHTML = `<div class="blank">${esc(err.message)}</div>`; }
  };
  const diffHtml = ops => ops.map(([k, t]) => k === 'del' ? `<del>${esc(t)}</del>` : k === 'ins' ? `<ins>${esc(t)}</ins>` : esc(t)).join('');
  const chips = (arr, cls = '') => arr.length ? arr.map(x => `<span class="tag ${cls}">${esc(x)}</span>`).join('') : '<span class="muted-note">—</span>';
  function renderCompare() {
    const r = C.res, k = r.counts, A_ = dn(r.a.name), B_ = dn(r.b.name);
    const labels = { same: 'Identical', changed: 'Changed', only_a: 'Only in A', only_b: 'Only in B' };
    const facts = Object.entries(r.facts).filter(([, v]) => v.only_a.length || v.only_b.length).map(([name, v]) => `
      <div class="fact-block"><h4>${name === 'Percentage' ? 'Percentages' : name + 's'}</h4><div class="three">
        <div><div class="col-h">Only in A</div>${chips(v.only_a, 'neg')}</div>
        <div><div class="col-h">In both</div>${chips(v.both)}</div>
        <div><div class="col-h">Only in B</div>${chips(v.only_b, 'pos')}</div></div></div>`).join('');
    $('#cmpOut').innerHTML = `
      <div class="cmp-head">
        <div class="cmp-sim"><b>${r.similarity}%</b><span>similar</span><div class="relbar"><i style="width:${r.similarity}%"></i></div></div>
        <div class="cmp-names"><div><span class="ab a">A</span> ${esc(A_)} <small>${r.a.pages}p · ${fmtNum(r.a.words)} words</small></div>
          <div><span class="ab b">B</span> ${esc(B_)} <small>${r.b.pages}p · ${fmtNum(r.b.words)} words</small></div></div>
      </div>
      <div class="cmp-chips" id="cmpChips">${Object.keys(labels).map(key => `<button class="cmp-chip ${key} ${C.show[key] ? 'on' : ''}" data-k="${key}">${labels[key]} <b>${k[key]}</b></button>`).join('')}</div>
      ${state.config.llm ? `<div class="card cmp-ai"><div class="row-between"><b>✨ Explain the differences</b><span><input id="cmpFocus" class="mini-input" style="width:200px;margin:0 6px 0 0" placeholder="Focus (optional), e.g. money"><button class="btn sm primary" id="cmpAi">Explain</button></span></div><div id="cmpAiOut"></div></div>` : ''}
      ${facts ? `<div class="card"><h3>What changed in the facts</h3><div class="sub">Dates, amounts and percentages found in each document.</div>${facts}</div>` : ''}
      <div class="card"><h3>Key terms</h3><div class="three" style="margin-top:8px">
        <div><div class="col-h">Only in A</div><div class="kw static">${chips(r.keywords.only_a)}</div></div>
        <div><div class="col-h">Shared</div><div class="kw static">${chips(r.keywords.shared)}</div></div>
        <div><div class="col-h">Only in B</div><div class="kw static">${chips(r.keywords.only_b)}</div></div></div></div>
      <div id="cmpItems"></div>`;
    renderCompareItems();
  }
  function renderCompareItems() {
    const r = C.res, items = r.items.filter(x => C.show[x.kind]);
    const side = (s, docId, diff, label) => s
      ? `<div class="cmp-side ${label}" data-doc="${docId}" data-page="${s.page}"><div class="cmp-tag"><span class="ab ${label}">${label.toUpperCase()}</span> page ${s.page}</div><div class="cmp-text">${diff ? diffHtml(diff) : esc(s.text)}</div></div>`
      : `<div class="cmp-side empty ${label}"><div class="cmp-text">— not in this document —</div></div>`;
    $('#cmpItems').innerHTML = items.length ? items.map(x => `
      <div class="cmp-row ${x.kind}"><div class="cmp-kind">${{ same: 'Identical', changed: `Changed · ${Math.round(x.similarity * 100)}% similar`, only_a: 'Only in A', only_b: 'Only in B' }[x.kind]}</div>
        <div class="cmp-pair">${side(x.a, r.a.id, x.diff_a, 'a')}${side(x.b, r.b.id, x.diff_b, 'b')}</div></div>`).join('')
      : '<div class="blank">Nothing to show with the current filters.</div>';
  }
  $('#cmpOut').addEventListener('click', async e => {
    const chip = e.target.closest('.cmp-chip');
    if (chip) { C.show[chip.dataset.k] = !C.show[chip.dataset.k]; chip.classList.toggle('on'); return renderCompareItems(); }
    const side = e.target.closest('.cmp-side[data-doc]');
    if (side) return openViewer(+side.dataset.doc, +side.dataset.page, [], side.querySelector('.cmp-text').textContent);
    if (e.target.id === 'cmpAi') {
      await busy(e.target, 'Thinking…', async () => {
        try { const r = await post('/api/compare/ai', { doc_a: C.res.a.id, doc_b: C.res.b.id, focus: $('#cmpFocus').value.trim() });
          $('#cmpAiOut').innerHTML = `<div class="ai-box prose">${md(r.summary)}</div>`; }
        catch (err) { toast(err.message, true); }
      });
    }
  });

  /* ================================================================ extract */
  const X = { res: null, type: 'all', q: '' };
  hooks('extract', () => {
    const n = state.selected.size;
    $('#exScope').textContent = n ? `Running on ${n} selected document${n > 1 ? 's' : ''}` : 'Select documents in the library';
    if (!state.config.llm) $('#exFields').title = 'Custom columns need a connected AI (see README)';
    if (!X.res) $('#exOut').innerHTML = `<div class="blank">Choose what to pull out and press <b>Extract</b>. Results are a table you can filter and download as CSV (opens in Excel).</div>`;
  });
  $('#exGo').onclick = async e => {
    const ids = [...state.selected]; if (!ids.length) return toast('Select at least one document in the library', true);
    const fields = $('#exFields').value.split(',').map(s => s.trim()).filter(Boolean);
    const groups = $$('#exGroups input:checked').map(i => i.value);
    if (!fields.length && !groups.length) return toast('Choose at least one type to extract', true);
    if (fields.length && !state.config.llm) return toast('Custom columns need a connected AI — add a free Gemini/Groq key (see README), or clear the columns box.', true);
    $('#exOut').innerHTML = skeletons(4);
    await busy(e.target, 'Extracting…', async () => {
      try { X.res = await post('/api/extract', { doc_ids: ids, groups, fields }); X.type = 'all'; X.q = ''; renderExtract(); }
      catch (err) { X.res = null; $('#exOut').innerHTML = `<div class="blank">${esc(err.message)}</div>`; }
    });
  };
  const exRows = () => X.res.rows.filter(r => (X.type === 'all' || r.type === X.type) &&
    (!X.q || Object.values(r).some(v => String(v).toLowerCase().includes(X.q))));
  function renderExtract() {
    const r = X.res, total = r.rows.length;
    if (!total) { $('#exOut').innerHTML = '<div class="blank">Nothing found. Try enabling more types, or select different documents.</div>'; return; }
    const types = Object.entries(r.counts);
    $('#exOut').innerHTML = `
      <div class="ex-bar">
        <div class="cmp-chips" id="exChips">${r.mode === 'rules' ? `<button class="cmp-chip on" data-t="all">All <b>${total}</b></button>${types.map(([t, n]) => `<button class="cmp-chip" data-t="${esc(t)}">${esc(t)} <b>${n}</b></button>`).join('')}` : `<span class="tag">${total} record${total > 1 ? 's' : ''}</span>`}</div>
        <input class="mini-input" id="exQ" placeholder="Filter results…" style="width:200px;margin:0">
        <button class="btn sm primary" id="exCsv">⬇ CSV</button>
      </div>
      <div class="table-wrap"><table class="dt"><thead><tr>${r.columns.map(c => `<th>${esc(c.charAt(0).toUpperCase() + c.slice(1))}</th>`).join('')}</tr></thead><tbody id="exBody"></tbody></table></div>
      <div class="muted-note" id="exNote"></div>`;
    renderExRows();
  }
  function renderExRows() {
    const r = X.res, rows = exRows();
    $('#exBody').innerHTML = rows.map((row, i) => `<tr data-i="${i}">${r.columns.map(c => {
      const v = row[c] ?? '';
      if (c === 'type') return `<td><span class="tag t-${String(v).toLowerCase()}">${esc(v)}</span></td>`;
      if (c === 'value') return `<td class="v">${esc(v)}</td>`;
      if (c === 'context') return `<td class="ctx">${hl(String(v), [row.value])}</td>`;
      if (c === 'document') return `<td class="nw">${esc(dn(v))}</td>`;
      return `<td class="${c === 'page' ? 'nw' : ''}">${esc(v)}</td>`;
    }).join('')}</tr>`).join('');
    $('#exNote').textContent = `${rows.length} of ${r.rows.length} rows · click a row to open its page`;
    X.view = rows;
  }
  $('#exOut').addEventListener('click', e => {
    const chip = e.target.closest('#exChips .cmp-chip');
    if (chip) { X.type = chip.dataset.t; $$('#exChips .cmp-chip').forEach(c => c.classList.toggle('on', c === chip)); return renderExRows(); }
    if (e.target.id === 'exCsv') {
      const q = v => { v = String(v ?? ''); return /[",\n\r]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };
      const cols = X.res.columns, lines = [cols.map(c => q(c.charAt(0).toUpperCase() + c.slice(1))).join(',')];
      X.view.forEach(r => lines.push(cols.map(c => q(r[c])).join(',')));
      download(new Blob(['﻿' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' }), 'docintel-extract.csv');
      return toast(`Downloaded ${X.view.length} rows`);
    }
    const tr = e.target.closest('#exBody tr');
    if (tr) { const row = X.view[+tr.dataset.i]; if (row.doc_id && row.page) openViewer(row.doc_id, +row.page, row.value ? [String(row.value)] : [], row.context || ''); }
  });
  $('#exOut').addEventListener('input', e => { if (e.target.id === 'exQ') { X.q = e.target.value.trim().toLowerCase(); renderExRows(); } });

  /* ================================================================ study */
  const S = { mode: 'questions', seed: 0, quiz: null, deck: null, items: {}, faq: {} };
  const badge = mode => `<span class="mode-badge ${mode}">${mode === 'llm' ? '✨ Written by AI' : 'Auto-generated'}</span>${mode === 'llm' ? '' : '<span class="muted-note hide-sm"> connect an AI for sharper questions</span>'}`;
  hooks('study', () => {
    const sel = $('#stDoc'), prev = sel.value;
    fillSelect(sel, [...state.selected][0] ?? state.docs[0]?.id);
    if (!prev && state.selected.size) sel.value = String([...state.selected][0]);
    renderStudy();
  });
  $('#stDoc').onchange = () => { S.quiz = null; S.deck = null; renderStudy(); };
  $('#stSeg').addEventListener('click', e => {
    const b = e.target.closest('.seg-btn'); if (!b) return;
    S.mode = b.dataset.mode; $$('#stSeg .seg-btn').forEach(x => x.classList.toggle('active', x === b)); renderStudy();
  });
  const stDoc = () => +$('#stDoc').value;
  function renderStudy() {
    const body = $('#stBody');
    if (!state.docs.length) { body.innerHTML = '<div class="blank">Upload a document to start studying it.</div>'; return; }
    ({ questions: stQuestions, faq: stFaq, quiz: stQuiz, cards: stCards })[S.mode](stDoc());
  }
  const pageLink = (p, id) => p ? `<button class="link-btn" data-open="${id}:${p}">p.${p} ↗</button>` : '';

  async function stQuestions(id) {
    const body = $('#stBody'); body.innerHTML = skeletons(3);
    const s = SUG[id] || await loadSug(id);
    if (S.mode !== 'questions' || stDoc() !== id) return;
    body.innerHTML = `<div class="row-between"><span>${badge(s.mode)}</span><button class="btn sm" id="stRefresh">↻ New questions</button></div>
      <div class="q-list">${s.questions.map(q => `<button class="q-card" data-q="${esc(q)}"><span>${esc(q)}</span><em>Ask →</em></button>`).join('') || '<div class="blank">No suggestions for this document.</div>'}</div>`;
  }
  async function stFaq(id) {
    const body = $('#stBody'); body.innerHTML = skeletons(4);
    try {
      const f = S.faq[id] || (S.faq[id] = await post(`/api/documents/${id}/faq`, {}));
      if (S.mode !== 'faq' || stDoc() !== id) return;
      body.innerHTML = `<div class="row-between"><span>${badge(f.mode)}</span><span><button class="btn sm" id="faqCopy">Copy as Markdown</button> <button class="btn sm" id="stRefresh">↻ Regenerate</button></span></div>
        ${f.items.map((it, i) => `<details class="faq-item" ${i === 0 ? 'open' : ''}><summary>${esc(it.q)}</summary>
          <div class="prose">${md(it.a)}</div><div class="faq-foot">${pageLink(it.page, id)}</div></details>`).join('') || '<div class="blank">Not enough text to build an FAQ.</div>'}`;
    } catch (err) { body.innerHTML = `<div class="blank">${esc(err.message)}</div>`; }
  }

  /* quiz + flashcards share the same generated items */
  async function getItems(id, n) {
    const key = `${id}:${n}:${S.seed}`;
    return S.items[key] || (S.items[key] = await post(`/api/documents/${id}/quiz`, { n, seed: S.seed }));
  }
  function stQuiz(id) {
    const body = $('#stBody'), q = S.quiz;
    if (!q || q.docId !== id) {
      body.innerHTML = `<div class="card st-start"><h3>Test yourself</h3><div class="sub">Multiple-choice questions built from this document, with the page to check each answer.</div>
        <div class="seg" id="qN"><button class="seg-btn" data-n="5">5</button><button class="seg-btn active" data-n="8">8</button><button class="seg-btn" data-n="12">12</button><button class="seg-btn" data-n="15">15</button></div>
        <div style="margin-top:14px"><button class="btn primary" id="qStart">Start quiz</button></div></div>`;
      return;
    }
    if (q.i >= q.items.length) return quizResults();
    const it = q.items[q.i], done = q.picked[q.i] != null;
    body.innerHTML = `<div class="quiz">
      <div class="q-prog"><span>Question ${q.i + 1} of ${q.items.length}</span><span>${q.score} correct</span></div>
      <div class="relbar"><i style="width:${(q.i / q.items.length) * 100}%"></i></div>
      <div class="q-text">${esc(it.q).replace(/_____/g, '<span class="blank-slot">&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;</span>')}</div>
      <div class="opts">${it.options.map((o, i) => {
        const cls = !done ? '' : i === it.answer ? 'right' : i === q.picked[q.i] ? 'wrong' : 'dim';
        return `<button class="opt ${cls}" data-i="${i}" ${done ? 'disabled' : ''}><kbd>${i + 1}</kbd><span>${esc(o)}</span></button>`;
      }).join('')}</div>
      ${done ? `<div class="reveal ${q.picked[q.i] === it.answer ? 'ok' : 'bad'}"><b>${q.picked[q.i] === it.answer ? 'Correct!' : 'Not quite.'}</b> ${esc(it.explanation || '')} ${pageLink(it.page, id)}
        <div style="margin-top:10px"><button class="btn primary" id="qNext">${q.i + 1 < q.items.length ? 'Next →' : 'See results'}</button></div></div>` : ''}</div>`;
  }
  function quizResults() {
    const q = S.quiz, n = q.items.length, p = Math.round(100 * q.score / n);
    const missed = q.items.map((it, i) => ({ it, i })).filter(x => q.picked[x.i] !== x.it.answer);
    $('#stBody').innerHTML = `<div class="card st-result"><div class="big">${q.score}<small>/${n}</small></div>
      <div class="sub">${p}% — ${p >= 90 ? 'Excellent!' : p >= 70 ? 'Good work.' : p >= 50 ? 'Getting there — review the misses below.' : 'Worth another pass through the document.'}</div>
      <div class="relbar" style="max-width:300px;margin:8px auto 16px"><i style="width:${p}%"></i></div>
      <div class="btn-row">${missed.length ? '<button class="btn primary" id="qRetry">Retry missed</button>' : ''}<button class="btn" id="qNew">New quiz</button><button class="btn" id="qToCards">Study as flashcards</button></div></div>
      ${missed.length ? `<h4 class="sec-title">To review</h4>${missed.map(({ it, i }) => `<div class="card miss"><div class="q-text sm">${esc(it.q)}</div>
        <div class="miss-row"><span class="tag neg">You: ${esc(it.options[q.picked[i]] ?? '—')}</span><span class="tag pos">Answer: ${esc(it.options[it.answer])}</span> ${pageLink(it.page, q.docId)}</div></div>`).join('')}` : ''}`;
  }
  async function startQuiz(items, id) {
    S.quiz = { docId: id, items, i: 0, picked: [], score: 0 }; stQuiz(id);
  }
  function pickOpt(i) {
    const q = S.quiz; if (!q || q.picked[q.i] != null) return;
    q.picked[q.i] = i; if (i === q.items[q.i].answer) q.score++; stQuiz(q.docId);
  }

  async function stCards(id) {
    const body = $('#stBody'), d = S.deck;
    if (!d || d.docId !== id) {
      body.innerHTML = skeletons(2);
      try {
        const r = await getItems(id, 12);
        if (S.mode !== 'cards' || stDoc() !== id) return;
        S.deck = { docId: id, items: r.items, order: r.items.map((_, i) => i), i: 0, flipped: false, known: new Set(), mode: r.mode };
        return stCards(id);
      } catch (err) { body.innerHTML = `<div class="blank">${esc(err.message)}</div>`; return; }
    }
    if (d.i >= d.order.length) {
      body.innerHTML = `<div class="card st-result"><div class="big">${d.known.size}<small>/${d.items.length}</small></div><div class="sub">cards marked as known</div>
        <div class="btn-row"><button class="btn primary" id="cRestart">Study again</button><button class="btn" id="cShuffle">Shuffle &amp; restart</button></div></div>`;
      return;
    }
    const it = d.items[d.order[d.i]];
    body.innerHTML = `<div class="row-between"><span>${badge(d.mode)}</span><span class="muted-note">Card ${d.i + 1} of ${d.order.length} · ${d.known.size} known</span></div>
      <div class="relbar"><i style="width:${(d.i / d.order.length) * 100}%"></i></div>
      <div class="flash ${d.flipped ? 'flipped' : ''}" id="flash" tabindex="0" role="button" aria-label="Flip card">
        <div class="face">${d.flipped ? `<div class="f-label">Answer</div><div class="f-answer">${esc(it.options[it.answer])}</div><div class="f-expl">${esc(it.explanation || '')}</div>${pageLink(it.page, id)}`
                                     : `<div class="f-label">Question</div><div class="f-q">${esc(it.q).replace(/_____/g, '<span class="blank-slot">&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;</span>')}</div><div class="f-hint">Click or press Space to flip</div>`}</div></div>
      <div class="btn-row"><button class="btn" id="cPrev" ${d.i === 0 ? 'disabled' : ''}>←</button><button class="btn" id="cAgain">↺ Again</button><button class="btn primary" id="cKnown">✓ Got it</button><button class="btn" id="cNext">→</button></div>`;
  }
  const flip = () => { if (S.deck) { S.deck.flipped = !S.deck.flipped; stCards(S.deck.docId); } };
  const advance = (delta, known) => {
    const d = S.deck; if (!d) return;
    const idx = d.order[d.i];
    if (known === true) d.known.add(idx); if (known === false) { d.known.delete(idx); d.order.push(idx); }
    d.i = Math.max(0, d.i + delta); d.flipped = false; stCards(d.docId);
  };

  $('#stBody').addEventListener('click', async e => {
    const t = e.target, id = stDoc(), open = t.closest('[data-open]');
    if (open) { const [d, p] = open.dataset.open.split(':'); return openViewer(+d, +p); }
    const q = t.closest('.q-card'); if (q) return askAbout(id, q.dataset.q);
    if (t.id === 'stRefresh') {
      delete SUG[id]; delete S.faq[id];
      if (S.mode === 'faq') { try { S.faq[id] = await post(`/api/documents/${id}/faq`, { refresh: true }); } catch (err) { toast(err.message, true); } }
      else { try { SUG[id] = await api(`/api/documents/${id}/suggestions?refresh=true`); } catch (err) { toast(err.message, true); } }
      return renderStudy();
    }
    if (t.id === 'faqCopy') { const f = S.faq[id]; navigator.clipboard.writeText(f.items.map(i => `**${i.q}**\n${i.a}`).join('\n\n')); return toast('FAQ copied'); }
    if (t.closest('#qN .seg-btn')) { $$('#qN .seg-btn').forEach(b => b.classList.toggle('active', b === t.closest('.seg-btn'))); return; }
    if (t.id === 'qStart') {
      const n = +($('#qN .active')?.dataset.n || 8);
      return busy(t, 'Building quiz…', async () => { try { const r = await getItems(id, n); S.lastN = n; await startQuiz(r.items, id); } catch (err) { toast(err.message, true); } });
    }
    const opt = t.closest('.opt'); if (opt) return pickOpt(+opt.dataset.i);
    if (t.id === 'qNext') { S.quiz.i++; return stQuiz(id); }
    if (t.id === 'qRetry') { const q = S.quiz; return startQuiz(q.items.filter((it, i) => q.picked[i] !== it.answer), id); }
    if (t.id === 'qNew') { S.seed++; S.quiz = null; S.deck = null; return stQuiz(id); }
    if (t.id === 'qToCards') { S.mode = 'cards'; $$('#stSeg .seg-btn').forEach(x => x.classList.toggle('active', x.dataset.mode === 'cards')); S.deck = null; return renderStudy(); }
    if (t.closest('#flash')) return flip();
    if (t.id === 'cKnown') return advance(1, true);
    if (t.id === 'cAgain') return advance(1, false);
    if (t.id === 'cNext') return advance(1);
    if (t.id === 'cPrev') return advance(-1);
    if (t.id === 'cRestart') { S.deck.i = 0; S.deck.order = S.deck.items.map((_, i) => i); S.deck.known.clear(); return stCards(id); }
    if (t.id === 'cShuffle') { const d = S.deck; d.order = d.items.map((_, i) => i).sort(() => Math.random() - .5); d.i = 0; d.known.clear(); return stCards(id); }
  });
  document.addEventListener('keydown', e => {
    if (state.tab !== 'study' || typing() || e.ctrlKey || e.metaKey) return;
    if (S.mode === 'quiz' && S.quiz) {
      if (/^[1-4]$/.test(e.key)) pickOpt(+e.key - 1);
      else if (e.key === 'Enter' && S.quiz.picked[S.quiz.i] != null && S.quiz.i < S.quiz.items.length) { S.quiz.i++; stQuiz(S.quiz.docId); }
    } else if (S.mode === 'cards' && S.deck) {
      if (e.key === ' ') { e.preventDefault(); flip(); }
      else if (e.key === 'ArrowRight') advance(1); else if (e.key === 'ArrowLeft') advance(-1);
    }
  });

  /* ================================================================ report */
  const modal = $('#reportModal');
  $('#reportBtn').onclick = () => {
    const n = state.selected.size;
    $('#rpScope').textContent = n ? `Covers the ${n} document${n > 1 ? 's' : ''} selected in your library.` : 'Select at least one document in the library first.';
    const chat = $('#rpChat'); chat.disabled = !state.chatId; chat.checked = !!state.chatId;
    $('#rpChatNote').textContent = state.chatId ? '' : '(ask something first)';
    modal.hidden = false; $('#rpTitle').focus();
  };
  const closeModal = () => { modal.hidden = true; };
  $('#rpClose').onclick = $('#rpCancel').onclick = closeModal;
  modal.addEventListener('pointerdown', e => { if (e.target === modal) closeModal(); });
  $('#rpFormat').addEventListener('click', e => { const b = e.target.closest('.seg-btn'); if (b) $$('#rpFormat .seg-btn').forEach(x => x.classList.toggle('active', x === b)); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !modal.hidden) closeModal(); });
  $('#reportForm').onsubmit = async e => {
    e.preventDefault();
    const ids = [...state.selected]; if (!ids.length) return toast('Select at least one document in the library', true);
    const fmt = $('#rpFormat .active').dataset.fmt;
    await busy($('#rpGo'), 'Building…', async () => {
      try {
        const { blob, name } = await fetchFile('/api/report', {
          title: $('#rpTitle').value.trim() || 'DocIntel report', format: fmt, doc_ids: ids, chat_id: state.chatId,
          include: { summaries: $('#rpSummaries').checked, facts: $('#rpFacts').checked, chat: $('#rpChat').checked && !!state.chatId,
                     bookmarks: $('#rpMarks').checked, annotations: $('#rpAnnots').checked } });
        download(blob, name); toast('Report downloaded'); closeModal();
      } catch (err) { toast(err.message, true); }
    });
  };
})();
