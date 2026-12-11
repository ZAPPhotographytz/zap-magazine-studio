/* ZAP Magazine Studio · UI */
const TOKEN = (window.__ZMS__ && window.__ZMS__.token) || new URLSearchParams(location.search).get("t") || "";
const API = (window.__ZMS__ && window.__ZMS__.api) || "";
const S = { view: "home", slug: null, proj: null, photos: {}, filter: "all", active: 0, light: null, pages: 30, tw: 170 };

async function api(path, body) {
  // (engine runs locally on this Mac)
  const r = await fetch(API + path, { method: body ? "POST" : "GET", headers: { "Content-Type": "application/json", "X-ZMS-Token": TOKEN },
    body: body ? JSON.stringify(body) : undefined });
  const j = await r.json();
  if (!r.ok || j.error) throw new Error(j.error || r.statusText);
  return j;
}
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const file = (rel) => `${API}/files/${S.slug}/${rel}${TOKEN ? "?t=" + TOKEN : ""}`;
const thumb = n => file("03_analysis/thumbs/" + encodeURIComponent(S.photos[n]?.proxy || n));
const proxy = n => file("03_analysis/proxies/" + encodeURIComponent(S.photos[n]?.proxy || n));
function toast(msg, err) { const t = $("#toast"); t.textContent = msg; t.className = "toast" + (err ? " err" : ""); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), 3600); }

// ------------------------------------------------------------------ jobs
async function runJob(title, start) {
  $("#busyTitle").textContent = title; $("#busyFill").style.width = "2%"; $("#busyMsg").textContent = "";
  $("#busy").classList.remove("hidden");
  try {
    const { job } = await start();
    while (true) {
      await new Promise(r => setTimeout(r, 700));
      const j = await api("/api/jobs/" + job);
      $("#busyFill").style.width = Math.max(2, j.progress * 100) + "%"; $("#busyMsg").textContent = j.message || "";
      if (j.status === "done") return j.result;
      if (j.status === "error") throw new Error(j.error);
    }
  } finally { $("#busy").classList.add("hidden"); }
}

// ------------------------------------------------------------------ navigation
function go(v) {
  if (v !== "home" && !S.slug) return;
  if (["choose", "story", "export"].includes(v)) { toast("This step arrives in the next stage of the build."); return; }
  S.view = v; (async function start() {
  // the engine takes a few seconds to start inside the app
  for (let i = 0; i < 60; i++) {
    try { await api("/api/state"); break; } catch (e) { await new Promise(r => setTimeout(r, 500)); }
  }
  render();
})();
}
document.querySelectorAll("#steps button").forEach(b => b.onclick = () => go(b.dataset.s));

async function openProject(slug) {
  const j = await api("/api/projects/" + slug);
  S.slug = slug; S.proj = j.project; S.photos = j.photos; S.active = 0;
  S.pages = S.proj.issue?.pages || 30;
  S.view = S.proj.status === "importing" ? "home" : (S.proj.preview && S.proj.status === "culled" ? "cull" : "cull");
  if (S.proj.status === "importing") {
    try { await runJob("Preparing photos", () => api(`/api/projects/${slug}/prepare`, {})); }
    catch (e) { showError(e.message); return; }
    return openProject(slug);
  }
  S._filterSet = false; _names = null;
  (async function start() {
  // the engine takes a few seconds to start inside the app
  for (let i = 0; i < 60; i++) {
    try { await api("/api/state"); break; } catch (e) { await new Promise(r => setTimeout(r, 500)); }
  }
  render();
})();
}

function render() {
  $("#steps").classList.toggle("off", S.view === "home");
  document.querySelectorAll("#steps button").forEach(b => b.classList.toggle("on", b.dataset.s === S.view));
  $("#projname").textContent = S.view === "home" ? "" : (S.proj?.name || "");
  ({ home: renderHome, cull: renderCull, pages: renderPages })[S.view]();
}

