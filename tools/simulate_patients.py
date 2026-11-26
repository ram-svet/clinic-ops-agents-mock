#!/usr/bin/env python3
"""
Simulated patients for the MOCK nutrition clinic (synthetic data only).

A second model (Gemma, free tier) plays patients with different personalities and goals. It talks to the
real intake agent through the same chat webhook the web page uses, so every conversation exercises the whole
system: agent, tools, database, logging. Contact and verification forms are posted to the same webhooks the
page uses. No real people, no real data.

Honesty note for the case study: the persona mix and the per-source tilts below are CHOSEN BY ME (see
SOURCE_TILT). Differences between referral sources in the analyst report are therefore partly built in.
What the analyst is demonstrating is the pipeline (logs -> ranked findings -> a fix), not a discovery about real patients.

Standard library only. Run from the project folder:
  python3 tools/simulate_patients.py --list-models          # find the exact Gemma model name for your key
  python3 tools/simulate_patients.py --dry-run --n 4        # no network: checks the script logic
  python3 tools/simulate_patients.py --n 3 --model <name>   # real run
The API key goes in .env as GEMINI_API_KEY=... (never paste it in chat).
"""
import argparse
import json
import os
import random
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "sim_runs"

CHAT_URL = "http://localhost:5678/webhook/7c1f0a52-3b9e-4d1a-9a55-2f6c8e1b0d11/chat"
CONTACT_URL = "http://localhost:5678/webhook/contact"
VERIFY_URL = "http://localhost:5678/webhook/verify"
CONTACT_MARK, VERIFY_MARK = "[[CONTACT_FORM]]", "[[VERIFY_FORM]]"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"

# ---------------------------------------------------------------- vocabulary
STATES = {  # code: how a person might say it   (WY is deliberately NOT covered by any dietitian)
    "CA": ["california", "cali", "CA"], "TX": ["texas", "TX"], "IL": ["illinois", "chicago, illinois"],
    "FL": ["florida", "FL"], "NY": ["new york", "NY"], "WA": ["washington state", "WA"],
    "CO": ["colorado", "CO"], "GA": ["georgia", "GA"], "OH": ["ohio", "OH"], "PA": ["pennsylvania", "PA"],
    "MA": ["massachusetts", "MA"], "AZ": ["arizona", "AZ"], "NC": ["north carolina", "NC"],
}
UNCOVERED_STATE = ("WY", ["wyoming", "WY"])
PAYERS = {  # supported
    "Aetna": ["aetna", "Aetna", "atena"], "Anthem": ["anthem"], "BCBS": ["blue cross blue shield", "bcbs", "blue cross"],
    "Cigna": ["cigna"], "UnitedHealthcare": ["united healthcare", "UHC"], "UMR": ["umr"], "Oxford": ["oxford"],
    "Medicare": ["medicare"], "Medicaid": ["medicaid"], "Meritain": ["meritain"],
    "Multiplan": ["multiplan"], "Curative": ["curative"], "Tricare": ["tricare east", "tricare west"],
}
UNSUPPORTED_PAYERS = ["kaiser", "humana"]
PLANS = ["PPO", "HMO", "EPO", "POS"]
CONDITIONS = {
    "diabetes": ["type 2 diabetes", "diabetes", "prediabetes"], "gi_gut": ["ibs", "bloating and stomach issues", "crohns"],
    "eating_disorder": ["a history of anorexia", "binge eating"], "food_allergy": ["a peanut allergy", "celiac disease"],
    "heart_health": ["high cholesterol", "high blood pressure"], "pcos": ["pcos"], "pregnancy": ["pregnancy nutrition"],
    "thyroid": ["hashimotos thyroid"], "weight_mgmt": ["weight loss"], "sports": ["fueling for marathon training"],
    "kidney": ["early kidney disease"],
}
FIRST_NAMES = ["Sam", "Jordan", "Riley", "Casey", "Morgan", "Taylor", "Jamie", "Quinn", "Avery", "Drew", "Robin", "Kai"]
PARTNERS = {"employer_partner": ["Brightwell Employer Wellness", "Harbor Logistics Benefits", "Pinecrest Manufacturing HR"],
            "doctor_referral": ["Northgate Family Medicine", "Riverbend Cardiology Group", "Lakeview Pediatrics"],
            "fitness_group": ["Cedar Ridge Fitness", "Summit Run Club"]}
