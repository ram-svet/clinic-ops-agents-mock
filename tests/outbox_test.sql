-- Outbox test. Runs in a transaction that is rolled back, so nothing is kept.
--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /tests/outbox_test.sql
BEGIN;
DO $$
DECLARE
  v_slot bigint; v_diet text; n integer; r record;
BEGIN
  SELECT id, dietitian_id INTO v_slot, v_diet FROM slots WHERE status = 'open' ORDER BY id LIMIT 1;
  INSERT INTO leads (lead_ref, status, dietitian_id, slot_id) VALUES ('outbox-test-1', 'booked', v_diet, v_slot);
  INSERT INTO lead_contacts (lead_ref, first_name, email, consent_text) VALUES ('outbox-test-1', 'Test', 'test.person@example.com', 'test');

  -- 1. a booking audit row queues exactly one 'booked' email, even if the audit row is written twice
  INSERT INTO audit_log (actor, action, detail) VALUES ('agent', 'slot_booked', jsonb_build_object('lead_ref', 'outbox-test-1'));
  INSERT INTO audit_log (actor, action, detail) VALUES ('agent', 'slot_booked', jsonb_build_object('lead_ref', 'outbox-test-1'));
  SELECT count(*) INTO n FROM email_outbox WHERE lead_ref = 'outbox-test-1' AND kind = 'booked';
  IF n <> 1 THEN RAISE EXCEPTION 'FAIL 1: expected one booked email, got %', n; END IF;
  RAISE NOTICE 'ok 1: one booked email queued';

  -- 2. claim returns the right details and no health data
  SELECT * INTO r FROM claim_emails(10) WHERE email = 'test.person@example.com';
  IF r.kind <> 'booked' OR r.dietitian_name IS NULL OR r.starts_at_utc IS NULL THEN RAISE EXCEPTION 'FAIL 2: bad claim row'; END IF;
  RAISE NOTICE 'ok 2: claimed with dietitian and time';

  -- 3. a second claim straight away returns nothing (no double send)
  SELECT count(*) INTO n FROM claim_emails(10) WHERE email = 'test.person@example.com';
  IF n <> 0 THEN RAISE EXCEPTION 'FAIL 3: email claimed twice'; END IF;
  RAISE NOTICE 'ok 3: not claimed twice';

  -- 4. marking sent works once, and a cancel queues its own email
  IF NOT mark_email_sent(r.id) THEN RAISE EXCEPTION 'FAIL 4a'; END IF;
  IF mark_email_sent(r.id) THEN RAISE EXCEPTION 'FAIL 4b: marked sent twice'; END IF;
  INSERT INTO audit_log (actor, action, detail) VALUES ('agent', 'booking_cancelled', jsonb_build_object('lead_ref', 'outbox-test-1'));
  SELECT count(*) INTO n FROM claim_emails(10) WHERE email = 'test.person@example.com' AND kind = 'cancelled';
  IF n <> 1 THEN RAISE EXCEPTION 'FAIL 4c: cancel email missing'; END IF;
  RAISE NOTICE 'ok 4: sent once, cancel email queued';

  -- 5. the audit log never contains the email address
  SELECT count(*) INTO n FROM audit_log WHERE detail::text ILIKE '%test.person@example.com%';
  IF n <> 0 THEN RAISE EXCEPTION 'FAIL 5: email found in audit log'; END IF;
  RAISE NOTICE 'ok 5: no email in audit log';
END $$;
ROLLBACK;
SELECT 'OUTBOX TESTS PASSED (all rolled back)' AS result;
