-- find_slots gate: no times are offered until state, age group and insurance are all known.
-- offer_slots now also returns a `missing` column. When details are missing it returns ONE row with
-- option_no NULL and missing = e.g. 'insurance', and the agent must ask for those details first.
-- Apply once (re-runnable), after 06_offers.sql:
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/08_missing_gate.sql
DROP FUNCTION IF EXISTS offer_slots(text);
CREATE OR REPLACE FUNCTION offer_slots(p_lead_ref text)
RETURNS TABLE (option_no integer, dietitian_name text, starts_at_utc text, missing text)
LANGUAGE plpgsql AS $$
DECLARE
  v_missing text;
BEGIN
  DELETE FROM slot_offers o WHERE o.lead_ref = p_lead_ref;

  SELECT NULLIF(concat_ws(', ',
           CASE WHEN COALESCE(l.state, '') = '' THEN 'state' END,
           CASE WHEN COALESCE(l.age_group, '') = '' THEN 'age' END,
           CASE WHEN COALESCE(l.payer, '') = '' THEN 'insurance' END), '')
    INTO v_missing
  FROM leads l WHERE l.lead_ref = p_lead_ref;

  IF v_missing IS NOT NULL THEN
    RETURN QUERY SELECT NULL::integer, NULL::text, NULL::text, v_missing; RETURN;
  END IF;

  INSERT INTO slot_offers (lead_ref, option_no, slot_id)
  SELECT p_lead_ref, (row_number() OVER (ORDER BY f.specialty_match DESC, f.starts_at))::integer, f.slot_id
  FROM leads l CROSS JOIN LATERAL find_slots(l.state, l.payer, l.conditions, l.age_group, 3) f
  WHERE l.lead_ref = p_lead_ref;

  RETURN QUERY
    SELECT o.option_no, d.name, to_char(s.starts_at AT TIME ZONE 'UTC', 'Dy DD Mon YYYY HH24:MI') || ' UTC', NULL::text
    FROM slot_offers o JOIN slots s ON s.id = o.slot_id JOIN dietitians d ON d.id = s.dietitian_id
    WHERE o.lead_ref = p_lead_ref
    ORDER BY o.option_no;
END;
$$;
