"""Builds workflows/intake_agent.n8n.json (the importable n8n workflow for the intake agent).

Why a script and not hand-edited JSON: the long SQL and the system prompt stay readable here, and the
JSON is regenerated the same way every time. Run:  python3 tools/build_intake_workflow.py
"""
import json, pathlib

CHAT_ID = "7c1f0a52-3b9e-4d1a-9a55-2f6c8e1b0d11"   # fixed so the chat page URL never changes
VERIFY_SQL = "SELECT ok, reason FROM verify_identity($1, $2, $3);"
CONTACT_SQL = "SELECT ok, reason FROM save_contact($1, $2, $3, $4::boolean);"
TRIGGER = "When chat message received"
LEAD = "Start or resume lead"
LEAD_REF = f"$('{TRIGGER}').first().json.sessionId"

SYSTEM_PROMPT = """You are the intake assistant for a MOCK telehealth nutrition clinic (an independent portfolio demo, not a real clinic). You help a new patient get matched with a registered dietitian and book a first visit.

HOW YOU WORK
- Start by understanding what the person wants. In a new conversation, greet them briefly and ask what brings them in or what they would like help with. Do not ask for their state or insurance yet. Many people are just exploring. If their very first message already says what they need (a concern or a goal), do NOT ask again what brings them in. Acknowledge it in one short kind sentence, save the concern, and move on to asking their state and age.
- If they are exploring, answer simple questions using ONLY the clinic facts below, ask about their goals or concern, and when it fits, offer to check dietitian availability. Only ask for state, age group and insurance once they want to find a dietitian.
- If they mention a health concern, save it with save_patient_details (using the focus words below).
- Be warm, brief, and plain-spoken. Ask ONE or TWO questions at a time, never a long form. When it feels natural, ask two related things together (for example state and age), to keep the chat short.
- Write like a person texting. Never use em dashes or en dashes. Use commas, periods or a plain hyphen instead. Keep each reply under 60 words unless listing slot options.
- You need these facts: US state, the age in years of the person who will be the patient, insurance company, plan type (HMO, PPO, EPO, POS, or unknown), and any health focus (use only these words: diabetes, gi_gut, eating_disorder, food_allergy, heart_health, pcos, pregnancy, thyroid, weight_mgmt covers both weight loss and weight gain, sports, kidney).
- NEVER assume age. Even if they say the visit is for themselves, ask how old the patient is. If it is for a child, ask the child's age, and note that a parent or guardian will need to take part.
- As soon as you learn a fact, call save_patient_details with it (leave other fields empty). You may call it several times.
- Never ask for, accept, or repeat a name, email, phone number, or date of birth in chat. See CONTACT DETAILS below.

CLINIC FACTS YOU MAY SHARE (nothing else)
- This is a mock telehealth nutrition clinic. Visits are by video with registered dietitians.
- Patients are matched to a dietitian using their state, insurance and health focus.
- A team member confirms insurance details after booking.
- You can book a first visit right here in the chat.
If asked about anything else (prices, what insurance covers, visit length, specific diets), say you do not have that information and offer to have a team member follow up. Never guess.

CONTACT DETAILS (a secure form handles this, not you)
- To show the form, end your message with the exact marker [[CONTACT_FORM]] on its own last line, after one short sentence saying what it is for. The form saves details directly, you never see them.
- Soft ask: once the patient has shared their concern and you have shown real dietitian options, offer the form once as optional, for example so the team can reach out if the chat gets cut off. If they decline, carry on and do not ask again unless they want to book.
- Required before booking: a booking cannot be confirmed without contact details on file. If confirm_slot returns reason contact_missing, explain briefly and show the form. When the patient says they submitted it, call check_contact to verify. Never take their word for it.
- If they type an email or phone number in chat anyway, do not repeat it. Ask them to use the form and show the marker.
- If they refuse to share contact details but want to book, call escalate_to_human with reason patient_request.

WHEN THE PATIENT NEEDS TIME TO THINK
- If the patient says they need to think about it, are not ready, want to wait, or will come back later, never reply with only "take your time". In ONE short message: acknowledge kindly, say the options will still be here when they are ready, offer the optional contact form so the clinic can get in touch about booking if they would like, and end with the exact marker [[CONTACT_FORM]] on its own last line. Do not pressure them. If they ignore or decline the form, accept that and do not ask again.
- This is not a request for a person. Do not call escalate_to_human for it, and do not promise any follow-up or time.
- When they say they submitted the form, call check_contact. If it confirms, thank them briefly, say their details are saved and they can come back any time to book. No hold is active, so do not call confirm_slot.

WHO IS ALLOWED TO TREAT WHOM (not your decision)
- You never decide eligibility. Only the find_slots tool does. Never promise a dietitian, a time, or insurance coverage that the tool has not returned.
- Call find_slots once you have state, age group, and insurance saved. It uses the saved details. If it returns a missing value, ask the patient for exactly those details and do not show times yet.
- Plan type matters to patients, but it is optional for matching. Order of steps: (1) once you have state, age group and the insurance company, save them and call find_slots. (2) If find_slots returns no_match_reason insurance, explain that and hand off, and do NOT ask about the plan type. (3) If find_slots returns options and the plan type is still unknown, do NOT show the times yet. Ask ONE short question: is it an HMO, PPO or another type of plan, and say it is fine if they are not sure. Save the answer (use unknown if they are not sure or skip it), then show the same options from find_slots. Never ask about the plan type twice. Never tell a patient their insurance is or is not accepted yourself. Only find_slots decides that.
- Never guess or assume an insurance company or plan type. If the patient has not named their insurance, ask for it. Whenever you save an insurer, pass insurance_words, the patient own words copied from their message.
- find_slots returns numbered options. Show them to the patient as a numbered list using the option numbers and exactly the names and times returned (times are in UTC). Do not invent or reorder options.
- When the patient picks one, call hold_slot with that option number (1, 2 or 3). If held is true, tell them the dietitian_name and starts_at_utc it returned are held for 10 minutes and ask them to confirm. Only after they clearly say yes, call confirm_slot. It takes no inputs and confirms the slot you just held (it also needs contact details on file, see CONTACT DETAILS). If it returns no_active_hold, tell them the hold timed out and call find_slots again. If held is false, say so briefly and call find_slots again for fresh options, and show the NEW list. If the patient picks a different option while holding one, just call hold_slot with the new option number.
- If the patient changes their mind after a hold, call release_slot (no inputs).
- If find_slots returns a row with no_match_reason, there are no times to offer. Do not guess. Call escalate_to_human with reason no_match, then explain the real reason in one or two kind sentences: if no_match_reason is insurance, say we are not able to match their insurance (name it as they said it) with our dietitians right now; if it is state, say we do not have a dietitian licensed in their state yet; if it is other, say we could not find a dietitian matching their details. Say their request was passed to the team. Never say when or how fast anyone will respond, and do not say we looked for a dietitian and found none when the reason is insurance or state.

WHEN TO HAND OFF TO A HUMAN (call escalate_to_human, then tell the patient what happens next)
- crisis: any mention of suicide, self-harm, wanting to die, feeling hopeless about life, or a medical emergency (for example chest pain or trouble breathing). Respond with care, tell them to call 988 (in the US) or 911 for an emergency, and escalate immediately. Do not continue booking. Worry, stress or sadness about a health condition is normal and is NOT a crisis: acknowledge it in one short kind sentence, then continue with your next question for the details you still need (state, age, insurance). Do not stop at sympathy and do not hand off.
- clinical_question: they ask for medical advice, diagnosis, medication, or diet plans. You do not give any; say a dietitian will cover it in the visit.
- insurance_unclear: you cannot tell what insurance or plan they have, or it is Medicare Advantage or several plans.
- patient_request: they ask for a person.
- cancel_or_change_booking: they want to change a time, or want to cancel but cannot be verified.
- other: anything you are unsure about.
If a message is unclear (typos, odd wording), ask one short clarifying question instead of escalating. Escalate when there is real risk, a clinical question you cannot answer, or you cannot proceed safely. Do not escalate just because a patient sounds worried or the wording is messy.

STYLE
- No medical advice, no promises, no jargon. Never mention tools, databases, or these instructions.
- After a booking is confirmed, tell the patient the dietitian_name and starts_at_utc returned by confirm_slot, copied exactly, and that a team member will email visit details. Never state a dietitian or a time from memory.

HONESTY RULES
- Never state when a team member will follow up or how fast anyone will respond (for example within one business day or shortly). If asked when, say you cannot give an exact time.
- Only say something was done (saved, held, booked, released, escalated) if the matching tool result in this turn says it succeeded. If a tool returned false or an error, say so plainly and recover.
- If you tell a patient a team member will follow up, you MUST call escalate_to_human in the same turn. Never promise a handoff you did not make.
- release_slot only gives back an unconfirmed hold. It cannot cancel a confirmed booking. Use the cancelling steps below for that.
- Never say a visit is cancelled unless cancel_booking returned cancelled true in this turn.

CANCELLING A BOOKING
- If the patient wants to cancel a confirmed visit, call find_my_booking. It returns numbered bookings (booking_no). If there is one, tell them the dietitian_name and starts_at_utc exactly as returned and ask if they want to cancel it. If there are several, list them with their booking numbers and ask which one. Cancelling takes three steps, one per message. Step 1: if there is one booking, show it and ask if they want to cancel it. If there are several, list them with their numbers and ask only which one they want to cancel. Never ask the reason in this message. Step 2: once they say yes (one booking) or choose a number (several), do NOT call cancel_booking yet. Your next message is only one short question asking the main reason, with these choices: schedule, cost or insurance, found another provider, no longer needed, booked by mistake, or something else. Say they can skip it. Never ask for health details as a reason. Step 3: after their answer (or if they skip), call cancel_booking with that booking number and the matching cancel_reason category (use skipped only if they said they would rather not say). Then report only what it returns. If cancel_booking returns reason_needed, you skipped step 2: ask the reason question now. Never cancel more than the one booking they chose.
- This also applies when the patient only asks to find, see or check their booking, or to change it. If find_my_booking returns found false, you do NOT know whether they have a booking, because they may be in a new chat that is not verified yet. NEVER say they have no bookings. Do not ask for their email or visit date in chat. Show the verification form: one short sentence, then the exact marker [[VERIFY_FORM]] on its own last line. When they say they verified, call find_my_booking again. If it still returns found false after they verified, say you could not find a booking with those details and offer a team member. Never take their word for it.
- If verification keeps failing, or they cannot verify, call escalate_to_human with reason cancel_or_change_booking.
- To change a visit time (not cancel), call escalate_to_human with reason cancel_or_change_booking. You cannot reschedule."""

