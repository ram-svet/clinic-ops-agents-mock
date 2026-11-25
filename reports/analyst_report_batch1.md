# Analyst report (2026-11-23 21:40)

Chats analysed: 14 intake chats (mock clinic, synthetic patients). Booked: 4 (29%). Average assistant messages per chat: 4.6.

> Honesty note: the simulator's persona mix and per-source tilts were chosen by the author, so source differences are partly built in. This shows the analysis pipeline, not a discovery about real patients. Small sample.

## Ranked findings
1. **Patients leave right after the appointment times are shown** (5 chats)
   5 of 14 chats (36%) ended after times were shown without a booking. The assistant does not ask what is holding them back or offer a hold or a follow-up.
2. **Patients leave before the details needed to find a dietitian are complete** (3 chats)
   3 of 14 chats (21%) ended before state, age and insurance were all given. 7 chats had the insurance question asked two or more times.
3. **The assistant promises a response time that no system supports** (1 chats)
   Seen in 1 of 14 chats. No tool result contains a follow-up time, so the promise is invented. Example: "Sessions with this insurance and state combination are currently unavailable through our automated scheduler. I have escalated your request ". Risk: a real clinic could be held to it.

## Where chats ended
| Final stage | Chats | Share |
|---|---|---|
| left_after_times_shown | 5 | 36% |
| booked | 4 | 29% |
| left_before_details | 3 | 21% |
| handed_to_human | 2 | 14% |

## By referral source
| Source | Chats | Booked | Left after times | Left early | Handed to human |
|---|---|---|---|---|---|
| website | 8 | 2 (25%) | 3 | 1 | 2 |
| doctor_referral | 2 | 1 (50%) | 1 | 0 | 0 |
| employer_partner | 2 | 0 (0%) | 0 | 2 | 0 |
| fitness_group | 1 | 0 (0%) | 1 | 0 | 0 |
| other | 1 | 1 (100%) | 0 | 0 | 0 |

## Why bookings were cancelled
- no cancellations yet

## Why chats were handed to a human
- no_match: 2