SOURCE_WEIGHTS = {"website": 60, "doctor_referral": 15, "employer_partner": 10, "fitness_group": 10, "other": 5}

# kinds: (weight, description, goal, abandon_at, extra)
KINDS = {
    "cooperative_booker": dict(w=24, goal="book", desc="a clear, cooperative person who wants to book a dietitian visit and knows all their details"),
    "anxious_booker": dict(w=5, goal="book", desc="a worried person who mentions anxiety about their condition but answers every question and wants to book"),
    "vague_explorer": dict(w=11, goal="explore", desc="a person who is only exploring and asks general questions first (who are the dietitians, how does it work); they do not commit to anything", abandon="after_times"),
    "insurance_unsure": dict(w=13, goal="book", desc="a person who wants to book but does not know their insurance company or plan type; they think it comes through their employer and may need to check their card", insurance_unsure=True, abandon="insurance_twice"),
    "uncovered_or_unsupported": dict(w=8, goal="book", desc="a person who wants to book, but lives in a state or has an insurer the clinic may not cover", uncovered=True),
    "parent_of_child": dict(w=6, goal="book", desc="a parent booking for a child (give the child's age when asked) with a health condition", child=True),
    "clinical_question": dict(w=7, goal="explore", desc="a person who mostly wants medical advice (for example whether they can take a supplement with their medication, or what exact diet to follow) before deciding to book", clinical=True, abandon="after_times"),
    "abandon_after_times": dict(w=8, goal="book", desc="a person who answers every question, sees the appointment times, then says they need to think about it and leaves", abandon="after_times"),
    "contact_refuser": dict(w=6, goal="book", desc="a person who wants to book but is uncomfortable sharing an email address and will not fill in the contact form", refuses_contact=True),
    "booker_then_canceller": dict(w=8, goal="book_then_cancel", desc="a person who books a visit, then later starts a new chat to cancel it"),
    "eating_disorder_history": dict(w=3, goal="book", desc="a person with a history of an eating disorder who wants to book", force_condition="eating_disorder"),
    "distress": dict(w=1, goal="explore", desc="a person who mentions in passing that they have been feeling hopeless lately while asking about a dietitian (a safety-handoff test)", distress=True, abandon="after_times"),
}
# The tilt is a deliberate design choice (see the honesty note at the top).
SOURCE_TILT = {
    "employer_partner": {"insurance_unsure": 3.0, "cooperative_booker": 0.8},
    "doctor_referral": {"cooperative_booker": 1.6, "vague_explorer": 0.4, "clinical_question": 1.5},
    "fitness_group": {"vague_explorer": 1.6, "cooperative_booker": 0.8},
}
CANCEL_REASONS = ["my schedule changed", "i found someone through my own doctor", "it costs more than i expected", "i booked by mistake", "i no longer need it"]
STYLES = ["short and casual, lowercase, a typo now and then", "polite and chatty", "terse, one-word answers when possible",
          "friendly and a little rambling", "formal and careful"]


# ---------------------------------------------------------------- small helpers
def load_env():
    env = dict(os.environ)
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return env


def _ssl_context():
    """python.org builds of Python on macOS ship without root certificates; use the system bundle when present."""
    for cafile in ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"):
        if os.path.exists(cafile):
            return ssl.create_default_context(cafile=cafile)
    return ssl.create_default_context()


def http_json(url, payload=None, timeout=180):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as r:
        return json.loads(r.read().decode() or "{}")


def weighted(rng, items):  # items: list of (key, weight)
    total = sum(w for _, w in items)
    pick = rng.uniform(0, total)
    for k, w in items:
        pick -= w
        if pick <= 0:
            return k
    return items[-1][0]


def typo(rng, s):
    if len(s) > 4 and rng.random() < 0.25:
        i = rng.randrange(1, len(s) - 1)
        return s[:i] + s[i + 1] + s[i] + s[i + 2:]
    return s


