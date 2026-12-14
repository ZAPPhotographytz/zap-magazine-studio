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
  S.slug = slug; S.proj = j.project; S.photos = j.photos; S.active = 0; S.spent = j.spent || 0;
  S.pages = S.proj.issue?.pages || 30; S.cer = null; S.sel = new Set(); S._q = null; S._stab = null; S._reply = "";
  _names = null; S._filterSet = false;
  if (S.proj.status === "importing" || j.needs_prepare) {
    try { await runJob(S.proj.status === "importing" ? "Preparing photos" : "Updating this project", () => api(`/api/projects/${slug}/prepare`, {})); }
    catch (e) { showError(e.message); return; }
    return openProject(slug);
  }
  if (S.pendingJob) { const pj = S.pendingJob; S.pendingJob = null; }
  S.view = "cull";
  render();
}

function render() {
  $("#steps").classList.toggle("off", S.view === "home");
  document.querySelectorAll("#steps button").forEach(b => b.classList.toggle("on", b.dataset.s === S.view));
  $("#projname").textContent = S.view === "home" ? "" : (S.proj?.name || "");
  ({ home: renderHome, cull: renderCull, choose: renderChoose, story: renderStory, pages: renderPages, export: renderExport })[S.view]();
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
const statusText = s => ({ importing: "importing", ready_to_cull: "ready", culled: "culled" }[s] || s || "");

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
const COLORS = ["#C9A96E", "#8DB38B", "#7FA7C9", "#D98B5F", "#B58BC9", "#C9C26E", "#6EC9B5", "#C96E8D", "#9B9B9B", "#E2A86A", "#7A8CE0", "#A0C96E"];
const sel = () => S.proj.selection || {};
const chapters = () => (S.proj.issue = S.proj.issue || {}, S.proj.issue.chapters = S.proj.issue.chapters || []);
const picked = () => new Set(chapters().flatMap(c => c.files));
const cers = () => (S.proj.ceremonies = S.proj.ceremonies || []);
const cerColor = c => c ? COLORS[Math.max(0, cers().indexOf(c)) % COLORS.length] : "#4A4540";
let _names = null;
function names() {
  const n = Object.keys(S.photos).length;
  if (!_names || _names.n !== n) _names = { n, list: Object.keys(S.photos).sort((a, b) => (S.photos[a].i ?? 0) - (S.photos[b].i ?? 0) || a.localeCompare(b)) };
  return _names.list;
}
function cerMap() {   // photo -> ceremony: direct assignment, else last "starts here" marker before it
  const m = {}, mk = S.proj.markers || {}, as = S.proj.assign || {}; let cur = null;
  for (const n of names()) { if (n in mk) cur = mk[n] || null; m[n] = as[n] || cur; }
  return (S._cer = m);
}
function reviewSet() { return new Set((sel().review || []).map(r => r.file)); }
function filtered() {
  const all = names(), p = picked(), a = new Set(sel().album || []), rv = reviewSet(), cm = S._cer || cerMap();
  let L = ({
    all: () => all, picks: () => all.filter(n => p.has(n)),
    more: () => all.filter(n => a.has(n) && !p.has(n)).sort((x, y) => (((S.proj.tags || {})[y] || {}).score || 0) - (((S.proj.tags || {})[x] || {}).score || 0)),
    review: () => all.filter(n => rv.has(n) || (S.photos[n].flags || []).length), untagged: () => all.filter(n => !cm[n]),
  })[S.filter]();
  if (S.cer) L = L.filter(n => cm[n] === S.cer);
  if (S.hideSoft && S.filter !== "review") L = L.filter(n => !(S.photos[n].flags || []).length);
  return L;
}
const CHUNK = 300;
function renderCull() {
  S.sel = S.sel || new Set(); cerMap();
  if (S.proj.status === "culled" && !S._filterSet) { S.filter = "picks"; S._filterSet = true; }
  $("#view").innerHTML = `
  <section class="cull">
    <div class="left" id="left">
      <div class="tools">
        <div class="tabs" id="tabs"></div>
        <label class="chk"><input type="checkbox" ${S.hideSoft ? "checked" : ""} onchange="S.hideSoft=this.checked;renderGrid()"> Hide soft & dark</label>
        <div class="size">Size <input type="range" min="110" max="320" value="${S.tw}" oninput="S.tw=+this.value;$('#grid').style.setProperty('--tw',this.value+'px')"></div>
      </div>
      <div id="cerbar" class="cerbar"></div>
      <div class="grid" id="grid" style="--tw:${S.tw}px"></div>
      <div style="height:90px"></div>
    </div>
    <aside class="side" id="side"></aside>
  </section>
  <div id="selbar" class="selbar hidden"></div>
  <div id="ctx" class="ctx hidden"></div>`;
  renderTabs(); renderCerbar(); renderGrid(); renderSide(); wireGrid();
}
function renderTabs() {
  const all = names(), p = picked(), a = new Set(sel().album || []), rv = reviewSet(), cm = S._cer;
  const n = (f) => f.length;
  const tabs = [["all", "All", all.length], ["picks", "Magazine", p.size],
    ...(a.size ? [["more", "More from Claude", all.filter(x => a.has(x) && !p.has(x)).length]] : []),
    ["review", "Check", all.filter(x => rv.has(x) || (S.photos[x].flags || []).length).length],
    ["untagged", "No ceremony", all.filter(x => !cm[x]).length]];
  $("#tabs").innerHTML = tabs.map(([k, l, c]) => `<button class="${S.filter === k ? "on" : ""}" onclick="S.filter='${k}';renderGrid();renderTabs()">${l}<i>${c}</i></button>`).join("");
}
function renderCerbar() {
  const cm = S._cer, counts = {}; names().forEach(n => { const c = cm[n] || ""; counts[c] = (counts[c] || 0) + 1; });
  $("#cerbar").innerHTML = `<button class="${!S.cer ? "on" : ""}" onclick="S.cer=null;renderCerbar();renderGrid()">All ceremonies</button>` +
    cers().map(c => `<button class="${S.cer === c ? "on" : ""}" onclick="S.cer=${JSON.stringify(c).replace(/"/g, "&quot;")};renderCerbar();renderGrid()"><span class="dot" style="background:${cerColor(c)}"></span>${esc(c)}<i>${counts[c] || 0}</i></button>`).join("");
}
function renderGrid() {
  cerMap(); const list = filtered(); S._list = list; S._shown = 0;
  $("#grid").innerHTML = list.length ? "" : `<div class="empty">${S.filter === "picks" ? "No magazine photos yet. Click photos to add them, or cull with Claude." : "Nothing here"}</div>`;
  $("#left").scrollTop = 0; moreGrid(); updateSelbar();
}
function moreGrid() {
  const list = S._list, p = picked(), a = new Set(sel().album || []);
  const next = list.slice(S._shown, S._shown + CHUNK);
  if (!next.length) return;
  $("#grid").insertAdjacentHTML("beforeend", next.map(n => tile(n, p, a)).join(""));
  S._shown += next.length;
}
function tile(n, p, a) {
  const ph = S.photos[n], t = (S.proj.tags || {})[n] || {}, c = S._cer[n], mk = (S.proj.markers || {})[n];
  const inP = p.has(n), flags = ph.flags || [], rv = (sel().review || []).find(r => r.file === n);
  const isCov = (sel().cover_candidates || []).includes(n);
  const dim = S.proj.status === "culled" && !inP && !a.has(n) && S.filter === "all";
  return `<div class="ph ${inP ? "pick" : ""} ${dim ? "out" : ""} ${S.sel.has(n) ? "selected" : ""}" data-n="${esc(n)}" draggable="true" title="${esc(n)}${t.note ? " · " + esc(t.note) : ""}${t.role ? " · " + esc(t.role) : ""}">
    <img loading="lazy" src="${thumb(n)}">
    ${mk !== undefined ? `<span class="marker" style="background:${cerColor(mk)}">▶ ${esc(mk || "no ceremony")}</span>` : ""}
    ${inP ? `<span class="badge">in magazine</span>` : (a.has(n) ? `<span class="badge alt">Claude</span>` : "")}
    ${flags.length || rv ? `<span class="flag">${rv ? "eyes?" : flags.join(" ")}</span>` : ""}
    ${isCov ? `<span class="cv">cover</span>` : ""}
    <span class="cer" style="background:${cerColor(c)}" title="${esc(c || "No ceremony")}"></span>
    <button class="zoom" data-z="1">⤢</button></div>`;
}
function refreshTile(n) {
  const el = document.querySelector(`.ph[data-n="${CSS.escape(n)}"]`); if (!el) return;
  el.outerHTML = tile(n, picked(), new Set(sel().album || []));
}
function wireGrid() {
  const grid = $("#grid"), left = $("#left");
  left.onscroll = () => { if (left.scrollTop + left.clientHeight > left.scrollHeight - 900) moreGrid(); hideCtx(); };
  grid.onclick = e => {
    const el = e.target.closest(".ph"); if (!el) return;
    const n = el.dataset.n;
    if (e.target.dataset.z) return openLight(n, S._list);
    if (e.metaKey || e.ctrlKey) { S.sel.has(n) ? S.sel.delete(n) : S.sel.add(n); S._last = n; refreshTile(n); return updateSelbar(); }
    if (e.shiftKey && S._last) {
      const L = S._list, a = L.indexOf(S._last), b = L.indexOf(n);
      if (a >= 0 && b >= 0) { L.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(x => { S.sel.add(x); refreshTile(x); }); }
      return updateSelbar();
    }
    S._last = n; togglePick(n);
  };
  grid.oncontextmenu = e => { const el = e.target.closest(".ph"); if (!el) return; e.preventDefault(); showCtx(el.dataset.n, e.clientX, e.clientY); };
  grid.ondragstart = e => {
    const el = e.target.closest(".ph"); if (!el) return;
    const n = el.dataset.n, list = S.sel.has(n) && S.sel.size > 1 ? [...S.sel] : [n];
    e.dataTransfer.setData("text/plain", JSON.stringify(list)); e.dataTransfer.effectAllowed = "move";
    if (list.length > 1) { const g = document.createElement("div"); g.className = "dragcount"; g.textContent = list.length + " photos"; document.body.appendChild(g); e.dataTransfer.setDragImage(g, 40, 20); setTimeout(() => g.remove(), 0); }
  };
}
document.addEventListener("keydown", e => { if (e.key === "Escape" && S.view === "cull" && S.sel?.size && $("#lightbox").classList.contains("hidden")) clearSel(); });
document.addEventListener("click", e => { if (!e.target.closest("#ctx")) hideCtx(); });
function hideCtx() { const c = $("#ctx"); if (c) c.classList.add("hidden"); }
function showCtx(n, x, y) {
  const targets = S.sel.has(n) && S.sel.size > 1 ? [...S.sel] : [n];
  const many = targets.length > 1, inP = picked().has(n), isCov = (sel().cover_candidates || []).includes(n);
  const c = $("#ctx");
  c.innerHTML = `
    <div class="h">${many ? targets.length + " photos" : esc(n)}</div>
    ${!many ? `<div class="sub">Ceremony starts here</div>${cers().map(cn => `<button onclick="markStart('${esc(n)}',${JSON.stringify(cn).replace(/"/g, "&quot;")})"><span class="dot" style="background:${cerColor(cn)}"></span>${esc(cn)}</button>`).join("")}
      ${(S.proj.markers || {})[n] !== undefined ? `<button onclick="markStart('${esc(n)}',undefined)">✕ Remove this marker</button>` : ""}` : ""}
    <div class="sub">${many ? "Set ceremony for these photos" : "This photo only"}</div>
    <div class="row">${cers().map(cn => `<button class="chip" title="${esc(cn)}" onclick="assignCer(${JSON.stringify(targets).replace(/"/g, "&quot;")},${JSON.stringify(cn).replace(/"/g, "&quot;")})"><span class="dot" style="background:${cerColor(cn)}"></span>${esc(cn)}</button>`).join("")}
      <button class="chip" onclick="assignCer(${JSON.stringify(targets).replace(/"/g, "&quot;")},null)">use marker</button></div>
    <div class="sub">Move to chapter</div>
    <div class="row">${chapters().map((ch, i) => `<button class="chip" onclick="moveMany(${JSON.stringify(targets).replace(/"/g, "&quot;")},${i})">${esc(ch.title)}</button>`).join("")}
      <button class="chip" onclick="moveMany(${JSON.stringify(targets).replace(/"/g, "&quot;")},'new')">+ New chapter</button></div>
    <div class="sep"></div>
    <button onclick="pickMany(${JSON.stringify(targets).replace(/"/g, "&quot;")},${!inP})">${inP && !many ? "Remove from magazine" : "Add to magazine"}</button>
    ${!many ? `<button onclick="toggleCoverCand('${esc(n)}');hideCtx()">${isCov ? "Remove from cover candidates" : "Make cover candidate"}</button>
    <button onclick="hideCtx();openLight('${esc(n)}',S._list)">View large</button>` : ""}`;
  c.classList.remove("hidden");
  const w = 300, h = Math.min(c.scrollHeight, innerHeight - 20);
  c.style.left = Math.min(x, innerWidth - w - 10) + "px"; c.style.top = Math.max(10, Math.min(y, innerHeight - h - 10)) + "px";
}
function updateSelbar() {
  const b = $("#selbar"); if (!b) return;
  if (!S.sel.size) return b.classList.add("hidden");
  const T = JSON.stringify([...S.sel]).replace(/"/g, "&quot;");
  b.innerHTML = `<b>${S.sel.size} selected</b>
    <button class="btn gold" onclick="pickMany(${T},true)">Add to magazine</button>
    <button class="btn" onclick="pickMany(${T},false)">Remove from magazine</button>
    <select onchange="if(this.value!==''){moveMany(${T},this.value==='new'?'new':+this.value)}"><option value="">Move to chapter…</option>
      ${chapters().map((c, i) => `<option value="${i}">${esc(c.title)}</option>`).join("")}<option value="new">+ New chapter</option></select>
    <select onchange="if(this.value){assignCer(${T},this.value==='__marker'?null:this.value)}"><option value="">Set ceremony…</option>
      ${cers().map(c => `<option>${esc(c)}</option>`).join("")}<option value="__marker">Use markers again</option></select>
    <button class="btn ghost" onclick="clearSel()">Clear (Esc)</button>
    <span class="hint">⌘-click adds one · Shift-click selects a range · right-click for more</span>`;
  b.classList.remove("hidden");
}
function clearSel() { const s = [...S.sel]; S.sel.clear(); s.forEach(refreshTile); updateSelbar(); }
function markStart(n, c) {
  S.proj.markers = S.proj.markers || {};
  if (c === undefined) delete S.proj.markers[n]; else S.proj.markers[n] = c;
  hideCtx(); saveCer(); cerMap(); syncChapterTitles(); renderCerbar(); renderTabs(); renderGrid();
  toast(c === undefined ? "Marker removed" : `${c} starts at this photo`);
}
function assignCer(list, c) {
  S.proj.assign = S.proj.assign || {};
  list.forEach(n => { if (c) S.proj.assign[n] = c; else delete S.proj.assign[n]; });
  hideCtx(); saveCer(); cerMap(); renderCerbar(); renderTabs(); list.forEach(refreshTile);
  toast(c ? `${list.length} photo${list.length > 1 ? "s" : ""} set to ${c}` : "Using the markers again");
}
function pickMany(list, add) {
  hideCtx();
  list.forEach(n => { const inP = !!chapterOf(n); if (add !== inP) togglePick(n, true); });
  afterChange(list); clearSel();
}
const chapterOf = n => chapters().find(c => c.files.includes(n));
function chapterFor(n) {
  // a photo goes to its ceremony's chapter (made if needed, in ceremony order); untagged photos go to the chosen chapter
  const c = S._cer[n];
  if (c) {
    let ch = chapters().find(x => x.title === c);
    if (!ch) {
      ch = { title: c, opener: null, files: [] };
      const t = S.photos[n]?.i ?? 0; const pos = chapters().findIndex(x => x.files.length && firstTime(x) > t);
      pos < 0 ? chapters().push(ch) : chapters().splice(pos, 0, ch);
    }
    return ch;
  }
  if (!chapters().length) chapters().push({ title: "Chapter 1", opener: null, files: [] });
  return chapters()[Math.min(S.active, chapters().length - 1)];
}
function togglePick(n, quiet) {
  const c = chapterOf(n);
  if (c) { c.files = c.files.filter(x => x !== n); if (c.opener === n) c.opener = c.files[0] || null; }
  else {
    const ch = chapterFor(n), order = names();
    ch.files.push(n); ch.files.sort((a, b) => order.indexOf(a) - order.indexOf(b)); if (!ch.opener) ch.opener = ch.files[0];
  }
  if (!quiet) afterChange([n]);
}
function syncChapterTitles() { /* chapters keep their own titles; nothing to do unless renamed */ }
function estPages() { const ch = chapters().filter(c => c.files.length); return ch.length ? 3 + ch.length + ch.reduce((s, c) => s + Math.max(0, c.files.length - 1), 0) : 0; }
const BAL = [["details", "Decor & details", [["none", "None"], ["few", "Few"], ["some", "Some"], ["many", "Many"]]],
  ["families", "Both families", [[true, "Yes"], [false, "No"]]],
  ["dance", "Dance & celebration", [["less", "Less"], ["normal", "Normal"], ["more", "More"]]],
  ["rituals", "Rituals", [["normal", "Normal"], ["more", "More"]]],
  ["portraits", "Couple portraits", [["few", "Few"], ["normal", "Normal"], ["more", "More"]]]];
const balance = () => (S.proj.balance = Object.assign({ details: "some", families: true, dance: "more", rituals: "normal", portraits: "normal" }, S.proj.balance || {}));
function setBal(k, v) { balance()[k] = v; api(`/api/projects/${S.slug}/update`, { balance: balance() }).catch(() => { }); renderSide(); }
function renderSide() {
  const p = picked(), culled = S.proj.status === "culled", s = sel(), cm = S._cer;
  const counts = {}; names().forEach(n => { const c = cm[n] || ""; counts[c] = (counts[c] || 0) + 1; });
  const untagged = counts[""] || 0;
  $("#side").innerHTML = `
      <h3>The issue</h3>
      <div class="sum">${p.size} photos in ${chapters().filter(c => c.files.length).length} chapters · ${S.pages}-page issue${S.spent ? ` · spent on Claude: $${S.spent.toFixed(2)}` : ""}</div>

      <div class="label">Ceremonies <span class="lh">· right-click the first photo of each: "starts here"</span></div>
      <div class="cerlist">${cers().map((c, i) => `
        <div class="ci"><span class="dot" style="background:${cerColor(c)}"></span>
          <input value="${esc(c)}" onchange="renameCer(${i},this.value)"><small>${counts[c] || 0}</small>
          <button title="Move up" onclick="moveCer(${i},-1)">↑</button><button title="Remove" onclick="delCer(${i})">✕</button></div>`).join("")}
        <div class="ci add"><input id="newCer" placeholder="Add a ceremony…" onkeydown="if(event.key==='Enter')addCer()"><button onclick="addCer()">+</button></div>
      </div>
      ${untagged === names().length ? `<div class="hintbox">Tip: tag ceremonies first (about 6-8 right-clicks). Claude then uses your names, so a Mandvo photo is never called Haldi.</div>` :
        untagged ? `<div class="hintbox">${untagged} photos have no ceremony yet (see the "No ceremony" tab).</div>` : ""}

      <div class="runbox">
        <div class="label" style="margin-top:0">Story balance</div>
        ${BAL.map(([k, l, opts]) => `<div class="bal"><span>${l}</span><div class="seg sm">${opts.map(([v, t]) => `<button class="${balance()[k] === v ? "on" : ""}" onclick='setBal("${k}",${JSON.stringify(v)})'>${t}</button>`).join("")}</div></div>`).join("")}
        <div class="bal"><span>Magazine pages</span><div class="seg sm">${[20, 30, 40, 50, 60].map(n => `<button class="${S.pages === n ? "on" : ""}" onclick="S.pages=${n};renderSide()">${n}</button>`).join("")}</div></div>
        <div class="row" style="margin-top:14px"><button class="btn gold" style="flex:1" onclick="runCull()">${culled && s.mode === "claude" ? "Cull again with Claude…" : "Cull with Claude…"}</button></div>
        <div class="note">${s.mode === "claude" ? `Last cull: ${s.economy ? "Economy" : "Fast"}, $${(s.usd || 0).toFixed(2)}${s.eye_check && s.eye_check !== "done" ? ` · eye check ${esc(String(s.eye_check).split(" (")[0])}` : ""}.` :
          s.mode === "demo" ? "Demo pick (no Claude key)." : "Or pick photos yourself: click a photo to add it to the magazine. No cost."}</div>
      </div>

      <div class="label">Cover candidates <span class="lh">· right-click a photo to add</span></div>
      <div class="covers">${(s.cover_candidates || []).map(n => `<div class="c ${S.proj.issue.cover?.image === n ? "on" : ""}" style="background-image:url('${thumb(n)}')" onclick="setCover('${esc(n)}')" title="${esc(n)}"></div>`).join("") || `<span class="sum">None yet</span>`}</div>
      <div class="label">Chapters <span class="lh">· drag photos onto a chapter · drag ⋮⋮ to move a chapter · double-click a photo: opener</span></div>
      <div id="pagecount" class="pagecount"></div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px"><button class="btn sm" onclick="sortChapters()" title="Put the chapters in the order they were photographed">Sort by time</button>
        <button class="btn sm ${S.compact ? "on" : ""}" onclick="S.compact=!S.compact;renderSide()" title="Hide the thumbnails to reorder chapters easily">${S.compact ? "Show photos" : "Compact"}</button></div>
      <div id="chaps" class="${S.compact ? "compact" : ""}">${chapters().map((c, i) => chap(c, i)).join("")}</div>
      <button class="btn" onclick="addChapter()">+ Add chapter</button>
      <div style="margin-top:22px"><button class="btn gold" style="width:100%" onclick="go('choose')" ${p.size ? "" : "disabled"}>Next: cover and style →</button></div>`;
  wireSide(); updatePageCount();
}
let pcT;
function updatePageCount() {
  clearTimeout(pcT);
  pcT = setTimeout(async () => {
    const el = $("#pagecount"); if (!el || !picked().size) { if (el) el.innerHTML = ""; return; }
    try {
      await api(`/api/projects/${S.slug}/update`, { issue: S.proj.issue });
      const r = await api("/api/pagecount/" + S.slug); if (!$("#pagecount")) return;
      const over = r.pages > r.target + 2;
      $("#pagecount").innerHTML = `<b>${r.photos} photos ≈ ${r.pages} pages</b> <span>(target ${r.target})</span>` +
        (over ? `<div class="warn">More pages than planned, so photos get small. For ${r.target} pages keep about ${r.fit_low}–${r.fit_high} photos, or choose a bigger size.</div>` : "");
    } catch (e) { }
  }, 700);
}
function moveChapter(from, to) {
  const L = chapters(); if (to < 0 || to >= L.length || from === to) return;
  const [c] = L.splice(from, 1); L.splice(to, 0, c); S.active = to; save(); renderSide();
}
function firstTime(c) { return Math.min(...c.files.map(n => S.photos[n]?.i ?? 1e9)); }
function sortChapters() { chapters().sort((a, b) => firstTime(a) - firstTime(b)); save(); renderSide(); toast("Chapters sorted in the order they were photographed"); }
function moveMany(list, to) {
  if (to === "new") { chapters().push({ title: "New chapter", opener: null, files: [] }); to = chapters().length - 1; }
  const order = names();
  chapters().forEach(c => { c.files = c.files.filter(x => !list.includes(x)); if (list.includes(c.opener)) c.opener = c.files[0] || null; });
  const ch = chapters()[to]; ch.files = [...new Set([...ch.files, ...list])].sort((a, b) => order.indexOf(a) - order.indexOf(b));
  if (!ch.opener) ch.opener = ch.files[0];
  hideCtx(); S.active = to; afterChange(list); clearSel(); toast(`${list.length} photo${list.length > 1 ? "s" : ""} moved to ${ch.title}`);
}
async function suggestMore(i) {
  const c = chapters()[i];
  if (!S.settings?.has_api_key) return showError("Add your Anthropic API key in Settings (⚙) to ask Claude for suggestions.");
  await api(`/api/projects/${S.slug}/update`, { issue: S.proj.issue });
  try {
    const r = await runJob(`Claude is looking for more ${c.title} photos`, () => api(`/api/projects/${S.slug}/suggest`, { chapter: c.title, count: 6 }));
    await reload(); renderCull();
    toast(r.added.length ? `${r.added.length} photos added to ${c.title} · $${(r.usd || 0).toFixed(2)}` : `Claude found nothing to add · $${(r.usd || 0).toFixed(2)}`);
  } catch (e) { showError(e.message); }
}
function addCer() { const v = $("#newCer").value.trim(); if (!v || cers().includes(v)) return; cers().push(v); saveCer(); renderSide(); renderCerbar(); }
function renameCer(i, v) {
  v = v.trim(); const old = cers()[i]; if (!v || v === old || cers().includes(v)) return renderSide();
  cers()[i] = v;
  for (const o of [S.proj.markers || {}, S.proj.assign || {}]) for (const k in o) if (o[k] === old) o[k] = v;
  chapters().forEach(c => { if (c.title === old) c.title = v; });
  if (S.cer === old) S.cer = v;
  saveCer(); save(); cerMap(); renderSide(); renderCerbar(); renderGrid();
}
function moveCer(i, d) { const L = cers(), j = i + d; if (j < 0) return; [L[i], L[j]] = [L[j], L[i]]; saveCer(); renderSide(); renderCerbar(); }
function delCer(i) {
  const c = cers()[i], used = Object.values(S._cer).filter(x => x === c).length;
  if (used && !confirmDel(i)) return;
  cers().splice(i, 1);
  for (const o of [S.proj.markers || {}, S.proj.assign || {}]) for (const k in o) if (o[k] === c) { if (o === S.proj.markers) o[k] = null; else delete o[k]; }
  if (S.cer === c) S.cer = null;
  saveCer(); cerMap(); renderSide(); renderCerbar(); renderGrid();
}
function confirmDel(i) { const el = document.querySelectorAll(".cerlist .ci button[title=Remove]")[i]; if (el.dataset.sure) return true; el.dataset.sure = 1; el.textContent = "sure?"; setTimeout(() => { if (el) { el.textContent = "✕"; delete el.dataset.sure; } }, 2500); return false; }
let cerT;
function saveCer() { clearTimeout(cerT); cerT = setTimeout(() => api(`/api/projects/${S.slug}/update`, { ceremonies: cers(), markers: S.proj.markers || {}, assign: S.proj.assign || {} }).catch(e => showError(e.message)), 250); }
function chap(c, i) {
  return `<div class="chap ${i === S.active ? "active" : ""}" data-i="${i}" onclick="if(!event.target.closest('input,button,.t')){S.active=${i};renderSide()}">
    <div class="hd"><span class="grip" draggable="true" data-i="${i}" title="Drag to move this chapter">⋮⋮</span><span class="dot" style="background:${cerColor(cers().includes(c.title) ? c.title : null)}"></span><input value="${esc(c.title)}" onchange="chapters()[${i}].title=this.value;save()"><small>${c.files.length}</small>
      <button class="x" title="Move up" onclick="moveChapter(${i},${i - 1})">↑</button><button class="x" title="Move down" onclick="moveChapter(${i},${i + 1})">↓</button>
      ${sel().mode === "claude" ? `<button class="x more" title="Claude suggests more story photos for this chapter" onclick="suggestMore(${i})">✦ More</button>` : ""}
      <button class="x" title="Remove chapter" onclick="removeChapter(${i})">✕</button></div>
    <div class="strip" data-i="${i}">${c.files.map(n => `<div class="t ${c.opener === n ? "op" : ""}" draggable="true" data-n="${esc(n)}" data-i="${i}" title="Double-click: make opener" style="background-image:url('${thumb(n)}')"></div>`).join("")}</div></div>`;
}
function wireSide() {
  document.querySelectorAll(".strip .t").forEach(d => d.ondragstart = e => { e.stopPropagation(); e.dataTransfer.setData("text/plain", JSON.stringify([d.dataset.n])); });
  document.querySelectorAll(".chap").forEach(box => {
    const i = +box.dataset.i;
    box.ondragover = e => { e.preventDefault(); box.classList.add("over"); };
    box.ondragleave = e => { if (!box.contains(e.relatedTarget)) box.classList.remove("over"); };
    box.ondrop = e => {
      e.preventDefault(); box.classList.remove("over");
      const raw = e.dataTransfer.getData("text/plain");
      if (raw.startsWith("chapter:")) { moveChapter(+raw.slice(8), i); return; }
      let list; try { list = JSON.parse(raw); } catch (x) { list = [raw]; }
      list = (Array.isArray(list) ? list : [list]).filter(n => S.photos[n]);
      if (!list.length) return;
      if (list.length === 1) moveTo(list[0], i, e.target.closest(".t")?.dataset.n);
      else moveMany(list, i);
    };
  });
  document.querySelectorAll(".chap .grip").forEach(g => g.ondragstart = e => { e.dataTransfer.setData("text/plain", "chapter:" + g.dataset.i); });
  document.querySelectorAll(".strip .t").forEach(t => {
    t.ondblclick = () => { chapters()[+t.dataset.i].opener = t.dataset.n; save(); renderSide(); };
    t.onclick = () => openLight(t.dataset.n, chapters()[+t.dataset.i].files);
  });
}
function afterChange(ns) { save(); renderSide(); renderTabs(); (ns || []).forEach(refreshTile); }
function moveTo(n, to, before) {
  chapters().forEach(c => { c.files = c.files.filter(x => x !== n); if (c.opener === n) c.opener = c.files[0] || null; });
  const ch = chapters()[to]; const idx = before ? ch.files.indexOf(before) : -1;
  if (idx >= 0) ch.files.splice(idx, 0, n); else ch.files.push(n);
  if (!ch.opener) ch.opener = n;
  afterChange([n]);
}
function addChapter() { chapters().push({ title: "New chapter", opener: null, files: [] }); S.active = chapters().length - 1; save(); renderSide(); toast("New chapter added at the end. Drag photos onto it, then move it with ⋮⋮ or ↑↓."); }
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
const usd = v => v < 0.995 ? "$" + v.toFixed(2) : "$" + v.toFixed(2);
async function runCull() {
  if (!S.settings?.has_api_key) return startCull(false);
  let est; try { est = await api(`/api/estimate/${S.slug}?pages=${S.pages}`); } catch (e) { return showError(e.message); }
  S._mode = S._mode || "fast";
  const untagged = est.photos - est.tagged;
  $("#modalBody").innerHTML = `
    <h2>Cull with Claude</h2>
    <p style="color:var(--soft);margin-top:-6px">${est.photos} photos · ${est.sheets} contact sheets · ${S.pages}-page magazine · ${esc(est.model)}</p>
    ${untagged ? `<div class="hintbox">${est.tagged ? untagged + " photos have no ceremony yet." : "No ceremonies are tagged yet."} Claude will guess those from your ceremony list. Tagging first gives better chapters.</div>` : ""}
    <div class="modes">
      <div class="mode ${S._mode === "fast" ? "on" : ""}" onclick="S._mode='fast';runCull()">
        <div class="t">Fast</div><div class="p">${usd(est.usd_fast)}</div>
        <div class="d">About ${est.minutes_fast} minutes. Results while you wait.</div></div>
      <div class="mode ${S._mode === "economy" ? "on" : ""}" onclick="S._mode='economy';runCull()">
        <div class="t">Economy</div><div class="p">${usd(est.usd_economy)}</div>
        <div class="d">Half price. Anthropic's queue: usually minutes, sometimes a few hours. You can close the app; it continues when you reopen this project.</div></div>
    </div>
    <p style="color:var(--dim);font-size:12.5px">Estimates. You see the real cost when it finishes.${est.done ? ` ${est.done} of ${est.batches} screening batches are already done and are not paid again.` : ""}${est.spent ? ` Spent on this magazine so far: $${est.spent.toFixed(2)}.` : ""}</p>
    <div class="actions"><button class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn gold" onclick="closeModal();startCull(S._mode==='economy')">Start ${S._mode === "economy" ? "Economy" : "Fast"} cull</button></div>`;
  $("#modal").classList.remove("hidden");
}
async function startCull(economy) {
  try {
    const r = await runJob(S.settings?.has_api_key ? (economy ? "Claude is culling (Economy)" : "Claude is culling") : "Demo cull",
      () => api(`/api/projects/${S.slug}/cull`, { pages: S.pages, economy, balance: balance() }));
    toast(`${r.highlights} magazine photos from ${r.album} album selects${r.mode === "claude" ? ` · cost $${(r.usd || 0).toFixed(2)}` : ""}`);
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

// ------------------------------------------------------------------ choose
const TEMPLATES = [["fashion", "Fashion Monthly"], ["haute", "Haute"], ["bold", "Editorial Bold"], ["bridal", "Classic Bridal"], ["gallery", "Gallery"]];
const STYLE_NAMES = [["classic", "Classic Ivory"], ["luxe", "Dark Luxe"], ["minimal", "Modern Minimal"]];
function cv() {
  const iss = S.proj.issue = S.proj.issue || {};
  iss.cover = Object.assign({ template: "fashion", fit: "fill", heads_over: true, masthead: (S.proj.facts || {}).masthead || "ZAP", tagline: "The Wedding Issue" }, iss.cover || {});
  if (!iss.cover.image) iss.cover.image = (sel().cover_candidates || [])[0] || chapters().flatMap(c => c.files)[0];
  return iss.cover;
}
function coverChoices() {
  const p = chapters().flatMap(c => c.files), cc = sel().cover_candidates || [];
  const port = p.filter(n => S.photos[n]?.orient === "portrait");
  return [...new Set([...cc, ...(cv().image ? [cv().image] : []), ...port])].filter(n => S.photos[n]).slice(0, 40);
}
function renderChoose() {
  cerMap(); const c = cv(); const logo = typeof c.masthead === "object" && c.masthead?.logo;
  const sp = (S.proj.style_previews || {}).files || {};
  const style = S.proj.issue.style || "luxe";
  $("#view").innerHTML = `
  <section class="choose">
    <div class="cprev"><img id="coverImg" alt=""><div id="coverMeta" class="cmeta"></div></div>
    <div class="cside">
      <h3>The cover</h3>
      <div class="label">Cover photo <span class="lh">· your cover candidates and portrait picks</span></div>
      <div class="covers big">${coverChoices().map(n => `<div class="c ${c.image === n ? "on" : ""}" style="background-image:url('${thumb(n)}')" onclick="setCv('image','${esc(n)}')" title="${esc(n)}"></div>`).join("") || `<span class="sum">Pick some photos first.</span>`}</div>
      <div class="label">Template</div>
      <div class="seg">${TEMPLATES.map(([k, l]) => `<button class="${c.template === k ? "on" : ""}" onclick="setCv('template','${k}')">${l}</button>`).join("")}</div>
      <div class="label">Masthead</div>
      <div class="seg"><button class="${!logo ? "on" : ""}" onclick="setMast('text')">Text</button><button class="${logo ? "on" : ""}" onclick="setMast('logo')">Logo</button></div>
      ${!logo ? `<input class="wide" value="${esc(typeof c.masthead === "string" ? c.masthead : "ZAP")}" placeholder="ZAP, the couple's names or a hashtag" oninput="setCv('masthead',this.value,true)">`
        : `<div class="row2"><span class="sum" style="word-break:break-all">${esc(c.masthead.logo.split("/").pop())}</span><button class="btn" onclick="pickLogo()">Change…</button></div>
           <div class="seg sm" style="margin-top:8px">${[["original", "Original colours"], ["white", "White"], ["black", "Black"], ["gold", "Gold"]].map(([k, l]) => `<button class="${(c.masthead.color || "original") === k ? "on" : ""}" onclick="setLogoColor('${k}')">${l}</button>`).join("")}</div>`}
      <div class="label">Line under the masthead</div>
      <input class="wide" value="${esc(c.tagline ?? "")}" placeholder="The Wedding Issue (leave empty for none)" oninput="setCv('tagline',this.value,true)">
      <div class="label">Photo</div>
      <div class="seg"><button class="${c.fit !== "border" ? "on" : ""}" onclick="setCv('fit','fill')">Fill the page (crop)</button><button class="${c.fit === "border" ? "on" : ""}" onclick="setCv('fit','border')">Thin border (no crop)</button></div>
      ${c.fit !== "border" ? `<div class="bal" style="margin-top:10px"><span>Photo position</span>
        <label class="chk"><input type="checkbox" ${c.focus ? "" : "checked"} onchange="setCv('focus',this.checked?null:[0.5,0.3])"> Automatic</label></div>
        ${c.focus ? `<input type="range" class="wide" min="0" max="100" value="${Math.round((c.focus[1] ?? 0.3) * 100)}" oninput="setCv('focus',[0.5,this.value/100],true)"><div class="sum">Slide to choose which part of the photo stays on the page.</div>` : ""}` : ""}
      <label class="chk" style="margin-top:12px"><input type="checkbox" ${c.heads_over !== false ? "checked" : ""} onchange="setCv('heads_over',this.checked)"> Couple in front of the masthead</label>
      <h3 style="margin-top:28px">Design style</h3>
      <div class="styles">${STYLE_NAMES.map(([k, l]) => `<div class="stc ${style === k ? "on" : ""}" onclick="setStyle('${k}')">
          ${sp[k] ? `<img src="${file(sp[k])}">` : `<div class="ph0">${l}</div>`}<div class="t">${l}</div></div>`).join("")}</div>
      ${Object.keys(sp).length ? "" : `<button class="btn" style="margin-top:10px" onclick="makeStylePreviews()">Show the styles with my photos</button>`}
      <div style="margin-top:26px;display:flex;gap:10px"><button class="btn" onclick="go('cull')">← Photos</button><button class="btn gold" style="flex:1" onclick="go('story')">Next: the story →</button></div>
    </div>
  </section>`;
  renderCover();
}
let covT, covN = 0;
function renderCover() {
  clearTimeout(covT);
  covT = setTimeout(async () => {
    const my = ++covN; $("#coverMeta").textContent = "Rendering…";
    try {
      const r = await api(`/api/projects/${S.slug}/cover_preview`, { cover: cv(), style: S.proj.issue.style || "luxe" });
      if (my !== covN || !$("#coverImg")) return;
      $("#coverImg").src = file(r.file);
      const t = r.trim;
      $("#coverMeta").innerHTML = t && (t.top + t.bottom + t.left + t.right) > 0 ? `Crop: top ${t.top}% · bottom ${t.bottom}% · left ${t.left}% · right ${t.right}%` : (cv().fit === "border" ? "Whole photo, no crop" : "No crop needed");
    } catch (e) { if ($("#coverMeta")) $("#coverMeta").textContent = e.message; }
  }, 350);
}
function setCv(k, v, quiet) { const c = cv(); if (v === null) delete c[k]; else c[k] = v; save(); quiet ? renderCover() : renderChoose(); }
function setMast(kind) {
  const c = cv();
  if (kind === "text") { c.masthead = (S.proj.facts || {}).masthead || "ZAP"; save(); renderChoose(); }
  else pickLogo();
}
async function pickLogo() {
  let p = null;
  if (window.__TAURI__?.dialog) p = await window.__TAURI__.dialog.open({ title: "Choose a logo (PNG with transparency or SVG)", filters: [{ name: "Logo", extensions: ["png", "svg", "PNG", "SVG"] }] });
  else p = prompt("Path to the logo file (PNG or SVG):");
  if (!p) return;
  cv().masthead = { logo: p, color: "original" }; save(); renderChoose();
}
function setLogoColor(k) { cv().masthead.color = k; save(); renderChoose(); }
function setStyle(k) { S.proj.issue.style = k; save(); renderChoose(); }
async function makeStylePreviews() {
  try { await runJob("Rendering the styles", () => api(`/api/projects/${S.slug}/style_previews`, {})); await reload(); renderChoose(); }
  catch (e) { showError(e.message); }
}

// ------------------------------------------------------------------ story
const TONES = [["romantic", "Romantic", "Warm and emotional: feelings, glances, closeness."], ["documentary", "Documentary", "Calm and observant: the day as it unfolded."], ["poetic", "Poetic", "Short lyrical lines, more space, fewer words."]];
const FACTS = [["couple", "Couple's names (as printed)", "Shreeya & Veer"], ["date", "Date", "20 November 2026"], ["venue", "Venue", "Serena Hotel"], ["city", "City / country", "Dar es Salaam, Tanzania"],
  ["bride_family", "Bride's family (optional)", "The Mehta family"], ["groom_family", "Groom's family (optional)", "The Shah family"],
  ["photographer", "Photography credit", "ZAP Photography"], ["issue_label", "Issue label", "The Wedding Issue"]];
const facts = () => (S.proj.facts = Object.assign({ couple: S.proj.name, photographer: "ZAP Photography", issue_label: "The Wedding Issue" }, S.proj.facts || {}));
const story = () => (S.proj.story = S.proj.story || {});
const iv = () => (S.proj.interview = Object.assign({ answers: {}, refined: {}, custom: [] }, S.proj.interview || {}));
const J = v => JSON.stringify(v).replace(/"/g, "&quot;");
async function renderStory() {
  if (!S._q) { try { S._q = await api("/api/interview/" + S.slug); } catch (e) { S._q = { questions: [], whatsapp: "" }; } }
  S._stab = S._stab || ((iv().answers && Object.keys(iv().answers).length) || story().opening?.title ? "words" : "theirs");
  const f = facts(), st = story(), tone = st.tone || S._tone || "romantic";
  const has = !!(st.opening && st.opening.title);
  $("#view").innerHTML = `
  <section class="story">
    <div class="facts">
      <h3>The facts</h3>
      <p class="sum">Claude uses only what you write here and the couple's answers for names, places and families.</p>
      ${FACTS.map(([k, l, ph]) => `<div class="field"><label>${l}</label><input value="${esc(f[k] || "")}" placeholder="${esc(ph)}" oninput="facts()['${k}']=this.value;saveFacts()"></div>`).join("")}
      <div class="field"><label>Notes for Claude (optional)</label><textarea rows="2" placeholder="e.g. the rain during the Garba, grandmother's blessing" oninput="facts().notes=this.value;saveFacts()">${esc(f.notes || "")}</textarea></div>
      <div class="label">Tone</div>
      <div class="tones">${TONES.map(([k, l, d]) => `<div class="tone ${tone === k ? "on" : ""}" onclick="S._tone='${k}';story().tone='${k}';renderStory()"><b>${l}</b><span>${d}</span></div>`).join("")}</div>
      <button class="btn gold" style="width:100%;margin-top:16px" onclick="writeStory()">${has ? "Write the story again with Claude…" : "Write the story with Claude…"}</button>
      <p class="sum" style="margin-top:8px">${Object.keys(iv().answers || {}).length ? `Uses the couple's ${Object.keys(iv().answers).length} answers${iv().note ? " and your note" : ""}.` : "Tip: add the couple's answers first (Their story). Without them Claude can only write about what it sees."}</p>
    </div>
    <div class="editor">
      <div class="top"><div class="tabs"><button class="${S._stab === "theirs" ? "on" : ""}" onclick="S._stab='theirs';renderStory()">Their story</button><button class="${S._stab === "words" ? "on" : ""}" onclick="S._stab='words';renderStory()">The words</button></div>
        <span class="sp"></span>${S._stab === "words" ? `<button class="btn gold" onclick="makePreview()">See the pages →</button>` : `<button class="btn gold" onclick="writeStory()">Next: write the story →</button>`}</div>
      ${S._stab === "theirs" ? theirsHtml() : wordsHtml()}
    </div>
  </section>`;
}
function theirsHtml() {
  const v = iv(); const qs = S._q.questions || [];
  return `
    <div class="blk"><div class="label">Ask the couple</div>
      <p class="sum">Send the questions on WhatsApp. When they reply, paste the whole reply below and Claude puts each part under the right question (about one cent). Or type the answers yourself.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn gold" onclick="openWhatsApp()">Open WhatsApp with the questions</button><button class="btn" onclick="copyQuestions()">Copy the questions</button></div>
      <textarea id="reply" rows="5" style="margin-top:12px" placeholder="Paste the couple's WhatsApp reply here">${esc(S._reply || "")}</textarea>
      <button class="btn" style="margin-top:8px" onclick="sortReply()">Sort the reply into the answers</button></div>
    ${qs.map(([k, q]) => {
      const raw = (v.answers || {})[k] || "", ref = (v.refined || {})[k] || "";
      return `<div class="blk qa"><div class="q">${esc(q)}</div>
        <textarea rows="2" placeholder="Their answer" oninput="setAns('${k}',this.value)">${esc(raw)}</textarea>
        ${ref ? `<div class="label" style="margin:10px 0 4px">Refined (used in the magazine; edit freely)</div><textarea rows="3" oninput="setRef('${k}',this.value)">${esc(ref)}</textarea>` : ""}</div>`;
    }).join("")}
    <div class="blk"><div class="label">Add your own question</div>
      <div style="display:flex;gap:8px"><input id="newQ" style="flex:1" placeholder="e.g. What song did you walk in to?"><button class="btn" onclick="addQ()">Add</button></div></div>
    <div class="blk qa"><div class="q">From behind the camera: your own note about this couple (optional)</div>
      <textarea rows="3" placeholder="What you noticed, the moment you will remember" oninput="iv().note=this.value;saveIv()">${esc(v.note || "")}</textarea>
      ${v.note_refined ? `<div class="label" style="margin:10px 0 4px">Refined</div><textarea rows="4" oninput="iv().note_refined=this.value;saveIv()">${esc(v.note_refined)}</textarea>` : ""}</div>
    <div style="display:flex;gap:10px;align-items:center"><button class="btn gold" onclick="refineAnswers()">Refine the answers with Claude</button>
      <span class="sum">Turns short answers into short paragraphs in their own voice. Keeps their facts and phrases, adds nothing. Usually under $0.05.</span></div>`;
}
function wordsHtml() {
  const st = story(); const sch = (st.chapters && !Array.isArray(st.chapters)) ? st.chapters : {};
  return `
      <div class="blk"><div class="label">Opening page</div>
        <input class="ttl" placeholder="Opening title" value="${esc(st.opening?.title || "")}" oninput="setOpen('opening','title',this.value)">
        <textarea rows="2" placeholder="Standfirst: one or two sentences that make people want to read" oninput="setOpen('opening','standfirst',this.value)">${esc(st.opening?.standfirst || "")}</textarea>
        <textarea rows="8" style="margin-top:8px" placeholder="The story. Leave an empty line between paragraphs." oninput="setOpen('opening','body',this.value)">${esc((st.opening?.body || []).join("\n\n"))}</textarea></div>
      <div class="blk"><div class="label">In their words (a page of the couple's answers)</div>
        ${(st.qa || []).map((x, i) => `<div class="qarow"><input placeholder="Question" value="${esc(x.q)}" oninput="story().qa[${i}].q=noDash(this.value);saveStory()">
          <textarea rows="2" placeholder="Answer" oninput="story().qa[${i}].a=noDash(this.value);saveStory()">${esc(x.a)}</textarea><button class="x" onclick="story().qa.splice(${i},1);saveStory();renderStory()">✕</button></div>`).join("") || `<p class="sum">Empty. This page appears when there are answers.</p>`}
        <button class="btn" onclick="(story().qa=story().qa||[]).push({q:'',a:''});saveStory();renderStory()">+ Add an answer</button></div>
      ${chapters().filter(c => c.files.length).map(c => {
        const sc = sch[c.title] || {}; const caps = sc.captions || {}; const T = J(c.title);
        return `<div class="blk"><div class="label"><span class="dot" style="background:${cerColor(cers().includes(c.title) ? c.title : null)}"></span> ${esc(c.title)}</div>
          <textarea rows="2" placeholder="Chapter intro (on the chapter's first page)" oninput="setCh(${T},'intro',this.value)">${esc(sc.intro || "")}</textarea>
          ${(sc.features || []).map((ft, i) => `<div class="feat"><img src="${ft.photo ? thumb(ft.photo) : ""}" title="Photo beside this story page">
              <div style="flex:1"><div class="label" style="margin:0 0 4px">Story page ${i + 1}</div><textarea rows="5" oninput="setFeat(${T},${i},this.value)">${esc((ft.body || []).join("\n\n"))}</textarea></div>
              <button class="x" onclick="chStory(${T}).features.splice(${i},1);saveStory();renderStory()">✕</button></div>`).join("")}
          <button class="btn sm" onclick="(chStory(${T}).features=chStory(${T}).features||[]).push({photo:null,body:[]});saveStory();renderStory()">+ Story page</button>
          ${(sc.quotes || []).map((q, i) => `<div class="qarow qt"><textarea rows="2" placeholder="Pull quote (their exact words)" oninput="chStory(${T}).quotes[${i}].text=noDash(this.value);saveStory()">${esc(q.text)}</textarea>
              <input placeholder="Who said it" value="${esc(q.who || "")}" oninput="chStory(${T}).quotes[${i}].who=this.value;saveStory()"><button class="x" onclick="chStory(${T}).quotes.splice(${i},1);saveStory();renderStory()">✕</button></div>`).join("")}
          <button class="btn sm" onclick="(chStory(${T}).quotes=chStory(${T}).quotes||[]).push({text:'',who:''});saveStory();renderStory()">+ Pull quote</button>
          <div class="caps">${c.files.map(n => `<div class="cap"><img src="${thumb(n)}" onclick="openLight('${esc(n)}',${J(c.files)})">
            <input placeholder="Caption (optional)" value="${esc(caps[n] || "")}" oninput="setCap(${T},'${esc(n)}',this.value)"></div>`).join("")}</div></div>`;
      }).join("")}
      ${iv().note || st.note?.body?.length ? `<div class="blk"><div class="label">From behind the camera</div>
        <textarea rows="5" oninput="story().note=Object.assign({title:'From behind the camera'},story().note||{},{body:noDash(this.value).split(/\\n\\s*\\n/).map(x=>x.trim()).filter(Boolean)});saveStory()">${esc((st.note?.body || []).join("\n\n"))}</textarea></div>` : ""}
      <div class="blk"><div class="label">Closing page</div>
        <input class="ttl" placeholder="Closing title" value="${esc(st.closing?.title || "")}" oninput="setOpen('closing','title',this.value)">
        <textarea rows="4" placeholder="A closing note for the couple." oninput="setOpen('closing','body',this.value)">${esc((st.closing?.body || []).join("\n\n"))}</textarea></div>`;
}
let factT, storyT, ivT;
function saveFacts() { clearTimeout(factT); factT = setTimeout(() => api(`/api/projects/${S.slug}/update`, { facts: facts() }).then(() => { S._q = null; }).catch(e => showError(e.message)), 400); }
function saveStory() { clearTimeout(storyT); storyT = setTimeout(() => api(`/api/projects/${S.slug}/update`, { story: story() }).catch(e => showError(e.message)), 400); }
function saveIv() { clearTimeout(ivT); ivT = setTimeout(() => api(`/api/projects/${S.slug}/update`, { interview: iv() }).catch(e => showError(e.message)), 400); }
function setAns(k, v) { iv().answers[k] = v; saveIv(); }
function setRef(k, v) { iv().refined[k] = noDash(v); saveIv(); }
function addQ() { const v = $("#newQ").value.trim(); if (!v) return; iv().custom = [...(iv().custom || []), v]; saveIv(); S._q = null; setTimeout(renderStory, 500); }
function noDash(v) { return v.replace(/\s*[—–]\s*/g, ", "); }
function setOpen(part, k, v) {
  const s = story(); s[part] = s[part] || { label: part === "opening" ? "The Story" : "With love" };
  s[part][k] = k === "body" ? noDash(v).split(/\n\s*\n/).map(x => x.trim()).filter(Boolean) : noDash(v); saveStory();
}
function chStory(t) { const s = story(); if (!s.chapters || Array.isArray(s.chapters)) s.chapters = {}; return (s.chapters[t] = s.chapters[t] || { intro: "", captions: {}, features: [], quotes: [] }); }
function setCh(t, k, v) { chStory(t)[k] = noDash(v); saveStory(); }
function setFeat(t, i, v) { chStory(t).features[i].body = noDash(v).split(/\n\s*\n/).map(x => x.trim()).filter(Boolean); saveStory(); }
function setCap(t, n, v) { const c = chStory(t); c.captions = c.captions || {}; if (v.trim()) c.captions[n] = noDash(v); else delete c.captions[n]; saveStory(); }
async function copyQuestions() {
  try { await navigator.clipboard.writeText(S._q.whatsapp); toast("Questions copied. Paste them into WhatsApp."); }
  catch (e) { $("#modalBody").innerHTML = `<h2>The questions</h2><textarea rows="14" style="width:100%">${esc(S._q.whatsapp)}</textarea><div class="actions"><button class="btn gold" onclick="closeModal()">Done</button></div>`; $("#modal").classList.remove("hidden"); }
}
async function openWhatsApp() {
  const url = "https://wa.me/?text=" + encodeURIComponent(S._q.whatsapp);
  try { if (window.__TAURI__?.opener) await window.__TAURI__.opener.openUrl(url); else window.open(url, "_blank"); }
  catch (e) { copyQuestions(); }
}
async function sortReply() {
  const t = $("#reply").value.trim(); S._reply = t;
  if (!t) return showError("Paste the couple's reply first.");
  if (!S.settings?.has_api_key) return showError("Add your Anthropic API key in Settings (⚙) to sort the reply, or type the answers yourself.");
  await api(`/api/projects/${S.slug}/update`, { interview: iv() });
  try { const r = await runJob("Sorting the reply", () => api(`/api/projects/${S.slug}/interview_sort`, { text: t })); toast(`${r.answers} answers filled in · $${(r.usd || 0).toFixed(3)}`); await reload(); renderStory(); }
  catch (e) { showError(e.message); }
}
async function refineAnswers() {
  if (!S.settings?.has_api_key) return showError("Add your Anthropic API key in Settings (⚙) to refine the answers.");
  await api(`/api/projects/${S.slug}/update`, { interview: iv() });
  try { const r = await runJob("Claude is refining the answers", () => api(`/api/projects/${S.slug}/interview_refine`, {})); toast(`${r.refined} answers refined · $${(r.usd || 0).toFixed(2)}`); await reload(); renderStory(); }
  catch (e) { showError(e.message); }
}
async function writeStory() {
  if (!S.settings?.has_api_key) return showError("Add your Anthropic API key in Settings (⚙) to write the story with Claude, or type the words yourself.");
  await api(`/api/projects/${S.slug}/update`, { facts: facts(), interview: iv() });
  let est; try { est = await api(`/api/story_estimate/${S.slug}`); } catch (e) { return showError(e.message); }
  const tone = story().tone || S._tone || "romantic";
  S._smode = S._smode || "fast";
  const nA = Object.values(iv().answers || {}).filter(x => x && x.trim()).length;
  $("#modalBody").innerHTML = `
    <h2>Write the story</h2>
    <p style="color:var(--soft);margin-top:-6px">${est.photos} photos · ${TONES.find(t => t[0] === tone)[1]} tone · ${nA} answers from the couple${iv().note ? " · your note" : ""} · ${esc(est.model)}</p>
    ${nA ? "" : `<div class="hintbox">No answers from the couple yet. The story will be written from the photos only, so it will read more like descriptions. Add their answers in "Their story" for a real story.</div>`}
    ${story().opening?.title ? `<div class="hintbox">This replaces the current words, including your edits.</div>` : ""}
    <div class="modes">
      <div class="mode ${S._smode === "fast" ? "on" : ""}" onclick="S._smode='fast';writeStory()"><div class="t">Fast</div><div class="p">${usd(est.usd)}</div><div class="d">About a minute.</div></div>
      <div class="mode ${S._smode === "economy" ? "on" : ""}" onclick="S._smode='economy';writeStory()"><div class="t">Economy</div><div class="p">${usd(est.usd_economy)}</div><div class="d">Half price, Anthropic's queue: usually minutes.</div></div>
    </div>
    <div class="actions"><button class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn gold" onclick="closeModal();startStory('${tone}',S._smode==='economy')">Write it</button></div>`;
  $("#modal").classList.remove("hidden");
}
async function startStory(tone, economy) {
  try {
    const r = await runJob("Claude is writing the story", () => api(`/api/projects/${S.slug}/story`, { tone, economy }));
    toast(`Story written · ${r.features} story pages · ${r.quotes} quotes · cost $${(r.usd || 0).toFixed(2)}`);
    await reload(); S.spent = (await api("/api/projects/" + S.slug)).spent; S._stab = "words"; renderStory();
  } catch (e) { showError(e.message); }
}

// ------------------------------------------------------------------ export
function renderExport() {
  const o = S._exp = Object.assign({ pdf: true, flipbook: true, psd: false, jpg_ig: false, jpg_full: false }, S._exp || {});
  const ex = (S.proj.exports || []).slice().reverse();
  const last = S._lastExport || ex[0];
  $("#view").innerHTML = `
  <section class="export">
    <h2>Export</h2>
    <p class="sum">Made from your full-resolution originals at 300 ppi (8 × 10 in pages). Keep the drive with the photos connected.</p>
    <div class="exopts">
      ${[["pdf", "Print PDF", "For the printer. 8 × 10 in, 300 ppi, photos untouched."], ["flipbook", "Flipbook", "A folder with the page-turning web magazine for the couple. Online hosting comes later on your VPS."],
         ["psd", "Layered Photoshop files", "One PSD per page: editable text layers, photos as Smart Objects, named groups. Photoshop builds them from a script."],
         ["jpg_ig", "Single pages for Instagram", "Every page as a 1080 × 1350 JPEG (4:5), in folders of 20 pages per post."],
         ["jpg_full", "Single pages at full size", "Every page as a 2400 × 3000 JPEG."]].map(([k, t, d]) =>
        `<label class="exo ${o[k] ? "on" : ""}"><input type="checkbox" ${o[k] ? "checked" : ""} onchange="S._exp.${k}=this.checked;renderExport()"><div><b>${t}</b><span>${d}</span></div></label>`).join("")}
    </div>
    <button class="btn gold" style="margin-top:18px;min-width:220px" onclick="doExport()" ${o.pdf || o.flipbook || o.psd || o.jpg_ig || o.jpg_full ? "" : "disabled"}>Export</button>
    ${last ? `<div class="exres">
      <div class="label">${S._lastExport ? "Done" : "Last export"} · ${last.pages} pages</div>
      ${last.pdf ? `<div class="exr"><b>Print PDF</b><span>${last.pdf_mb || ""} MB</span><button class="btn" onclick="openPath('${esc(last.pdf)}')">Open</button><button class="btn ghost" onclick="openPath('${esc(last.pdf)}',true)">Show in Finder</button></div>` : ""}
      ${last.flipbook ? `<div class="exr"><b>Flipbook</b><span>folder</span><button class="btn" onclick="openPath('${esc(last.flipbook)}/index.html')">Open in browser</button><button class="btn ghost" onclick="openPath('${esc(last.flipbook)}',true)">Show in Finder</button></div>` : ""}
      ${last.psd_script ? `<div class="exr"><b>Layered PSDs</b><span>Photoshop script</span><button class="btn gold" onclick="openPS('${esc(last.psd_script)}')">Build in Photoshop</button><button class="btn ghost" onclick="openPath('${esc(last.psd_script)}',true)">Show in Finder</button></div>
        <p class="sum">Photoshop asks once whether to run the script, then builds one PSD per page next to it (a few minutes; leave it working). For the same typefaces in the text layers,
          <a href="#" onclick="installFonts();return false">install the magazine fonts on this Mac</a> first (free, open licence).</p>` : ""}
      ${last.instagram ? `<div class="exr"><b>Instagram pages</b><span>1080 × 1350 · ${last.instagram_posts} post${last.instagram_posts > 1 ? "s" : ""} of up to 20</span><button class="btn ghost" onclick="openPath('${esc(last.instagram)}',true)">Show in Finder</button></div>` : ""}
      ${last.jpeg_full ? `<div class="exr"><b>Pages as JPEG</b><span>2400 × 3000</span><button class="btn ghost" onclick="openPath('${esc(last.jpeg_full)}',true)">Show in Finder</button></div>` : ""}
      <div class="exr"><b>All files</b><span>${esc(last.folder.split("/").slice(-2).join("/"))}</span><button class="btn ghost" onclick="openPath('${esc(last.folder)}',true)">Show in Finder</button></div>
    </div>` : ""}
  </section>`;
}
async function doExport() {
  try {
    S._lastExport = await runJob("Exporting", () => api(`/api/projects/${S.slug}/export`, S._exp));
    await reload(); renderExport(); toast("Export finished");
  } catch (e) { showError(e.message); }
}
async function openPath(p, reveal) { try { await api("/api/open", { path: p, reveal: !!reveal }); } catch (e) { showError(e.message); } }
async function openPS(p) { try { const r = await api("/api/photoshop", { path: p }); r.ok ? toast(`Opening in ${r.app}`) : showError(r.error); } catch (e) { showError(e.message); } }
async function installFonts() { try { const r = await api("/api/fonts/install", {}); toast(r.added.length ? `Installed ${r.added.length} fonts` : "The fonts are already installed"); } catch (e) { showError(e.message); } }

// ------------------------------------------------------------------ lightbox
function openLight(n, list) { S.light = { list, i: list.indexOf(n) }; showLight(); $("#lightbox").classList.remove("hidden"); }
function showLight() {
  const n = S.light.list[S.light.i]; const t = (S.proj.tags || {})[n] || {}, ph = S.photos[n] || {};
  $("#lbImg").src = proxy(n);
  const inP = picked().has(n);
  $("#lbCap").innerHTML = `<b>${esc(n)}</b> · ${S.light.i + 1} of ${S.light.list.length}${t.scene ? " · " + esc(t.scene.replace("_", " ")) : ""}${t.role ? " · " + esc(t.role) : ""}${t.note ? " · " + esc(t.note) : ""}
     &nbsp; <span style="color:var(--brass2)">${esc(S._cer?.[n] || "")}</span> &nbsp; <button class="btn ${inP ? "" : "gold"}" onclick="togglePick('${esc(n)}');showLight()">${inP ? "Remove from magazine" : "Add to magazine"}</button> <kbd>P</kbd>`;
}
function lightStep(d) { const L = S.light; L.i = (L.i + d + L.list.length) % L.list.length; showLight(); }
function closeLight() { $("#lightbox").classList.add("hidden"); S.light = null; }
document.addEventListener("keydown", e => {
  if (!S.light || $("#lightbox").classList.contains("hidden")) return;
  if (e.key === "ArrowRight") lightStep(1); else if (e.key === "ArrowLeft") lightStep(-1); else if (e.key === "Escape") closeLight();
  else if ((e.key === "p" || e.key === "P") && S.view === "cull") { togglePick(S.light.list[S.light.i]); showLight(); }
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
      <span class="sp"></span><button class="btn" onclick="go('story')">← Edit the words</button><button class="btn" onclick="makePreview()">${pv.length ? "Refresh pages" : "Lay out the pages"}</button><button class="btn gold" onclick="go('export')">Export →</button></div>
    ${pv.length ? `<div class="spreads">${spreads}</div>` : `<div class="empty">Lay out the pages to see your issue.</div>`}
    <p class="sum" style="color:var(--dim);margin-top:30px">Preview quality. The print files are made from your full-resolution originals at export.</p>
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
