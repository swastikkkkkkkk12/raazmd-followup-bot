const $ = (id) => document.getElementById(id);
let status = "open";
let flags = [];
let currentId = null;

const ACTIONS = {
  called: { action_type: "called", outcome: "real", text: "Called" },
  messaged: { action_type: "messaged", outcome: "real", text: "Messaged" },
  false_alarm: { action_type: null, outcome: "false_alarm", text: "False alarm" },
};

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

function actionText(f) {
  const a = f.outcome === "false_alarm" ? "False alarm" : f.action_type === "called" ? "Called" : "Messaged";
  return `${a} · ${fmtMinutes(f.minutes_to_action)} after the flag`;
}

async function loadList() {
  const { data } = await api(`/api/flags?status=${status}`);
  flags = data;
  if (status === "open") $("open-count").textContent = `(${data.length})`;
  const list = $("flag-list");
  list.innerHTML = "";
  $("list-empty").hidden = data.length > 0;
  $("list-empty").textContent = status === "open" ? "No open flags. Nothing needs you right now." : "No actioned flags yet.";
  for (const f of data) {
    const li = document.createElement("li");
    const b = document.createElement("button");
    b.type = "button";
    b.className = `flag-item cat-${f.category}`;
    b.setAttribute("aria-current", String(f.id === currentId));
    const top = document.createElement("span");
    top.className = "fi-top";
    top.textContent = `${f.category_text} · ${f.patient.name}`;
    const sub = document.createElement("span");
    sub.className = "fi-sub";
    sub.textContent = f.status === "open"
      ? `${f.reply ? `“${f.reply}”` : f.why} · ${ago(f.created_at)}`
      : actionText(f);
    b.append(top, sub);
    b.onclick = () => openFlag(f.id);
    li.appendChild(b);
    list.appendChild(li);
  }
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
  document.querySelectorAll("#actions button").forEach((b) => (b.disabled = done));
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
  document.querySelectorAll(".flag-item").forEach((el, i) =>
    el.setAttribute("aria-current", String(flags[i] && flags[i].id === f.id)));
}

async function openFlag(id) {
  const { ok, data } = await api(`/api/flags/${id}`);
  if (!ok) return;
  if (location.hash !== `#${id}`) history.replaceState(null, "", `#${id}`);
  render(data);
  $("flag").scrollIntoView({ block: "start", behavior: "smooth" });
}

async function act(key) {
  const a = ACTIONS[key];
  document.querySelectorAll("#actions button").forEach((b) => (b.disabled = true));
  const { ok, status: code, data } = await api(`/api/flags/${currentId}/action`, {
    method: "POST",
    body: { action_type: a.action_type, outcome: a.outcome },
  });
  if (!ok && code !== 409) {
    $("d-status").textContent = data.detail || "Could not save. Try again.";
    $("d-status").className = "status warn";
    document.querySelectorAll("#actions button").forEach((b) => (b.disabled = false));
    return;
  }
  render(code === 409 ? data.flag : data);
  await loadList();
}

function back() {
  $("doc-layout").classList.remove("showing-detail");
  history.replaceState(null, "", location.pathname);
}

document.querySelectorAll(".segmented button").forEach((b) =>
  b.addEventListener("click", async () => {
    status = b.dataset.status;
    document.querySelectorAll(".segmented button").forEach((x) =>
      x.setAttribute("aria-pressed", String(x === b)));
    await loadList();
  }));
document.querySelectorAll("#actions button").forEach((b) =>
  b.addEventListener("click", () => act(b.dataset.action)));
$("back").addEventListener("click", back);

(async () => {
  await loadList();
  const fromHash = Number(location.hash.slice(1));
  if (fromHash) await openFlag(fromHash);
})();
