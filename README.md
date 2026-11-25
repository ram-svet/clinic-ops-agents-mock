# Clinic Ops Agents (MOCK demo)

> **Independent portfolio demo. Not affiliated with Health Loft or any real clinic.** Built from public information only.
> Every dietitian, partner and patient is fictional. No real patient data. No access to anyone's systems.

## What this is
A mock telehealth nutrition clinic with five parts, built to show an AI automation workflow end to end:

1. **Intake agent** (n8n AI Agent + Gemini free tier). Chats with a new patient, collects state, age, insurance and health focus, offers dietitian times, holds and books a visit, and can verify and cancel a booking. It talks; the database decides.
2. **Analyst** (`tools/analyst.py`, read-only). Reads the saved chats and writes a ranked report of where patients drop off and where the assistant misbehaves, including by referral source and cancel reason.
3. **One fix, measured.** The analyst's top finding became a change to the assistant, and the same test was run before and after.

4. **Emails** (n8n + SMTP). A booking email and a cancellation email go to the address the patient gave in the contact form. A database trigger writes each email to an outbox table; an n8n workflow claims due rows (with retries, at most 5 attempts) and sends them. Simulated patients use @example.com addresses and are skipped, never emailed. An optional "instant" variant uses Postgres LISTEN/NOTIFY instead of polling every minute (`db/11_email_notify.sql`, `workflows/email_notifications_instant.n8n.json`; untested).
5. **Slack digest** (n8n + a Slack incoming webhook). A daily message with counts only (chats, booked, left after seeing times, hesitant patients kept in touch, last 24 hours of bookings and cancellations). No names or emails. The webhook URL is not in the repo: paste it into the "Post to Slack" node after importing `workflows/analyst_digest.n8n.json`.

Result of the fix (see `docs/case_study.md`): in the simulation, patients who said they needed time to think went from **0 of 6 to 6 of 6** offered a way to stay in touch. Patients who leave silently are still a gap.

## Design rules
- **The AI reads and writes language. SQL decides facts.** Eligibility (state licence, insurer, age group, eating-disorder certification), ids, identity checks and availability live in database functions, not in the prompt.
- **The AI never supplies ids.** The chat session is the lead id. Slots are held by option number, bookings are cancelled by booking number.
- **Facts are quoted only from tool results.** Insurer names must appear in the patient's own words. Missing state, age or insurance is refused in SQL. A cancellation without a reason is refused in SQL.
- **PHI minimisation.** The email lives only in `lead_contacts`. The audit log never holds it. Verification attempts store a hash.
- **No double booking, holds expire after 10 minutes, outside bookings displace holds.**
- **Adapters.** Storage, scheduling, CRM and notifications are separate capabilities behind one contract (`docs/adapters.md`). Only the Postgres adapter is built. Notion, Google Sheets and GoHighLevel adapters are designed, not built.

## Honest limits (please read)
- **Mock and synthetic.** Nothing here is Health Loft's system, data or process.
- **The test patients are not real people.** The simulator is rule-based (no second AI). The patient's lines are written by the project author. The assistant's replies are real and live, so findings about the assistant are real. Findings about patients are not.
- **The persona mix and the per-source tilts are chosen by the author**, so differences between referral sources in the report are partly built in. The analyst demonstrates the pipeline, not a discovery about real patients.
- **Small samples.** 14 chats in the first analysed batch; 6 chats before and 6 after the fix, with different random personas in each.
- **In the simulation, hesitant patients always fill in the contact form when it is offered.** Real people would sometimes decline. The measured improvement is in the assistant's behaviour (offering a consent-based way to stay in touch), not real acceptance.
- **Not for real patients.** The free Gemini tier may use data to improve Google's models. A production version would use a paid or private model setup, collect contact details through a form outside the AI, and verify identity with an emailed one-time code instead of a visit date.
- **I am not a lawyer.** Nothing here is legal or compliance advice.

## Run it (Mac, Docker Desktop)
```bash
cp .env.example .env            # set the passwords; add GEMINI_API_KEY for the simulator only if you use the Gemma patient
docker compose up -d
docker compose ps               # postgres should say healthy
docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /tests/tests.sql
docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /tests/intake_queries.sql
```
Then open n8n at http://localhost:5678, import the files in `workflows/` (`intake_agent`, `contact_capture`, `verify_identity`, `email_notifications`, `analyst_digest`), re-select the Postgres and Google Gemini credentials, and Publish each one. Serve the chat page: `cd ui && python3 -m http.server 8000`, then open http://localhost:8000/chat.html.
Database files in `db/` only run on a fresh volume; later files (04 to 11) are applied by hand with `psql -f`.

Emails: in the email workflow's "Set sender" node put your sending address, create an SMTP credential (for Gmail use an app password, entered only in n8n; port 465 with SSL on, or 587 with SSL off), and Publish. The workflow only runs while the laptop and Docker are running, so a real deployment would need hosting.

## Generate chats, analyse, compare
```bash
docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 < tools/reset_demo.sql   # wipe demo data
docker compose restart n8n                                                                            # clears the chat memory
python3 tools/simulate_patients.py --scripted --n 15 --delay 12 --daily-cap 20   # --kind abandon_after_times to test one type
python3 tools/analyst.py --json reports/run.json                                  # prints and saves reports/analyst_report.md
```
The free Gemini tier allows roughly 15 full chats a day.

## What is where
| Path | What it is |
|---|---|
| `db/` | Schema, scheduling and booking functions, contact capture, cancel and verify, numbered offers, required-info gates |
| `workflows/` | n8n workflows (generated by `tools/build_intake_workflow.py`) |
| `ui/chat.html` | The chat page with the secure contact and verify forms |
| `tools/simulate_patients.py` | Simulated patients that talk to the real assistant |
| `tools/analyst.py` | The analyst report |
| `reports/` | Analyst output, including `before.json` and `after.json` |
| `tests/` | Database and tool-query tests (all run in a rolled-back transaction) |
| `docs/` | Adapter contract and the case study |

## Next steps (not built)
Notion or Google Sheets as a second storage and CRM adapter; GoHighLevel adapter; a reschedule flow; hosting so emails and the digest run without a laptop; a Metabase dashboard; a reply agent for follow-ups; cancel-policy time limits; a flag for possible duplicate bookings; emailed one-time-code verification.