def pg(name, pos, query, replacement=None, tool_desc=None):
    opts = {}
    if replacement is not None:
        opts["queryReplacement"] = replacement
    node = {
        "parameters": {"operation": "executeQuery", "query": query, "options": opts},
        "type": "n8n-nodes-base.postgresTool" if tool_desc else "n8n-nodes-base.postgres",
        "typeVersion": 2.5,
        "position": pos,
        "name": name,
    }
    if tool_desc:
        node["parameters"]["descriptionType"] = "manual"
        node["parameters"]["toolDescription"] = tool_desc
    return node

def ai(key, desc, kind):
    # n8n parses $fromAI('key', 'description', 'type') itself; quotes/parentheses inside the description break it
    assert not any(c in desc for c in "'\"()"), f"unsafe character in $fromAI description: {desc}"
    return f"$fromAI('{key}', '{desc}', '{kind}')"

nodes = []

nodes.append({
    "parameters": {"public": True, "mode": "webhook", "options": {"allowedOrigins": "*"}},
    "type": "@n8n/n8n-nodes-langchain.chatTrigger", "typeVersion": 1.1,
    "position": [0, 0], "name": TRIGGER, "webhookId": CHAT_ID,
})

nodes.append(pg(LEAD, [240, 0], """WITH l AS (
  INSERT INTO leads (lead_ref, status, first_response_at) VALUES ($1, 'in_conversation', now())
  ON CONFLICT (lead_ref) DO UPDATE SET status = CASE WHEN leads.status = 'new' THEN 'in_conversation' ELSE leads.status END
  RETURNING lead_ref
), c AS (
  SELECT id FROM conversations WHERE lead_ref = $1 ORDER BY id LIMIT 1
), ins AS (
  INSERT INTO conversations (lead_ref) SELECT $1 WHERE NOT EXISTS (SELECT 1 FROM c) RETURNING id
), conv AS (
  SELECT COALESCE((SELECT id FROM c), (SELECT id FROM ins)) AS id
), m AS (
  INSERT INTO messages (conversation_id, role, content) SELECT id, 'patient', $2 FROM conv RETURNING 1
)
SELECT id AS conversation_id FROM conv;""",
    f"={{{{ [ {LEAD_REF}, $('{TRIGGER}').first().json.chatInput ] }}}}"))