// ------------------------------------------------------------------ home
async function renderHome() {
  const st = await api("/api/state");
  S.settings = st.settings;
  const cards = st.projects.map(p => `
    <div class="card" onclick="openProject('${p.slug}')">
      <div class="cov" style="background-image:url('${p.cover ? `${API}/files/${p.slug}/03_analysis/thumbs/${encodeURIComponent(p.cover)}${TOKEN ? "?t=" + TOKEN : ""}` : ""}')"></div>
      <div class="t">${esc(p.name)}</div>
      <div class="m">${p.count} photos · ${statusText(p.status)}</div>
    </div>`).join("");
  $("#view").innerHTML = `
    <section class="home">
      <h1>Every shoot, <em>an issue.</em></h1>
      <p class="lead">Choose a finished wedding or couple shoot. Claude culls it with your select-photos skill, then you shape the magazine.</p>
      ${st.settings.has_api_key ? "" : `<p class="trim" style="display:inline-block;margin:-14px 0 28px">No Claude key yet: culling runs in demo mode. Add your Anthropic API key in Settings (⚙).</p>`}
      <div class="cards">
        <div class="card new" onclick="newProject()"><div class="cov"><b>+</b><span>New magazine</span></div><div class="t">&nbsp;</div></div>
        ${cards}
      </div>
    </section>`;
}
const statusText = s => ({ importing: "importing", ready_to_cull: "ready to cull", culled: "culled" }[s] || s || "");

function newProject() {
  S.np = { name: "", kind: "wedding", source: "" };
  $("#modalBody").innerHTML = `
    <h2>New magazine</h2>
    <div class="field"><label>Name</label><input id="npName" placeholder="Amina & Karim"><div class="hint">Usually the couple's names. You can change how they print later.</div></div>
    <div class="field"><label>Shoot</label><div class="seg" id="npKind">
      <button data-k="wedding" class="on">Wedding</button><button data-k="couple">Couple shoot</button><button data-k="other">Other shoot</button></div></div>
    <div class="field"><label>Photos folder</label>
      <div style="display:flex;gap:8px"><input id="npSrc" placeholder="Choose the unzipped Pixieset folder" style="flex:1"><button class="btn" onclick="pickFolder()">Choose…</button></div>
      <div class="hint">Your originals are never moved or changed. The app links to them and makes its own previews.</div>
      <div id="npPicker"></div></div>
    <div class="actions"><button class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn gold" onclick="createProject()">Import photos</button></div>`;
  $("#modal").classList.remove("hidden");
  $("#npKind").onclick = e => { const b = e.target.closest("button"); if (!b) return; S.np.kind = b.dataset.k; [...$("#npKind").children].forEach(x => x.classList.toggle("on", x === b)); };
  $("#npName").focus();
}
function closeModal() { $("#modal").classList.add("hidden"); }

async function pickFolder() {
  // In the Mac app a native folder dialog opens; in a browser we show a simple folder browser.
  if (window.__TAURI__?.dialog) {
    const p = await window.__TAURI__.dialog.open({ directory: true, title: "Choose the photos folder" });
    if (p) $("#npSrc").value = p; return;
  }
  browse($("#npSrc").value || "");
}
async function browse(path) {
  try {
    const j = await api("/api/browse?path=" + encodeURIComponent(path));
    $("#npPicker").innerHTML = `<div class="picker" style="margin-top:10px">
      <div class="path"><button class="btn" onclick="browse('${esc(j.parent)}')">↑</button><b>${esc(j.path)}</b><span style="margin-left:auto">${j.images} photos here</span>
      <button class="btn gold" onclick="$('#npSrc').value='${esc(j.path).replace(/'/g, "\\'")}';$('#npPicker').innerHTML=''">Use</button></div>
      <ul>${j.dirs.map(d => `<li onclick="browse('${esc((j.path + "/" + d).replace(/'/g, "\\'"))}')">📁 ${esc(d)}</li>`).join("") || "<li>No subfolders</li>"}</ul></div>`;
  } catch (e) { toast(e.message, true); }
}
async function createProject() {
  const name = $("#npName").value.trim(), source = $("#npSrc").value.trim();
  if (!name || !source) return toast("Add a name and choose the photos folder.", true);
  closeModal();
  try {
    const r = await runJob("Preparing photos", async () => { const j = await api("/api/projects", { name, source, kind: S.np.kind }); S.slug = j.slug; return j; });
    await openProject(S.slug);
  } catch (e) { showError(e.message); renderHome(); }
}

