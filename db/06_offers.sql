-- Numbered slot offers. The agent shows options 1..3 and the patient picks a NUMBER; SQL resolves the real slot.
-- The model never handles slot ids (it once passed an option number where an id was expected).
-- Apply once to an existing database (re-runnable):
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/06_offers.sql

CREATE TABLE IF NOT EXISTS slot_offers (
  lead_ref    text NOT NULL REFERENCES leads(lead_ref),
  option_no   integer NOT NULL CHECK (option_no BETWEEN 1 AND 9),
  slot_id     bigint NOT NULL REFERENCES slots(id),
  offered_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (lead_ref, option_no)
);

-- Replace this lead's offers with the current top 3 eligible options and return them numbered.
CREATE OR REPLACE FUNCTION offer_slots(p_lead_ref text)
RETURNS TABLE (option_no integer, dietitian_name text, starts_at_utc text)
LANGUAGE plpgsql AS $$
BEGIN
  DELETE FROM slot_offers o WHERE o.lead_ref = p_lead_ref;
  INSERT INTO slot_offers (lead_ref, option_no, slot_id)
  SELECT p_lead_ref, (row_number() OVER (ORDER BY f.specialty_match DESC, f.starts_at))::integer, f.slot_id
  FROM leads l CROSS JOIN LATERAL find_slots(l.state, l.payer, l.conditions, l.age_group, 3) f
  WHERE l.lead_ref = p_lead_ref;

  RETURN QUERY
    SELECT o.option_no, d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
    FROM slot_offers o JOIN slots s ON s.id = o.slot_id JOIN dietitians d ON d.id = s.dietitian_id
    WHERE o.lead_ref = p_lead_ref
    ORDER BY o.option_no;
END;
$$;

-- Hold the slot behind the chosen option. Re-checks eligibility, so a stale or tampered offer cannot be held.
-- A new successful hold releases this lead's other holds (switching options just works).
CREATE OR REPLACE FUNCTION hold_option(p_lead_ref text, p_option integer)
RETURNS TABLE (held boolean, reason text, dietitian_name text, starts_at_utc text)
LANGUAGE plpgsql AS $$
DECLARE
  v_slot bigint;
BEGIN
  SELECT o.slot_id INTO v_slot FROM slot_offers o WHERE o.lead_ref = p_lead_ref AND o.option_no = p_option;
  IF v_slot IS NULL THEN
    RETURN QUERY SELECT false, 'invalid_option'::text, NULL::text, NULL::text; RETURN;
  END IF;

  -- already holding exactly this slot: fine, say so
  IF EXISTS (SELECT 1 FROM slots s WHERE s.id = v_slot AND s.status = 'held' AND s.held_by = p_lead_ref AND s.held_until >= now()) THEN
    RETURN QUERY
      SELECT true, 'ok'::text, d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
      FROM slots s JOIN dietitians d ON d.id = s.dietitian_id WHERE s.id = v_slot;
    RETURN;
  END IF;

  IF NOT EXISTS (
      SELECT 1 FROM leads l CROSS JOIN LATERAL find_slots(l.state, l.payer, l.conditions, l.age_group, 50) f
      WHERE l.lead_ref = p_lead_ref AND f.slot_id = v_slot) THEN
    RETURN QUERY SELECT false, 'slot_unavailable'::text, NULL::text, NULL::text; RETURN;
  END IF;

  IF hold_slot(v_slot, p_lead_ref, 10) THEN
    UPDATE slots SET status = 'open', held_by = NULL, held_until = NULL, updated_at = now()
     WHERE held_by = p_lead_ref AND status = 'held' AND id <> v_slot;
    RETURN QUERY
      SELECT true, 'ok'::text, d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC'
      FROM slots s JOIN dietitians d ON d.id = s.dietitian_id WHERE s.id = v_slot;
  ELSE
    RETURN QUERY SELECT false, 'slot_unavailable'::text, NULL::text, NULL::text;
  END IF;
END;
$$;