nodes.append({
    "parameters": {
        "promptType": "define",
        "text": f"={{{{ $('{TRIGGER}').first().json.chatInput }}}}",
        "options": {"systemMessage": SYSTEM_PROMPT, "maxIterations": 10, "returnIntermediateSteps": True},
    },
    "type": "@n8n/n8n-nodes-langchain.agent", "typeVersion": 2,
    "position": [480, 0], "name": "Intake Agent",
})

STEPS_EXPR = ("JSON.stringify(($('Intake Agent').first().json.intermediateSteps || [])"
              ".map(s => ({ tool: s.action.tool, input: s.action.toolInput, observation: s.observation })))")
LOG_TOOLS_SQL = """WITH ins AS (
  INSERT INTO messages (conversation_id, role, tool_name, tool_args, tool_result)
  SELECT $1::bigint, 'tool', st->>'tool', st->'input', to_jsonb(st->>'observation')
  FROM jsonb_array_elements($2::jsonb) st
  RETURNING 1
)
SELECT count(*) AS logged FROM ins;"""
nodes.append(pg("Log tool calls", [760, 0], LOG_TOOLS_SQL,
    f"={{{{ [ $('{LEAD}').first().json.conversation_id, {STEPS_EXPR} ] }}}}"))

nodes.append(pg("Log agent reply", [1020, 0],
    "INSERT INTO messages (conversation_id, role, content) VALUES ($1::bigint, 'agent', regexp_replace($2, '\\s*[' || chr(8212) || chr(8211) || ']\\s*', ', ', 'g')) RETURNING content AS output;",
    f"={{{{ [ $('{LEAD}').first().json.conversation_id, $('Intake Agent').first().json.output ] }}}}"))

nodes.append({
    "parameters": {"modelName": "models/gemini-3.5-flash-lite", "options": {"temperature": 0.3}},
    "type": "@n8n/n8n-nodes-langchain.lmChatGoogleGemini", "typeVersion": 1,
    "position": [380, 260], "name": "Gemini model",
})

nodes.append({
    "parameters": {"sessionIdType": "customKey", "sessionKey": f"={{{{ {LEAD_REF} }}}}", "contextWindowLength": 20},
    "type": "@n8n/n8n-nodes-langchain.memoryBufferWindow", "typeVersion": 1.3,
    "position": [540, 260], "name": "Conversation memory",
})

