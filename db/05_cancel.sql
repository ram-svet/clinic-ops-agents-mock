-- Verified self-service cancellation.
-- The AI never decides who owns a booking: identity is checked in SQL, outside the model, via a form.
-- Apply once to an existing database (re-runnable):
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/05_cancel.sql

-- 1. leads can now be 'cancelled' (drop whichever CHECK on status exists, add the extended one)
DO $$
DECLARE c record;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
           WHERE conrelid = 'leads'::regclass AND contype = 'c'
             AND pg_get_constraintdef(oid) LIKE '%''in_conversation''%'
  LOOP
    EXECUTE format('ALTER TABLE leads DROP CONSTRAINT %I', c.conname);
  END LOOP;
  ALTER TABLE leads ADD CONSTRAINT leads_status_check CHECK (status IN
    ('new', 'in_conversation', 'matched', 'booked', 'ineligible', 'escalated', 'abandoned', 'cancelled'));
END $$;

-- 2. a verified chat session is linked to the lead whose booking it may manage
CREATE TABLE IF NOT EXISTS session_links (
  session_ref  text PRIMARY KEY,
  lead_ref     text NOT NULL REFERENCES leads(lead_ref),
  verified_at  timestamptz NOT NULL DEFAULT now()
);

-- failed/successful verification attempts (email is stored only as a hash) for lockout
CREATE TABLE IF NOT EXISTS verify_attempts (
  id          bigserial PRIMARY KEY,
  session_ref text NOT NULL,
  email_hash  text NOT NULL,
  at          timestamptz NOT NULL DEFAULT now(),
  ok          boolean NOT NULL
);
CREATE INDEX IF NOT EXISTS verify_attempts_idx ON verify_attempts (at);

-- 3. which lead's upcoming booking can this chat session manage? Own booking, or a verified link.
CREATE OR REPLACE FUNCTION resolve_booking_lead(p_session text)
RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT l.lead_ref
  FROM leads l JOIN slots s ON s.id = l.slot_id
  WHERE l.status = 'booked' AND s.status = 'booked' AND s.booked_by = l.lead_ref AND s.starts_at > now()
    AND (l.lead_ref = p_session OR l.lead_ref = (SELECT sl.lead_ref FROM session_links sl WHERE sl.session_ref = p_session))
  ORDER BY (l.lead_ref = p_session) DESC
  LIMIT 1;
$$;

-- 4. identity check used by the verify form (never reveals which part was wrong)
CREATE OR REPLACE FUNCTION verify_identity(p_session text, p_email text, p_visit_date text)
RETURNS TABLE (ok boolean, reason text)
LANGUAGE plpgsql AS $$
DECLARE
  v_email text := lower(btrim(coalesce(p_email, '')));
  v_hash  text := md5(lower(btrim(coalesce(p_email, ''))));
  v_date  date;
  v_lead  text;
  v_fails integer;
BEGIN
  SELECT count(*) INTO v_fails FROM verify_attempts
   WHERE at > now() - interval '15 minutes' AND NOT verify_attempts.ok
     AND (session_ref = p_session OR email_hash = v_hash);
  IF v_fails >= 5 THEN
    RETURN QUERY SELECT false, 'too_many_attempts'::text; RETURN;
  END IF;

  BEGIN v_date := p_visit_date::date; EXCEPTION WHEN others THEN v_date := NULL; END;

  SELECT c.lead_ref INTO v_lead
  FROM lead_contacts c
  JOIN leads l ON l.lead_ref = c.lead_ref
  JOIN slots s ON s.id = l.slot_id
  WHERE c.email = v_email AND l.status = 'booked' AND s.status = 'booked' AND s.booked_by = l.lead_ref
    AND (s.starts_at AT TIME ZONE 'UTC')::date = v_date AND s.starts_at > now()
  ORDER BY s.starts_at LIMIT 1;

  IF v_lead IS NULL THEN
    INSERT INTO verify_attempts (session_ref, email_hash, ok) VALUES (p_session, v_hash, false);
    RETURN QUERY SELECT false, 'not_found'::text; RETURN;
  END IF;

  INSERT INTO session_links (session_ref, lead_ref) VALUES (p_session, v_lead)
  ON CONFLICT (session_ref) DO UPDATE SET lead_ref = EXCLUDED.lead_ref, verified_at = now();
  INSERT INTO verify_attempts (session_ref, email_hash, ok) VALUES (p_session, v_hash, true);
  INSERT INTO audit_log (actor, action, detail)
  VALUES ('verify_form', 'identity_verified', jsonb_build_object('lead_ref', v_lead));
  RETURN QUERY SELECT true, 'ok'::text;
END;
$$;

-- 5. what the agent may tell the patient about their booking (facts come from the database)
CREATE OR REPLACE FUNCTION my_booking(p_session text)
RETURNS TABLE (found boolean, dietitian_name text, starts_at_utc text)
LANGUAGE plpgsql AS $$
DECLARE
  v_lead text := resolve_booking_lead(p_session);
BEGIN
  IF v_lead IS NULL THEN
    RETURN QUERY SELECT false, NULL::text, NULL::text; RETURN;
  END IF;
  RETURN QUERY
    SELECT true, d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
    FROM leads l JOIN slots s ON s.id = l.slot_id JOIN dietitians d ON d.id = s.dietitian_id
    WHERE l.lead_ref = v_lead;
END;
$$;

-- 6. cancel: slot reopens, lead marked cancelled (nothing deleted), verification is single-use
CREATE OR REPLACE FUNCTION cancel_my_booking(p_session text)
RETURNS TABLE (cancelled boolean, reason text, dietitian_name text, starts_at_utc text)
LANGUAGE plpgsql AS $$
DECLARE
  v_lead text := resolve_booking_lead(p_session);
  v_slot bigint;
  v_name text;
  v_when text;
BEGIN
  IF v_lead IS NULL THEN
    RETURN QUERY SELECT false, 'not_verified_or_no_booking'::text, NULL::text, NULL::text; RETURN;
  END IF;
  SELECT l.slot_id, d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
    INTO v_slot, v_name, v_when
  FROM leads l JOIN slots s ON s.id = l.slot_id JOIN dietitians d ON d.id = s.dietitian_id
  WHERE l.lead_ref = v_lead;

  UPDATE slots SET status = 'open', booked_by = NULL, held_by = NULL, held_until = NULL, updated_at = now()
   WHERE id = v_slot AND status = 'booked' AND booked_by = v_lead;
  UPDATE leads SET status = 'cancelled' WHERE lead_ref = v_lead;
  DELETE FROM session_links WHERE lead_ref = v_lead;
  INSERT INTO audit_log (actor, action, detail)
  VALUES ('agent', 'booking_cancelled',
          jsonb_build_object('lead_ref', v_lead, 'slot_id', v_slot,
                             'via', CASE WHEN v_lead = p_session THEN 'same_session' ELSE 'verified_session' END));
  RETURN QUERY SELECT true, 'ok'::text, v_name, v_when;
END;
$$;
