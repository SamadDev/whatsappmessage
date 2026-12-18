// ===================================================================== helpers
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.json !== undefined) {
    init.method = init.method || "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(opts.json);
  }
  const r = await fetch(path, init);
  const data = await r.json().catch(() => ({}));
  if (data.login) showGate("login");
  if (data.setup) showGate("setup");
  if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
  return data;
}

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove("show"), 2600);
}

function setMsg(el, text, ok) {
  el.textContent = text;
  el.className = "msg " + (ok ? "ok" : "err");
}

const fmtTime = (iso) => (iso ? new Date(iso).toLocaleString() : "");
const vars = (text) => [...new Set([...(text || "").matchAll(/\{\{(\d+)\}\}/g)].map((m) => +m[1]))].sort((a, b) => a - b);

// WhatsApp formatting -> HTML (input is escaped first)
function waFormat(escaped) {
  return escaped
    .replace(/\*([^*\n]+)\*/g, "<b>$1</b>")
    .replace(/_([^_\n]+)_/g, "<i>$1</i>")
    .replace(/~([^~\n]+)~/g, "<s>$1</s>");
}

function bubbleHTML({ header, body, footer, buttons }, samples = {}) {
  if (!header && !body && !footer) return '<div class="empty-preview">Start typing to see your message here</div>';
  let b = waFormat(esc(body)).replace(/\{\{(\d+)\}\}/g, (m, n) =>
    `<span class="var">${samples[n] ? esc(samples[n]) : m}</span>`);
  const time = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  let html = `<div class="bubble">
    ${header ? `<div class="h">${waFormat(esc(header))}</div>` : ""}
    <div class="b">${b}</div>
    ${footer ? `<div class="f">${esc(footer)}</div>` : ""}
    <div class="t">${time}</div></div>`;
  if (buttons?.length) html += `<div class="wa-btns">${buttons.map((t) => `<div>${esc(t)}</div>`).join("")}</div>`;
  return html;
}

function statusPill(s) {
  s = (s || "").toUpperCase();
  const cls = s.startsWith("APPROVED") ? "green" : s.startsWith("PENDING") || s.startsWith("IN_APPEAL") ? "amber" : s.startsWith("REJECTED") || s.startsWith("DISABLED") || s.startsWith("PAUSED") ? "red" : "gray";
  return `<span class="pill ${cls}">${esc(s)}</span>`;
}

