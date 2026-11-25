# Adapter contract

The agents never talk to a specific product. They call a small fixed set of **actions**, grouped into
four **capabilities**. An **adapter** translates those actions for one real tool. A config file picks
which adapter serves each capability, so swapping Google Sheets for Notion changes a setting, not the agent.

| Capability | Actions (inputs -> output) |
|---|---|
| **storage** | `start_conversation(lead_ref) -> conversation_id` · `save_lead(fields) -> lead_ref` · `update_lead(lead_ref, fields)` · `log_message(conversation_id, role, content, tool_name?, tool_args?, tool_result?)` |
| **scheduling** | `find_slots(state, payer, conditions[], age_group, limit) -> [{dietitian_id, dietitian_name, slot_id, starts_at, specialty_match}]` · `hold_slot(slot_id, lead_ref, minutes) -> bool` · `confirm_slot(slot_id, lead_ref) -> bool` · `release_slot(slot_id, lead_ref) -> bool` |
| **crm** | `upsert_contact(email, fields) -> contact_id` · `add_tag(contact_id, tag)` |
| **notify** | `draft_patient_message(to, subject, body) -> draft_id` · `alert_staff(subject, body, priority)` |

## Rules every adapter must follow
1. **Booleans mean "it worked."** `hold_slot` / `confirm_slot` return `false` instead of throwing when the slot is gone. The agent is built to recover from `false`.
2. **Atomic or nothing.** A slot is held or booked by exactly one lead. No read-then-write races.
3. **Minimum data.** Adapters receive only the fields their action needs. Names and emails go to `crm` and `notify` only, never to the LLM.
4. **Per-agent permissions.** Each agent is allowed only certain actions (see `config/adapters.example.json`). The analyst agent gets read-only storage and nothing else.

## Status
| Adapter | Capabilities | Status |
|---|---|---|
| `postgres` | storage, scheduling | **Written** (`db/`), awaiting its first Docker run |
| `google_sheets` | storage, crm | Planned, stage 2 (free; needs your Google account) |
| `notion` | storage, crm | Planned, stage 2 (free; needs your Notion account) |
| `gmail` | notify | Planned, stage 2 (drafts only, no auto-send) |
| `healthie` / `google_calendar` | scheduling | **Not planned for the demo.** Needs a real account; would be written against its API docs and untested |

Only two or three adapters are needed to prove the idea. Supporting "any tool" automatically is not a goal:
every tool still needs its own sign-in and field mapping.