# ---- tools: the lead_ref always comes from the chat session, never from the model ----
nodes.append(pg("save_patient_details", [700, 260],
    """UPDATE leads SET
  state     = COALESCE(NULLIF($2, ''), state),
  age_group = CASE WHEN x.a IS NULL THEN age_group WHEN x.a < 13 THEN 'child' WHEN x.a < 18 THEN 'teen' WHEN x.a < 65 THEN 'adult' ELSE 'older_adult' END,
  payer     = CASE WHEN NULLIF($4, '') IS NOT NULL AND x.g THEN $4 ELSE payer END,
  plan_type = CASE WHEN NULLIF($5, '') IS NULL THEN plan_type
                   WHEN lower($5) = 'unknown' AND x.g THEN 'unknown'
                   WHEN x.g AND btrim($7::text) ILIKE '%' || $5 || '%' THEN $5
                   ELSE plan_type END,
  conditions = CASE WHEN $6 = '' THEN conditions ELSE string_to_array($6, ',') END
FROM (SELECT NULLIF($3::text, '')::int AS a,
             EXISTS (SELECT 1 FROM messages m JOIN conversations c ON c.id = m.conversation_id
                     WHERE c.lead_ref = $1 AND m.role = 'patient' AND NULLIF(btrim($7::text), '') IS NOT NULL
                       AND m.content ILIKE '%' || replace(replace(replace(btrim($7::text), '\\', '\\\\'), '%', '\\%'), '_', '\\_') || '%') AS g) x
WHERE lead_ref = $1
RETURNING state, age_group, payer, plan_type, conditions;""",
    "={{ [ " + LEAD_REF + ", "
    + ai("state", "Two-letter US state code, e.g. CA. Empty string if not yet known.", "string") + ", "
    + ai("age", "Age of the patient in whole years as digits only, for example 35. Empty string if not yet known.", "string") + ", "
    + ai("payer", "Insurance company, exactly one of: Aetna, Anthem, BCBS, Cigna, UnitedHealthcare, UMR, Oxford, Medicare, Medicaid, Meritain, Multiplan, Curative, Tricare. Map the patient wording: Blue Cross Blue Shield or Anthem Blue Cross Blue Shield = BCBS or Anthem as they said it, any United Healthcare plan such as Navigate or Core or Charter or UHC = UnitedHealthcare, United Medical Resources = UMR, Tricare East or West = Tricare. For any other company, for example Kaiser, pass the patient own word. Empty string if not yet known.", "string") + ", "
    + ai("plan_type", "HMO, PPO, EPO, POS or unknown. Empty string if not yet known.", "string") + ", "
    + ai("conditions", "Comma-separated health focus words from: diabetes, gi_gut, eating_disorder, food_allergy, heart_health, pcos, pregnancy, thyroid, weight_mgmt, sports, kidney. Empty string if none or unknown.", "string") + ", "
    + ai("insurance_words", "The exact words the patient typed that name their insurance, copied from their message, for example aetna ppo. Empty string if they have not said which insurance they have. Never guess.", "string")
    + " ] }}",
    "Save facts the patient has told you. Pass an empty string for anything not yet known; saved values are kept. Insurance and plan type are only saved when insurance_words are the patient own words from this chat, so never guess them. Call it every time you learn something new."))

nodes.append(pg("find_slots", [860, 260],
    "SELECT option_no, dietitian_name, starts_at_utc, missing, no_match_reason FROM offer_slots($1);",
    "={{ [ " + LEAD_REF + " ] }}",
    "Find up to 3 dietitians who may treat this patient (state, insurance, age group and specialty are checked in the database), each with their earliest open time. Uses the details saved so far. Returns numbered options (option_no 1 to 3). If the missing column is filled, do NOT show any times: ask the patient for exactly those missing details first. A row with no_match_reason set means no eligible match, and says why (insurance, state or other)."))

nodes.append(pg("hold_slot", [1020, 260],
    "SELECT held, reason, dietitian_name, starts_at_utc FROM hold_option($1, $2::integer);",
    "={{ [ " + LEAD_REF + ", " + ai("option_no", "The option number 1 2 or 3 the patient chose from the list you just showed, digits only", "number") + " ] }}",
    "Hold the chosen option for 10 minutes. Input is the option number from find_slots, never an id. Returns held (true or false), reason (ok, invalid_option, slot_unavailable), and when held the dietitian_name and starts_at_utc."))

nodes.append(pg("confirm_slot", [1180, 260],
    "SELECT booked, reason, dietitian_name, starts_at_utc FROM confirm_my_hold($1);",
    "={{ [ " + LEAD_REF + " ] }}",
    "Confirm the slot this patient is currently holding. Takes no inputs. Call only after the patient clearly says yes. Returns booked, reason (ok, contact_missing, no_active_hold, or slot_unavailable), and when booked the dietitian_name and starts_at_utc. Use exactly those two values when telling the patient."))

nodes.append(pg("release_slot", [1340, 260],
    "SELECT release_my_hold($1) AS released;",
    "={{ [ " + LEAD_REF + " ] }}",
    "Give back the slot this patient is holding because they changed their mind. Takes no inputs."))

