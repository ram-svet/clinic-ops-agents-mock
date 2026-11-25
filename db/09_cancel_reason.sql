-- Cancellation reason, stored as a fixed category (never free text, so no health details end up in it).
-- Apply once (re-runnable), after 07_multi_cancel.sql:
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/09_cancel_reason.sql
ALTER TABLE leads ADD COLUMN IF NOT EXISTS cancel_reason text;

DROP FUNCTION IF EXISTS cancel_my_booking(text, integer);
CREATE OR REPLACE FUNCTION cancel_my_booking(p_session text, p_booking_no integer, p_reason text DEFAULT '')
RETURNS TABLE (cancelled boolean, reason text, dietitian_name text, starts_at_utc text)
LANGUAGE plpgsql AS $$
DECLARE
  v_lead   text;
  v_slot   bigint;
  v_name   text;
  v_when   text;
  v_reason text := CASE WHEN lower(btrim(coalesce(p_reason, ''))) IN
      ('schedule_conflict', 'cost_or_insurance', 'found_other_provider', 'no_longer_needed', 'booked_by_mistake', 'skipped')
    THEN lower(btrim(p_reason)) ELSE 'other' END;
BEGIN
  -- the reason question must be asked first: an empty reason is refused, nothing is cancelled
  IF btrim(coalesce(p_reason, '')) = '' THEN
    RETURN QUERY SELECT false, 'reason_needed'::text, NULL::text, NULL::text; RETURN;
  END IF;
  SELECT m.lead_ref, m.slot_id INTO v_lead, v_slot FROM manageable_bookings(p_session) m WHERE m.booking_no = p_booking_no;
  IF v_lead IS NULL THEN
    RETURN QUERY SELECT false, 'not_verified_or_no_booking'::text, NULL::text, NULL::text; RETURN;
  END IF;
  SELECT d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
    INTO v_name, v_when
  FROM slots s JOIN dietitians d ON d.id = s.dietitian_id WHERE s.id = v_slot;

  UPDATE slots SET status = 'open', booked_by = NULL, held_by = NULL, held_until = NULL, updated_at = now()
   WHERE id = v_slot AND status = 'booked' AND booked_by = v_lead;
  UPDATE leads SET status = 'cancelled', escalation_reason = NULL, cancel_reason = v_reason WHERE lead_ref = v_lead;
  DELETE FROM session_links WHERE lead_ref = v_lead;
  INSERT INTO audit_log (actor, action, detail)
  VALUES ('agent', 'booking_cancelled',
          jsonb_build_object('lead_ref', v_lead, 'slot_id', v_slot, 'cancel_reason', v_reason,
                             'via', CASE WHEN v_lead = p_session THEN 'same_session' ELSE 'verified_session' END));
  RETURN QUERY SELECT true, 'ok'::text, v_name, v_when;
END;
$$;
