-- Instant notification: when an email lands in the outbox, tell any listener right away (Postgres LISTEN/NOTIFY).
-- The n8n "instant" workflow listens on this channel. The polling workflow keeps working as a safety net.
-- Apply once (re-runnable), after 10_email_outbox.sql:
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/11_email_notify.sql
CREATE OR REPLACE FUNCTION notify_email_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_notify('email_outbox', NEW.id::text);   -- the id only, never an email address
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_notify_email ON email_outbox;
CREATE TRIGGER trg_notify_email AFTER INSERT ON email_outbox
  FOR EACH ROW EXECUTE FUNCTION notify_email_outbox();
