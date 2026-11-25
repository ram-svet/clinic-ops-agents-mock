-- Wipe all demo conversations/leads and reopen every slot. Dietitians and slots stay. Synthetic data only.
-- Run from the project folder:
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 < tools/reset_demo.sql
BEGIN;
TRUNCATE email_outbox, verify_attempts, session_links, slot_offers, lead_contacts, messages, conversations, audit_log RESTART IDENTITY CASCADE;
UPDATE slots SET status = 'open', held_by = NULL, held_until = NULL, booked_by = NULL, updated_at = now();
DELETE FROM leads;
COMMIT;
SELECT (SELECT count(*) FROM leads) AS leads, (SELECT count(*) FROM slots WHERE status <> 'open') AS non_open_slots;
