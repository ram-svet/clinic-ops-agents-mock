-- Stage 1 schema. MOCK clinic, SYNTHETIC data only. Not Health Loft's real system.
--
-- Design notes
--  * Availability is derived from the slots table. There is no stored "capacity" counter that
--    could drift out of sync (an improvement over the first draft of this demo).
--  * All times are timestamptz (UTC). Convert for display in the agent layer.
--  * messages.content stores raw conversation text. That is only acceptable because every
--    patient here is simulated. In any real deployment this must be redacted/encrypted and
--    covered by the right agreements (HIPAA BAAs).

CREATE TABLE dietitians (
  id               text PRIMARY KEY,
  name             text NOT NULL,
  states           text[] NOT NULL,            -- licensed states
  specialties      text[] NOT NULL,
  payers           text[] NOT NULL,            -- insurers they are credentialed with
  accepts_peds     boolean NOT NULL DEFAULT false,
  ed_certified     boolean NOT NULL DEFAULT false,
  employment       text NOT NULL CHECK (employment IN ('employee', 'per_diem')),
  availability_pct integer NOT NULL CHECK (availability_pct BETWEEN 0 AND 100)  -- seed only
);

CREATE TABLE slots (
  id            bigserial PRIMARY KEY,
  dietitian_id  text NOT NULL REFERENCES dietitians(id),
  starts_at     timestamptz NOT NULL,
  ends_at       timestamptz NOT NULL,
  status        text NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'held', 'booked', 'blocked_external')),
  held_by       text,                          -- lead_ref holding the slot
  held_until    timestamptz,
  booked_by     text,                          -- lead_ref that booked it
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (dietitian_id, starts_at),
  CHECK (ends_at > starts_at),
  CHECK ((status = 'held')   = (held_by IS NOT NULL AND held_until IS NOT NULL)),
  CHECK ((status = 'booked') = (booked_by IS NOT NULL))
);
CREATE INDEX slots_open_idx ON slots (starts_at) WHERE status IN ('open', 'held');

-- Organisations that refer patients (all names in the seed are fictional).
CREATE TABLE partners (
  id    serial PRIMARY KEY,
  name  text NOT NULL UNIQUE,
  type  text NOT NULL CHECK (type IN ('employer', 'healthcare_org', 'fitness_group'))
);

CREATE TABLE leads (
  lead_ref          text PRIMARY KEY,
  created_at        timestamptz NOT NULL DEFAULT now(),
  source            text NOT NULL DEFAULT 'website'
                    CHECK (source IN ('website', 'doctor_referral', 'employer_partner', 'fitness_group', 'other')),
  partner_id        integer REFERENCES partners(id),
  state             text,
  age_group         text CHECK (age_group IN ('child', 'teen', 'adult', 'older_adult')),
  payer             text,
  plan_type         text,
  conditions        text[] NOT NULL DEFAULT '{}',
  status            text NOT NULL DEFAULT 'new'
                    CHECK (status IN ('new', 'in_conversation', 'matched', 'booked', 'ineligible', 'escalated', 'abandoned')),
  escalation_reason text,
  first_response_at timestamptz,
  booked_at         timestamptz,
  dietitian_id      text REFERENCES dietitians(id),
  slot_id           bigint REFERENCES slots(id)
);
CREATE INDEX leads_source_idx ON leads (source, status);

CREATE TABLE conversations (
  id          bigserial PRIMARY KEY,
  lead_ref    text NOT NULL REFERENCES leads(lead_ref),
  channel     text NOT NULL DEFAULT 'chat',
  started_at  timestamptz NOT NULL DEFAULT now(),
  ended_at    timestamptz,
  outcome     text,
  turn_count  integer NOT NULL DEFAULT 0
);

CREATE TABLE messages (
  id               bigserial PRIMARY KEY,
  conversation_id  bigint NOT NULL REFERENCES conversations(id),
  created_at       timestamptz NOT NULL DEFAULT now(),
  role             text NOT NULL CHECK (role IN ('patient', 'agent', 'tool', 'system')),
  content          text,
  tool_name        text,
  tool_args        jsonb,
  tool_result      jsonb
);

-- Every automated action is recorded here so a human can audit what the agent did.
CREATE TABLE audit_log (
  id      bigserial PRIMARY KEY,
  at      timestamptz NOT NULL DEFAULT now(),
  actor   text NOT NULL,
  action  text NOT NULL,
  detail  jsonb NOT NULL DEFAULT '{}'
);