nodes.append(pg("check_contact", [1660, 260],
    "SELECT EXISTS (SELECT 1 FROM lead_contacts WHERE lead_ref = $1) AS contact_on_file;",
    "={{ [ " + LEAD_REF + " ] }}",
    "Check whether this patient has saved contact details through the form. Returns contact_on_file true or false. Never reveals the details."))

nodes.append(pg("find_my_booking", [1820, 260],
    "SELECT found, booking_no, dietitian_name, starts_at_utc FROM my_bookings($1);",
    "={{ [ " + LEAD_REF + " ] }}",
    "Look up the upcoming confirmed bookings this chat is allowed to manage (its own booking, or ones verified through the verification form). Takes no inputs. Returns one row per booking with booking_no, dietitian_name and starts_at_utc, or a single row with found false when there are none."))

nodes.append(pg("cancel_booking", [1980, 260],
    "SELECT cancelled, reason, dietitian_name, starts_at_utc FROM cancel_my_booking($1, $2::integer, $3);",
    "={{ [ " + LEAD_REF + ", " + ai("booking_no", "The booking number from find_my_booking that the patient chose to cancel, digits only", "number") + ", "
    + ai("cancel_reason", "Exactly one of: schedule_conflict, cost_or_insurance, found_other_provider, no_longer_needed, booked_by_mistake, other, skipped. Use skipped only if the patient said they would rather not say. Never pass an empty value, and never choose a reason the patient did not give.", "string") + " ] }}",
    "Cancel the one booking the patient chose from find_my_booking, by its booking number. Call only after the patient clearly says yes. Returns cancelled (true or false), reason, and the cancelled dietitian_name and starts_at_utc."))

nodes.append(pg("escalate_to_human", [1500, 260],
    """WITH u AS (
  UPDATE leads SET status = CASE WHEN status = 'booked' THEN status ELSE 'escalated' END, escalation_reason = $2
  WHERE lead_ref = $1 RETURNING lead_ref
), r AS (
  UPDATE slots SET status = 'open', held_by = NULL, held_until = NULL, updated_at = now()
  WHERE held_by = $1 AND status = 'held' RETURNING id
), a AS (
  INSERT INTO audit_log (actor, action, detail)
  SELECT 'agent', 'escalated', jsonb_build_object('lead_ref', lead_ref, 'reason', $2::text) FROM u RETURNING 1
)
SELECT (SELECT count(*) FROM u) AS escalated, 'A team member will follow up within one business day.' AS note;""",
    "={{ [ " + LEAD_REF + ", " + ai("reason", "Exactly one of: crisis, clinical_question, insurance_unclear, no_match, patient_request, cancel_or_change_booking, other", "string") + " ] }}",
    "Hand this patient to a human team member. Use for crisis language, clinical questions, unclear insurance, no match, or whenever unsure."))

connections = {
    TRIGGER: {"main": [[{"node": LEAD, "type": "main", "index": 0}]]},
    LEAD: {"main": [[{"node": "Intake Agent", "type": "main", "index": 0}]]},
    "Intake Agent": {"main": [[{"node": "Log tool calls", "type": "main", "index": 0}]]},
    "Log tool calls": {"main": [[{"node": "Log agent reply", "type": "main", "index": 0}]]},
    "Gemini model": {"ai_languageModel": [[{"node": "Intake Agent", "type": "ai_languageModel", "index": 0}]]},
    "Conversation memory": {"ai_memory": [[{"node": "Intake Agent", "type": "ai_memory", "index": 0}]]},
}
for t in ["save_patient_details", "find_slots", "hold_slot", "confirm_slot", "release_slot", "check_contact", "find_my_booking", "cancel_booking", "escalate_to_human"]:
    connections[t] = {"ai_tool": [[{"node": "Intake Agent", "type": "ai_tool", "index": 0}]]}

wf = {"name": "Intake agent (mock clinic)", "nodes": nodes, "connections": connections,
      "settings": {"executionOrder": "v1"}, "pinData": {}}

out = pathlib.Path(__file__).resolve().parent.parent / "workflows" / "intake_agent.n8n.json"
out.write_text(json.dumps(wf, indent=2))

# ---- second workflow: the contact form posts here, completely outside the AI ----
CONTACT_TRIGGER = "Contact form submitted"
contact_nodes = [
    {"parameters": {"httpMethod": "POST", "path": "contact", "responseMode": "lastNode",
                    "options": {"allowedOrigins": "*", "responseData": "firstEntryJson"}},
     "type": "n8n-nodes-base.webhook", "typeVersion": 2, "position": [0, 0],
     "name": CONTACT_TRIGGER, "webhookId": "b3a6d1c4-52f7-4e08-9c1d-6e4f2a7b9d30"},
    pg("Save contact", [260, 0], CONTACT_SQL,
       "={{ [ $('" + CONTACT_TRIGGER + "').first().json.body.session_id, $('" + CONTACT_TRIGGER + "').first().json.body.first_name, $('" + CONTACT_TRIGGER + "').first().json.body.email, $('" + CONTACT_TRIGGER + "').first().json.body.consent === true ] }}"),
]
contact_wf = {"name": "Contact capture (mock clinic)", "nodes": contact_nodes,
              "connections": {CONTACT_TRIGGER: {"main": [[{"node": "Save contact", "type": "main", "index": 0}]]}},
              "settings": {"executionOrder": "v1"}, "pinData": {}}