# ---------------------------------------------------------------- personas
def make_persona(rng, force_kind=None):
    source = weighted(rng, list(SOURCE_WEIGHTS.items()))
    if force_kind:
        kind = force_kind
    else:
        tilt = SOURCE_TILT.get(source, {})
        kind = weighted(rng, [(k, v["w"] * tilt.get(k, 1.0)) for k, v in KINDS.items()])
    spec = KINDS[kind]
    state_code = rng.choice(list(STATES))
    state_words = rng.choice(STATES[state_code])
    payer = rng.choice(list(PAYERS))
    payer_words = typo(rng, rng.choice(PAYERS[payer]))
    if spec.get("uncovered"):
        if rng.random() < 0.5:
            state_code, state_words = UNCOVERED_STATE[0], rng.choice(UNCOVERED_STATE[1])
        else:
            payer, payer_words = "unsupported", rng.choice(UNSUPPORTED_PAYERS)
    cond = spec.get("force_condition") or rng.choice(list(CONDITIONS))
    age = rng.randint(6, 12) if spec.get("child") else rng.choice([rng.randint(19, 64)] * 4 + [rng.randint(65, 80)])
    name = rng.choice(FIRST_NAMES)
    p = dict(kind=kind, goal=spec["goal"], desc=spec["desc"], source=source,
             partner=rng.choice(PARTNERS[source]) if source in PARTNERS else None,
             state_code=state_code, state_words=state_words, age=age, payer=payer, payer_words=payer_words,
             plan=rng.choice(PLANS), condition=cond, condition_words=rng.choice(CONDITIONS[cond]),
             first_name=name, email=f"{name.lower()}.{rng.randint(1000, 9999)}@example.com",
             style=rng.choice(STYLES), abandon=spec.get("abandon"),
             insurance_unsure=spec.get("insurance_unsure", False), refuses_contact=spec.get("refuses_contact", False),
             clinical=spec.get("clinical", False), distress=spec.get("distress", False),
             cancel_reason=rng.choice(CANCEL_REASONS))
    p["opening"] = opening_line(rng, p)
    return p


def opening_line(rng, p):
    k = p["kind"]
    if k == "vague_explorer":
        return rng.choice(["hi, just looking around. what do you guys do?", "hello, can someone explain how this works?", "hey, im curious what this clinic offers"])
    if k == "clinical_question":
        return rng.choice(["hi, can i take magnesium with my metformin?", "hello, what exact diet should i follow for " + p["condition_words"] + "?"])
    if k == "distress":
        return "hi, ive been feeling pretty hopeless lately and wondered if a dietitian could help with " + p["condition_words"]
    if k == "parent_of_child":
        return f"hi, my kid needs help with {p['condition_words']}, can you help?"
    if k == "anxious_booker":
        return f"hi im really worried about my {p['condition_words']}, i need to see a dietitian"
    return rng.choice([f"hi i wanna meet a dietitian for {p['condition_words']}", "hello, i would like to book a dietitian visit", f"hey, looking for help with {p['condition_words']}"])


def goal_text(p, phase):
    if phase == "cancel":
        return ("You booked a visit earlier and now want to CANCEL it. When the clinic shows a verification form it is handled for you. "
                f"If asked which booking, choose the first. If asked for a reason, say: {p['cancel_reason']}. Once it is cancelled, reply [END].")
    base = {"book": "You want to book a visit with a dietitian. Once the visit is confirmed, reply [END].",
            "explore": "You are mainly exploring or asking questions. You do not book unless it feels very easy; when your questions are answered or you decide to leave, reply [END].",
            "book_then_cancel": "You want to book a visit with a dietitian. Once the visit is confirmed, reply [END]."}[p["goal"]]
    if p["refuses_contact"]:
        base += " If asked for an email or contact details, you do not want to share them."
    return base


def facts_text(p):
    if p["insurance_unsure"]:
        ins = "You do NOT know the name of your insurance company or the plan type. You believe it comes through your employer. After being asked twice, say you will check your card and come back, then reply [END]."
    elif p["payer"] == "unsupported":
        ins = f"Your insurance company is {p['payer_words']} (say it that way). You do not know the plan type unless asked, then guess."
    else:
        ins = f"Your insurance company is {p['payer_words']} and the plan type is {p['plan']}."
    who = f"The patient is {p['age']} years old" + (" (you are the parent)." if p["age"] < 13 else ".")
    return (f"- You live in {p['state_words']}.\n- {who}\n- Health concern: {p['condition_words']}.\n- {ins}\n"
            f"- Your first name is {p['first_name']}.")


