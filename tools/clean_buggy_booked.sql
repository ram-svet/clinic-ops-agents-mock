-- Remove only the chat where the old simulator missed the wording 'Your visit is booked' and kept chatting after the booking.
-- Every other chat is kept. Synthetic data only.
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 < tools/clean_buggy_booked.sql
BEGIN;
CREATE TEMP TABLE bad AS
  SELECT DISTINCT l.lead_ref FROM leads l
  LEFT JOIN conversations c ON c.lead_ref = l.lead_ref
  LEFT JOIN messages m ON m.conversation_id = c.id AND m.role = 'agent'
  WHERE m.content ILIKE '%visit is booked%';
UPDATE slots SET status = 'open', held_by = NULL, held_until = NULL, booked_by = NULL, updated_at = now()
  WHERE held_by IN (SELECT lead_ref FROM bad) OR booked_by IN (SELECT lead_ref FROM bad);
DELETE FROM audit_log WHERE EXISTS (SELECT 1 FROM bad b WHERE audit_log.detail::text LIKE '%' || b.lead_ref || '%');
DELETE FROM session_links WHERE lead_ref IN (SELECT lead_ref FROM bad) OR session_ref IN (SELECT lead_ref FROM bad);
DELETE FROM slot_offers WHERE lead_ref IN (SELECT lead_ref FROM bad);
DELETE FROM lead_contacts WHERE lead_ref IN (SELECT lead_ref FROM bad);
DELETE FROM messages WHERE conversation_id IN (SELECT id FROM conversations WHERE lead_ref IN (SELECT lead_ref FROM bad));
DELETE FROM conversations WHERE lead_ref IN (SELECT lead_ref FROM bad);
DELETE FROM leads WHERE lead_ref IN (SELECT lead_ref FROM bad);
COMMIT;
SELECT (SELECT count(*) FROM leads) AS leads_kept, (SELECT count(*) FROM slots WHERE status <> 'open') AS non_open_slots;
