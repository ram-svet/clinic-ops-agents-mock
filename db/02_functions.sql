-- Stage 1 functions: the "scheduling toolbox" the agents will call.
-- Each function is one atomic step, so two patients can never end up with the same slot.
-- Reads treat an expired hold as open, so the system self-heals without a cron job.

-- ---------------------------------------------------------------------------------------------
-- find_slots: eligible dietitians (state, insurer, age group, eating-disorder certification) and
-- each one's earliest open slot, best specialty match first. Eligibility is plain SQL on purpose:
-- the LLM never decides who is allowed to treat whom.
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION find_slots(
  p_state       text,
  p_payer       text,
  p_conditions  text[],
  p_age_group   text,
  p_limit       integer DEFAULT 5
)
RETURNS TABLE (dietitian_id text, dietitian_name text, slot_id bigint, starts_at timestamptz, specialty_match integer)
LANGUAGE sql STABLE AS $$
  WITH eligible AS (
    SELECT d.id AS d_id, d.name AS d_name,
           cardinality(ARRAY(SELECT unnest(d.specialties) INTERSECT SELECT unnest(COALESCE(p_conditions, '{}')))) AS spec_match
    FROM dietitians d
    WHERE p_state = ANY (d.states)
      AND p_payer = ANY (d.payers)
      AND (p_age_group NOT IN ('child', 'teen') OR d.accepts_peds)
      AND (NOT ('eating_disorder' = ANY (COALESCE(p_conditions, '{}'))) OR d.ed_certified)
  ),
  earliest AS (
    SELECT DISTINCT ON (e.d_id) e.d_id, e.d_name, e.spec_match, s.id AS s_id, s.starts_at AS s_start
    FROM eligible e
    JOIN slots s ON s.dietitian_id = e.d_id
    WHERE s.starts_at > now()
      AND (s.status = 'open' OR (s.status = 'held' AND s.held_until < now()))
    ORDER BY e.d_id, s.starts_at
  )
  SELECT earliest.d_id, earliest.d_name, earliest.s_id, earliest.s_start, earliest.spec_match
  FROM earliest
  ORDER BY earliest.spec_match DESC, earliest.s_start ASC
  LIMIT p_limit;
$$;

-- ---------------------------------------------------------------------------------------------
-- hold_slot: reserve a slot for a lead for a few minutes. Returns false if someone else got there
-- first. The single guarded UPDATE is what makes double-booking impossible.
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION hold_slot(p_slot_id bigint, p_lead_ref text, p_minutes integer DEFAULT 10)
RETURNS boolean
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  UPDATE slots
     SET status = 'held', held_by = p_lead_ref,
         held_until = now() + make_interval(mins => p_minutes), updated_at = now()
   WHERE id = p_slot_id
     AND starts_at > now()
     AND (status = 'open' OR (status = 'held' AND held_until < now()));
  GET DIAGNOSTICS n = ROW_COUNT;
  INSERT INTO audit_log (actor, action, detail)
  VALUES ('agent', CASE WHEN n = 1 THEN 'slot_held' ELSE 'slot_hold_failed' END,
          jsonb_build_object('slot_id', p_slot_id, 'lead_ref', p_lead_ref));
  RETURN n = 1;
END;
$$;

-- ---------------------------------------------------------------------------------------------
-- confirm_slot: turn this lead's live hold into a booking. Fails if the hold expired, belongs to
-- someone else, or the slot was taken by an outside booking in the meantime.
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION confirm_slot(p_slot_id bigint, p_lead_ref text)
RETURNS boolean
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
  v_dietitian text;
BEGIN
  UPDATE slots
     SET status = 'booked', booked_by = p_lead_ref, held_by = NULL, held_until = NULL, updated_at = now()
   WHERE id = p_slot_id AND status = 'held' AND held_by = p_lead_ref AND held_until >= now()
  RETURNING dietitian_id INTO v_dietitian;
  GET DIAGNOSTICS n = ROW_COUNT;

  IF n = 1 THEN
    UPDATE leads
       SET status = 'booked', booked_at = now(), dietitian_id = v_dietitian, slot_id = p_slot_id
     WHERE lead_ref = p_lead_ref;
  END IF;

  INSERT INTO audit_log (actor, action, detail)
  VALUES ('agent', CASE WHEN n = 1 THEN 'slot_booked' ELSE 'slot_confirm_failed' END,
          jsonb_build_object('slot_id', p_slot_id, 'lead_ref', p_lead_ref));
  RETURN n = 1;
END;
$$;

-- ---------------------------------------------------------------------------------------------
-- release_slot: the holder gives the slot back (patient changed their mind).
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION release_slot(p_slot_id bigint, p_lead_ref text)
RETURNS boolean
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  UPDATE slots
     SET status = 'open', held_by = NULL, held_until = NULL, updated_at = now()
   WHERE id = p_slot_id AND status = 'held' AND held_by = p_lead_ref;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n = 1;
END;
$$;

-- ---------------------------------------------------------------------------------------------
-- release_expired_holds: optional tidy-up (reads already treat expired holds as open).
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION release_expired_holds()
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  UPDATE slots
     SET status = 'open', held_by = NULL, held_until = NULL, updated_at = now()
   WHERE status = 'held' AND held_until < now();
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END;
$$;

-- ---------------------------------------------------------------------------------------------
-- simulate_external_booking: demo helper for "someone booked this dietitian on another platform".
-- Returns the slot's previous status (NULL if no such slot). If an unconfirmed hold is displaced,
-- the audit log records which lead lost it so the agent can re-offer. If the slot was ALREADY booked
-- here, it is flagged as a real double booking for a human and left unchanged.
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION simulate_external_booking(p_slot_id bigint)
RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
  v_prev   text;
  v_holder text;
BEGIN
  SELECT status, held_by INTO v_prev, v_holder FROM slots WHERE id = p_slot_id FOR UPDATE;
  IF v_prev IS NULL THEN
    RETURN NULL;
  ELSIF v_prev IN ('open', 'held') THEN
    UPDATE slots
       SET status = 'blocked_external', held_by = NULL, held_until = NULL, updated_at = now()
     WHERE id = p_slot_id;
    INSERT INTO audit_log (actor, action, detail)
    VALUES ('external', 'external_booking',
            jsonb_build_object('slot_id', p_slot_id, 'previous_status', v_prev, 'displaced_lead', v_holder));
  ELSIF v_prev = 'booked' THEN
    INSERT INTO audit_log (actor, action, detail)
    VALUES ('external', 'double_booking_needs_human', jsonb_build_object('slot_id', p_slot_id));
  END IF;
  RETURN v_prev;
END;
$$;