function openSettings() {
  const st = S.settings || {};
  $("#modalBody").innerHTML = `
    <h2>Settings</h2>
    <div class="field"><label>Anthropic API key</label><input id="stKey" type="password" placeholder="${st.has_api_key ? "Saved in your Mac Keychain (paste to replace)" : "sk-ant-…"}">
      <div class="hint">Used for culling and story writing. Stored in your Mac's Keychain, never in a file.</div></div>
    <div class="field"><label>Culling model</label><select id="stModel">
      ${["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"].map(m => `<option ${m === st.model ? "selected" : ""}>${m}</option>`).join("")}</select>
      <div class="hint">Sonnet is the best balance of judgement and cost for culling.</div></div>
    <div class="actions"><button class="btn ghost" onclick="closeModal()">Close</button><button class="btn gold" onclick="saveSettings()">Save</button></div>`;
  $("#modal").classList.remove("hidden");
}
async function saveSettings() {
  const body = { model: $("#stModel").value }; const k = $("#stKey").value.trim(); if (k) body.api_key = k;
  S.settings = await api("/api/settings", body); closeModal(); toast("Settings saved"); if (S.view === "home") renderHome();
}

// ------------------------------------------------------------------ cull
const sel = () => S.proj.selection || {};
const chapters = () => (S.proj.issue = S.proj.issue || {}, S.proj.issue.chapters = S.proj.issue.chapters || []);
const picked = () => new Set(chapters().flatMap(c => c.files));
let _names = null;
function names() { return _names && _names.n === Object.keys(S.photos).length ? _names.list : (_names = { n: Object.keys(S.photos).length, list: Object.keys(S.photos).sort() }).list; }
function reviewSet() { return new Set((sel().review || []).map(r => r.file)); }
function filtered() {
  const all = names(), p = picked(), a = new Set(sel().album || []), rv = reviewSet();
  return ({
    all: () => all, picks: () => chapters().flatMap(c => c.files), album: () => all.filter(n => a.has(n)),
    review: () => all.filter(n => rv.has(n) || (S.photos[n].flags || []).length), rest: () => all.filter(n => !p.has(n)),
  })[S.filter]();
}
const CHUNK = 300;
function renderCull() {
  if (S.proj.status === "culled" && !S._filterSet) { S.filter = "picks"; S._filterSet = true; }
  $("#view").innerHTML = `
  <section class="cull">
    <div class="left" id="left">
      <div class="tools">
        <div class="tabs" id="tabs"></div>
        <div class="size">Size <input type="range" min="110" max="320" value="${S.tw}" oninput="S.tw=+this.value;$('#grid').style.setProperty('--tw',this.value+'px')"></div>
      </div>
      <div class="grid" id="grid" style="--tw:${S.tw}px"></div>
      <div id="more" style="height:40px"></div>
    </div>
    <aside class="side" id="side"></aside>
  </section>`;
  renderTabs(); renderGrid(); renderSide(); wireGrid();
}
function renderTabs() {
  const p = picked(), a = new Set(sel().album || []), rv = reviewSet();
  const rvN = names().filter(n => rv.has(n) || (S.photos[n].flags || []).length).length;
  const tabs = [["all", "All", names().length], ["picks", "Magazine picks", p.size], ["album", "Album select", a.size], ["review", "Check", rvN], ["rest", "Not picked", names().length - p.size]];
  $("#tabs").innerHTML = tabs.map(([k, l, n]) => `<button class="${S.filter === k ? "on" : ""}" onclick="S.filter='${k}';renderGrid();renderTabs()">${l}<i>${n}</i></button>`).join("");
}
function renderGrid() {
  const list = filtered(); S._list = list; S._shown = 0;
  const g = $("#grid"); g.innerHTML = list.length ? "" : `<div class="empty">Nothing here</div>`;
  $("#left").scrollTop = 0; moreGrid();
}
function moreGrid() {
  const list = S._list, p = picked(), a = new Set(sel().album || []);
  const next = list.slice(S._shown, S._shown + CHUNK);
  if (!next.length) return;
  $("#grid").insertAdjacentHTML("beforeend", next.map(n => tile(n, p, a)).join(""));
  S._shown += next.length;
}
function wireGrid() {
  const grid = $("#grid"), left = $("#left");
  left.onscroll = () => { if (left.scrollTop + left.clientHeight > left.scrollHeight - 900) moreGrid(); };
  grid.onclick = e => {
    const el = e.target.closest(".ph"); if (!el) return;
    const n = el.dataset.n;
    if (e.target.dataset.z || S.proj.status !== "culled") return openLight(n, S._list);
    togglePick(n);
  };
  grid.oncontextmenu = e => { const el = e.target.closest(".ph"); if (!el) return; e.preventDefault(); toggleCoverCand(el.dataset.n); };
  grid.ondragstart = e => { const el = e.target.closest(".ph"); if (el) e.dataTransfer.setData("text/plain", el.dataset.n); };
}
function tile(n, p, a) {
  const ph = S.photos[n], t = (S.proj.tags || {})[n] || {};
  const inP = p.has(n), flags = ph.flags || [], rv = (sel().review || []).find(r => r.file === n);
  const isCov = (sel().cover_candidates || []).includes(n);
  return `<div class="ph ${inP ? "pick" : (S.proj.status === "culled" && !a.has(n) ? "out" : "")}" data-n="${esc(n)}" draggable="true" title="${esc(n)}${t.note ? " · " + esc(t.note) : ""}">
    <img loading="lazy" src="${thumb(n)}">
    ${inP ? `<span class="badge">${esc(chapterOf(n)?.title || "")}</span>` : (a.has(n) ? `<span class="badge">album</span>` : "")}
    ${flags.length || rv ? `<span class="flag">${rv ? "eyes?" : flags.join(" ")}</span>` : ""}
    ${isCov ? `<span class="cv">cover</span>` : ""}
    <button class="zoom" data-z="1">⤢</button></div>`;
}
function refreshTile(n) {
  const el = document.querySelector(`.ph[data-n="${CSS.escape(n)}"]`); if (!el) return;
  el.outerHTML = tile(n, picked(), new Set(sel().album || []));
}
const chapterOf = n => chapters().find(c => c.files.includes(n));
function estPages() { const ch = chapters(); return ch.length ? 3 + ch.length + ch.reduce((s, c) => s + Math.max(0, c.files.length - 1), 0) : 0; }
function renderSide() {
  const p = picked(), culled = S.proj.status === "culled", usage = sel().usage, mode = sel().mode;
  const eye = sel().eye_check || "";
  $("#side").innerHTML = `
      <h3>The issue</h3>
      <div class="sum">${p.size} photos in ${chapters().length} chapters · about ${estPages()} pages</div>
      <div class="runbox">
        <div class="row"><div class="seg">${[20, 30, 40].map(n => `<button class="${S.pages === n ? "on" : ""}" onclick="S.pages=${n};renderSide()">${n} pages</button>`).join("")}</div></div>
        <div class="row" style="margin-top:12px"><button class="btn gold" style="flex:1" onclick="runCull()">${culled ? "Cull again with Claude" : "Cull with Claude"}</button></div>
        <div class="note">${culled ? (mode === "claude" ? `Culled by Claude (select-photos skill).${usage ? ` ${Math.round((usage.input || 0) / 1000)}k tokens in, ${Math.round((usage.output || 0) / 1000)}k out.` : ""}${eye && eye !== "done" ? ` Eye check ${esc(eye.split(" (")[0])}.` : ""}` : "Demo pick (no Claude key). Add your key in Settings for a real cull.")
          : "Claude follows your select-photos skill: coverage, expression, composition, focus, no duplicates, closed-eye swaps."}</div>
      </div>
      ${culled ? `
      <div class="label">Cover candidates <span style="text-transform:none;letter-spacing:0;color:var(--dim)">· right-click a photo to add</span></div>
      <div class="covers">${(sel().cover_candidates || []).map(n => `<div class="c ${S.proj.issue.cover?.image === n ? "on" : ""}" style="background-image:url('${thumb(n)}')" onclick="setCover('${esc(n)}')" title="${esc(n)}"></div>`).join("") || `<span class="sum">None yet</span>`}</div>
      <div class="label">Chapters <span style="text-transform:none;letter-spacing:0;color:var(--dim)">· click a chapter, then click photos to add them</span></div>
      <div id="chaps">${chapters().map((c, i) => chap(c, i)).join("")}</div>
      <button class="btn" onclick="addChapter()">+ Add chapter</button>
      <div style="margin-top:22px"><button class="btn gold" style="width:100%" onclick="go('pages')">See the pages →</button></div>` : ""}`;
  wireSide();
}
function chap(c, i) {
  return `<div class="chap ${i === S.active ? "active" : ""}" data-i="${i}" onclick="if(!event.target.closest('input,button,.t')){S.active=${i};renderSide()}">
    <div class="hd"><input value="${esc(c.title)}" onchange="chapters()[${i}].title=this.value;save()"><small>${c.files.length}</small>
      <button class="x" title="Remove chapter" onclick="removeChapter(${i})">✕</button></div>
    <div class="strip" data-i="${i}">${c.files.map(n => `<div class="t ${c.opener === n ? "op" : ""}" draggable="true" data-n="${esc(n)}" data-i="${i}" title="Double-click: make opener" style="background-image:url('${thumb(n)}')"></div>`).join("")}</div></div>`;
}
function wireSide() {
  document.querySelectorAll(".strip .t").forEach(d => d.ondragstart = e => e.dataTransfer.setData("text/plain", d.dataset.n));
  document.querySelectorAll(".strip").forEach(s => {
    s.ondragover = e => { e.preventDefault(); s.classList.add("over"); };
    s.ondragleave = () => s.classList.remove("over");
    s.ondrop = e => {
      e.preventDefault(); s.classList.remove("over");
      const n = e.dataTransfer.getData("text/plain"); if (!n || !S.photos[n]) return;
      moveTo(n, +s.dataset.i, e.target.closest(".t")?.dataset.n);
    };
  });
  document.querySelectorAll(".strip .t").forEach(t => {
    t.ondblclick = () => { chapters()[+t.dataset.i].opener = t.dataset.n; save(); renderSide(); };
    t.onclick = () => openLight(t.dataset.n, chapters()[+t.dataset.i].files);
  });
}
function afterChange(ns) { save(); renderSide(); renderTabs(); (ns || []).forEach(refreshTile); }
function togglePick(n) {
  const c = chapterOf(n);
  if (c) { c.files = c.files.filter(x => x !== n); if (c.opener === n) c.opener = c.files[0] || null; }
  else {
    if (!chapters().length) chapters().push({ title: "Chapter 1", opener: null, files: [] });
    S.active = Math.min(S.active, chapters().length - 1);
    const ch = chapters()[S.active], order = names();
    ch.files.push(n); ch.files.sort((a, b) => order.indexOf(a) - order.indexOf(b)); if (!ch.opener) ch.opener = ch.files[0];
  }
  afterChange([n]);
}
function moveTo(n, to, before) {
  chapters().forEach(c => { c.files = c.files.filter(x => x !== n); if (c.opener === n) c.opener = c.files[0] || null; });
  const ch = chapters()[to]; const idx = before ? ch.files.indexOf(before) : -1;
  if (idx >= 0) ch.files.splice(idx, 0, n); else ch.files.push(n);
  if (!ch.opener) ch.opener = n;
  afterChange([n]);
}
function addChapter() { chapters().push({ title: "New chapter", opener: null, files: [] }); S.active = chapters().length - 1; save(); renderSide(); }
function removeChapter(i) {
  const c = chapters()[i]; if (c.files.length && !confirmInline(i)) return;
  const gone = c.files.slice(); chapters().splice(i, 1); S.active = 0; afterChange(gone);
}
function confirmInline(i) { const el = document.querySelector(`.chap[data-i="${i}"] .x`); if (el.dataset.sure) return true; el.dataset.sure = 1; el.textContent = "remove?"; setTimeout(() => { if (el) { el.textContent = "✕"; delete el.dataset.sure; } }, 2500); return false; }
function setCover(n) { S.proj.issue.cover = Object.assign({}, S.proj.issue.cover, { image: n }); save(); renderSide(); }
function toggleCoverCand(n) {
  const s = sel(); s.cover_candidates = s.cover_candidates || [];
  s.cover_candidates = s.cover_candidates.includes(n) ? s.cover_candidates.filter(x => x !== n) : [...s.cover_candidates, n];
  S.proj.selection = s; save({ selection: s }); renderSide(); refreshTile(n);
}
let saveT;
function save(extra) {
  clearTimeout(saveT);
  saveT = setTimeout(() => api(`/api/projects/${S.slug}/update`, Object.assign({ issue: S.proj.issue }, extra || {})).catch(e => showError(e.message)), 250);
}
async function runCull() {
  if (!S.settings?.has_api_key) return startCull();
  let est; try { est = await api("/api/estimate/" + S.slug); } catch (e) { return showError(e.message); }
  $("#modalBody").innerHTML = `
    <h2>Cull with Claude</h2>
    <p style="color:var(--soft)">Claude will look at <b style="color:var(--ink)">${est.sheets} contact sheets</b> (${est.photos} photos), then choose about
      ${S.pages === 20 ? "24-34" : S.pages === 40 ? "50-70" : "36-52"} photos for a ${S.pages}-page issue and check closed eyes.</p>
    <p style="color:var(--soft)">Estimate: about <b style="color:var(--ink)">${Math.round(est.tokens / 1000)}k tokens</b> and ${est.minutes} minutes.
      ${est.done ? `<br><span style="color:var(--brass2)">${est.done} of ${est.batches} batches are already done and will not be paid for again.</span>` : ""}</p>
    <p style="color:var(--dim);font-size:12.5px">Every answer is saved as it arrives. If anything stops, press Cull again and it continues where it left off.</p>
    <div class="actions"><button class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn gold" onclick="closeModal();startCull()">Start</button></div>`;
  $("#modal").classList.remove("hidden");
}
async function startCull() {
  try {
    const r = await runJob(S.settings?.has_api_key ? "Claude is culling" : "Demo cull", () => api(`/api/projects/${S.slug}/cull`, { pages: S.pages }));
    toast(`${r.highlights} magazine picks from ${r.album} album selects`);
    S.filter = "picks"; S._filterSet = true; await openProject(S.slug);
  } catch (e) { showError(e.message); }
}
function showError(msg) {
  $("#modalBody").innerHTML = `<h2>That didn't work</h2>
    <p style="color:var(--ink);line-height:1.6">${esc(msg)}</p>
    <p style="color:var(--dim);font-size:12.5px">A full report is saved in <b>ZAP Magazine Studio › logs › engine.log</b> in your home folder.</p>
    <div class="actions"><button class="btn gold" onclick="closeModal()">OK</button></div>`;
  $("#modal").classList.remove("hidden");
}

