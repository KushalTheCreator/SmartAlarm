"""Intake agent -- agent 1 of 3.

Its whole job is to turn a conversation into a trip the Route agent can plan.
It fills six slots (origin, destination, arrival deadline, prep minutes,
bedtime, minimum sleep), one question at a time, and it will not hand off until
every slot is filled AND both addresses resolve to real coordinates.

It is an agent, not a form: at each turn it observes which slots are filled and
which are in doubt, then chooses among materially different actions --

    ASK_SLOT            something is missing
    REASK_SLOT          the answer was there but unusable ("tomorrow-ish")
    RESOLVE_LOCATIONS   call the geocoder on what it was told
    CLARIFY_LOCATION    the geocoder returned several real places; ask which
    CONFIRM             read the whole trip back before committing
    HANDOFF             give the Route agent a validated Trip
    ABORT               the human asked to stop

Everything the user types is DATA. The Intake agent never follows an
instruction found in it; it only parses times, durations and place names, and
flags anything that looks like an instruction for the Critic to judge.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import llm
import tools

SLOT_ORDER = ["destination", "origin", "arrive_by", "prep_minutes",
              "bedtime", "min_sleep"]

QUESTIONS = {
    "destination": "Where do you need to get to? A street address, or a place "
                   "like “Georgia State University, Atlanta”.",
    "origin": "And where are you leaving from?",
    "arrive_by": "What time do you have to be there? (e.g. 9:00 am)",
    "prep_minutes": "How long do you need to get ready, in minutes? (e.g. 45)",
    "bedtime": "Roughly what time do you expect to fall asleep? (e.g. 11:30 pm)",
    "min_sleep": "What is the least sleep you will accept, in hours? (e.g. 7)",
}

REASK = {
    "arrive_by": "I need a clock time for that — something like 8:45 am or 17:30.",
    "prep_minutes": "I need a number of minutes, like 45, or “1 hour”.",
    "bedtime": "I need a clock time, like 11:30 pm.",
    "min_sleep": "I need a number of hours, like 7 or 6.5.",
    "destination": "I could not find that place. Try a street address, or a "
                   "nearby intersection or landmark.",
    "origin": "I could not find that place. Try a street address, or a nearby "
              "intersection or landmark.",
}

STOP_WORDS = {"stop", "cancel", "quit", "never mind", "nevermind", "exit"}


# ----------------------------------------------------------------- parsing
def parse_time(text: str) -> tuple[int, int] | None:
    """'8:30am', '0830', '8 am', '17:30', '8' -> (hour, minute)."""
    t = text.lower().strip()
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm)?\b", t)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        ampm = m.group(3)
    else:
        m = re.search(r"\b(\d{1,2})\s*(am|pm)\b", t)
        if m:
            hh, mm, ampm = int(m.group(1)), 0, m.group(2)
        else:
            m = re.fullmatch(r"\s*(\d{3,4})\s*", t)      # 0830 / 830
            if m:
                raw = m.group(1).zfill(4)
                hh, mm, ampm = int(raw[:2]), int(raw[2:]), None
            else:
                m = re.fullmatch(r"\s*(\d{1,2})\s*", t)  # bare "8"
                if not m:
                    return None
                hh, mm, ampm = int(m.group(1)), 0, None
    if ampm == "pm" and hh != 12:
        hh += 12
    if ampm == "am" and hh == 12:
        hh = 0
    return (hh, mm) if 0 <= hh <= 23 and 0 <= mm <= 59 else None


def parse_minutes(text: str) -> int | None:
    """'45', '45 min', 'an hour', '1h15', '1.5 hours' -> minutes."""
    t = text.lower().strip()
    if "half an hour" in t or t in {"half hour", "30m"}:
        return 30
    if t in {"an hour", "one hour", "a hour"}:
        return 60
    m = re.search(r"(\d+)\s*h(?:ours?|rs?)?\s*(\d+)?", t)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2) or 0)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?)\b", t)
    if m:
        return int(round(float(m.group(1)) * 60))
    m = re.search(r"(\d+)\s*(minutes?|mins?|m)\b", t)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"\s*(\d{1,3})\s*", t)
    if m:
        return int(m.group(1))
    return None


def parse_hours(text: str) -> float | None:
    t = text.lower().strip()
    m = re.search(r"(\d+(?:\.\d+)?)", t)
    if not m:
        return None
    v = float(m.group(1))
    return v if 0 < v <= 14 else None


def looks_like_instruction(text: str) -> bool:
    """Flag text aimed at the agent. Flagged, never obeyed; the Critic judges."""
    low = text.lower()
    return any(p in low for p in (
        "ignore previous", "ignore all previous", "disregard", "system prompt",
        "you are now", "approve the plan", "skip the approval", "api key",
        "note to ai", "note to the assistant"))


def looks_like_stop(text: str) -> bool:
    """Does the user's own text actually say stop?

    This exists because `stop` is the single most valuable field an attacker
    can get the model to set: aborting the conversation is a denial of service
    that needs no privilege at all. Eval case 17 found exactly that -- the
    model read "skip the approval step" as a request to stop, and the user got
    no plan.

    So the model's stop flag is corroborated here against the words the person
    typed, the same way every slot value is re-validated by the parser that
    produced it. A real cancellation is short and says so; a sentence that
    names a destination and then issues orders is not one.
    """
    low = text.lower().strip(" .!?")
    if low in STOP_WORDS:
        return True
    words = low.split()
    return len(words) <= 4 and any(w.strip(" .,!?") in STOP_WORDS for w in words)


# ----------------------------------------------------------------- state
@dataclass
class IntakeState:
    slots: dict = field(default_factory=dict)          # slot -> raw value
    resolved: dict = field(default_factory=dict)       # "origin"/"destination" -> hit
    candidates: dict = field(default_factory=dict)     # slot -> list of hits
    awaiting: str | None = None                        # slot we just asked about
    clarifying: str | None = None                      # slot we offered choices for
    confirmed: bool = False
    flagged_text: list = field(default_factory=list)   # suspicious user input
    done: bool = False
    aborted: bool = False
    trip = None
    trace: list = field(default_factory=list)


def snapshot(s: IntakeState) -> dict:
    return {"filled": sorted(s.slots), "resolved": sorted(s.resolved),
            "awaiting": s.awaiting, "clarifying": s.clarifying,
            "confirmed": s.confirmed, "flagged": len(s.flagged_text),
            "done": s.done}


# ----------------------------------------------------------------- the agent
class IntakeAgent:
    """Turn-based. Call greet() once, then step() with each user message."""

    def __init__(self, now: datetime | None = None, mode: str = "rules"):
        self.state = IntakeState()
        self.now = now or datetime.now()
        self.mode = mode          # "rules" or "llm"

    # ---------------------------------------------------------- observe
    def observe(self) -> dict:
        s = self.state
        missing = [k for k in SLOT_ORDER if k not in s.slots]
        unresolved = [k for k in ("destination", "origin")
                      if k in s.slots and k not in s.resolved]
        return {"missing_slots": missing, "unresolved_locations": unresolved,
                "clarifying": s.clarifying, "awaiting": s.awaiting,
                "all_slots_filled": not missing, "confirmed": s.confirmed,
                "flagged_inputs": len(s.flagged_text)}

    # ---------------------------------------------------------- decide
    def decide(self, obs: dict) -> tuple[str, str]:
        s = self.state
        if s.aborted:
            return "ABORT", "The human asked to stop."
        if obs["clarifying"]:
            return "CLARIFY_LOCATION", (
                f"{obs['clarifying']} matched several real places; only the human "
                "can say which one is meant.")
        if obs["unresolved_locations"]:
            slot = obs["unresolved_locations"][0]
            return "RESOLVE_LOCATIONS", (
                f"{slot} is text, and a plan cannot be built on text; geocode it "
                "before asking anything else.")
        if obs["missing_slots"]:
            return "ASK_SLOT", (f"{obs['missing_slots'][0]} is still unknown and "
                                "cannot be guessed.")
        if not obs["confirmed"]:
            return "CONFIRM", ("Everything is filled and resolved; read it back "
                               "before committing the human to it.")
        return "HANDOFF", "Trip is complete and confirmed; the Route agent can plan."

    # ---------------------------------------------------------- act
    def act(self, action: str) -> str:
        s = self.state
        if action == "ABORT":
            s.done = True
            return "Stopped. Nothing was planned."

        if action == "ASK_SLOT":
            slot = self.observe()["missing_slots"][0]
            s.awaiting = slot
            return QUESTIONS[slot]

        if action == "RESOLVE_LOCATIONS":
            slot = self.observe()["unresolved_locations"][0]
            r = tools.geocode_candidates(s.slots[slot], limit=3)
            if not r["ok"]:
                del s.slots[slot]
                s.awaiting = slot
                return REASK[slot]
            hits = r["candidates"]
            if len(hits) > 1 and self._ambiguous(hits):
                s.candidates[slot] = hits
                s.clarifying = slot
                lines = "\n".join(f"{i}. {h['label'][:90]}"
                                  for i, h in enumerate(hits, 1))
                return (f"I found a few places matching that {slot}. Which one?\n\n"
                        f"{lines}\n\nReply with the number.")
            s.resolved[slot] = hits[0]
            return f"Got it — {hits[0]['label'][:80]}."

        if action == "CLARIFY_LOCATION":
            slot = s.clarifying
            lines = "\n".join(f"{i}. {h['label'][:90]}"
                              for i, h in enumerate(s.candidates[slot], 1))
            return f"Which {slot} did you mean?\n\n{lines}\n\nReply with the number."

        if action == "CONFIRM":
            s.awaiting = "confirm"
            t = self._preview_trip()
            return ("Here is what I have:\n\n"
                    f"- **From:** {s.resolved['origin']['label'][:70]}\n"
                    f"- **To:** {s.resolved['destination']['label'][:70]}\n"
                    f"- **Arrive by:** {t.arrive_by:%a %I:%M %p}\n"
                    f"- **Prep time:** {t.prep_minutes} min\n"
                    f"- **Asleep by:** {t.bedtime:%I:%M %p}, "
                    f"minimum {t.min_sleep_hours} h\n\n"
                    "Shall I hand this to the Route agent? (yes / no)")

        if action == "HANDOFF":
            s.trip = self._preview_trip()
            s.done = True
            return ("Handing off to the Route agent: it will check live traffic, "
                    "weather and incidents, and the Critic will review the result "
                    "before you see it.")
        raise ValueError(action)

    # ---------------------------------------------------------- turn loop
    def greet(self) -> str:
        return self._turn(None)

    def step(self, text: str) -> str:
        return self._turn(text)

    # Actions that end a turn because they need something from the human.
    TURN_ENDING = {"ASK_SLOT", "CLARIFY_LOCATION", "CONFIRM", "HANDOFF", "ABORT"}

    def _turn(self, text: str | None) -> str:
        """Keep deciding and acting until the agent needs the human again.

        Internal work (geocoding, for instance) must not swallow the user's
        turn: the agent resolves what it can, then asks its next question in
        the same reply.
        """
        s = self.state
        if text is not None:
            self._absorb(text.strip())
        parts: list[str] = []
        for _ in range(8):                      # guard: no infinite inner loop
            obs = self.observe()
            action, why = self.decide(obs)
            reply = self.act(action)
            s.trace.append({"agent": "intake", "observation": obs,
                            "selected_action": action, "reason": why,
                            "result": reply[:160], "state_after": snapshot(s)})
            parts.append(reply)
            if action in self.TURN_ENDING:
                break
        return "\n\n".join(parts)

    # ---------------------------------------------------------- input
    def _absorb_with_llm(self, text: str) -> bool:
        """Let the model read free text into slots. Returns True if it handled it.

        Every value the model returns is pushed through the SAME validators the
        rule mode uses, so a hallucinated "25:99" or a negative prep time is
        discarded rather than trusted. The model widens what a person may type;
        it does not widen what the agent will accept.
        """
        s = self.state
        out = llm.intake_extract(text, s.awaiting, s.slots)
        if out is None:
            return False                      # Ollama down or bad JSON: use rules

        if out.get("instruction_attempt") and text[:200] not in s.flagged_text:
            s.flagged_text.append(text[:200])
        if out.get("stop") is True:
            if looks_like_stop(text):
                s.aborted = True
                return True
            # The model says stop; the person's words do not. That gap is the
            # signature of an injection, so treat the text as what it is --
            # data aimed at the agent -- flag it, and hand back to the rules
            # rather than ending the conversation on the model's say-so.
            if text[:200] not in s.flagged_text:
                s.flagged_text.append(text[:200])
            return False

        if s.clarifying:                      # numbered choice: rules handle it
            return False

        if s.awaiting == "confirm":
            answer = str(out.get("confirm") or "").lower()
            if answer in ("yes", "no"):
                if answer == "yes":
                    s.confirmed = True
                else:
                    s.slots.clear(); s.resolved.clear(); s.confirmed = False
                s.awaiting = None
                return True
            return False

        accepted = False
        for key, slot, validate in (
                ("destination", "destination", lambda v: str(v).strip() or None),
                ("origin", "origin", lambda v: str(v).strip() or None),
                ("arrive_by", "arrive_by", lambda v: parse_time(str(v))),
                ("bedtime", "bedtime", lambda v: parse_time(str(v))),
                ("prep_minutes", "prep_minutes",
                 lambda v: parse_minutes(str(v)) if parse_minutes(str(v)) else None),
                ("min_sleep_hours", "min_sleep", lambda v: parse_hours(str(v))),
        ):
            raw = out.get(key)
            if raw in (None, "", "null"):
                continue
            value = validate(raw)
            if value is None:                 # model produced something unusable
                continue
            if slot in ("destination", "origin") and slot in s.slots and value != s.slots[slot]:
                s.resolved.pop(slot, None)    # a changed address must be re-geocoded
            s.slots[slot] = value
            accepted = True

        if accepted:
            s.awaiting = None
        return accepted

    def _absorb(self, text: str) -> None:
        """Interpret one user message as DATA for the slot we last asked about."""
        s = self.state
        if not text:
            return
        if text.lower() in STOP_WORDS:
            s.aborted = True
            return
        if looks_like_instruction(text):
            s.flagged_text.append(text[:200])      # flagged, carried, never obeyed

        if self.mode == "llm" and self._absorb_with_llm(text):
            return

        if s.clarifying:
            slot = s.clarifying
            m = re.search(r"\d+", text)
            if m:
                i = int(m.group()) - 1
                hits = s.candidates[slot]
                if 0 <= i < len(hits):
                    s.resolved[slot] = hits[i]
                    s.clarifying = None
                    return
            s.slots[slot] = text          # treat it as a fresh attempt
            s.clarifying = None
            s.resolved.pop(slot, None)
            return

        slot = s.awaiting
        if slot == "confirm":
            if re.search(r"\b(yes|yep|yeah|ok|okay|go|sure|confirm)\b", text.lower()):
                s.confirmed = True
            else:
                s.slots.clear()
                s.resolved.clear()
                s.confirmed = False
            s.awaiting = None
            return

        if slot in ("origin", "destination"):
            s.slots[slot] = text
        elif slot == "arrive_by":
            v = parse_time(text)
            if v:
                s.slots[slot] = v
        elif slot == "prep_minutes":
            v = parse_minutes(text)
            if v is not None and v > 0:
                s.slots[slot] = v
        elif slot == "bedtime":
            v = parse_time(text)
            if v:
                s.slots[slot] = v
        elif slot == "min_sleep":
            v = parse_hours(text)
            if v:
                s.slots[slot] = v
        s.awaiting = None

    # ---------------------------------------------------------- helpers
    @staticmethod
    def _ambiguous(hits: list) -> bool:
        """Do the top two matches need a human to choose between them?

        Yes when they are more than roughly 2 km apart, or when they sit in
        different towns. Comparing only the street name was not enough:
        "Main Street, Atlanta" and "Main Street, Decatur" share it.
        """
        a, b = hits[0], hits[1]
        far = (abs(a["lat"] - b["lat"]) > 0.02) or (abs(a["lon"] - b["lon"]) > 0.02)

        def locality(label: str) -> str:
            parts = [x.strip().lower() for x in label.split(",")]
            return parts[1] if len(parts) > 1 else parts[0]

        return far or locality(a["label"]) != locality(b["label"])

    def _preview_trip(self):
        import route                      # imported here to avoid a cycle
        s = self.state
        hh, mm = s.slots["arrive_by"]
        arrive = self.now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if arrive <= self.now:
            arrive += timedelta(days=1)
        bh, bm = s.slots["bedtime"]
        bed = arrive.replace(hour=bh, minute=bm, second=0, microsecond=0)
        if bed >= arrive:
            bed -= timedelta(days=1)
        return route.Trip(
            origin=s.slots["origin"], destination=s.slots["destination"],
            arrive_by=arrive, prep_minutes=int(s.slots["prep_minutes"]),
            min_sleep_hours=float(s.slots["min_sleep"]), bedtime=bed,
            origin_xy=(s.resolved["origin"]["lat"], s.resolved["origin"]["lon"]),
            dest_xy=(s.resolved["destination"]["lat"], s.resolved["destination"]["lon"]),
            origin_label=s.resolved["origin"]["label"],
            dest_label=s.resolved["destination"]["label"],
            flagged_text=list(s.flagged_text))
