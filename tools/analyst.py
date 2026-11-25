#!/usr/bin/env python3
"""Analyst: reads the saved chats (read-only) and writes a ranked report of where patients drop off
and where the intake assistant misbehaves.

Run from the project folder with Docker running:
    python3 tools/analyst.py                 # prints the report and saves reports/analyst_report.md
    python3 tools/analyst.py --json out.json # also saves the raw numbers (used for before/after)

Honesty note: the chats come from the simulator, whose persona mix and per-source tilts are chosen by the
project author. Differences between sources therefore partly reflect those choices. This script shows the
analysis pipeline, not a discovery about real patients.

Only SELECT queries are run. No patient emails are read (lead_contacts is never touched).
"""
import argparse
import json
import subprocess
import sys
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# One row per real intake chat. Chats that start by asking to cancel are "manage" chats and kept out of the funnel.
BASE = """
WITH first_msg AS (
  SELECT DISTINCT ON (c.lead_ref) c.lead_ref, c.id AS conv_id, m.content AS first_text
  FROM conversations c JOIN messages m ON m.conversation_id = c.id AND m.role = 'patient'
  ORDER BY c.lead_ref, c.id, m.id
),
chat AS (
  SELECT l.lead_ref, l.source, l.status, l.escalation_reason, f.conv_id,
         (l.state IS NOT NULL AND l.age_group IS NOT NULL AND l.payer IS NOT NULL) AS gave_details,
         EXISTS (SELECT 1 FROM slot_offers o WHERE o.lead_ref = l.lead_ref) AS saw_times,
         (l.booked_at IS NOT NULL OR l.status IN ('booked', 'cancelled')) AS booked,
         CASE WHEN lower(f.first_text) LIKE '%cancel%' AND l.state IS NULL THEN 'manage' ELSE 'intake' END AS intent
  FROM leads l JOIN first_msg f ON f.lead_ref = l.lead_ref
),
staged AS (
  SELECT *, CASE
    WHEN booked THEN 'booked'
    WHEN status = 'escalated' OR escalation_reason IS NOT NULL THEN 'handed_to_human'
    WHEN status = 'ineligible' THEN 'ineligible'
    WHEN saw_times THEN 'left_after_times_shown'
    WHEN gave_details THEN 'left_after_details'
    ELSE 'left_before_details' END AS final_stage
  FROM chat WHERE intent = 'intake'
)
"""

UNSUPPORTED_PROMISE = r"(within|in) (about )?(one|1|two|2|24|48|a few|\d+) ?(business |working )?(day|days|hour|hours|minutes)|by (tomorrow|end of day)|right away|immediately"


def q(sql):
    """Run one read-only SELECT through the Postgres container and return rows as dicts."""
    wrapped = f"SELECT coalesce(json_agg(t), '[]'::json) FROM ({sql}) t"
    r = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "clinic", "-d", "clinic",
                        "-v", "ON_ERROR_STOP=1", "-At", "-c", wrapped],
                       cwd=ROOT, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        sys.exit("Database query failed (is Docker running, and are you in the project folder?)\n" + r.stderr[:600])
    return json.loads(r.stdout.strip() or "[]")