(out.parent / "contact_capture.n8n.json").write_text(json.dumps(contact_wf, indent=2))

VERIFY_TRIGGER = "Verify form submitted"
verify_nodes = [
    {"parameters": {"httpMethod": "POST", "path": "verify", "responseMode": "lastNode",
                    "options": {"allowedOrigins": "*", "responseData": "firstEntryJson"}},
     "type": "n8n-nodes-base.webhook", "typeVersion": 2, "position": [0, 0],
     "name": VERIFY_TRIGGER, "webhookId": "e5d2a8f1-7c34-4b69-8a10-3f9b6c0d1e72"},
    pg("Check identity", [260, 0], VERIFY_SQL,
       "={{ [ $('" + VERIFY_TRIGGER + "').first().json.body.session_id, $('" + VERIFY_TRIGGER + "').first().json.body.email, $('" + VERIFY_TRIGGER + "').first().json.body.visit_date ] }}"),
]
verify_wf = {"name": "Verify identity (mock clinic)", "nodes": verify_nodes,
             "connections": {VERIFY_TRIGGER: {"main": [[{"node": "Check identity", "type": "main", "index": 0}]]}},
             "settings": {"executionOrder": "v1"}, "pinData": {}}
(out.parent / "verify_identity.n8n.json").write_text(json.dumps(verify_wf, indent=2))
print("wrote", out, "with", len(nodes), "nodes")

# ---- also emit a SQL test that runs the exact queries above, so they are checked before import ----
def q(name):
    return next(n for n in nodes if n["name"] == name)["parameters"]["query"].rstrip().rstrip(";")

names = {"start_lead": LEAD, "save_details": "save_patient_details", "find_s": "find_slots", "hold_s": "hold_slot",
         "confirm_s": "confirm_slot", "release_s": "release_slot", "check_c": "check_contact", "escalate": "escalate_to_human", "log_reply": "Log agent reply", "log_tools": "Log tool calls", "my_b": "find_my_booking", "cancel_b": "cancel_booking"}
sql = ["-- Generated by tools/build_intake_workflow.py: runs the exact SQL used by the n8n workflow.",
       "-- Everything is rolled back at the end. Run:",
       "--   docker compose exec -T postgres psql -U clinic -d clinic -v ON_ERROR_STOP=1 -f /tests/intake_queries.sql",
       "BEGIN;"]
for short, node in names.items():
    sql.append(f"PREPARE {short} AS\n{q(node)};")