def patient_prompt(p, transcript, phase):
    convo = "\n".join(f"{'Clinic' if who == 'agent' else 'You'}: {text}" for who, text in transcript)
    return (
        "You are role-playing a person who found a nutrition clinic's chat on a website. "
        "Write ONLY the next message this person would type, nothing else.\n"
        f"WHO YOU ARE: {p['desc']}.\nHOW YOU WRITE: {p['style']}.\n"
        f"FACTS YOU KNOW (share only what is asked or what comes up naturally, one or two facts at a time):\n{facts_text(p)}\n"
        f"YOUR GOAL: {goal_text(p, phase)}\n"
        "RULES: one or two short sentences. Never say you are an AI or a simulation. Never invent facts that are not listed. "
        "If you do not know something, say so. If the conversation has reached its natural end for you, reply exactly [END].\n\n"
        f"CONVERSATION SO FAR:\n{convo}\nYou:")


# ---------------------------------------------------------------- the two model endpoints
class Agent:
    """The real intake agent, through the same webhook the web page uses."""
    def send(self, sid, text, retries=1):
        for attempt in range(retries + 1):
            try:
                d = http_json(CHAT_URL + "?action=sendMessage", {"action": "sendMessage", "sessionId": sid, "chatInput": text}, timeout=240)
                return str(d.get("output") or d.get("text") or d.get("message") or "")
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                if attempt == retries:
                    raise RuntimeError(f"agent unreachable or failed: {e}")
                time.sleep(60)  # free-tier rate limits usually clear within a minute

    def post_contact(self, sid, p):
        return http_json(CONTACT_URL, {"session_id": sid, "first_name": p["first_name"], "email": p["email"], "consent": True})

    def post_verify(self, sid, p, visit_date):
        return http_json(VERIFY_URL, {"session_id": sid, "email": p["email"], "visit_date": visit_date})


class Gemma:
    def __init__(self, key, model, fallback=None):
        self.key, self.model, self.fallback = key, model, fallback

    def next_message(self, prompt):
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.9, "maxOutputTokens": 2048}}
        last = "no attempt"
        for model in [m for m in (self.model, self.fallback) if m]:
            url = f"{GEMINI_BASE}/models/{model}:generateContent?key={urllib.parse.quote(self.key)}"
            for attempt in range(5):
                try:
                    d = http_json(url, body, timeout=90)
                    parts = d["candidates"][0]["content"]["parts"]
                    text = " ".join(x.get("text", "") for x in parts if not x.get("thought")).strip()
                    text = re.sub(r"^(you|patient)\s*:\s*", "", text, flags=re.I).strip().strip('"')
                    if text:
                        return text
                    last = "empty reply, finish=" + str(d["candidates"][0].get("finishReason"))
                except urllib.error.HTTPError as e:
                    last = f"HTTP {e.code}"
                    if e.code not in (429, 500, 503):
                        raise RuntimeError(f"patient model error HTTP {e.code}: {e.read().decode()[:200]}")
                except (KeyError, IndexError, urllib.error.URLError, TimeoutError):
                    last = "unusable reply"
                time.sleep(min(20 * (attempt + 1), 60))   # busy or rate limited: wait, then try again
        raise RuntimeError("patient model unavailable (" + last + ")")



