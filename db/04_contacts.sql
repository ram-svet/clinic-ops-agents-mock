-- Contact capture. Name and email live HERE, never in the messages log, and never reach the LLM:
-- a form outside the AI saves them through save_contact(). Booking is blocked until a consented contact exists.
-- Existing databases: the Docker init folder only runs on a fresh volume, so apply this file by hand once:
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/04_contacts.sql

CREATE TABLE IF NOT EXISTS lead_contacts (
  lead_ref      text PRIMARY KEY REFERENCES leads(lead_ref),
  first_name    text NOT NULL CHECK (length(btrim(first_name)) BETWEEN 1 AND 60),
  email         text NOT NULL CHECK (email ~* '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$' AND length(email) <= 254),
  consent_at    timestamptz NOT NULL DEFAULT now(),
  consent_text  text NOT NULL,
  captured_via  text NOT NULL DEFAULT 'chat_form'
);

-- Returns (ok, reason). Never throws on bad input, so the form can show a friendly message.
CREATE OR REPLACE FUNCTION save_contact(p_lead_ref text, p_first_name text, p_email text, p_consent boolean)
RETURNS TABLE (ok boolean, reason text)
LANGUAGE plpgsql AS $$
DECLARE
  v_consent_text constant text :=
    'I agree the clinic team may contact me about my visit, and follow up if I do not finish booking.';
BEGIN
  IF p_consent IS NOT TRUE THEN
    RETURN QUERY SELECT false, 'consent_required'::text; RETURN;
  END IF;
  IF p_first_name IS NULL OR length(btrim(p_first_name)) NOT BETWEEN 1 AND 60 THEN
    RETURN QUERY SELECT false, 'name_required'::text; RETURN;
  END IF;
  IF p_email IS NULL OR p_email !~* '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$' OR length(p_email) > 254 THEN
    RETURN QUERY SELECT false, 'invalid_email'::text; RETURN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM leads WHERE lead_ref = p_lead_ref) THEN
    RETURN QUERY SELECT false, 'unknown_session'::text; RETURN;
  END IF;

  INSERT INTO lead_contacts (lead_ref, first_name, email, consent_text)
  VALUES (p_lead_ref, btrim(p_first_name), lower(btrim(p_email)), v_consent_text)
  ON CONFLICT (lead_ref) DO UPDATE
    SET first_name = EXCLUDED.first_name, email = EXCLUDED.email,
        consent_at = now(), consent_text = EXCLUDED.consent_text;

  -- audit trail records THAT a contact was saved, never the email itself
  INSERT INTO audit_log (actor, action, detail)
  VALUES ('contact_form', 'contact_saved', jsonb_build_object('lead_ref', p_lead_ref));
  RETURN QUERY SELECT true, 'ok'::text;
END;
$$;

-- The booking gate: refuses to confirm unless a consented contact is on file. Wraps confirm_slot().
CREATE OR REPLACE FUNCTION confirm_booking(p_slot_id bigint, p_lead_ref text)
RETURNS TABLE (booked boolean, reason text)
LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM lead_contacts WHERE lead_ref = p_lead_ref) THEN
    RETURN QUERY SELECT false, 'contact_missing'::text; RETURN;
  END IF;
  IF confirm_slot(p_slot_id, p_lead_ref) THEN
    RETURN QUERY SELECT true, 'ok'::text;
  ELSE
    RETURN QUERY SELECT false, 'hold_expired_or_taken'::text;
  END IF;
END;
$$;

-- The agent never passes a slot id when confirming or releasing: the database already knows which slot this
-- lead is holding. (A model once confused "2nd one" with slot_id 2; deriving the id removes that failure.)
-- Returns the booked dietitian and time FROM THE SLOT ROW, so the agent quotes the database and never its memory.
-- (The return type changed from an earlier version, so the old one is dropped first.)
DROP FUNCTION IF EXISTS confirm_my_hold(text);
CREATE FUNCTION confirm_my_hold(p_lead_ref text)
RETURNS TABLE (booked boolean, reason text, dietitian_name text, starts_at_utc text)
LANGUAGE plpgsql AS $$
DECLARE
  v_slot bigint;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM lead_contacts WHERE lead_ref = p_lead_ref) THEN
    RETURN QUERY SELECT false, 'contact_missing'::text, NULL::text, NULL::text; RETURN;
  END IF;
  SELECT id INTO v_slot FROM slots
   WHERE held_by = p_lead_ref AND status = 'held' AND held_until >= now()
   ORDER BY held_until DESC LIMIT 1;
  IF v_slot IS NULL THEN
    RETURN QUERY SELECT false, 'no_active_hold'::text, NULL::text, NULL::text; RETURN;
  END IF;
  IF confirm_slot(v_slot, p_lead_ref) THEN
    RETURN QUERY
      SELECT true, 'ok'::text, d.name,
             to_char(sl.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
      FROM slots sl JOIN dietitians d ON d.id = sl.dietitian_id WHERE sl.id = v_slot;
  ELSE
    RETURN QUERY SELECT false, 'slot_unavailable'::text, NULL::text, NULL::text;
  END IF;
END;
$$;

CREATE OR REPLACE FUNCTION release_my_hold(p_lead_ref text)
RETURNS boolean
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  UPDATE slots SET status = 'open', held_by = NULL, held_until = NULL, updated_at = now()
   WHERE held_by = p_lead_ref AND status = 'held';
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n > 0;
END;
$$;