// ------------------------------------------------------------------ lightbox
function openLight(n, list) { S.light = { list, i: list.indexOf(n) }; showLight(); $("#lightbox").classList.remove("hidden"); }
function showLight() {
  const n = S.light.list[S.light.i]; const t = (S.proj.tags || {})[n] || {}, ph = S.photos[n] || {};
  $("#lbImg").src = proxy(n);
  const inP = picked().has(n);
  $("#lbCap").innerHTML = `<b>${esc(n)}</b> · ${S.light.i + 1} of ${S.light.list.length}${t.scene ? " · " + esc(t.scene.replace("_", " ")) : ""}${t.role ? " · " + esc(t.role) : ""}${t.note ? " · " + esc(t.note) : ""}
    ${S.proj.status === "culled" ? ` &nbsp; <button class="btn ${inP ? "" : "gold"}" onclick="togglePick('${esc(n)}');showLight()">${inP ? "Remove from magazine" : "Add to magazine"}</button> <kbd>P</kbd>` : ""}`;
}
function lightStep(d) { const L = S.light; L.i = (L.i + d + L.list.length) % L.list.length; showLight(); }
function closeLight() { $("#lightbox").classList.add("hidden"); S.light = null; }
document.addEventListener("keydown", e => {
  if (!S.light || $("#lightbox").classList.contains("hidden")) return;
  if (e.key === "ArrowRight") lightStep(1); else if (e.key === "ArrowLeft") lightStep(-1); else if (e.key === "Escape") closeLight();
  else if ((e.key === "p" || e.key === "P") && S.proj.status === "culled" && S.view === "cull") { togglePick(S.light.list[S.light.i]); showLight(); }
});