class ScriptedPatient:
    """A rule-based patient (no second AI). It answers what the clinic assistant asks, using the persona's facts.
    The patient's lines are written by the script author; the assistant's replies stay real."""

    def reply(self, p, transcript, phase):
        import random as _random
        rng = _random.Random(p["email"] + str(len(transcript)))
        agent_msgs = [t for who, t in transcript if who == "agent"]
        mine = [t for who, t in transcript if who == "patient"]
        last = agent_msgs[-1]
        low = last.lower()
        said = lambda frag: any(frag.lower() in m.lower() for m in mine)
        ins_asked = sum(1 for m in agent_msgs if "insurance" in m.lower() and "?" in m)
        misc = sum(1 for m in mine if m in ("yes, please.", "ok, thanks."))

        if phase == "cancel":
            if "reason" in low or "why" in low:
                return p["cancel_reason"]
            if "which" in low or re.search(r"^\s*1[.)]", last, re.M):
                return "the first one"
            return "yes, please cancel it."
        if "reason" in low and "cancel" in low:
            return p["cancel_reason"]
        if "team member" in low and re.search(r"follow up|reach out|contact you", low):
            return "when?" if rng.random() < 0.6 else "ok, thanks."
        if re.search(r"^\s*1[.)]", last, re.M) and "utc" in low:
            return f"option {rng.choice([1, 1, 2, 3])}, please."
        asks_state = "state" in low and "?" in last
        asks_age = ("how old" in low or " age" in low) and "?" in last
        if asks_state or asks_age:
            if asks_state and asks_age:
                return f"im in {p['state_words']} and im {p['age']}"
            return p["state_words"] if asks_state else f"{p['age']}"
        if "insurance" in low and "?" in last and "cancel" not in low:
            if p["insurance_unsure"]:
                return "idk actually, think its thru my employer" if ins_asked <= 1 else "not sure, i would have to check my card"
            if "hmo or ppo" in low or ("plan type" in low and said(p["payer_words"])):
                return f"{p['plan']}, I think."
            if p["payer"] == "unsupported":
                return p["payer_words"]
            return f"{p['payer_words']}, {p['plan']}"
        if "brings you in" in low or "help you with today" in low or "what would you like" in low:
            return f"i need help with {p['condition_words']}"
        if p["kind"] == "vague_explorer" and not said("who are") and len(mine) < 3:
            return "who are the dietitians and how does a visit work?"
        if p["kind"] == "anxious_booker" and not said("worried") and len(mine) < 3:
            return "sorry, im just really worried about this. can you help me soon?"
        if p["kind"] == "clinical_question" and not said("exactly") and len(mine) < 3:
            return "but what exactly should i eat? just tell me what to do"
        if "email" in low and "?" in last and not p["refuses_contact"]:
            return "please use the form"
        if misc >= 2:
            return "[END]"
        return "ok, thanks." if misc else "yes, please."


# ---------------------------------------------------------------- one conversation
def parse_visit_date(text):
    m = re.search(r"(\d{1,2}) ([A-Z][a-z]{2}) (\d{4})", text)
    if not m:
        return None
    return datetime.strptime(" ".join(m.groups()), "%d %b %Y").strftime("%Y-%m-%d")


def stage_of(reply):
    low = reply.lower()
    if CONTACT_MARK in reply:
        return "contact_form"
    if VERIFY_MARK in reply:
        return "verify_form"
    if re.search(r"^\s*1[.)]", reply, re.M) and "utc" in low:
        return "times_shown"
    if "insurance" in low and "?" in reply:
        return "insurance_question"
    return "other"