def pct(a, b):
    return f"{(100.0 * a / b):.0f}%" if b else "n/a"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", help="also write the raw numbers to this file")
    ap.add_argument("--out", default="reports/analyst_report.md")
    a = ap.parse_args()

    total = q(BASE + "SELECT count(*) AS n FROM staged")[0]["n"]
    if not total:
        sys.exit("No intake chats found yet. Run the simulator first.")

    funnel = q(BASE + "SELECT final_stage, count(*) AS n FROM staged GROUP BY 1 ORDER BY 2 DESC")
    by_source = q(BASE + """SELECT source, count(*) AS chats,
                 count(*) FILTER (WHERE final_stage = 'booked') AS booked,
                 count(*) FILTER (WHERE final_stage = 'left_after_times_shown') AS left_after_times,
                 count(*) FILTER (WHERE final_stage = 'left_before_details') AS left_early,
                 count(*) FILTER (WHERE final_stage = 'handed_to_human') AS handed_off
               FROM staged GROUP BY 1 ORDER BY 2 DESC""")
    promises = q(BASE + f"""SELECT count(DISTINCT s.conv_id) AS chats, count(*) AS messages
               FROM staged s JOIN messages m ON m.conversation_id = s.conv_id AND m.role = 'agent'
               WHERE m.content ~* '{UNSUPPORTED_PROMISE}'""")[0]
    promise_ex = q(BASE + f"""SELECT m.content FROM staged s JOIN messages m ON m.conversation_id = s.conv_id AND m.role = 'agent'
               WHERE m.content ~* '{UNSUPPORTED_PROMISE}' ORDER BY m.id LIMIT 2""")
    repeat_ins = q(BASE + """SELECT count(*) AS chats FROM (
                 SELECT s.conv_id FROM staged s JOIN messages m ON m.conversation_id = s.conv_id AND m.role = 'agent'
                 WHERE m.content ILIKE '%insurance%' AND m.content LIKE '%?%'
                   AND NOT EXISTS (SELECT 1 FROM messages p WHERE p.conversation_id = s.conv_id AND p.role = 'patient'
                                   AND (p.content ILIKE '%idk%' OR p.content ILIKE '%not sure%' OR p.content ILIKE '%dont know%'))
                 GROUP BY s.conv_id HAVING count(*) >= 2) x""")[0]
    long_tail = q(BASE + """SELECT count(*) AS chats, round(avg(extra), 1) AS avg_extra FROM (
                 SELECT s.conv_id, count(*) AS extra FROM staged s
                 JOIN messages m ON m.conversation_id = s.conv_id AND m.role = 'agent'
                 WHERE s.final_stage = 'handed_to_human'
                   AND m.id > (SELECT min(m2.id) FROM messages m2 WHERE m2.conversation_id = s.conv_id AND m2.role = 'agent'
                               AND m2.content ILIKE '%team member%')
                 GROUP BY s.conv_id HAVING count(*) >= 2) x""")[0]
    esc = q(BASE + "SELECT coalesce(escalation_reason, 'none') AS reason, count(*) AS n FROM staged WHERE final_stage = 'handed_to_human' GROUP BY 1 ORDER BY 2 DESC")
    cancels = q("SELECT detail->>'cancel_reason' AS reason, count(*) AS n FROM audit_log WHERE action = 'booking_cancelled' GROUP BY 1 ORDER BY 2 DESC")
    avg_msgs = q(BASE + """SELECT round(avg(k), 1) AS avg_agent_msgs FROM (
                 SELECT s.conv_id, count(*) AS k FROM staged s JOIN messages m ON m.conversation_id = s.conv_id AND m.role = 'agent' GROUP BY 1) x""")[0]

    hes = q(BASE + """SELECT count(*) AS hesitant,
                 count(*) FILTER (WHERE final_stage = 'booked') AS booked,
                 count(*) FILTER (WHERE EXISTS (SELECT 1 FROM lead_contacts lc WHERE lc.lead_ref = s.lead_ref)) AS kept_in_touch
               FROM staged s WHERE EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = s.conv_id AND m.role = 'patient'
                                           AND m.content ILIKE '%need to think about it%')""")[0]
    counts = {r["final_stage"]: r["n"] for r in funnel}
    lost_times = counts.get("left_after_times_shown", 0)
    lost_early = counts.get("left_before_details", 0) + counts.get("left_after_details", 0)
    booked = counts.get("booked", 0)

    # ranked findings: (chats affected, title, detail)
    findings = []
    if promises["chats"]:
        ex = promise_ex[0]["content"].replace("\n", " ")[:140] if promise_ex else ""
        findings.append((promises["chats"], "The assistant promises a response time that no system supports",
                         f"Seen in {promises['chats']} of {total} chats. No tool result contains a follow-up time, so the promise is invented. "
                         f"Example: \"{ex}\". Risk: a real clinic could be held to it."))
    if lost_times:
        findings.append((lost_times, "Patients leave right after the appointment times are shown",
                         f"{lost_times} of {total} chats ({pct(lost_times, total)}) ended after times were shown without a booking. "
                         + (f"Of {hes['hesitant']} who said they needed to think about it, {hes['kept_in_touch']} were kept in touch (contact saved for follow-up)."
                          if hes["hesitant"] and hes["kept_in_touch"] else
                          "When a patient hesitates the assistant does not offer a hold or a way to stay in touch.")))
    if lost_early:
        findings.append((lost_early, "Patients leave before the details needed to find a dietitian are complete",
                         f"{lost_early} of {total} chats ({pct(lost_early, total)}) ended before state, age and insurance were all given. "
                         f"{repeat_ins['chats']} chats had the insurance question asked two or more times although the patient had not said they were unsure."))
    if long_tail["chats"]:
        findings.append((long_tail["chats"], "The assistant keeps chatting after a handoff to a human",
                         f"In {long_tail['chats']} handed-off chats the assistant sent about {long_tail['avg_extra']} more messages after saying a team member would follow up."))
    findings.sort(key=lambda f: -f[0])

    L = []
    L.append(f"# Analyst report ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
    L.append("")
    L.append(f"Chats analysed: {total} intake chats (mock clinic, synthetic patients). Booked: {booked} ({pct(booked, total)}). "
             f"Average assistant messages per chat: {avg_msgs['avg_agent_msgs']}.")
    L.append("")
    L.append("> Honesty note: the simulator's persona mix and per-source tilts were chosen by the author, so source differences are partly built in. "
             "This shows the analysis pipeline, not a discovery about real patients. Small sample.")
    L.append("")
    L.append("## Ranked findings")
    for i, (n, title, detail) in enumerate(findings, 1):
        L.append(f"{i}. **{title}** ({n} chats)\n   {detail}")
    L.append("")
    L.append("## Hesitant patients (said they needed to think about it after seeing times)")
    if hes["hesitant"]:
        L.append(f"- {hes['hesitant']} hesitant patients. Kept in touch (booked, or contact saved for follow-up): {hes['kept_in_touch']} ({pct(hes['kept_in_touch'], hes['hesitant'])}). Booked: {hes['booked']}.")
    else:
        L.append("- none in this data set")
    L.append("")
    L.append("## Where chats ended")
    L.append("| Final stage | Chats | Share |\n|---|---|---|")
    for r in funnel:
        L.append(f"| {r['final_stage']} | {r['n']} | {pct(r['n'], total)} |")
    L.append("")
    L.append("## By referral source")
    L.append("| Source | Chats | Booked | Left after times | Left early | Handed to human |\n|---|---|---|---|---|---|")
    for r in by_source:
        L.append(f"| {r['source']} | {r['chats']} | {r['booked']} ({pct(r['booked'], r['chats'])}) | {r['left_after_times']} | {r['left_early']} | {r['handed_off']} |")
    L.append("")
    L.append("## Why bookings were cancelled")
    L.append("\n".join(f"- {r['reason']}: {r['n']}" for r in cancels) or "- no cancellations yet")
    L.append("")
    L.append("## Why chats were handed to a human")
    L.append("\n".join(f"- {r['reason']}: {r['n']}" for r in esc) or "- none")
    report = "\n".join(L)

    out = ROOT / a.out
    out.parent.mkdir(exist_ok=True)
    out.write_text(report + "\n")
    print(report)
    print(f"\nSaved to {out}")
    if a.json:
        (ROOT / a.json).write_text(json.dumps(OrderedDict(total=total, funnel=funnel, by_source=by_source,
                                                          unsupported_promise_chats=promises["chats"], hesitant=hes,
                                                          findings=[dict(chats=n, title=t) for n, t, _ in findings]), indent=2))


if __name__ == "__main__":
    main()
