-- Database tests for stage 1. Run AFTER `docker compose up` (see README).
-- Everything happens inside a transaction that is rolled back, so your data is left untouched.
-- Any failure raises an exception that names the broken rule; success prints ALL TESTS PASSED.
\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
  s1 bigint; s2 bigint; s3 bigint;
  prev text;
  r record;
  n integer;
BEGIN
  INSERT INTO leads (lead_ref, source) VALUES ('T1', 'website'), ('T2', 'website');

  -- Use RD001's three earliest slots (RD001 is licensed in CA, takes Aetna, kids and eating disorders).
  SELECT id INTO s1 FROM slots WHERE dietitian_id = 'RD001' AND status = 'open' ORDER BY starts_at LIMIT 1 OFFSET 0;
  SELECT id INTO s2 FROM slots WHERE dietitian_id = 'RD001' AND status = 'open' ORDER BY starts_at LIMIT 1 OFFSET 1;
  SELECT id INTO s3 FROM slots WHERE dietitian_id = 'RD001' AND status = 'open' ORDER BY starts_at LIMIT 1 OFFSET 2;
  IF s1 IS NULL OR s2 IS NULL OR s3 IS NULL THEN RAISE EXCEPTION 'SETUP: RD001 has fewer than 3 open slots (is the seed loaded?)'; END IF;

  -- 0. sanity: the earliest slot is offered before anyone touches it
  IF NOT EXISTS (SELECT 1 FROM find_slots('CA', 'Aetna', '{}', 'adult', 100) WHERE slot_id = s1) THEN
    RAISE EXCEPTION 'FAIL 0: find_slots should offer RD001''s earliest open slot';
  END IF;

  -- 1. only one lead can hold a slot
  IF NOT hold_slot(s1, 'T1') THEN RAISE EXCEPTION 'FAIL 1a: first hold should succeed'; END IF;
  IF hold_slot(s1, 'T2') THEN RAISE EXCEPTION 'FAIL 1b: second lead must NOT be able to hold a held slot'; END IF;

  -- 2. only the holder can confirm; booking is final
  IF confirm_slot(s1, 'T2') THEN RAISE EXCEPTION 'FAIL 2a: non-holder confirmed a slot'; END IF;
  IF NOT confirm_slot(s1, 'T1') THEN RAISE EXCEPTION 'FAIL 2b: holder could not confirm'; END IF;
  IF (SELECT status FROM slots WHERE id = s1) <> 'booked' THEN RAISE EXCEPTION 'FAIL 2c: slot not marked booked'; END IF;
  IF (SELECT status FROM leads WHERE lead_ref = 'T1') <> 'booked' THEN RAISE EXCEPTION 'FAIL 2d: lead not marked booked'; END IF;
  IF hold_slot(s1, 'T2') THEN RAISE EXCEPTION 'FAIL 2e: a booked slot was held again'; END IF;
  IF EXISTS (SELECT 1 FROM find_slots('CA', 'Aetna', '{}', 'adult', 100) WHERE slot_id = s1) THEN
    RAISE EXCEPTION 'FAIL 2f: find_slots offered a booked slot';
  END IF;

  -- 3. an expired hold can be taken by someone else, and the old holder can no longer confirm
  IF NOT hold_slot(s2, 'T1') THEN RAISE EXCEPTION 'FAIL 3a: hold failed'; END IF;
  UPDATE slots SET held_until = now() - interval '1 minute' WHERE id = s2;
  IF NOT hold_slot(s2, 'T2') THEN RAISE EXCEPTION 'FAIL 3b: expired hold could not be taken over'; END IF;
  IF confirm_slot(s2, 'T1') THEN RAISE EXCEPTION 'FAIL 3c: previous holder confirmed after losing the slot'; END IF;
  IF NOT confirm_slot(s2, 'T2') THEN RAISE EXCEPTION 'FAIL 3d: new holder could not confirm'; END IF;

  -- 4. an outside booking displaces a live hold; the displaced lead cannot confirm and is logged
  IF NOT hold_slot(s3, 'T1') THEN RAISE EXCEPTION 'FAIL 4a: hold failed'; END IF;
  prev := simulate_external_booking(s3);
  IF prev IS DISTINCT FROM 'held' THEN RAISE EXCEPTION 'FAIL 4b: expected previous status held, got %', prev; END IF;
  IF confirm_slot(s3, 'T1') THEN RAISE EXCEPTION 'FAIL 4c: confirmed a slot that was booked elsewhere'; END IF;
  SELECT count(*) INTO n FROM audit_log WHERE action = 'external_booking' AND detail->>'displaced_lead' = 'T1';
  IF n <> 1 THEN RAISE EXCEPTION 'FAIL 4d: displaced lead not recorded in audit log'; END IF;

  -- 5. eligibility rules are enforced in SQL
  SELECT count(*) INTO n FROM find_slots('CA', 'Aetna', '{}', 'child', 100);
  IF n = 0 THEN RAISE EXCEPTION 'FAIL 5a: expected at least one pediatric option in CA/Aetna'; END IF;
  FOR r IN SELECT * FROM find_slots('CA', 'Aetna', '{}', 'child', 100) LOOP
    IF NOT (SELECT accepts_peds FROM dietitians WHERE id = r.dietitian_id) THEN
      RAISE EXCEPTION 'FAIL 5b: % does not accept children but was offered', r.dietitian_id;
    END IF;
  END LOOP;

  SELECT count(*) INTO n FROM find_slots('IL', 'Cigna', '{eating_disorder}', 'adult', 100);
  IF n = 0 THEN RAISE EXCEPTION 'FAIL 5c: expected at least one eating-disorder option in IL/Cigna'; END IF;
  FOR r IN SELECT * FROM find_slots('IL', 'Cigna', '{eating_disorder}', 'adult', 100) LOOP
    IF NOT (SELECT ed_certified FROM dietitians WHERE id = r.dietitian_id) THEN
      RAISE EXCEPTION 'FAIL 5d: % is not ED-certified but was offered', r.dietitian_id;
    END IF;
  END LOOP;

  IF EXISTS (SELECT 1 FROM find_slots('WY', 'Aetna', '{}', 'adult', 100)) THEN
    RAISE EXCEPTION 'FAIL 5e: no dietitian is licensed in WY but one was offered';
  END IF;
  IF EXISTS (SELECT 1 FROM find_slots('CA', 'Lakeside Mutual', '{}', 'adult', 100)) THEN
    RAISE EXCEPTION 'FAIL 5f: an unaccepted insurer returned results';
  END IF;

  -- 6. best specialty match is ranked first
  SELECT * INTO r FROM find_slots('CA', 'Aetna', '{eating_disorder,gi_gut}', 'adult', 100) LIMIT 1;
  IF r.specialty_match < (SELECT max(specialty_match) FROM find_slots('CA', 'Aetna', '{eating_disorder,gi_gut}', 'adult', 100)) THEN
    RAISE EXCEPTION 'FAIL 6: results are not ordered by specialty match';
  END IF;

  RAISE NOTICE 'ALL TESTS PASSED';
END;
$$;

ROLLBACK;