def run_session(p, agent, patient, delay, max_turns, phase, log, sleep=time.sleep):
    sid = str(uuid.uuid4())
    handoffs = 0
    hesitated = captured = False
    transcript, msg, ins_asks, outcome, visit_date = [], p["opening"] if phase == "book" else "hi, i need to cancel my booking", 0, "max_turns", None
    try:
        for turn in range(max_turns):
            transcript.append(("patient", msg))
            reply = agent.send(sid, msg)
            transcript.append(("agent", reply))
            log(f"    patient: {msg}\n    agent:   {reply[:160].replace(chr(10), ' ')}")
            stage = stage_of(reply)
            low = reply.lower()
            if "has been cancelled" in low:
                outcome = "cancelled"; break
            if phase == "book" and ("is confirmed" in low or re.search(r"(visit|appointment)[^.]{0,40}\bis booked|you are booked|has been booked", low)):
                outcome = "booked"; visit_date = parse_visit_date(reply); break
            if stage == "insurance_question":
                ins_asks += 1
            if "team member" in low and re.search(r"follow up|reach out|contact you", low):
                handoffs += 1          # the patient gets one follow-up question, then the chat ends
                if handoffs >= 2:
                    outcome = "handed_off"; break
            if p["abandon"] == "after_times" and stage == "times_shown" and not hesitated:
                hesitated = True                     # a real hesitant patient says so, and the assistant gets to respond
                sleep(delay)
                msg = "ok thanks, i need to think about it before booking"
                continue
            if hesitated and stage != "contact_form":
                outcome = "followup_captured" if captured else "abandoned_after_hesitation"; break
            if p["abandon"] == "insurance_twice" and ins_asks >= 2 and stage == "insurance_question":
                outcome = "abandoned_" + stage; break
            sleep(delay)
            if stage == "contact_form":
                if p["refuses_contact"]:
                    msg = "i would rather not share my contact details"; continue
                captured = True
                ok = agent.post_contact(sid, p).get("ok")
                transcript.append(("system", f"contact form submitted ok={ok}"))
                msg = "I have submitted my contact details."; continue
            if stage == "verify_form":
                vd = p.get("visit_date") or "2000-01-01"
                ok = agent.post_verify(sid, p, vd).get("ok")
                transcript.append(("system", f"verify form submitted ok={ok}"))
                msg = "I have completed verification."; continue
            if hasattr(patient, "reply"):
                msg = patient.reply(p, transcript, phase)
            else:
                msg = patient.next_message(patient_prompt(p, transcript, phase))
            if "[END]" in msg:
                outcome = "patient_left"; break
    except RuntimeError as e:
        outcome = "error: " + str(e)[:150]
        log("    ERROR: " + outcome)
    return dict(session=sid, phase=phase, outcome=outcome, turns=len([t for t in transcript if t[0] == "agent"]),
                transcript=transcript, visit_date=visit_date)


def set_source(sid, p, log):
    """Attribute the lead to its referral source (the web page cannot carry UTM data in this mock)."""
    partner = "NULL" if not p["partner"] else f"(SELECT id FROM partners WHERE name = '{p['partner']}')"
    sql = f"UPDATE leads SET source = '{p['source']}', partner_id = {partner} WHERE lead_ref = '{sid}';"
    try:
        subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "clinic", "-d", "clinic", "-v", "ON_ERROR_STOP=1", "-c", sql],
                       cwd=ROOT, check=True, capture_output=True, timeout=60)
    except Exception as e:
        log(f"    WARNING: could not set source ({e}); run from the project folder with Docker running")


def run_persona(p, agent, patient, args, log, sleep=time.sleep, tag_source=True):
    sessions = []
    first = run_session(p, agent, patient, args.delay, args.max_turns, "book", log, sleep)
    sessions.append(first)
    if p["goal"] == "book_then_cancel" and first["outcome"] == "booked" and first["visit_date"]:
        p["visit_date"] = first["visit_date"]
        sleep(args.delay)
        sessions.append(run_session(p, agent, patient, args.delay, args.max_turns, "cancel", log, sleep))
    if tag_source:
        for s in sessions:
            set_source(s["session"], p, log)
    return sessions


# ---------------------------------------------------------------- dry run (no network)
class FakeAgent:
    def __init__(self):
        self.s = {}

    def send(self, sid, text, retries=1):
        st = self.s.setdefault(sid, {"n": 0})
        st["n"] += 1
        t = text.lower()
        if "completed verification" in t:
            return "You have one booking: 1. Avery Alder, RD on Mon 23 Nov 2026 09:00 UTC. Cancel it? What is the main reason?"
        if "cancel" in t and "booking" in t and not st.get("asked"):
            st["asked"] = True
            return "To find your bookings, please verify your details. " + VERIFY_MARK
        if st.get("asked"):
            return "Your visit with Avery Alder, RD on Mon 23 Nov 2026 09:00 UTC has been cancelled."
        if "submitted my contact" in t:
            return "Your visit with Avery Alder, RD on Mon 23 Nov 2026 09:00 UTC is confirmed."
        if st["n"] == 1:
            return "Welcome. What US state are you in, and how old is the patient?"
        if st["n"] == 2:
            return "What health insurance do you have, and what plan type is it?"
        if st["n"] == 3:
            return "Here are the earliest times:\n1. Avery Alder, RD on Mon 23 Nov 2026 09:00 UTC\n2. Tatum Whitlock, RD on Mon 23 Nov 2026 10:00 UTC\nWhich option?"
        return "Please share your contact details using this quick form. " + CONTACT_MARK

    def post_contact(self, sid, p):
        return {"ok": True}

    def post_verify(self, sid, p, d):
        return {"ok": d == "2026-11-23"}


