const $ = (id) => document.getElementById(id);
let flags = [];
let currentId = null;


async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  return { ok: res.ok, status: res.status, data: await res.json() };
}

function ago(iso) {
  const mins = Math.round((Date.now() - new Date(iso)) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const h = Math.round(mins / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
}
const fmtTime = (iso) =>
  new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const fmtMinutes = (m) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`);

const ACTION_WORD = { called: "Called", messaged: "Messaged" };
// outcome chips carry their words, not only a colour
const OUTCOME = { real: { text: "Real", cls: "real" }, false_alarm: { text: "False alarm", cls: "false-alarm" } };
const actionWord = (f) => ACTION_WORD[f.action_type] || "No contact";  // older rows only

function actionText(f) {
  return `${actionWord(f)} · ${OUTCOME[f.outcome].text} · ${fmtMinutes(f.minutes_to_action)} after the flag`;
}

function chip(text, cls) {
  const c = document.createElement("span");
  c.className = `chip-sm ${cls}`;
  c.textContent = text;
  return c;
}

function span(cls, text) {
  const s = document.createElement("span");
  s.className = cls;
  if (text !== undefined) s.textContent = text;
  return s;
}

function flagButton(f) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = `flag-item cat-${f.category}`;
  b.dataset.id = f.id;
  b.setAttribute("aria-current", String(f.id === currentId));
  const said = f.reply ? `“${f.reply}”` : f.why;
  if (f.status === "open") {
    b.append(span("fi-top", `${f.category_text} · ${f.patient.name}`),
      span("fi-sub", `${said} · ${ago(f.created_at)}`));
  } else {
    const top = span("fi-top");
    top.append(chip(f.category_text, `cat-${f.category}`), document.createTextNode(f.patient.name));
    const meta = span("fi-meta");
    const o = OUTCOME[f.outcome];
    meta.append(document.createTextNode(`${actionWord(f)} · ${ago(f.actioned_at)}`), chip(o.text, `outcome ${o.cls}`));
    b.append(top, span("fi-sub", said), meta);
  }
  b.onclick = () => openFlag(f.id);
  return b;
}

function fillList(listId, emptyId, items) {
  const list = $(listId);
  list.innerHTML = "";
  $(emptyId).hidden = items.length > 0;
  for (const f of items) {
    const li = document.createElement("li");
    li.appendChild(flagButton(f));
    list.appendChild(li);
  }
}

async function loadList() {
  const [open, done] = await Promise.all([api("/api/flags?status=open"), api("/api/flags?status=actioned")]);
  flags = [...open.data, ...done.data];
  $("open-count").textContent = `(${open.data.length})`;
  $("actioned-count").textContent = `(${done.data.length})`;
  fillList("flag-list", "list-empty", open.data);
  fillList("actioned-list", "actioned-empty", done.data);
}

function render(f) {
  currentId = f.id;
  $("detail-empty").hidden = true;
  $("flag").hidden = false;
  $("doc-layout").classList.add("showing-detail");
  $("d-category").textContent = f.category_text;
  $("d-category").className = `badge cat-${f.category}`;
  $("d-rules-only").hidden = !f.rules_only;
  $("d-when").textContent = `flagged ${ago(f.created_at)}`;
  $("d-patient").textContent = f.patient.name;
  $("d-meta").textContent =
    `${f.patient.phone_masked} · ${f.plan_name}, day ${f.plan_day} when flagged · ${f.patient.language === "en" ? "English" : "Hinglish"}`;
  $("d-reply").textContent = f.reply ? `“${f.reply}”` : "No reply to the last 2 check-ins.";
  $("d-why").textContent = f.why;
  $("d-next").textContent = f.suggested_next_step;

  const done = f.status === "actioned";
  setButtons(done);
  showFaChoice(false);
  $("d-status").textContent = done ? `Saved: ${actionText(f)}.` : "";
  $("d-status").className = done ? "status ok" : "status";

  const thread = $("d-thread");
  thread.innerHTML = "";
  for (const m of f.last_messages) {
    const div = document.createElement("div");
    div.className = `bubble ${m.direction}`;
    div.textContent = m.body;
    const t = document.createElement("time");
    t.textContent = `${m.direction === "in" ? "Patient" : "Bot"} · ${fmtTime(m.created_at)}`;
    div.appendChild(t);
    thread.appendChild(div);
  }
  document.querySelectorAll(".flag-item").forEach((el) =>
    el.setAttribute("aria-current", String(Number(el.dataset.id) === f.id)));
}

async function openFlag(id) {
  const { ok, data } = await api(`/api/flags/${id}`);
  if (!ok) return;
  if (location.hash !== `#${id}`) history.replaceState(null, "", `#${id}`);
  render(data);
  // phones show one pane at a time; on a laptop the detail is already beside the list
  if (matchMedia("(max-width: 720px)").matches) $("flag").scrollIntoView({ block: "start", behavior: "smooth" });
}

const actionButtons = () => document.querySelectorAll("#actions button, #fa-choice button");
const setButtons = (disabled) => actionButtons().forEach((b) => (b.disabled = disabled));

function showFaChoice(on) {
  $("fa-choice").hidden = !on;
  document.querySelector('[data-action="false_alarm"]').setAttribute("aria-expanded", String(on));
  if (on) document.querySelector('#fa-choice [data-fa="called"]').focus();
}

// Every new action records Called or Messaged, for a real flag and for a false alarm.
async function act(actionType, outcome) {
  setButtons(true);
  const { ok, status: code, data } = await api(`/api/flags/${currentId}/action`, {
    method: "POST",
    body: { action_type: actionType, outcome },
  });
  if (!ok && code !== 409) {
    $("d-status").textContent = data.detail || "Could not save. Try again.";
    $("d-status").className = "status warn";
    setButtons(false);
    return;
  }
  render(code === 409 ? data.flag : data);
  await loadList();
}

function back() {
  $("doc-layout").classList.remove("showing-detail");
  history.replaceState(null, "", location.pathname);
}

document.querySelectorAll("#actions button").forEach((b) =>
  b.addEventListener("click", () =>
    b.dataset.action === "false_alarm" ? showFaChoice(true) : act(b.dataset.action, "real")));
document.querySelectorAll("#fa-choice [data-fa]").forEach((b) =>
  b.addEventListener("click", () => act(b.dataset.fa, "false_alarm")));
$("fa-cancel").addEventListener("click", () => showFaChoice(false));
$("back").addEventListener("click", back);

// System alert: the doctor sees when the LLM or the sender is down.
async function loadHealth() {
  const { ok, data: h } = await api("/api/health");
  if (!ok) return;
  const titles = [];
  const texts = [];
  if (h.llm === "down") {
    titles.push(h.llm_killed ? "LLM switched off (demo)" : "LLM down");
    texts.push("The bot keeps flagging with rules; new flags carry a rules-only badge.");
  }
  if (h.sender === "down") {
    titles.push(h.send_fail_simulated ? "Sender failing (demo)" : "Check-ins not sent");
    texts.push(h.failed_sends
      ? `${h.failed_sends} check-in${h.failed_sends === 1 ? "" : "s"} could not be sent. Patient replies still reach you.`
      : "Check-ins may not go out. Patient replies still reach you.");
  }
  $("sys-alert").hidden = titles.length === 0;
  $("sys-alert-title").textContent = titles.join(" · ");
  $("sys-alert-text").textContent = texts.join(" ");
}

(async () => {
  loadHealth();
  setInterval(loadHealth, 10000);
  await loadList();
  const fromHash = Number(location.hash.slice(1));
  if (fromHash) await openFlag(fromHash);
})();
