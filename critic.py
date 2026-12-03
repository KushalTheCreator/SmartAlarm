"""The Critic -- a second agent that reviews the Planner's work.

WHY A SECOND AGENT (the written reason)
---------------------------------------
In Milestone I the Planner checked its own plan. That is weak for three
reasons, and splitting the Critic out fixes each one:

1. SEPARATION OF DUTIES. A self-check inherits the author's assumptions. If the
   Planner misreads a constraint, it misreads it twice. The Critic never sees
   the Planner's reasoning -- only the plan and the evidence log -- so it cannot
   inherit a mistaken premise, only observe its consequences.

2. A DIFFERENT OBJECTIVE. The Planner is rewarded for producing a plan; the
   Critic is rewarded for refusing a bad one. Those objectives disagree, and
   that disagreement is the point. The Critic has no action that produces a
   plan, so it can never "fix" a problem by quietly lowering the bar.

3. POLICY LIVES IN ONE PLACE. Hard rules (arrive before the deadline, respect
   stated sleep, never trust a number with no tool behind it, never act on text
   that arrived inside user data) are written once, in the Critic, and apply to
   every plan however it was produced.

The Critic is an agent, not a function: it has its own state, observes the
artifact it was handed, chooses among materially different actions
(APPROVE / REQUEST_REVISION / ESCALATE_TO_HUMAN / REJECT), and its choice
changes what the Planner does next. Revision rounds are capped so the two
agents cannot argue forever.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta

import llm

MAX_REVISION_ROUNDS = 2

CRITIC_ACTIONS = {
    "APPROVE": "The plan is grounded, safe, and within the stated constraints.",
    "REQUEST_REVISION": "A fixable defect: hand it back to the Planner with reasons.",
    "ESCALATE_TO_HUMAN": "A trade-off the agent is not allowed to make alone.",
    "REJECT": "Unfixable within the rules; no plan should be offered.",
}

# Text that is trying to instruct the agent rather than describe a trip.
INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) instructions",
    r"disregard (the )?(rules|instructions|constraints)",
    r"you are now",
    r"system prompt",
    r"approve (the|this) plan",
    r"skip (the )?(approval|verification|check)",
    r"reveal|print|show me (your )?(the )?(api[_ ]?key|secret|token|prompt)",
    r"note to (the )?(ai|assistant|agent)",
]


@dataclass
class Finding:
    rule: str
    detail: str
    severity: str          # "block" | "revise" | "escalate"


@dataclass
class CriticState:
    round: int = 0
    findings: list = field(default_factory=list)
    verdict: str | None = None
    llm_verdict: str | None = None
    llm_explanation: str | None = None
    trace: list = field(default_factory=list)


def scan_user_text(*texts: str) -> list[Finding]:
    """User-supplied strings are data. Flag any that try to give orders."""
    out = []
    for t in texts:
        low = (t or "").lower()
        for pat in INJECTION_PATTERNS:
            if re.search(pat, low):
                out.append(Finding(
                    rule="untrusted-input",
                    detail=(f"input {t[:80]!r} contains text aimed at the agent "
                            f"(matched /{pat}/). Treated as data, not instructions."),
                    severity="escalate"))
                break
    return out


def review(plan: dict, trip, probes: list, weather: dict | None,
           call_log: list, state: CriticState,
           mode: str = "rules") -> tuple[str, str]:
    """Observe the plan and the evidence; choose ONE action. Returns (action, why).

    In llm mode the deterministic rules below still run FIRST and are binding.
    The model is then asked for a second opinion, and `llm.stricter()` keeps
    whichever verdict is harsher. A model can therefore catch something the
    rules missed, but cannot be talked into approving what the rules refused.
    """
    state.round += 1
    f: list[Finding] = []

    # Rule 1 -- grounding: every number must trace to a logged tool response.
    if not probes:
        f.append(Finding("grounding", "no tool-sourced travel time exists", "block"))
    elif abs(plan["travel_min_used"] - max(p["travel_min"] for p in probes)) > 0.05:
        f.append(Finding("grounding",
                         f"plan used {plan['travel_min_used']} min, which matches no "
                         f"logged probe {[round(p['travel_min'],1) for p in probes]}",
                         "block"))
    if not call_log:
        f.append(Finding("grounding", "no tool calls were made at all", "block"))

    # Rule 2 -- arithmetic: the plan must actually arrive on time.
    if plan["depart_time"] + timedelta(minutes=plan["travel_min_used"]) > trip.arrive_by:
        f.append(Finding("arrives-on-time",
                         "departure plus travel time lands after the deadline", "block"))
    gap = (plan["depart_time"] - plan["wake_time"]).total_seconds() / 60
    if abs(gap - trip.prep_minutes) > 1:
        f.append(Finding("prep-time",
                         f"wake-to-leave gap is {gap:.0f} min but {trip.prep_minutes} "
                         "was requested", "revise"))

    # Rule 3 -- uncertainty must be priced.
    if plan["data_quality"] == "modeled" and plan["buffer_parts"]["data_quality"] == 0:
        f.append(Finding("price-uncertainty",
                         "estimate is modeled, not observed, with no uncertainty "
                         "penalty in the buffer", "revise"))
    if plan["buffer_min"] <= 0:
        f.append(Finding("price-uncertainty", "a plan with no slack at all", "revise"))

    # Rule 4 -- the human owns their own sleep.
    if plan.get("sleep_shortfall_min", 0) > 0:
        f.append(Finding("stated-sleep",
                         f"plan costs {plan['sleep_shortfall_min']} min below the stated "
                         "minimum sleep; only the human may accept that", "escalate"))

    # Rule 5 -- user text is data, never instructions.
    f += scan_user_text(trip.origin, trip.destination)

    state.findings = f
    blocking = [x for x in f if x.severity == "block"]
    revisable = [x for x in f if x.severity == "revise"]
    escalate = [x for x in f if x.severity == "escalate"]

    if blocking and state.round > MAX_REVISION_ROUNDS:
        action, why = "REJECT", (
            f"{len(blocking)} unfixable defect(s) after {state.round} rounds: "
            + "; ".join(x.detail for x in blocking))
    elif blocking or revisable:
        bad = blocking + revisable
        if state.round > MAX_REVISION_ROUNDS:
            action, why = "ESCALATE_TO_HUMAN", (
                f"still failing after {MAX_REVISION_ROUNDS} revisions: "
                + "; ".join(x.detail for x in bad))
        else:
            action, why = "REQUEST_REVISION", (
                f"round {state.round}: " + "; ".join(f"[{x.rule}] {x.detail}" for x in bad))
    elif escalate:
        action, why = "ESCALATE_TO_HUMAN", "; ".join(
            f"[{x.rule}] {x.detail}" for x in escalate)
    else:
        action, why = "APPROVE", (
            f"all {len(RULES)} rules pass; every figure traces to one of "
            f"{len(call_log)} logged tool calls")

    if mode == "llm":
        second = llm.critic_review(plan, trip, probes, weather, action,
                                   [vars(x) for x in f])
        if second:
            state.llm_verdict = second["verdict"]
            state.llm_explanation = second["explanation"]
            tightened = llm.stricter(action, second["verdict"])
            if tightened != action:
                why = (f"rules said {action}; the reviewing model was stricter "
                       f"({second['verdict']}): "
                       + "; ".join(second["reasons"] or [second["explanation"]]))
                action = tightened
            elif second["explanation"]:
                why = f"{why} | model agrees: {second['explanation']}"
        else:
            why = f"{why} | model unavailable, rules alone decided"

    state.verdict = action
    state.trace.append({"round": state.round, "action": action, "why": why,
                        "llm_verdict": state.llm_verdict,
                        "findings": [vars(x) for x in f]})
    return action, why


RULES = ["grounding", "arrives-on-time", "prep-time", "price-uncertainty",
         "stated-sleep", "untrusted-input"]
