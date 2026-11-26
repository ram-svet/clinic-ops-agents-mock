-- offer_slots now says WHY nothing matched, so the assistant can tell the patient the real reason
-- (insurance not accepted, state not covered) instead of a vague "no dietitian found".
-- When there are no options it returns ONE row: option_no NULL, missing NULL, no_match_reason set.
--   no_match_reason = 'insurance'  : no dietitian at all accepts this insurer
--                     'state'      : no dietitian is licensed in this state
--                     'other'      : the insurer and state exist, but not together with this age group or focus, or no open times
-- Apply once (re-runnable):
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/13_no_match_reason.sql
DROP FUNCTION IF EXISTS offer_slots(text);
CREATE OR REPLACE FUNCTION offer_slots(p_lead_ref text)
RETURNS TABLE (option_no integer, dietitian_name text, starts_at_utc text, missing text, no_match_reason text)
LANGUAGE plpgsql AS $$
DECLARE
  v_missing text;
  v_state text;
  v_payer text;
  v_offers integer;
BEGIN
  DELETE FROM slot_offers o WHERE o.lead_ref = p_lead_ref;

  SELECT NULLIF(concat_ws(', ',
           CASE WHEN COALESCE(l.state, '') = '' THEN 'state' END,
           CASE WHEN COALESCE(l.age_group, '') = '' THEN 'age' END,
           CASE WHEN COALESCE(l.payer, '') = '' THEN 'insurance' END), ''), l.state, l.payer
    INTO v_missing, v_state, v_payer
  FROM leads l WHERE l.lead_ref = p_lead_ref;

  IF v_missing IS NOT NULL THEN
    RETURN QUERY SELECT NULL::integer, NULL::text, NULL::text, v_missing, NULL::text; RETURN;
  END IF;

  INSERT INTO slot_offers (lead_ref, option_no, slot_id)
  SELECT p_lead_ref, (row_number() OVER (ORDER BY f.specialty_match DESC, f.starts_at))::integer, f.slot_id
  FROM leads l CROSS JOIN LATERAL find_slots(l.state, l.payer, l.conditions, l.age_group, 3) f
  WHERE l.lead_ref = p_lead_ref;

  SELECT count(*) INTO v_offers FROM slot_offers o WHERE o.lead_ref = p_lead_ref;

  IF v_offers = 0 THEN
    RETURN QUERY SELECT NULL::integer, NULL::text, NULL::text, NULL::text,
      CASE
        WHEN NOT EXISTS (SELECT 1 FROM dietitians d WHERE v_payer = ANY (d.payers)) THEN 'insurance'
        WHEN NOT EXISTS (SELECT 1 FROM dietitians d WHERE v_state = ANY (d.states)) THEN 'state'
        ELSE 'other'
      END;
    RETURN;
  END IF;

  RETURN QUERY
    SELECT o.option_no, d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC', NULL::text, NULL::text
    FROM slot_offers o JOIN slots s ON s.id = o.slot_id JOIN dietitians d ON d.id = s.dietitian_id
    WHERE o.lead_ref = p_lead_ref
    ORDER BY o.option_no;
END;
$$;
