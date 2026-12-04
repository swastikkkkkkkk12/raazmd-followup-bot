const $ = (id) => document.getElementById(id);
const REFRESH_MS = 5000;
let chart = null;
let health = null;

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  return { ok: res.ok, data: await res.json() };
}

const pct = (v) => (v === null || v === undefined ? "n/a" : `${Math.round(v * 100)}%`);
const num = (v) => (v === null || v === undefined ? "n/a" : String(v));
const fmtTime = (iso) =>
  new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const fmtMinutes = (m) => (m === null ? "n/a" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`);

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

/* --- health banner ----------------------------------------------------- */
function renderHealth(h) {
  health = h;
  const down = [];
  if (h.llm === "down") down.push(h.llm_killed ? "LLM switched off (demo)" : "LLM down");
  if (h.sender === "down") down.push(h.send_fail_simulated ? "Sender failing (demo)" : "Sender had failures");
  const banner = $("banner");
  if (down.length) {
    banner.className = "banner alert";
    $("banner-title").textContent = down.join(" · ");
    const parts = [];
    if (h.llm === "down") parts.push("The bot keeps running on rules; new flags are marked rules-only.");
    if (h.sender === "down") {
      const n = h.failed_sends;
      parts.push(n ? `${n} check-in${n === 1 ? "" : "s"} not sent (each tried twice); still scheduled.`
        : "Check-in sends fail after 1 retry and stay scheduled.");
    }
    $("banner-text").textContent = parts.join(" ");
  } else if (h.llm === "not_enabled") {
    banner.className = "banner info";
    $("banner-title").textContent = "LLM: not enabled";
    $("banner-text").textContent = "The bot runs on rules only (LLM_PROVIDER=none). Sender ok.";
  } else {
    banner.className = "banner ok";
    $("banner-title").textContent = "All systems ok";
    $("banner-text").textContent = "LLM and sender are working.";
  }
  $("retry-box").hidden = !h.failed_sends;
  const list = $("events");
  list.innerHTML = "";
  if (!h.last_events.length) list.appendChild(el("li", "muted", "No system events yet."));
  for (const e of h.last_events) {
    const li = el("li");
    li.appendChild(el("span", `ev-kind ev-${e.kind}`, e.kind));
    li.appendChild(document.createTextNode(` ${e.detail} `));
    li.appendChild(el("time", "muted", fmtTime(e.created_at)));
    list.appendChild(li);
  }
  $("llm-toggle").textContent = h.llm_killed ? "Restore LLM" : "Kill LLM";
  $("llm-toggle").setAttribute("aria-pressed", String(h.llm_killed));
  $("send-toggle").textContent = h.send_fail_simulated ? "Restore sends" : "Fail sends";
  $("send-toggle").setAttribute("aria-pressed", String(h.send_fail_simulated));
}

/* --- KPI tiles ----------------------------------------------------------- */
function tile(label, value, hint) {
  const t = el("div", "tile");
  t.appendChild(el("div", "tile-label", label));
  t.appendChild(el("div", "tile-value", value));
  if (hint) t.appendChild(el("div", "tile-hint", hint));
  return t;
}

function renderKpis(k) {
  const tiles = $("tiles");
  tiles.innerHTML = "";
  tiles.append(
    tile("Reply rate", pct(k.reply_rate), `${k.replied} replied / ${k.sent} sent check-ins`),
    tile("Adherence", pct(k.adherence), `${k.replies_ok} ok / ${k.replies} replies`),
    tile("Open flags", num(k.open_flags), "waiting for a doctor"),
    tile("Flags per day", num(k.flags_per_day), `${k.flags_today} today · average of the last 7 days`),
    tile("Actioned flags", num(k.actioned_flags), "called or messaged"),
    tile("Real vs false alarm", `${k.real} / ${k.false_alarm}`, "doctor's verdict on actioned flags"),
    tile("False alarm share", pct(k.false_alarm_share),
      `${k.false_alarm} of ${k.actioned_with_outcome} actioned flags = ${pct(k.false_alarm_share)}`),
    tile("Median time to action", fmtMinutes(k.median_minutes_to_action), "flag raised → doctor acted"),
  );
  renderWeeks(k.checkins_by_week);
}

function renderWeeks(weeks) {
  const labels = weeks.map((w) => `w/c ${new Date(w.week_start).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}`);
  const empty = weeks.every((w) => w.sent === 0);
  $("weeks-empty").hidden = !empty;
  $("weeks-chart").parentElement.hidden = empty;
  if (empty) {
    $("weeks-fallback").hidden = true;
    return;
  }
  if (typeof Chart === "undefined") {  // CDN unreachable: plain table instead
    $("weeks-chart").parentElement.hidden = true;
    const box = $("weeks-fallback");
    box.hidden = false;
    box.innerHTML = "";
    const table = el("table", "mini-table");
    table.innerHTML = "<thead><tr><th>Week</th><th>Replied</th><th>Missed</th><th>Awaiting</th></tr></thead>";
    const body = el("tbody");
    weeks.forEach((w, i) => {
      const tr = el("tr");
      [labels[i], w.replied, w.missed, w.awaiting].forEach((v) => tr.appendChild(el("td", "", String(v))));
      body.appendChild(tr);
    });
    table.appendChild(body);
    box.appendChild(table);
    return;
  }
  const datasets = [
    { label: "Replied", data: weeks.map((w) => w.replied), backgroundColor: "#0F5C5A" },
    { label: "Missed", data: weeks.map((w) => w.missed), backgroundColor: "#9A4A06" },
    { label: "Awaiting reply", data: weeks.map((w) => w.awaiting), backgroundColor: "#b9c4c4" },
  ];
  if (chart) {
    chart.data.labels = labels;
    chart.data.datasets.forEach((d, i) => (d.data = datasets[i].data));
    chart.update("none");
    return;
  }
  chart = new Chart($("weeks-chart"), {
    type: "bar",
    data: { labels, datasets },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      scales: { x: { stacked: true }, y: { stacked: true, beginAtZero: true, ticks: { precision: 0 } } },
      plugins: { legend: { position: "bottom" } },
    },
  });
}

/* --- eval card ------------------------------------------------------------ */
function renderEval(e) {
  const body = $("eval-body");
  body.innerHTML = "";
  if (!e.available) {
    body.appendChild(el("p", "empty", e.message || "Run make eval"));
    return;
  }
  const modes = [["rules_only", "Rules only"], ["rules_plus_ollama", "Rules + Ollama"]];
  const groups = [["all", "All"], ["en", "English"], ["hinglish", "Hinglish"], ["mixed", "Mixed"], ["holdout", "Holdout"]];
  const wrap = el("div", "table-wrap");
  const table = el("table", "mini-table eval-table");
  table.innerHTML = "<thead><tr><th>Group</th><th>Mode</th><th>Precision</th><th>Recall</th>" +
    "<th>False alarm share</th><th>False positive rate</th></tr></thead>";
  const tbody = el("tbody");
  for (const [g, gname] of groups) {
    modes.forEach(([m, mname], i) => {
      const mode = e.modes[m];
      const tr = el("tr", g === "holdout" ? "holdout" : "");
      const th = el("th", "", i === 0 ? gname : "");
      if (i === 0 && g === "holdout") th.appendChild(el("span", "rough", "rough, only 10 rows"));
      tr.appendChild(th);
      tr.appendChild(el("td", "", mname));
      if (!mode || mode.status !== "ok") {
        const td = el("td", "muted", "LLM: not available");
        td.colSpan = 4;
        tr.appendChild(td);
      } else {
        const r = mode.groups[g];
        [r.precision, r.recall, r.false_alarm_share, r.false_positive_rate].forEach((v) =>
          tr.appendChild(el("td", "", v === null ? "n/a" : v.toFixed(2))));
      }
      tbody.appendChild(tr);
    });
  }
  table.appendChild(tbody);
  wrap.appendChild(table);
  body.appendChild(wrap);

  const llmMode = e.modes.rules_plus_ollama;
  const notes = el("ul", "eval-notes");
  if (llmMode && llmMode.status === "ok") {
    notes.appendChild(el("li", "", `Median LLM latency: ${llmMode.llm.median_latency_ms} ms ` +
      `(${llmMode.llm.calls} calls to ${llmMode.model}, only for replies the rules called unclear).`));
  } else if (llmMode) {
    notes.appendChild(el("li", "", `Rules + Ollama: ${llmMode.reason}`));
  }
  if (health && health.llm === "not_enabled") {
    notes.appendChild(el("li", "", "Live bot: LLM not enabled. The Rules + Ollama row is from the last make eval run."));
  }
  const formula = (f) => f.replace(/\s{2,}\(.*\)\s*$/, "");  // drop the trailing "(share of ...)" note
  notes.appendChild(el("li", "", `False alarm share = ${formula(e.formulas.false_alarm_share)}. ` +
    `False positive rate = ${formula(e.formulas.false_positive_rate)}. A flag = red_flag, stopped or asked_human.`));
  notes.appendChild(el("li", "", `${e.dataset.rows} hand-labelled replies (${e.dataset.dev} dev, ` +
    `${e.dataset.holdout} holdout). Last run ${e.generated_at.replace("T", " ")}.`));
  body.appendChild(notes);
}

/* --- refresh loop and demo controls --------------------------------------- */
async function refresh() {
  const [h, k] = await Promise.all([api("/api/health"), api("/api/kpis")]);
  if (h.ok) renderHealth(h.data);
  if (k.ok) renderKpis(k.data);
}

async function toggle(path, done) {
  const { ok, data } = await api(path, { method: "POST" });
  $("demo-status").textContent = ok ? done(data) : "Could not switch. Try again.";
  $("demo-status").className = ok ? "status ok" : "status warn";
  await refresh();
}

$("llm-toggle").addEventListener("click", () =>
  toggle("/api/admin/llm-toggle", (d) => d.llm === "not_enabled"
    ? "Kill switch set, but the LLM is not enabled, so nothing changes."
    : d.llm_killed ? "LLM switched off: the bot runs on rules only." : `LLM restored (status: ${d.llm}).`));
$("retry-sends").addEventListener("click", async () => {
  $("retry-sends").disabled = true;
  const { ok, data } = await api("/api/admin/retry-sends", { method: "POST" });
  $("retry-sends").disabled = false;
  $("retry-status").textContent = !ok ? "Retry could not run. Try again."
    : data.still_failing ? `Sent ${data.sent} of ${data.retried}. ${data.still_failing} still failing: the sender is down.`
    : `Sent ${data.sent} of ${data.retried}. All failed check-ins are out.`;
  await refresh();
});
$("send-toggle").addEventListener("click", () =>
  toggle("/api/admin/send-fail-toggle", (d) => d.send_fail_simulated
    ? "Sends now fail. Send a check-in from the Chat page to see it."
    : d.failed_sends ? "Sender restored. Tap “Retry failed sends” in the banner to send what failed."
    : "Sends restored."));

(async () => {
  await refresh();
  const e = await api("/api/eval/latest");
  renderEval(e.ok ? e.data : { available: false, message: "Run make eval" });
  setInterval(refresh, REFRESH_MS);
})();