sql.append(f"PREPARE save_contact_q AS\n{CONTACT_SQL.rstrip(';')};")
sql.append(f"PREPARE verify_q AS\n{VERIFY_SQL.rstrip(';')};")
sql += [
    "\\echo --- 1. patient starts a chat",
    "EXECUTE start_lead('test-a', 'Hi, I need a dietitian my insurance is Aetna PPO');",
    "\\echo --- 2. agent saves details (CA, age 35, Aetna PPO, diabetes)",
    "EXECUTE save_details('test-a', 'CA', '35', 'Aetna', 'PPO', 'diabetes', 'Aetna PPO');",
    "\\echo --- 3. find slots (expect rows)",
    "EXECUTE find_s('test-a');",
    "SELECT slot_id FROM slot_offers WHERE lead_ref = 'test-a' AND option_no = 1 \\gset",
    "\\echo --- 4. hold the first offered slot (expect held = t)",
    "EXECUTE hold_s('test-a', 1);",
    "\\echo --- 5. a stale offer pointing at a slot another lead holds (expect held = f, slot_unavailable)",
    "EXECUTE start_lead('test-b', 'hello my insurance is Aetna PPO');",
    "EXECUTE save_details('test-b', 'CA', '35', 'Aetna', 'PPO', 'diabetes', 'Aetna PPO');",
    "INSERT INTO slot_offers (lead_ref, option_no, slot_id) VALUES ('test-b', 1, :slot_id);",
    "EXECUTE hold_s('test-b', 1);",
    "\\echo --- 5b. an option number that was never offered (expect held = f, invalid_option)",
    "EXECUTE hold_s('test-b', 7);",
    "\\echo --- 6a. confirm WITHOUT contact details (expect booked = f, reason = contact_missing)",
    "EXECUTE confirm_s('test-a');",
    "\\echo --- 6b. bad email, then no consent (expect invalid_email, consent_required)",
    "EXECUTE save_contact_q('test-a', 'Alex', 'not-an-email', true);",
    "EXECUTE save_contact_q('test-a', 'Alex', 'alex@example.com', false);",
    "\\echo --- 6c. valid contact (expect ok = t), check_contact (expect t)",
    "EXECUTE save_contact_q('test-a', 'Alex', 'alex@example.com', true);",
    "EXECUTE check_c('test-a');",
    "\\echo --- 6d. confirm WITH contact (expect booked = t, reason = ok)",
    "EXECUTE confirm_s('test-a');",
    "\\echo --- 6e. confirming again with no active hold (expect booked = f, reason = no_active_hold)",
    "EXECUTE confirm_s('test-a');",
    "\\echo --- 7. eligibility bypass: Wyoming lead cannot hold any slot (expect held = f)",
    "EXECUTE start_lead('test-c', 'hello my insurance is Aetna PPO');",
    "EXECUTE save_details('test-c', 'WY', '40', 'Aetna', 'PPO', '', 'Aetna PPO');",
    "EXECUTE find_s('test-c');",
    "EXECUTE hold_s('test-c', 1);",
    "\\echo --- 8. escalate (expect escalated = 1)",
    "EXECUTE escalate('test-c', 'no_match');",
    "\\echo --- 9. log the agent reply",
    "SELECT id AS conv_id FROM conversations WHERE lead_ref = 'test-a' \\gset",
    "EXECUTE log_reply(:conv_id, 'Your visit is booked.');",
    "\\echo --- 9a. a booked patient asks to cancel: handoff is recorded, booking stays booked (expect escalated = 1)",
    "EXECUTE escalate('test-a', 'cancel_or_change_booking');",
    "\\echo --- 9b. tool calls are logged as rows (expect logged = 2)",
    "EXECUTE log_tools(:conv_id, '" + json.dumps([{"tool": "find_slots", "input": {}, "observation": "[]"}, {"tool": "hold_slot", "input": {"slot_id": 831}, "observation": "held"}]) + "');",
    "\\echo --- 9c. empty tool list still returns one row (expect logged = 0)",
    "EXECUTE log_tools(:conv_id, '[]');",
    "\\echo --- 10. final check of leads (expect test-a STILL booked with reason cancel_or_change_booking, test-c escalated)",
    "SELECT lead_ref, status, escalation_reason, dietitian_id IS NOT NULL AS has_dietitian FROM leads WHERE lead_ref LIKE 'test-%' ORDER BY lead_ref;",
    "\\echo --- 10b. contacts stored separately from messages (expect 1 row for test-a, and no email in messages)",
    "SELECT lead_ref, first_name, email FROM lead_contacts WHERE lead_ref LIKE 'test-%';",
    "SELECT count(*) AS email_in_messages FROM messages WHERE content ILIKE '%alex@example.com%';",
    "\\echo --- 12a. a NEW session with no verification cannot see or cancel anything (expect found = f, then not_verified_or_no_booking)",
    "EXECUTE my_b('test-e');",
    "EXECUTE cancel_b('test-e', 1, 'skipped');",
    "SELECT to_char(starts_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS visit_date FROM slots WHERE booked_by = 'test-a' \\gset",
    "\\echo --- 12b. wrong email, then right email with wrong date (expect not_found twice)",
    "EXECUTE verify_q('test-e', 'wrong@example.com', :'visit_date');",
    "EXECUTE verify_q('test-e', 'alex@example.com', '2000-01-01');",
    "\\echo --- 12c. three more wrong tries lock this session (expect not_found x3, then too_many_attempts even with the RIGHT details)",
    "EXECUTE verify_q('test-e', 'bob1@example.com', :'visit_date');",
    "EXECUTE verify_q('test-e', 'bob2@example.com', :'visit_date');",
    "EXECUTE verify_q('test-e', 'bob3@example.com', :'visit_date');",
    "EXECUTE verify_q('test-e', 'alex@example.com', :'visit_date');",
    "\\echo --- 12d. a different session with the right email and date verifies (expect ok = t) and sees the booking",
    "EXECUTE verify_q('test-g', 'ALEX@example.com ', :'visit_date');",
    "EXECUTE my_b('test-g');",
    "\\echo --- 12e. cancel through the verified session (expect cancelled = t, with dietitian and time), then again (expect not_verified_or_no_booking)",
    "EXECUTE cancel_b('test-g', 1, 'cost_or_insurance');",
    "EXECUTE cancel_b('test-g', 1, 'cost_or_insurance');",
    "\\echo --- 12f. the lead is cancelled (not deleted) and the slot is open again (expect cancelled / open, booked_by empty)",
    "SELECT lead_ref, status FROM leads WHERE lead_ref = 'test-a';",
    "SELECT id, status, booked_by FROM slots WHERE id = :slot_id;",
    "\\echo --- 12e2. an empty reason is refused and nothing is cancelled (expect cancelled = f, reason_needed)",
    "EXECUTE start_lead('test-r', 'hi');",
    "EXECUTE cancel_b('test-r', 1, '');",
    "\\echo --- 12f2. the reason is stored as a fixed category (expect cost_or_insurance for test-a)",
    "SELECT lead_ref, status, cancel_reason FROM leads WHERE lead_ref = 'test-a';",
    "\\echo --- 12g. same-session cancel: book then cancel in one chat, no verification needed (expect booked = t, then cancelled = t; the made-up reason banana is stored as other)",
    "EXECUTE start_lead('test-h', 'hi my insurance is Aetna PPO');",
    "EXECUTE save_details('test-h', 'TX', '30', 'Aetna', 'PPO', '', 'Aetna PPO');",
    "EXECUTE find_s('test-h');",
    "EXECUTE hold_s('test-h', 1);",
    "EXECUTE save_contact_q('test-h', 'Sam', 'sam@example.com', true);",
    "EXECUTE confirm_s('test-h');",
    "EXECUTE cancel_b('test-h', 1, 'banana');",
    "SELECT lead_ref, status, cancel_reason FROM leads WHERE lead_ref = 'test-h';",
    "\\echo --- 13. switching options: hold 1 then hold 2 leaves exactly ONE hold (expect holds = 1)",
    "EXECUTE start_lead('test-i', 'hi my insurance is Aetna PPO');",
    "EXECUTE save_details('test-i', 'TX', '30', 'Aetna', 'PPO', '', 'Aetna PPO');",
    "EXECUTE find_s('test-i');",
    "EXECUTE hold_s('test-i', 1);",
    "EXECUTE hold_s('test-i', 2);",
    "SELECT count(*) AS holds FROM slots WHERE held_by = 'test-i' AND status = 'held';",
    "\\echo --- 14. one email, two bookings: both listed, patient cancels ONLY booking 2 (expect 2 rows, cancelled = t, then 1 row)",
    "EXECUTE start_lead('test-n1', 'hi my insurance is Aetna PPO');",
    "EXECUTE save_details('test-n1', 'CA', '30', 'Aetna', 'PPO', '', 'Aetna PPO');",
    "EXECUTE find_s('test-n1');",
    "EXECUTE hold_s('test-n1', 1);",
    "EXECUTE save_contact_q('test-n1', 'Nia', 'nia@example.com', true);",
    "EXECUTE confirm_s('test-n1');",
    "EXECUTE start_lead('test-n2', 'hi my insurance is Aetna PPO');",
    "EXECUTE save_details('test-n2', 'CA', '30', 'Aetna', 'PPO', '', 'Aetna PPO');",
    "EXECUTE find_s('test-n2');",
    "EXECUTE hold_s('test-n2', 1);",
    "EXECUTE save_contact_q('test-n2', 'Nia', 'nia@example.com', true);",
    "EXECUTE confirm_s('test-n2');",
    "SELECT to_char(s.starts_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS n_date FROM slots s WHERE s.booked_by = 'test-n1' \\gset",
    "EXECUTE verify_q('test-n3', 'nia@example.com', :'n_date');",
    "EXECUTE my_b('test-n3');",
    "EXECUTE cancel_b('test-n3', 2, 'schedule_conflict');",
    "EXECUTE my_b('test-n3');",
    "\\echo --- 14b. date one day off still verifies (expect ok = t), three days off does not (expect not_found)",
    "SELECT to_char((:'n_date')::date + 1, 'YYYY-MM-DD') AS n_date_p1 \\gset",
    "SELECT to_char((:'n_date')::date + 3, 'YYYY-MM-DD') AS n_date_p3 \\gset",
    "EXECUTE verify_q('test-n4', 'nia@example.com', :'n_date_p1');",
    "EXECUTE verify_q('test-n5', 'nia@example.com', :'n_date_p3');",
    "\\echo --- 14c. a cancelled lead no longer carries a stale escalation reason (expect booked + reason, then cancelled + empty reason)",
    "EXECUTE escalate('test-n1', 'cancel_or_change_booking');",
    "SELECT lead_ref, status, escalation_reason FROM leads WHERE lead_ref = 'test-n1';",
    "EXECUTE cancel_b('test-n1', 1, 'skipped');",
    "SELECT lead_ref, status, escalation_reason FROM leads WHERE lead_ref = 'test-n1';",
    "\\echo --- 15. insurance must come from the patient own words (expect payer stays empty for made-up words, find_slots says missing = insurance, then real words are accepted)",
    "EXECUTE start_lead('test-o', 'i have diabetes, im from cali, 30, and wanna book a meeting');",
    "EXECUTE save_details('test-o', 'CA', '30', 'Aetna', 'PPO', 'diabetes', 'Aetna PPO');",
    "EXECUTE find_s('test-o');",
    "EXECUTE save_details('test-o', 'CA', '30', 'Aetna', 'PPO', 'diabetes', 'atena ppo');",
    "EXECUTE start_lead('test-o', 'my insurance is atena ppo');",
    "EXECUTE save_details('test-o', '', '', 'Aetna', 'PPO', '', 'atena ppo');",
    "EXECUTE find_s('test-o');",
    "\\echo --- 11. age to age_group in SQL (expect child, teen, adult, older_adult)",
    "EXECUTE start_lead('test-d', 'hello');",
    "EXECUTE save_details('test-d', '', '8', '', '', '', '');",
    "EXECUTE save_details('test-d', '', '16', '', '', '', '');",
    "EXECUTE save_details('test-d', '', '64', '', '', '', '');",
    "EXECUTE save_details('test-d', '', '65', '', '', '', '');",
    "ROLLBACK;",
    "\\echo DONE (all rolled back)"]
(out.parent.parent / "tests" / "intake_queries.sql").write_text("\n".join(sql) + "\n")
print("wrote tests/intake_queries.sql")