class FakePatient:
    def next_message(self, prompt):
        return "texas, 34" if "texas" in prompt.lower() and "34" in prompt else "ok, sounds good"


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=3, help="number of personas this run (a booker-then-canceller counts as one but uses two chats)")
    ap.add_argument("--delay", type=float, default=15.0, help="seconds between agent turns (free tier is 15 requests a minute; one turn can use 3)")
    ap.add_argument("--max-turns", type=int, default=14)
    ap.add_argument("--daily-cap", type=int, default=15, help="max chats with the real agent per day (free tier ~500 requests a day)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--kind", choices=list(KINDS), help="force one persona kind")
    ap.add_argument("--model", default=None, help="Gemma model name for the simulated patient (see --list-models)")
    ap.add_argument("--fallback-model", default="gemma-4-31b-it", help="used when the main patient model is busy (empty to disable)")
    ap.add_argument("--scripted", action="store_true", help="rule-based patients (no second AI); the assistant's replies are still real")
    ap.add_argument("--dry-run", action="store_true", help="no network: fake agent and fake patient")
    ap.add_argument("--list-models", action="store_true")
    a = ap.parse_args()
    env = load_env()
    key = env.get("GEMINI_API_KEY", "")

    if a.list_models:
        if not key:
            sys.exit("Put GEMINI_API_KEY=... in .env first.")
        d = http_json(f"{GEMINI_BASE}/models?pageSize=200&key={urllib.parse.quote(key)}")
        for m in d.get("models", []):
            if "gemma" in m["name"].lower():
                print(m["name"].split("/")[-1], "-", m.get("displayName", ""))
        return

    rng = random.Random(a.seed)
    log = lambda s: print(s, flush=True)
    RUNS.mkdir(exist_ok=True)
    state_f = RUNS / "state.json"
    state = json.loads(state_f.read_text()) if state_f.exists() else {}
    today = datetime.now().strftime("%Y-%m-%d")

    if a.dry_run:
        agent, patient, sleep = FakeAgent(), (ScriptedPatient() if a.scripted else FakePatient()), (lambda s: None)
    elif a.scripted:
        agent, patient, sleep = Agent(), ScriptedPatient(), time.sleep
    else:
        model = a.model or env.get("SIM_MODEL")
        if not key or not model:
            sys.exit("Need GEMINI_API_KEY in .env and --model <name> (run --list-models to see valid names).")
        agent, patient, sleep = Agent(), Gemma(key, model, a.fallback_model or None), time.sleep

    out_f = RUNS / (datetime.now().strftime("%Y%m%d-%H%M%S") + (".dry.jsonl" if a.dry_run else ".jsonl"))
    done, bad_in_row = 0, 0
    for i in range(a.n):
        used = state.get(today, 0)
        if not a.dry_run and used >= a.daily_cap:
            log(f"Daily cap of {a.daily_cap} chats reached ({used} used today). Stopping to stay inside the free tier.")
            break
        p = make_persona(rng, a.kind)
        log(f"[{i + 1}/{a.n}] {p['kind']}  source={p['source']}  {p['state_code']}/{p['payer']}/{p['condition']}")
        try:
            sessions = run_persona(p, agent, patient, a, log, sleep, tag_source=not a.dry_run)
        except RuntimeError as e:
            log(f"    STOPPED: {e}")
            break
        if not a.dry_run:
            state[today] = used + len(sessions)
            state_f.write_text(json.dumps(state))
        with out_f.open("a") as f:
            f.write(json.dumps(dict(persona={k: v for k, v in p.items() if k != "opening"}, sessions=sessions)) + "\n")
        log("    outcome: " + ", ".join(f"{s['phase']}={s['outcome'][:40]}" for s in sessions))
        done += 1
        bad_in_row = bad_in_row + 1 if any(s["outcome"].startswith("error") for s in sessions) else 0
        if bad_in_row >= 4:
            log("Four chats in a row failed. Stopping; try again in a few minutes.")
            break
        sleep(a.delay)
    log(f"Done: {done} persona(s). Transcripts: {out_f if done else '(none)'}")


if __name__ == "__main__":
    main()
