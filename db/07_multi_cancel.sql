-- Cancellation improvements:
--  * one email can have several upcoming bookings: they are numbered and the patient picks which to cancel
--  * the visit date on the verify form may be off by one day (time zones)
--  * a successful cancel clears the stale escalation reason (the audit log keeps the history)
-- Apply once (re-runnable), after 05_cancel.sql:
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/07_multi_cancel.sql

-- a session can now be linked to several leads
ALTER TABLE session_links DROP CONSTRAINT IF EXISTS session_links_pkey;
ALTER TABLE session_links ADD PRIMARY KEY (session_ref, lead_ref);

DROP FUNCTION IF EXISTS resolve_booking_lead(text);

-- numbered list of upcoming bookings this chat session may manage (own booking plus verified links)
CREATE OR REPLACE FUNCTION manageable_bookings(p_session text)
RETURNS TABLE (booking_no integer, lead_ref text, slot_id bigint)
LANGUAGE sql STABLE AS $$
  SELECT (row_number() OVER (ORDER BY s.starts_at, l.lead_ref))::integer, l.lead_ref, s.id
  FROM leads l JOIN slots s ON s.id = l.slot_id
  WHERE l.status = 'booked' AND s.status = 'booked' AND s.booked_by = l.lead_ref AND s.starts_at > now()
    AND (l.lead_ref = p_session
         OR l.lead_ref IN (SELECT sl.lead_ref FROM session_links sl WHERE sl.session_ref = p_session));
$$;

CREATE OR REPLACE FUNCTION verify_identity(p_session text, p_email text, p_visit_date text)
RETURNS TABLE (ok boolean, reason text)
LANGUAGE plpgsql AS $$
DECLARE
  v_email text := lower(btrim(coalesce(p_email, '')));
  v_hash  text := md5(lower(btrim(coalesce(p_email, ''))));
  v_date  date;
  v_fails integer;
  v_n     integer;
BEGIN
  SELECT count(*) INTO v_fails FROM verify_attempts
   WHERE at > now() - interval '15 minutes' AND NOT verify_attempts.ok
     AND (session_ref = p_session OR email_hash = v_hash);
  IF v_fails >= 5 THEN
    RETURN QUERY SELECT false, 'too_many_attempts'::text; RETURN;
  END IF;

  BEGIN v_date := p_visit_date::date; EXCEPTION WHEN others THEN v_date := NULL; END;

  -- every upcoming booking under this email within one day of the date given (time zone tolerance)
  INSERT INTO session_links (session_ref, lead_ref)
  SELECT p_session, c.lead_ref
  FROM lead_contacts c
  JOIN leads l ON l.lead_ref = c.lead_ref
  JOIN slots s ON s.id = l.slot_id
  WHERE c.email = v_email AND l.status = 'booked' AND s.status = 'booked' AND s.booked_by = l.lead_ref
    AND s.starts_at > now()
    AND abs((s.starts_at AT TIME ZONE 'UTC')::date - v_date) <= 1
  ON CONFLICT DO NOTHING;
  GET DIAGNOSTICS v_n = ROW_COUNT;

  IF v_n = 0 THEN
    INSERT INTO verify_attempts (session_ref, email_hash, ok) VALUES (p_session, v_hash, false);
    RETURN QUERY SELECT false, 'not_found'::text; RETURN;
  END IF;

  INSERT INTO verify_attempts (session_ref, email_hash, ok) VALUES (p_session, v_hash, true);
  INSERT INTO audit_log (actor, action, detail)
  VALUES ('verify_form', 'identity_verified', jsonb_build_object('session', p_session, 'bookings', v_n));
  RETURN QUERY SELECT true, 'ok'::text;
END;
$$;

DROP FUNCTION IF EXISTS my_booking(text);
-- numbered bookings; one row with found = false when there are none
CREATE OR REPLACE FUNCTION my_bookings(p_session text)
RETURNS TABLE (found boolean, booking_no integer, dietitian_name text, starts_at_utc text)
LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM manageable_bookings(p_session)) THEN
    RETURN QUERY SELECT false, NULL::integer, NULL::text, NULL::text; RETURN;
  END IF;
  RETURN QUERY
    SELECT true, m.booking_no, d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
    FROM manageable_bookings(p_session) m
    JOIN slots s ON s.id = m.slot_id JOIN dietitians d ON d.id = s.dietitian_id
    ORDER BY m.booking_no;
END;
$$;

DROP FUNCTION IF EXISTS cancel_my_booking(text);
CREATE OR REPLACE FUNCTION cancel_my_booking(p_session text, p_booking_no integer)
RETURNS TABLE (cancelled boolean, reason text, dietitian_name text, starts_at_utc text)
LANGUAGE plpgsql AS $$
DECLARE
  v_lead text;
  v_slot bigint;
  v_name text;
  v_when text;
BEGIN
  SELECT m.lead_ref, m.slot_id INTO v_lead, v_slot FROM manageable_bookings(p_session) m WHERE m.booking_no = p_booking_no;
  IF v_lead IS NULL THEN
    RETURN QUERY SELECT false, 'not_verified_or_no_booking'::text, NULL::text, NULL::text; RETURN;
  END IF;
  SELECT d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
    INTO v_name, v_when
  FROM slots s JOIN dietitians d ON d.id = s.dietitian_id WHERE s.id = v_slot;

  UPDATE slots SET status = 'open', booked_by = NULL, held_by = NULL, held_until = NULL, updated_at = now()
   WHERE id = v_slot AND status = 'booked' AND booked_by = v_lead;
  UPDATE leads SET status = 'cancelled', escalation_reason = NULL WHERE lead_ref = v_lead;
  DELETE FROM session_links WHERE lead_ref = v_lead;
  INSERT INTO audit_log (actor, action, detail)
  VALUES ('agent', 'booking_cancelled',
          jsonb_build_object('lead_ref', v_lead, 'slot_id', v_slot,
                             'via', CASE WHEN v_lead = p_session THEN 'same_session' ELSE 'verified_session' END));
  RETURN QUERY SELECT true, 'ok'::text, v_name, v_when;
END;
$$;
