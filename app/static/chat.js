const $ = (id) => document.getElementById(id);
let current = null;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  return { ok: res.ok, status: res.status, data: await res.json() };
}

const fmtTime = (iso) =>
  new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const dayLabel = (d) => (d === "refill" ? "Refill" : `Day ${d}`);

function setStatus(text, kind = "") {
  $("status").textContent = text;
  $("status").className = `status ${kind}`;
}

async function loadPatients() {
  const { data } = await api("/api/patients");
  const sel = $("patient-select");
  sel.innerHTML = "";
  if (!data.length) {
    $("empty").hidden = false;
    return;
  }
  for (const p of data) {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = `#${p.id} ${p.name} · ${p.language === "en" ? "EN" : "Hinglish"} · ${p.plan_name}`;
    sel.appendChild(opt);
  }
  await selectPatient(Number(sel.value));
}

function renderPatient(p) {
  current = p;
  $("patient-info").hidden = false;
  $("f-phone").textContent = p.phone_masked;
  $("f-plan").textContent = `${p.plan_name}, day ${p.plan_day}`;
  $("f-consent").textContent = p.consent ? "Yes" : "No";
  $("f-optout").textContent = p.opted_out ? "Yes" : "No";
  $("f-quiet").textContent = `${p.quiet_hours} IST`;
  $("f-next").textContent = p.next_checkin
    ? `${dayLabel(p.next_checkin.day_offset)} (due ${fmtTime(p.next_checkin.due_at)})`
    : "None left";
  $("p-name").textContent = p.name;
  $("p-phone").textContent = p.phone_masked;
  document.querySelectorAll(".segmented button").forEach((b) =>
    b.setAttribute("aria-pressed", String(b.dataset.lang === p.language)));
  const quick = $("quick");
  quick.innerHTML = "";
  for (const q of p.quick_replies) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip";
    b.textContent = q.text;
    b.onclick = () => sendReply(q.text);
    quick.appendChild(b);
  }
}

async function loadThread() {
  const { data } = await api(`/api/patients/${current.id}/messages`);
  const thread = $("thread");
  thread.innerHTML = "";
  if (!data.length) {
    thread.innerHTML = '<p class="thread-empty">No messages yet. Send a check-in.</p>';
  }
  for (const m of data) {
    const div = document.createElement("div");
    div.className = `bubble ${m.direction}`;
    div.textContent = m.body;
    const t = document.createElement("time");
    t.textContent = fmtTime(m.created_at);
    div.appendChild(t);
    thread.appendChild(div);
  }
  thread.scrollTop = thread.scrollHeight;
}

async function selectPatient(id) {
  setStatus("");
  const { data } = await api(`/api/patients/${id}`);
  renderPatient(data);
  await loadThread();
}

async function sendCheckin() {
  const { ok, data } = await api(`/api/patients/${current.id}/checkin/send`, { method: "POST" });
  await selectPatient(current.id);
  setStatus(ok ? `Sent ${dayLabel(data.day_offset)} check-in.` : data.message, ok ? "ok" : "warn");
}

async function sendReply(text) {
  if (!text.trim()) return;
  const { ok, data } = await api("/api/webhook/reply", { method: "POST", body: { patient_id: current.id, text } });
  if (!ok) return setStatus(data.detail || "Reply failed", "warn");
  await loadThread();
  await selectPatient(current.id);
  if (data.flag_id) setStatus(`Flag #${data.flag_id} created: ${data.label} (${data.reason}). Doctor alerted.`, "warn");
  else if (data.label) setStatus(`Classified: ${data.label}${data.reason ? ` (${data.reason})` : ""}.`, "ok");
}

$("patient-select").addEventListener("change", (e) => selectPatient(Number(e.target.value)));
$("send-checkin").addEventListener("click", sendCheckin);
$("compose").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("text").value;
  $("text").value = "";
  sendReply(text);
});
document.querySelectorAll(".segmented button").forEach((b) =>
  b.addEventListener("click", async () => {
    const { data } = await api(`/api/patients/${current.id}/language`, { method: "POST", body: { language: b.dataset.lang } });
    renderPatient(data);
    const opt = $("patient-select").selectedOptions[0];
    opt.textContent = `#${data.id} ${data.name} · ${data.language === "en" ? "EN" : "Hinglish"} · ${data.plan_name}`;
    setStatus(`Language set to ${b.textContent}. New bot messages use it.`, "ok");
  }));

loadPatients();
