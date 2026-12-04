# Architecture

**This is a rules classifier plus an optional LLM classifier. It is not RAG.** There is no
retrieval, no vector store and no generated text for patients. Keyword rules (English and
Hinglish, one combined list) label each reply. Only when the rules say `unclear`, and only if
`LLM_PROVIDER=ollama`, a local Ollama model is asked to pick one of six labels as JSON. Every
message a patient sees is a fixed template from `app/bot/messages.py`.

## The reply pipeline

```mermaid
flowchart TD
    P([Patient on WhatsApp<br/>mock: /chat page]) -->|reply| W[POST /api/webhook/reply<br/>handle_reply]
    W --> S{STOP?}
    S -->|yes| SO[set opted_out<br/>template: opt-out confirmed]
    S -->|no| Q{Quick-reply button<br/>or 1 / 2 / 3 follow-up?}
    Q -->|yes| QL[label from the button<br/>2 = red_flag, 3 = asked_human]
    Q -->|no, free text| R[rules.classify<br/>rules.yaml: en + hinglish, negations,<br/>fuzzy match 85]
    R -->|label found| L[label]
    R -->|unclear| E{LLM_PROVIDER<br/>= ollama?}
    E -->|no| L
    E -->|yes| O[Ollama /api/chat<br/>JSON label only, 10 s timeout]
    O -->|valid label| L
    O -->|timeout / error / kill switch| D[SystemEvent llm_down<br/>keep rules result<br/>flags become rules_only]
    D --> L
    QL --> L
    L --> T{red_flag, stopped<br/>or asked_human?}
    T -->|yes| F[(Flag: open<br/>source rules / llm / rules_only)]
    T -->|yes| TT[template: doctor has been told]
    T -->|unclear| TC[template: clarifying question, once]
    T -->|ok / missed| TA[template: acknowledgement]
    F --> DS[Doctor screen /doctor<br/>Called / Messaged / False alarm]
    DS -->|actioned_at, outcome| DB[(SQLite)]
    DB --> K[GET /api/kpis, cached 30 s]
    K --> DASH[Dashboard /dashboard<br/>KPIs, eval card, health banner]

    subgraph OUT [Outgoing check-ins]
      SC[Send next check-in<br/>scheduler] --> G{consent, not opted out,<br/>outside quiet hours?}
      G -->|no| B[blocked, with a reason]
      G -->|yes| SE[mock sender<br/>1 retry]
      SE -->|fails twice| SF[SystemEvent send_failed<br/>check-in stays scheduled]
      SE -->|ok| P
    end
    SF --> H[GET /api/health]
    D --> H
    H --> DASH
    H --> DS
```

The scheduler also marks a check-in `missed` after 24 h without a reply, and two missed check-ins
in a row create a `no_reply` flag. That flag goes to the same doctor screen.

## What runs where

| Part | Where it runs | Code |
|---|---|---|
| Web app and API | FastAPI, one local process (`make run`, port 8000) | `app/main.py`, `app/api/` |
| Reply pipeline | In the request, synchronously | `app/bot/handler.py`, `classify.py` |
| Rules classifier | In-process Python, no network | `app/bot/rules.py`, `rules.yaml` |
| LLM classifier (optional) | Local Ollama at `OLLAMA_URL` (default `qwen2.5:7b`); off by default | `app/bot/llm.py`, `app/health.py` |
| Patient-facing text | Fixed templates, English and Hinglish | `app/bot/messages.py` |
| Check-in scheduler | Runs on startup and before each send (demo tick) | `app/scheduler.py` |
| WhatsApp sender | Mock: nothing leaves the machine; demo switch makes it fail | `app/sender.py` |
| Database | SQLite file `raaz.db` (indexes on flag status/created_at, message patient_id, check-in status) | `app/models.py`, `app/db.py` |
| Doctor screen, dashboard, chat | Server-rendered Jinja pages + vanilla JS; Chart.js and the Inter font from CDNs | `app/templates/`, `app/static/` |
| Eval | Offline script on `eval/eval.csv`, writes `eval/results.json` | `eval/run_eval.py` |

**What is stored:** patients (masked phone only), prescriptions (plan names only, no medicines),
check-ins, every message in and out (with its label), flags (category, source, reason, doctor's
action and outcome, timestamps), and system events (LLM down or recovered, send failed or recovered).

**Why pages load fast:** indexed queries, KPIs cached for 30 s (cleared when something changes),
and an LLM that is called only for `unclear` replies, with a 10 s timeout and a warm-up on startup.

## Production plan (not built)

- **Real WhatsApp Business API.** Use a BSP or the Cloud API with a verified inbound webhook
  (signature check), delivery receipts, and a queue with retries in place of the in-process
  mock sender.
- **Clinic-approved templates.** Every outgoing message is a WhatsApp-approved template, reviewed
  by the clinic's doctors in both languages and versioned. The LLM never writes patient text.
- **Consent store.** Record when, how and for what each patient gave consent, keep opt-outs
  (STOP) permanent and auditable, and keep quiet hours per patient.
- **Audit log.** Append-only record of who saw which flag and what they did, plus every change
  to rules or templates.
- **Auth for the doctor screen.** Clinic SSO with roles (doctor, care team, admin). Admin and
  demo endpoints off in production. Patient data shown only to the patient's care team.
- **Postgres.** Managed Postgres with encryption at rest, backups and migrations (Alembic). Real
  phone numbers in a separate encrypted store, with only masked numbers in the app.
- **Monitoring.** Alerts on send failures, LLM down, flag age (open red flags not actioned within
  N hours) and webhook errors; dashboards for latency; error tracking.
- **Classifier changes are measured.** A bigger, doctor-labelled eval set and a fixed holdout.
  Any rule or prompt change must not lower red-flag recall.
