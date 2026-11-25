# Case study: finding and fixing a lead leak in a mock clinic intake chat

**Context.** A mock telehealth nutrition clinic. An AI intake assistant (n8n + Gemini free tier) matches new patients to registered dietitians and books visits. Eligibility, ids and identity checks are enforced in SQL; the AI only handles language. Everything is synthetic and independent of any real company.

**The loop.** (1) Generate realistic chats. (2) Let an analyst agent read the saved chats and rank problems. (3) Fix the top problem. (4) Re-run the same test and compare.

**What the analyst found (14 chats).** 36% of chats ended right after the appointment times were shown, with no booking. 29% booked. The assistant also invented a response time ("within one business day") that no system supports, which is a promise a real clinic could be held to. Other behaviours were good: unsupported states and insurers were handed to a person, medical-advice questions were refused politely, and the database refused a cancellation without a reason.

**The problem behind the top finding.** When a patient said "I need to think about it", the assistant replied "take your time" and the lead was gone. Contact details are only collected through a consent-based form, and the assistant never offered it at that moment.

**The fix.** Two instruction changes to the assistant: when someone hesitates, acknowledge them, say the options will still be there, and offer the optional contact form (no pressure, no escalation, no promised follow-up time); and never state how fast anyone will respond.

**Result.**

| Hesitant patients | Before | After |
|---|---|---|
| Kept in touch (contact saved or booked) | 0 of 6 | 6 of 6 |

The invented response-time promise was also removed from the assistant's behaviour. It appeared only once in the analysed batch, so that part was not separately measured.

**After the measured test.** I later changed the assistant's prompt again (it asked "what brings you in" after the patient had already said it) and added booking and cancellation emails (outbox pattern, mock addresses skipped) and a daily Slack digest of counts. Those changes were checked by hand, not in the before/after test.

**Honest limits.** The test patients are rule-based and written by me; the assistant's replies are real. The sample is small (6 and 6, different random personas). In the simulation every hesitant patient accepts the form, which real people would not, so the number shows the assistant's behaviour changing, not a real-world conversion rate. Differences between referral sources in the report are partly built in by my persona mix. The free Gemini tier is not suitable for real patient data, and a production version would collect contact details outside the AI and verify identity with an emailed one-time code. I am not a lawyer.

**What I would do next.** Measure real acceptance with a live pilot, add a second storage and CRM adapter (Notion or GoHighLevel), build a reschedule flow, and add a flag for possible duplicate bookings.

**Stack.** n8n, Postgres 16, Gemini free tier, Docker, Python (standard library only), plain HTML.