// ------------------------------------------------------------------ pages
function renderPages() {
  const pv = S.proj.preview?.pages || [];
  const img = p => `<img src="${file("04_plan/preview/" + p.file)}" onclick="openPageLight(${p.num - 1})" title="Page ${p.num}">`;
  let spreads = "";
  if (pv.length) {
    spreads += `<div class="spwrap"><div class="spread"><img class="solo" src="${file("04_plan/preview/" + pv[0].file)}" onclick="openPageLight(0)" style="width:50%"></div><div class="pn">Cover</div></div>`;
    for (let i = 1; i < pv.length; i += 2) {
      spreads += `<div class="spwrap"><div class="spread">${img(pv[i])}${pv[i + 1] ? img(pv[i + 1]) : ""}</div><div class="pn">${pv[i].num}${pv[i + 1] ? "–" + pv[i + 1].num : ""}</div></div>`;
    }
  }
  const tr = pv[0]?.trim;
  $("#view").innerHTML = `<section class="pages">
    <div class="top"><h2>The pages</h2><span class="sum" style="color:var(--soft)">${pv.length ? pv.length + " pages · preview quality" : ""}</span>
      ${tr ? `<span class="trim">Cover crop: top ${tr.top}% · bottom ${tr.bottom}% · left ${tr.left}% · right ${tr.right}%</span>` : ""}
      <span class="sp"></span><button class="btn" onclick="go('cull')">← Back to photos</button><button class="btn gold" onclick="makePreview()">${pv.length ? "Refresh pages" : "Lay out the pages"}</button></div>
    ${pv.length ? `<div class="spreads">${spreads}</div>` : `<div class="empty">Lay out the pages to see your issue.</div>`}
    <p class="sum" style="color:var(--dim);margin-top:30px">Text on these pages is a placeholder: the story is written in the Story step (next stage). Print files are made from your full-resolution originals at export.</p>
  </section>`;
}
function openPageLight(i) {
  const pv = S.proj.preview.pages;
  S.light = { list: pv.map(p => p.file), i, pages: true };
  const show = () => { $("#lbImg").src = file("04_plan/preview/" + pv[S.light.i].file); $("#lbCap").innerHTML = `Page ${S.light.i + 1} of ${pv.length} · ${pv[S.light.i].kind}`; };
  window.showLight = show; show(); $("#lightbox").classList.remove("hidden");
}
const _showLight = showLight;
const origOpen = openLight;
openLight = function (n, list) { window.showLight = _showLight; origOpen(n, list); };
async function makePreview() {
  try { await runJob("Laying out the pages", () => api(`/api/projects/${S.slug}/preview`, {})); await reload(); S.view = "pages"; render(); }
  catch (e) { showError(e.message); }
}
async function reload() { const j = await api("/api/projects/" + S.slug); S.proj = j.project; S.photos = j.photos; }

(async function start() {
  // the engine takes a few seconds to start inside the app
  for (let i = 0; i < 60; i++) {
    try { await api("/api/state"); break; } catch (e) { await new Promise(r => setTimeout(r, 500)); }
  }
  render();
})();