// ===================================================================== tabs
let currentTab = "overview";
function showTab(name) {
  currentTab = name;
  $$("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
  ({ overview: loadOverview, design: loadTemplates, leads: loadLeads, send: loadSend, history: loadHistory })[name]?.();
}
$$("nav button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

// ===================================================================== overview
let STATUS = {};
async function loadStatus() {
  STATUS = await api("/api/status");
  const badge = $("#modeBadge");
  badge.className = "mode " + (STATUS.demo ? "demo" : "live");
  badge.textContent = STATUS.demo ? "● DEMO mode: nothing is really sent" : `● LIVE · number ${STATUS.phone_id}`;
  $("#demoNotice").classList.toggle("hidden", !STATUS.demo);
  $("#storageNotice").classList.toggle("hidden", STATUS.storage !== "temporary");
  $("#logoutBtn").classList.toggle("hidden", !STATUS.auth);
  return STATUS;
}

async function loadOverview() {
  const s = await loadStatus();
  $("#sLeads").textContent = s.leads;
  $("#sReach").textContent = s.reachable;
  $("#sOut").textContent = s.opted_out;
  $("#sSent").textContent = s.sent_24h;
  $("#sLimit").textContent = s.daily_limit;
  $("#sMeter").style.width = Math.min(100, (s.sent_24h / s.daily_limit) * 100) + "%";
  const camps = await api("/api/campaigns");
  $("#recent").innerHTML = camps.length ? campTable(camps.slice(0, 5)) : '<p class="muted">No campaigns yet.</p>';
  bindCampRows($("#recent"));
}

// ===================================================================== design
const body = $("#tBody");
const samplesState = {};

function designData() {
  const quick = $("#tQuick").value.split(",").map((s) => s.trim()).filter(Boolean).slice(0, 3);
  const urlText = $("#tUrlText").value.trim();
  return {
    name: $("#tName").value.trim().toLowerCase().replace(/[^a-z0-9_]+/g, "_"),
    category: $("#tCategory").value,
    language: $("#tLang").value,
    header: $("#tHeader").value.trim(),
    body: body.value,
    footer: $("#tFooter").value.trim(),
    quick_replies: quick,
    url_text: urlText,
    url: $("#tUrl").value.trim(),
    samples: { ...samplesState },
    buttons: [...quick, ...(urlText ? ["↗ " + urlText] : [])],
  };
}

function renderSamples() {
  const v = vars(body.value);
  $("#sampleBox").classList.toggle("hidden", !v.length);
  const box = $("#samples");
  const existing = new Set($$("#samples input").map((i) => i.dataset.n));
  if (v.join() === [...existing].join()) return;
  box.innerHTML = v.map((n) => `<div class="sample"><span>{{${n}}}</span>
    <input data-n="${n}" value="${esc(samplesState[n] ?? (n === 1 ? "Alice" : ""))}" placeholder="example value"></div>`).join("");
  $$("#samples input").forEach((inp) => {
    samplesState[inp.dataset.n] = inp.value;
    inp.addEventListener("input", () => { samplesState[inp.dataset.n] = inp.value; renderPreview(); });
  });
}

function renderPreview() {
  renderSamples();
  $("#bodyCount").textContent = `${body.value.length} / 1024`;
  $("#preview").innerHTML = bubbleHTML(designData(), samplesState);
}

["#tHeader", "#tBody", "#tFooter", "#tQuick", "#tUrlText"].forEach((s) => $(s).addEventListener("input", renderPreview));
$("#tName").addEventListener("blur", (e) => (e.target.value = e.target.value.trim().toLowerCase().replace(/[^a-z0-9_]+/g, "_")));

$$(".toolbar [data-wrap]").forEach((btn) => btn.addEventListener("click", () => {
  const w = btn.dataset.wrap, s = body.selectionStart, e = body.selectionEnd;
  const sel = body.value.slice(s, e) || "text";
  body.setRangeText(w + sel + w, s, e, "select");
  body.focus(); renderPreview();
}));

$("#addVar").addEventListener("click", () => {
  const next = (vars(body.value).at(-1) || 0) + 1;
  body.setRangeText(`{{${next}}}`, body.selectionStart, body.selectionEnd, "end");
  body.focus(); renderPreview();
});

$("#submitTpl").addEventListener("click", async () => {
  const msg = $("#tplMsg");
  const btn = $("#submitTpl");
  btn.disabled = true;
  try {
    const r = await api("/api/templates", { json: designData() });
    setMsg(msg, `Submitted ✓ Status: ${r.status}. ${STATUS.demo ? "" : "WhatsApp usually reviews within minutes."}`, true);
    loadTemplates();
  } catch (e) {
    setMsg(msg, e.message, false);
  } finally {
    btn.disabled = false;
  }
});

let TEMPLATES = [];
function tplParts(t) {
  const get = (type) => (t.components || []).find((c) => (c.type || "").toUpperCase() === type) || {};
  return {
    header: get("HEADER").text || "",
    body: get("BODY").text || "",
    footer: get("FOOTER").text || "",
    buttons: (get("BUTTONS").buttons || []).map((b) => (b.type === "URL" ? "↗ " : "") + b.text),
    example: (get("BODY").example?.body_text || [[]])[0] || [],
  };
}

async function loadTemplates() {
  await loadStatus();
  const list = $("#tplList");
  if (!STATUS.demo && !STATUS.can_manage_templates) {
    list.innerHTML = '<p class="muted">Add <code>WA_BUSINESS_ACCOUNT_ID</code> to <code>.env</code> to create and list templates from here.</p>';
  }
  try {
    TEMPLATES = await api("/api/templates");
  } catch (e) {
    list.innerHTML = `<p class="msg err">${esc(e.message)}</p>`;
    return TEMPLATES;
  }
  if (!TEMPLATES.length) {
    list.innerHTML = '<p class="muted">No templates yet. Design one above and submit it.</p>';
    return TEMPLATES;
  }
  list.innerHTML = TEMPLATES.map((t, i) => `<div class="tpl-row">
      <b>${esc(t.name)}</b>${statusPill(t.status)}<span class="pill gray">${esc(t.language)}</span>
      <span class="body">${esc(tplParts(t).body)}</span>
      <button class="link" data-edit="${i}">Copy into editor</button>
      <button class="link danger" data-del="${esc(t.name)}">Delete</button>
      ${t.rejected_reason && t.rejected_reason !== "NONE" ? `<span class="pill red">${esc(t.rejected_reason)}</span>` : ""}
    </div>`).join("");
  $$("[data-edit]").forEach((b) => b.addEventListener("click", () => {
    const t = TEMPLATES[b.dataset.edit], p = tplParts(t);
    $("#tName").value = t.name + "_v2";
    $("#tCategory").value = t.category || "MARKETING";
    $("#tLang").value = t.language;
    $("#tHeader").value = p.header; body.value = p.body; $("#tFooter").value = p.footer;
    $("#tQuick").value = p.buttons.filter((x) => !x.startsWith("↗")).join(", ");
    p.example.forEach((v, i) => (samplesState[i + 1] = v));
    $("#samples").innerHTML = "";
    renderPreview(); window.scrollTo({ top: 0, behavior: "smooth" });
  }));
  $$("[data-del]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm(`Delete template "${b.dataset.del}"? This also deletes it on WhatsApp.`)) return;
    try { await api(`/api/templates/${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" }); toast("Template deleted"); loadTemplates(); }
    catch (e) { toast(e.message); }
  }));
  return TEMPLATES;
}
$("#reloadTpl").addEventListener("click", () => loadTemplates().then(() => toast("Statuses refreshed")));

// ===================================================================== leads
const selected = new Set();
let LEADS = [];

function leadStatus(l) {
  if (l.opted_out) return '<span class="pill red">Opted out</span>';
  if (l.opted_in) return '<span class="pill green">Opted in</span>';
  return '<span class="pill gray">No consent</span>';
}

async function loadTags() {
  const tags = await api("/api/tags");
  for (const sel of [$("#leadTag"), $("#sTag")]) {
    const cur = sel.value;
    sel.innerHTML = (sel.id === "leadTag" ? '<option value="">All lists</option>' : "") +
      tags.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("");
    if ([...sel.options].some((o) => o.value === cur)) sel.value = cur;
  }
}

async function loadLeads() {
  loadTags();
  const params = new URLSearchParams({ q: $("#leadSearch").value, tag: $("#leadTag").value });
  LEADS = await api("/api/leads?" + params);
  $("#leadCount").textContent = `(${LEADS.length})`;
  $("#leadRows").innerHTML = LEADS.length ? LEADS.map((l) => `<tr>
      <td><input type="checkbox" data-id="${l.id}" ${selected.has(l.id) ? "checked" : ""}></td>
      <td class="mono">+${esc(l.phone)}</td>
      <td>${esc(l.name)}</td>
      <td>${l.tag ? `<span class="pill blue">${esc(l.tag)}</span>` : ""}</td>
      <td>${leadStatus(l)}</td>
      <td style="text-align:right;white-space:nowrap">
        ${l.opted_out ? `<button class="link" data-act="resub" data-id="${l.id}">Undo opt-out</button>`
          : `${l.opted_in ? "" : `<button class="link" data-act="optin" data-id="${l.id}">Mark opted in</button>`}
             <button class="link danger" data-act="optout" data-id="${l.id}">Opt out</button>`}
      </td></tr>`).join("")
    : '<tr><td colspan="6" class="muted" style="text-align:center;padding:30px">No leads found. Import some above.</td></tr>';
  $$("#leadRows input[type=checkbox]").forEach((c) => c.addEventListener("change", () => {
    c.checked ? selected.add(+c.dataset.id) : selected.delete(+c.dataset.id);
    updateSel();
  }));
  $$("#leadRows [data-act]").forEach((b) => b.addEventListener("click", async () => {
    const patch = { optin: { opted_in: 1 }, optout: { opted_out: 1 }, resub: { opted_out: 0 } }[b.dataset.act];
    await api(`/api/leads/${b.dataset.id}`, { method: "PATCH", json: patch });
    loadLeads();
  }));
  updateSel();
}

function updateSel() {
  $("#selCount").textContent = `${selected.size} selected`;
  $("#sSelCount").textContent = `(${selected.size})`;
  const boxes = $$("#leadRows input[type=checkbox]");
  $("#selAll").checked = boxes.length > 0 && boxes.every((b) => b.checked);
}

$("#selAll").addEventListener("change", (e) => {
  LEADS.forEach((l) => (e.target.checked ? selected.add(l.id) : selected.delete(l.id)));
  loadLeads();
});

let searchTimer;
$("#leadSearch").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadLeads, 250); });
$("#leadTag").addEventListener("change", loadLeads);

async function bulkPatch(patch) {
  if (!selected.size) return toast("Select some leads first");
  await Promise.all([...selected].map((id) => api(`/api/leads/${id}`, { method: "PATCH", json: patch })));
  toast(`Updated ${selected.size} leads`);
  loadLeads();
}
$("#bulkOptIn").addEventListener("click", () => {
  if (!selected.size) return toast("Select some leads first");
  if (confirm(`Confirm that these ${selected.size} people agreed to receive WhatsApp messages from you?`)) bulkPatch({ opted_in: 1 });
});
$("#bulkOptOut").addEventListener("click", () => bulkPatch({ opted_out: 1 }));
$("#bulkDelete").addEventListener("click", async () => {
  if (!selected.size) return toast("Select some leads first");
  if (!confirm(`Delete ${selected.size} leads?`)) return;
  await api("/api/leads/delete", { json: { ids: [...selected] } });
  selected.clear(); toast("Deleted"); loadLeads();
});
$("#sendSelected").addEventListener("click", () => {
  if (!selected.size) return toast("Select some leads first");
  showTab("send");
  $('input[name=aud][value="selected"]').checked = true;
});

$("#impBtn").addEventListener("click", async () => {
  const fd = new FormData();
  if ($("#impFile").files[0]) fd.append("file", $("#impFile").files[0]);
  fd.append("text", $("#impText").value);
  fd.append("tag", $("#impTag").value);
  fd.append("consent", $("#impConsent").checked ? "1" : "");
  try {
    const r = await api("/api/leads/import", { method: "POST", body: fd });
    setMsg($("#impMsg"), `Added ${r.added}, updated ${r.updated}${r.invalid ? `, ${r.invalid} invalid numbers skipped` : ""}.`, true);
    $("#impFile").value = ""; $("#impText").value = "";
    loadLeads();
  } catch (e) { setMsg($("#impMsg"), e.message, false); }
});

$("#addBtn").addEventListener("click", async () => {
  try {
    const r = await api("/api/leads", { json: {
      phone: $("#addPhone").value, name: $("#addName").value, tag: $("#addTag").value, opted_in: $("#addConsent").checked,
    } });
    setMsg($("#addMsg"), r.result === "added" ? "Lead added ✓" : "Lead already existed, updated ✓", true);
    $("#addPhone").value = ""; $("#addName").value = "";
    loadLeads();
  } catch (e) { setMsg($("#addMsg"), e.message, false); }
});

// ===================================================================== send
let sendTpl = null;
const SOURCES = [["first_name", "Lead's first name"], ["name", "Lead's full name"], ["phone", "Lead's phone"], ["tag", "Lead's list name"], ["text", "Same text for everyone"]];

async function loadSend() {
  await Promise.all([loadTemplates(), loadTags(), loadStatus()]);
  updateSel();
  const approved = TEMPLATES.filter((t) => (t.status || "").toUpperCase().startsWith("APPROVED"));
  const sel = $("#sTemplate");
  const prev = sel.value;
  sel.innerHTML = approved.length
    ? approved.map((t) => `<option value="${esc(t.name)}|${esc(t.language)}">${esc(t.name)} (${esc(t.language)})</option>`).join("")
    : '<option value="">No approved templates yet</option>';
  if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
  $("#sTplHint").textContent = approved.length ? "" : "Design a message and wait for WhatsApp to approve it first.";
  onTemplateChange();
  if (!driving) loadProgress();
}

function onTemplateChange() {
  const [name, lang] = $("#sTemplate").value.split("|");
  sendTpl = TEMPLATES.find((t) => t.name === name && t.language === lang) || null;
  $("#previewOut").innerHTML = "";
  $("#sendBtn").disabled = true;
  if (!sendTpl) { $("#mapBox").innerHTML = ""; return; }
  const p = tplParts(sendTpl);
  const v = vars(p.body);
  $("#mapBox").innerHTML = (v.length ? '<div class="sub muted small" style="margin:8px 0">Fill in the personalised parts:</div>' : "") +
    v.map((n) => `<div class="map-row"><span>{{${n}}}</span>
      <select data-n="${n}">${SOURCES.map(([k, l]) => `<option value="${k}" ${(n === 1 ? "first_name" : "text") === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      <input data-v="${n}" value="${esc(n === 1 ? "there" : p.example[n - 1] || "")}" placeholder="text / fallback"></div>`).join("");
  $$("#mapBox select, #mapBox input").forEach((el) => el.addEventListener("input", () => { $("#sendBtn").disabled = true; $("#previewOut").innerHTML = ""; }));
  $$("#mapBox select").forEach((s) => {
    const fix = () => ($(`#mapBox input[data-v="${s.dataset.n}"]`).placeholder = s.value === "text" ? "text for everyone" : "fallback if empty");
    s.addEventListener("change", fix); fix();
  });
}
$("#sTemplate").addEventListener("change", onTemplateChange);
$$('input[name=aud], #sTag, #sSkip, #sLimitIn').forEach((el) => el.addEventListener("change", () => { $("#sendBtn").disabled = true; }));

function campaignPayload() {
  const p = tplParts(sendTpl);
  return {
    template: sendTpl.name,
    language: sendTpl.language,
    body: p.body,
    mapping: vars(p.body).map((n) => ({
      source: $(`#mapBox select[data-n="${n}"]`).value,
      value: $(`#mapBox input[data-v="${n}"]`).value,
    })),
    audience: $("input[name=aud]:checked").value,
    tag: $("#sTag").value,
    lead_ids: [...selected],
    skip_already: $("#sSkip").checked,
    limit: +$("#sLimitIn").value || 0,
    rate: +$("#sRate").value || 5,
  };
}

$("#previewBtn").addEventListener("click", async () => {
  if (!sendTpl) return toast("Choose an approved message first");
  const d = campaignPayload();
  const r = await api("/api/campaigns/preview", { json: d });
  const willSend = d.limit ? Math.min(d.limit, r.count) : r.count;
  const skipped = Object.entries(r.skipped).filter(([, n]) => n).map(([k, n]) => `${n} ${k}`).join(" · ");
  const p = tplParts(sendTpl);
  $("#previewOut").innerHTML = `<div class="summary">
      <div class="big">${willSend} recipient${willSend === 1 ? "" : "s"}</div>
      ${skipped ? `<div class="muted small">Skipped: ${esc(skipped)}</div>` : ""}
      ${!r.demo && willSend > r.daily_remaining ? `<div class="warn">⚠ Only ${r.daily_remaining} left in today's limit. The rest will wait until you send again tomorrow.</div>` : ""}
      ${r.samples.length ? '<div class="muted small" style="margin-top:10px">Example of what they receive:</div>' : ""}
      ${r.samples.map((s) => `<div class="sample-msg"><div class="muted small">to ${esc(s.name || s.phone)}</div>
        ${p.header ? `<b>${esc(p.header)}</b>\n` : ""}${waFormat(esc(s.text))}</div>`).join("")}
    </div>`;
  $("#sendBtn").disabled = willSend === 0;
  $("#sendBtn").textContent = r.demo ? `Simulate sending to ${willSend}` : `Send to ${willSend} now`;
});

$("#sendBtn").addEventListener("click", async () => {
  const d = campaignPayload();
  if (!STATUS.demo && !confirm(`Send "${d.template}" to these leads now? This sends real WhatsApp messages.`)) return;
  try {
    const r = await api("/api/campaigns", { json: d });
    toast(`Sending to ${r.total}…`);
    $("#sendBtn").disabled = true;
    drive(r.id);
  } catch (e) { toast(e.message); }
});

// The browser drives sending: each /step call sends for a few seconds, then we call again.
// (Serverless hosts like Vercel can't run a background job, so keep this tab open while sending.)
let driving = null;
async function drive(cid) {
  if (driving === cid) return;
  driving = cid;
  try {
    while (driving === cid) {
      const c = await api(`/api/campaigns/${cid}/step`, { method: "POST" });
      renderProgress(c);
      if (c.status !== "sending") break;
    }
  } catch (e) {
    toast("Sending paused: " + e.message);
  } finally {
    if (driving === cid) driving = null;
    loadProgress();
    loadStatus();
  }
}

window.addEventListener("beforeunload", (e) => {
  if (driving) { e.preventDefault(); e.returnValue = ""; }
});

async function loadProgress() {
  const s = await api("/api/status");
  const id = s.active || (await api("/api/campaigns"))[0]?.id;
  if (id) renderProgress(await api(`/api/campaigns/${id}`));
}

function renderProgress(c) {
  const done = c.sent + c.failed;
  const pct = c.total ? Math.round((done / c.total) * 100) : 0;
  const live = driving === c.id;
  let btns = "";
  if (live) btns = `<button class="ghost danger" id="stopBtn">■ Stop</button>`;
  else if (c.status === "sending" || c.status === "paused")
    btns = `<button class="ghost danger" id="stopBtn">■ Stop</button> <button class="primary small" id="resumeBtn">▶ ${c.status === "paused" ? "Resume" : "Continue sending"}</button>`;
  $("#progress").innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
      <div><b>${esc(c.template)}</b> ${campStatusPill(c.status)} ${c.demo ? '<span class="pill amber">demo</span>' : ""}</div>
      <div>${btns}</div>
    </div>
    <div class="progress-bar"><div style="width:${pct}%"></div></div>
    <div class="muted small">${done} of ${c.total} · <b style="color:var(--accent)">${c.sent} sent</b> · <b style="color:var(--danger)">${c.failed} failed</b>${c.queued ? ` · ${c.queued} waiting` : ""}</div>
    ${live ? '<div class="msg ok" style="margin-top:6px">Sending… keep this tab open until it finishes.</div>' : ""}
    ${!live && c.status === "sending" ? '<div class="msg err" style="margin-top:6px">Paused because the page was closed. Press Continue sending to finish.</div>' : ""}
    ${c.note ? `<div class="msg ${c.status === "done" ? "ok" : "err"}" style="margin-top:6px">${esc(c.note)}</div>` : ""}
    <div class="feed">${c.messages.slice(0, 50).map(msgLine).join("")}</div>`;
  $("#stopBtn")?.addEventListener("click", async () => {
    driving = null;
    renderProgress(await api(`/api/campaigns/${c.id}/stop`, { method: "POST" }));
    toast("Stopped");
  });
  $("#resumeBtn")?.addEventListener("click", async () => {
    if (c.status === "paused") await api(`/api/campaigns/${c.id}/resume`, { method: "POST" });
    drive(c.id);
  });
}

function msgLine(m) {
  const pill = m.status === "sent" ? "green" : m.status === "simulated" ? "amber" : "red";
  return `<div><span class="mono">+${esc(m.phone)}</span><span style="flex:1">${esc(m.name)}</span>
    <span class="pill ${pill}">${esc(m.status)}</span>${m.status === "failed" ? `<span class="muted small">${esc(m.detail)}</span>` : ""}</div>`;
}

// ===================================================================== setup check & test send
$("#checkBtn").addEventListener("click", async () => {
  const out = $("#checkOut");
  out.innerHTML = '<span class="muted">Checking…</span>';
  try {
    const r = await api("/api/setup-check");
    const lines = [];
    if (r.missing.length) lines.push(`<div class="msg err">Missing: ${r.missing.map(esc).join(", ")}</div>`);
    if (r.phone) lines.push(`<div class="msg ok">✓ Connected: ${esc(r.phone.verified_name || "")} ${esc(r.phone.display_phone_number || "")}
      · quality ${esc(r.phone.quality_rating || "?")} · limit ${esc(r.phone.messaging_limit_tier || "?")}</div>`);
    if (r.templates) lines.push(`<div class="msg ok">✓ Templates: ${Object.entries(r.templates).map(([k, n]) => `${n} ${esc(k)}`).join(", ") || "none yet"}</div>`);
    r.errors.forEach((e) => lines.push(`<div class="msg err">✗ ${esc(e)}</div>`));
    if (r.demo && !r.errors.length) lines.push('<div class="muted">Demo mode: nothing to check until the credentials are added.</div>');
    out.innerHTML = lines.join("");
  } catch (e) { out.innerHTML = `<div class="msg err">${esc(e.message)}</div>`; }
});

$("#testBtn").addEventListener("click", async () => {
  const msg = $("#testMsg");
  if (!sendTpl) return setMsg(msg, "Choose an approved message on the left first.", false);
  const p = tplParts(sendTpl);
  const params = vars(p.body).map((n) => $(`#mapBox input[data-v="${n}"]`).value || "test");
  $("#testBtn").disabled = true;
  try {
    const r = await api("/api/test-send", { json: { phone: $("#testPhone").value, template: sendTpl.name, language: sendTpl.language, params } });
    setMsg(msg, "✓ " + r.note, true);
  } catch (e) { setMsg(msg, "✗ " + e.message, false); }
  finally { $("#testBtn").disabled = false; }
});

// ===================================================================== history
function campStatusPill(s) {
  const cls = { done: "green", sending: "blue", paused: "amber", stopped: "red", error: "red" }[s] || "gray";
  return `<span class="pill ${cls}">${esc(s)}</span>`;
}

function campTable(rows) {
  return `<table><thead><tr><th>#</th><th>Message</th><th>Started</th><th>Recipients</th><th>Sent</th><th>Failed</th><th>Status</th></tr></thead><tbody>
    ${rows.map((c) => `<tr class="clickable" data-cid="${c.id}"><td class="num">${c.id}</td><td><b>${esc(c.template)}</b> ${c.demo ? '<span class="pill amber">demo</span>' : ""}</td>
      <td class="muted">${fmtTime(c.created)}</td><td class="num">${c.total}</td><td class="num">${c.sent}</td><td class="num">${c.failed}</td><td>${campStatusPill(c.status)}</td></tr>`).join("")}
    </tbody></table>`;
}

function bindCampRows(root) {
  root.querySelectorAll("[data-cid]").forEach((tr) => tr.addEventListener("click", () => { showTab("history"); openCampaign(tr.dataset.cid); }));
}

async function loadHistory() {
  const camps = await api("/api/campaigns");
  $("#campList").innerHTML = camps.length ? campTable(camps) : '<p class="muted">No campaigns yet.</p>';
  bindCampRows($("#campList"));
}

async function openCampaign(id) {
  const c = await api(`/api/campaigns/${id}`);
  const box = $("#campDetail");
  box.classList.remove("hidden");
  box.innerHTML = `<div class="card-head"><h2>Campaign #${c.id}: ${esc(c.template)}</h2>${campStatusPill(c.status)}</div>
    ${c.note ? `<p class="msg err">${esc(c.note)}</p>` : ""}
    <div class="table-wrap"><table><thead><tr><th>Phone</th><th>Name</th><th>Status</th><th>Detail</th><th>Time</th></tr></thead><tbody>
    ${c.messages.map((m) => `<tr><td class="mono">+${esc(m.phone)}</td><td>${esc(m.name)}</td>
      <td><span class="pill ${m.status === "sent" ? "green" : m.status === "simulated" ? "amber" : "red"}">${esc(m.status)}</span></td>
      <td class="muted small">${esc(m.detail)}</td><td class="muted small">${fmtTime(m.ts)}</td></tr>`).join("")}
    </tbody></table></div>`;
  box.scrollIntoView({ behavior: "smooth" });
}

// ===================================================================== start
// ===================================================================== login
function showGate(kind) {
  $("#gate").classList.remove("hidden");
  $("#gateLogin").classList.toggle("hidden", kind !== "login");
  $("#gateSetup").classList.toggle("hidden", kind !== "setup");
  if (kind === "login") setTimeout(() => $("#loginPass").focus(), 50);
}

$("#loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/login", { json: { password: $("#loginPass").value } });
    $("#loginPass").value = "";
    $("#gate").classList.add("hidden");
    start();
  } catch (err) { $("#loginMsg").textContent = err.message; }
});

$("#logoutBtn").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" });
  showGate("login");
});

function start() {
  renderPreview();
  loadOverview();
}

(async () => {
  const s = await api("/api/session");
  if (s.setup_needed) return showGate("setup");
  if (!s.logged_in) return showGate("login");
  start();
})();
