-- Email outbox: the database records WHEN an email is due; n8n sends it. The chat AI never sees an email address
-- and never sends mail. Emails carry only the dietitian name and time (no health details).
-- Apply once (re-runnable):
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/10_email_outbox.sql

CREATE TABLE IF NOT EXISTS email_outbox (
  id          bigserial PRIMARY KEY,
  kind        text NOT NULL CHECK (kind IN ('booked', 'cancelled')),
  lead_ref    text NOT NULL REFERENCES leads(lead_ref),
  created_at  timestamptz NOT NULL DEFAULT now(),
  claimed_at  timestamptz,
  attempts    integer NOT NULL DEFAULT 0,
  sent_at     timestamptz,
  UNIQUE (lead_ref, kind)                      -- one booked email and one cancelled email per visit, never duplicates
);

-- When a booking is confirmed or cancelled the existing functions already write an audit row. Hook onto that.
CREATE OR REPLACE FUNCTION queue_email_from_audit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.action IN ('slot_booked', 'booking_cancelled') AND NEW.detail ? 'lead_ref' THEN
    INSERT INTO email_outbox (kind, lead_ref)
    VALUES (CASE WHEN NEW.action = 'slot_booked' THEN 'booked' ELSE 'cancelled' END, NEW.detail->>'lead_ref')
    ON CONFLICT (lead_ref, kind) DO NOTHING;
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_queue_email ON audit_log;
CREATE TRIGGER trg_queue_email AFTER INSERT ON audit_log
  FOR EACH ROW EXECUTE FUNCTION queue_email_from_audit();

-- n8n calls this every minute. It claims due emails (so two runs never send the same one) and returns what to send.
-- A claimed email that was never marked sent is retried after 5 minutes, up to 5 attempts.
CREATE OR REPLACE FUNCTION claim_emails(p_limit integer DEFAULT 10)
RETURNS TABLE (id bigint, kind text, first_name text, email text, dietitian_name text, starts_at_utc text)
LANGUAGE sql AS $$
  WITH picked AS (
    SELECT o.id FROM email_outbox o
    WHERE o.sent_at IS NULL AND o.attempts < 5 AND (o.claimed_at IS NULL OR o.claimed_at < now() - interval '5 minutes')
    ORDER BY o.id LIMIT p_limit FOR UPDATE SKIP LOCKED
  ), upd AS (
    UPDATE email_outbox o SET claimed_at = now(), attempts = o.attempts + 1
    FROM picked WHERE o.id = picked.id
    RETURNING o.id, o.kind, o.lead_ref
  )
  SELECT u.id, u.kind, c.first_name, c.email, d.name,
         to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
  FROM upd u
  JOIN lead_contacts c ON c.lead_ref = u.lead_ref
  JOIN leads l ON l.lead_ref = u.lead_ref
  JOIN slots s ON s.id = l.slot_id
  JOIN dietitians d ON d.id = s.dietitian_id
  ORDER BY u.id;
$$;

CREATE OR REPLACE FUNCTION mark_email_sent(p_id bigint) RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
  UPDATE email_outbox SET sent_at = now() WHERE id = p_id AND sent_at IS NULL;
  RETURN FOUND;
END;
$$;
