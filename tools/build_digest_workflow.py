#!/usr/bin/env python3
"""Builds workflows/analyst_digest.n8n.json: a daily Slack digest of the intake funnel.

Flow: Schedule (daily) or Manual run -> Postgres (one read-only query that builds the message)
      -> HTTP Request posting to a Slack incoming webhook.
The Slack webhook URL is NOT stored in the repo. Paste it into the 'Post to Slack' node after import.
Only counts are sent. No names, no emails.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SQL = r"""
WITH first_msg AS (
  SELECT DISTINCT ON (c.lead_ref) c.lead_ref, c.id AS conv_id, m.content AS first_text
  FROM conversations c JOIN messages m ON m.conversation_id = c.id AND m.role = 'patient'
  ORDER BY c.lead_ref, c.id, m.id
),
chat AS (
  SELECT l.lead_ref, l.status, l.escalation_reason, f.conv_id,
         (l.state IS NOT NULL AND l.age_group IS NOT NULL AND l.payer IS NOT NULL) AS gave_details,
         EXISTS (SELECT 1 FROM slot_offers o WHERE o.lead_ref = l.lead_ref) AS saw_times,
         (l.booked_at IS NOT NULL OR l.status IN ('booked','cancelled')) AS booked,
         CASE WHEN lower(f.first_text) LIKE '%cancel%' AND l.state IS NULL THEN 'manage' ELSE 'intake' END AS intent
  FROM leads l JOIN first_msg f ON f.lead_ref = l.lead_ref
),
staged AS (
  SELECT *, CASE
    WHEN booked THEN 'booked'
    WHEN status = 'escalated' OR escalation_reason IS NOT NULL THEN 'handed'
    WHEN status = 'ineligible' THEN 'ineligible'
    WHEN saw_times THEN 'left_after_times'
    WHEN gave_details THEN 'left_after_details'
    ELSE 'left_early' END AS stage
  FROM chat WHERE intent = 'intake'
),
n AS (
  SELECT count(*) AS chats,
         count(*) FILTER (WHERE stage = 'booked') AS booked,
         count(*) FILTER (WHERE stage = 'left_after_times') AS left_times,
         count(*) FILTER (WHERE stage = 'left_early' OR stage = 'left_after_details') AS left_early,
         count(*) FILTER (WHERE stage = 'handed') AS handed
  FROM staged
),
hes AS (
  SELECT count(*) AS hesitant,
         count(*) FILTER (WHERE EXISTS (SELECT 1 FROM lead_contacts lc WHERE lc.lead_ref = s.lead_ref)) AS kept
  FROM staged s
  WHERE EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = s.conv_id AND m.role = 'patient'
                AND m.content ILIKE '%need to think about it%')
),
day AS (
  SELECT count(*) FILTER (WHERE action = 'slot_booked') AS booked_24h,
         count(*) FILTER (WHERE action = 'booking_cancelled') AS cancelled_24h
  FROM audit_log WHERE at > now() - interval '24 hours'
)
SELECT
  '*Daily intake digest (MOCK clinic, synthetic data)*' || E'\n' ||
  'Chats analysed: ' || n.chats || E'\n' ||
  'Booked: ' || n.booked || ' (' || CASE WHEN n.chats > 0 THEN round(100.0 * n.booked / n.chats) ELSE 0 END || '%)' || E'\n' ||
  'Left after seeing times: ' || n.left_times || E'\n' ||
  'Left before seeing times: ' || n.left_early || E'\n' ||
  'Handed to a team member: ' || n.handed || E'\n' ||
  'Hesitant patients: ' || hes.hesitant || ', kept in touch via contact form: ' || hes.kept || E'\n' ||
  'Last 24h: ' || day.booked_24h || ' booked, ' || day.cancelled_24h || ' cancelled' || E'\n' ||
  'Top issue: ' ||
    CASE WHEN n.left_times >= n.left_early AND n.left_times > 0 THEN 'patients leave after seeing times'
         WHEN n.left_early > 0 THEN 'patients leave before seeing times'
         ELSE 'none flagged' END
  AS text
FROM n, hes, day;
"""


def build():
    nodes = [
        {"parameters": {"rule": {"interval": [{"field": "days", "daysInterval": 1, "triggerAtHour": 9}]}},
         "type": "n8n-nodes-base.scheduleTrigger", "typeVersion": 1.2, "position": [0, 0], "name": "Every day 9am"},
        {"parameters": {}, "type": "n8n-nodes-base.manualTrigger", "typeVersion": 1, "position": [0, 200],
         "name": "Run now (demo)"},
        {"parameters": {"operation": "executeQuery", "query": SQL.strip(), "options": {}},
         "type": "n8n-nodes-base.postgres", "typeVersion": 2.5, "position": [260, 100], "name": "Build digest"},
        {"parameters": {
            "method": "POST",
            "url": "PASTE-YOUR-SLACK-WEBHOOK-URL-HERE",
            "sendBody": True, "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify({ text: $json.text }) }}",
            "options": {}},
         "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.2, "position": [520, 100], "name": "Post to Slack"},
    ]
    conns = {
        "Every day 9am": {"main": [[{"node": "Build digest", "type": "main", "index": 0}]]},
        "Run now (demo)": {"main": [[{"node": "Build digest", "type": "main", "index": 0}]]},
        "Build digest": {"main": [[{"node": "Post to Slack", "type": "main", "index": 0}]]},
    }
    return {"name": "Analyst digest to Slack (mock clinic)", "nodes": nodes, "connections": conns,
            "settings": {"executionOrder": "v1"}, "pinData": {}}


if __name__ == "__main__":
    out = ROOT / "workflows" / "analyst_digest.n8n.json"
    out.write_text(json.dumps(build(), indent=2))
    print("wrote", out)
