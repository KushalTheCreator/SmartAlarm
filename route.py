"""Route agent -- agent 2 of 3.

Takes a validated Trip from the Intake agent and turns live data into a wake
time: free-flow baseline, four traffic-aware probes at different departure
times, the forecast for the arrival hour, and incidents when the estimate looks
weak. Then it works backward from the deadline.

Loop:  OBSERVE -> DECIDE -> ACT -> RECORD -> UPDATE STATE -> OBSERVE ...
Hand-off: it cannot approve its own plan. CRITIC_REVIEW passes the plan and the
evidence log to the Critic (critic.py), whose verdict decides what happens next.
Stops when: the Critic approves, a human must be asked, the Critic rejects, or
the MAX_ITERATIONS guard trips.

No number enters a plan unless a tool returned it.
"""
from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import critic
import llm
import tools

MAX_ITERATIONS = 16
MIN_BUFFER_MIN = 5
OUT = Path(__file__).resolve().parent / "outputs"

ACTIONS = {
    "ASK_USER": "Stop and ask the human for something the agent must not invent.",
    "GEOCODE": "Resolve addresses that arrived without coordinates.",
    "BASELINE_ROUTE": "Get free-flow driving time and distance.",
    "PROBE_DEPARTURES": "Query travel time for several candidate departure times.",
    "CHECK_WEATHER": "Get the forecast for the arrival hour and price it as risk.",
    "CHECK_INCIDENTS": "Look for live incidents near the destination.",
    "COMPUTE_PLAN": "Work backward from the deadline to a departure and a wake time.",
    "CRITIC_REVIEW": "Hand the plan to the Critic agent for independent review.",
    "REVISE_PLAN": "Apply the Critic's findings and rebuild the plan.",
    "FINISH": "Stop and return whatever the Critic allowed.",
}


@dataclass
class Trip:
    origin: str
    destination: str
    arrive_by: datetime
    prep_minutes: int
    min_sleep_hours: float
    bedtime: datetime | None = None
    # filled by the Intake agent when it has already resolved the addresses
    origin_xy: tuple | None = None
    dest_xy: tuple | None = None
    origin_label: str | None = None
    dest_label: str | None = None
    flagged_text: list = field(default_factory=list)


@dataclass
class State:
    trip: Trip
    origin_xy: tuple | None = None
    dest_xy: tuple | None = None
    free_flow_min: float | None = None
    distance_km: float | None = None
    probes: list = field(default_factory=list)
    weather: dict | None = None
    incidents: dict | None = None
    buffer_min: int = 0
    extra_buffer: int = 0
    plan: dict | None = None
    critic_state: critic.CriticState = field(default_factory=critic.CriticState)
    critic_verdict: str | None = None
    critic_why: str | None = None
    question: str | None = None
    tool_error: str | None = None
    mode: str = "rules"
    done: bool = False

    def __post_init__(self):
        # trust the Intake agent's resolved coordinates when it supplied them
        self.origin_xy = self.origin_xy or self.trip.origin_xy
        self.dest_xy = self.dest_xy or self.trip.dest_xy


def snapshot(s: State) -> dict:
    return {"has_coords": bool(s.origin_xy and s.dest_xy),
            "free_flow_min": round(s.free_flow_min, 1) if s.free_flow_min else None,
            "probes": len(s.probes), "weather": bool(s.weather),
            "incidents_checked": s.incidents is not None,
            "buffer_min": s.buffer_min, "plan": bool(s.plan),
            "critic_round": s.critic_state.round, "critic_verdict": s.critic_verdict,
            "tool_error": s.tool_error, "done": s.done}


# --------------------------------------------------------------- 1. OBSERVE
def observe(s: State) -> dict:
    spread = quality = None
    if s.probes:
        times = [p["travel_min"] for p in s.probes]
        spread = round(max(times) - min(times), 1)
        quality = "live_traffic" if all(p.get("quality") == "live_traffic"
                                        for p in s.probes) else "modeled"
    return {
        "coords_known": bool(s.origin_xy and s.dest_xy),
        "baseline_known": s.free_flow_min is not None,
        "probe_count": len(s.probes),
        "probe_spread_min": spread,
        "data_quality": quality,
        "weather_checked": s.weather is not None,
        "precip_mm": (s.weather or {}).get("precip_mm"),
        "incidents_checked": s.incidents is not None,
        "incident_count": (s.incidents or {}).get("count"),
        "plan_built": bool(s.plan),
        "critic_verdict": s.critic_verdict,
        "critic_round": s.critic_state.round,
        "missing_input": missing_input(s),
        "tool_error": s.tool_error,
    }


def missing_input(s: State) -> str | None:
    t = s.trip
    if not t.destination.strip():
        return "destination"
    if not t.origin.strip():
        return "origin"
    if t.prep_minutes <= 0:
        return "prep_minutes"
    if t.arrive_by <= datetime.now():
        return "arrive_by (must be in the future)"
    return None


# ------------------------------------------- 2. AVAILABLE ACTIONS + DECIDE
def available_actions(s: State, o: dict) -> list[str]:
    acts = ["ASK_USER", "FINISH"]
    if not o["coords_known"]:
        acts.append("GEOCODE")
    elif not o["baseline_known"]:
        acts.append("BASELINE_ROUTE")
    else:
        if o["probe_count"] == 0:
            acts.append("PROBE_DEPARTURES")
        if not o["weather_checked"]:
            acts.append("CHECK_WEATHER")
        if o["probe_count"] and not o["incidents_checked"]:
            acts.append("CHECK_INCIDENTS")
        if o["probe_count"] and o["weather_checked"] and not o["plan_built"]:
            acts.append("COMPUTE_PLAN")
        if o["plan_built"] and o["critic_verdict"] in (None, "REQUEST_REVISION"):
            acts.append("CRITIC_REVIEW")
        if o["critic_verdict"] == "REQUEST_REVISION":
            acts.append("REVISE_PLAN")
    return acts


def decide(s: State, o: dict, acts: list[str], mode: str = "rules") -> tuple[str, str]:
    """Pick ONE action.

    In llm mode the model proposes and the rules dispose: the choice must be in
    `acts`, and three situations are never handed to a model at all -- invalid
    input, a failed tool, and a Critic verdict already in hand. Those decide
    themselves, and letting a model revisit them would only add a way to go
    wrong.
    """
    if mode == "llm" and not (o["missing_input"] or o["tool_error"]
                              or o["critic_verdict"]):
        # ASK_USER and FINISH are always legal, and a small model will happily
        # pick one on step 1 and end the run with nothing. Terminal actions are
        # the rules' job; the model only chooses among steps that make progress.
        choices = [a for a in acts if a not in ("ASK_USER", "FINISH")]
        if choices:
            picked = llm.route_choose(o, choices)
            if picked:
                return picked["action"], f"[model] {picked['reason']}"
        # fall through to the rule policy when the model is down or off-list

    return decide_rules(s, o, acts)


def decide_rules(s: State, o: dict, acts: list[str]) -> tuple[str, str]:
    if o["missing_input"]:
        return "ASK_USER", f"Cannot plan: {o['missing_input']} is missing or invalid."
    if o["tool_error"]:
        return "ASK_USER", (f"A tool failed and repeating it would not help: "
                            f"{o['tool_error']} The agent will not guess a location "
                            "or a travel time.")
    if o["critic_verdict"] == "REJECT":
        return "FINISH", "The Critic rejected the plan; no wake time will be offered."
    if o["critic_verdict"] == "ESCALATE_TO_HUMAN":
        return "ASK_USER", f"The Critic escalated: {s.critic_why}"
    if o["critic_verdict"] == "APPROVE":
        return "FINISH", "The Critic approved the plan; it now needs your approval."
    if "REVISE_PLAN" in acts:
        return "REVISE_PLAN", f"The Critic asked for changes: {s.critic_why}"
    if "GEOCODE" in acts:
        return "GEOCODE", ("No coordinates arrived with this trip, so they must be "
                           "resolved before anything can be routed.")
    if "BASELINE_ROUTE" in acts:
        return "BASELINE_ROUTE", "A free-flow baseline is needed before sampling."
    if "PROBE_DEPARTURES" in acts:
        return "PROBE_DEPARTURES", "Travel time depends on departure time, so sample several."
    if "CHECK_WEATHER" in acts:
        return "CHECK_WEATHER", "Rain changes both the travel time and its variance."
    if "CHECK_INCIDENTS" in acts and (o["data_quality"] == "modeled"
                                      or (o["probe_spread_min"] or 0) >= 8):
        return "CHECK_INCIDENTS", (f"Estimate is {o['data_quality']} with a "
                                   f"{o['probe_spread_min']}-min spread; check for "
                                   "live incidents before committing.")
    if "COMPUTE_PLAN" in acts:
        return "COMPUTE_PLAN", "Enough observations to work backward from the deadline."
    if "CRITIC_REVIEW" in acts:
        return "CRITIC_REVIEW", ("A plan exists, and the Route agent may not approve "
                                 "its own work; hand it to the Critic.")
    return "FINISH", "Nothing further can be done safely."


# --------------------------------------------------------------- 3. ACT
def act(s: State, action: str) -> str:
    t = s.trip
    if action == "GEOCODE":
        o_r, d_r = tools.geocode(t.origin), tools.geocode(t.destination)
        if not (o_r["ok"] and d_r["ok"]):
            bad = t.origin if not o_r["ok"] else t.destination
            s.tool_error = (f"geocoding could not find {bad!r}. Check the spelling, "
                            "or try a nearby intersection or landmark.")
            s.question = s.tool_error
            return f"Geocoding failed -- {s.tool_error}"
        s.origin_xy, s.dest_xy = (o_r["lat"], o_r["lon"]), (d_r["lat"], d_r["lon"])
        return f"Resolved origin and destination ({d_r['label'][:60]})."

    if action == "BASELINE_ROUTE":
        r = tools.route_free_flow(s.origin_xy, s.dest_xy)
        if not r["ok"]:
            s.tool_error = f"the routing service failed ({r['error']})."
            s.question = s.tool_error
            return f"Baseline route failed: {r['error']}"
        s.free_flow_min, s.distance_km = r["free_flow_min"], r["distance_km"]
        return f"Free-flow {r['free_flow_min']:.1f} min over {r['distance_km']:.1f} km."

    if action == "PROBE_DEPARTURES":
        for offset in (0, 15, 30, 45):
            depart = t.arrive_by - timedelta(minutes=offset + (s.free_flow_min or 20))
            r = tools.route_with_traffic(s.origin_xy, s.dest_xy, depart, s.free_flow_min)
            if r["ok"]:
                s.probes.append(r)
        if not s.probes:
            s.tool_error = "every traffic probe failed, so no travel time was observed."
            s.question = s.tool_error
            return "All departure probes failed; no traffic estimate available."
        times = [p["travel_min"] for p in s.probes]
        return (f"{len(s.probes)} probes, {min(times):.1f}-{max(times):.1f} min "
                f"(source: {s.probes[0]['source']}).")

    if action == "CHECK_WEATHER":
        s.weather = tools.weather(*s.dest_xy, t.arrive_by)
        if not s.weather.get("ok"):
            return f"Weather unavailable: {s.weather.get('error')}"
        return (f"At {s.weather['hour']}: {s.weather['precip_mm']} mm precipitation, "
                f"wind {s.weather['wind_kmh']} km/h.")

    if action == "CHECK_INCIDENTS":
        s.incidents = tools.incidents(*s.dest_xy)
        if not s.incidents.get("ok"):
            return f"Incident feed unavailable: {s.incidents.get('error')}"
        return f"{s.incidents['count']} active incidents within 15 km."

    if action == "COMPUTE_PLAN":
        return compute_plan(s)

    if action == "CRITIC_REVIEW":
        verdict, why = critic.review(s.plan, s.trip, s.probes, s.weather,
                                     tools.CALL_LOG, s.critic_state, mode=s.mode)
        s.critic_verdict, s.critic_why = verdict, why
        if verdict in ("REJECT", "ESCALATE_TO_HUMAN"):
            s.question = why
        return f"Critic round {s.critic_state.round}: {verdict} -- {why}"

    if action == "REVISE_PLAN":
        s.extra_buffer += 10
        s.critic_verdict = None
        s.plan = None
        return (f"Applying the Critic's findings: buffer raised by 10 min "
                f"(total extra {s.extra_buffer}); plan rebuilt from the same evidence.")

    if action == "ASK_USER":
        s.done = True
        return f"PAUSED for human input: {s.question}"

    if action == "FINISH":
        s.done = True
        return "Route agent finished."
    raise ValueError(action)


def compute_plan(s: State) -> str:
    t = s.trip
    times = [p["travel_min"] for p in s.probes]
    worst = max(times)
    spread = max(times) - min(times)
    quality = ("live_traffic" if all(p.get("quality") == "live_traffic" for p in s.probes)
               else "modeled")

    variance_buf = max(spread, statistics.pstdev(times) * 2 if len(times) > 1 else 0)
    precip = (s.weather or {}).get("precip_mm") or 0
    weather_buf = 10 if precip >= 2.5 else 5 if precip >= 0.2 else 0
    quality_buf = 0 if quality == "live_traffic" else 8
    incident_buf = 5 if (s.incidents or {}).get("count") else 0
    s.buffer_min = max(MIN_BUFFER_MIN,
                       round(variance_buf + weather_buf + quality_buf + incident_buf)
                       ) + s.extra_buffer

    depart = (t.arrive_by - timedelta(minutes=worst + s.buffer_min)
              ).replace(second=0, microsecond=0)
    wake = depart - timedelta(minutes=t.prep_minutes)
    shortfall = 0
    if t.bedtime:
        sleep_min = (wake - t.bedtime).total_seconds() / 60
        shortfall = max(0, round(t.min_sleep_hours * 60 - sleep_min))
    s.plan = {"wake_time": wake, "depart_time": depart,
              # full precision: the Critic reconciles this against the logged probe
              "travel_min_used": worst, "buffer_min": s.buffer_min,
              "buffer_parts": {"variance": round(variance_buf, 1), "weather": weather_buf,
                               "data_quality": quality_buf, "incidents": incident_buf,
                               "critic_revisions": s.extra_buffer},
              "data_quality": quality, "sleep_shortfall_min": shortfall}
    return (f"Wake {wake:%H:%M}, leave {depart:%H:%M} (travel {worst:.1f} + buffer "
            f"{s.buffer_min} min, quality={quality}).")


# --------------------------------------------------------------- 4. LOOP
def run(trip: Trip, verbose: bool = True, reset_tools: bool = True,
        mode: str = "rules") -> tuple[State, list[dict]]:
    if reset_tools:
        tools.reset_budget()
    s = State(trip=trip, mode=mode)
    trace: list[dict] = []
    stop_reason = "completed"
    for step in range(1, MAX_ITERATIONS + 1):
        before = snapshot(s)
        o = observe(s)
        acts = available_actions(s, o)
        action, reason = decide(s, o, acts, mode=mode)
        if action == "ASK_USER" and not s.question:
            s.question = reason
        try:
            result = act(s, action)
        except tools.ToolBudgetExceeded as exc:
            s.done, s.question = True, str(exc)
            result = f"STOPPED: {exc}"
            stop_reason = "tool-call budget exceeded"
        trace.append({"step": step, "state_before": before, "observation": o,
                      "available_actions": acts, "selected_action": action,
                      "reason": reason, "result": result,
                      "agent": "critic" if action == "CRITIC_REVIEW" else "route",
                      "state_after": snapshot(s)})
        if verbose:
            print(f"[{step:02d}] {action:<17} {result}")
        if s.done:
            break
    else:
        stop_reason = f"STOPPED: hit MAX_ITERATIONS={MAX_ITERATIONS} guard"
        if verbose:
            print(stop_reason)
    for i, t_ in enumerate(trace):
        t_["next_decision"] = (trace[i + 1]["selected_action"]
                               if i + 1 < len(trace) else stop_reason)
    return s, trace


def save_trace(trace: list[dict], label: str) -> Path:
    OUT.mkdir(exist_ok=True)
    (OUT / f"trace_{label}.jsonl").write_text(
        "\n".join(json.dumps(t, default=str) for t in trace), encoding="utf-8")
    md = [f"# WakeAlert decision trace -- {label}", "",
          "Sequence: " + " -> ".join(t["selected_action"] for t in trace), "",
          f"Tool calls made: {len(tools.CALL_LOG)}", ""]
    for t in trace:
        md += [f"## Step {t['step']}: {t['selected_action']}  _(agent: {t['agent']})_",
               f"- **State before:** `{json.dumps(t['state_before'], default=str)}`",
               f"- **Observation:** `{json.dumps(t['observation'], default=str)}`",
               f"- **Available actions:** {', '.join(t['available_actions'])}",
               f"- **Selected action:** **{t['selected_action']}** -- {t['reason']}",
               f"- **Result:** {t['result']}",
               f"- **State after:** `{json.dumps(t['state_after'], default=str)}`",
               f"- **Next decision:** {t['next_decision']}", ""]
    md += ["## Tool call log", ""] + [f"{i}. `{c['url']}` -- {c['status']} ({c['at']})"
                                      for i, c in enumerate(tools.CALL_LOG, 1)]
    p = OUT / f"trace_{label}.md"
    p.write_text("\n".join(md), encoding="utf-8")
    return p


def build_trip(origin: str, destination: str, arrive: str, prep: int,
               bedtime: str, min_sleep: float, now: datetime | None = None) -> Trip:
    """Build a Trip without the Intake agent (CLI and tests)."""
    now = now or datetime.now()
    hh, mm = map(int, arrive.split(":"))
    arrive_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if arrive_dt <= now:
        arrive_dt += timedelta(days=1)
    bh, bm = map(int, bedtime.split(":"))
    bed = arrive_dt.replace(hour=bh, minute=bm)
    if bed >= arrive_dt:
        bed -= timedelta(days=1)
    return Trip(origin, destination, arrive_dt, prep, min_sleep, bed)


def main() -> None:
    ap = argparse.ArgumentParser(description="WakeAlert Route agent (+ Critic)")
    ap.add_argument("--from", dest="origin",
                    default="Georgia State University, Atlanta, GA")
    ap.add_argument("--to", dest="destination",
                    default="Hartsfield-Jackson Atlanta International Airport")
    ap.add_argument("--arrive", default="09:00")
    ap.add_argument("--prep", type=int, default=45)
    ap.add_argument("--bedtime", default="23:30")
    ap.add_argument("--min-sleep", type=float, default=7.0)
    ap.add_argument("--label", default=datetime.now().strftime("%Y%m%d_%H%M%S"))
    ap.add_argument("--mode", choices=["rules", "llm"], default="rules",
                    help="rules = deterministic policy; llm = Ollama chooses")
    a = ap.parse_args()

    trip = build_trip(a.origin, a.destination, a.arrive, a.prep, a.bedtime, a.min_sleep)
    if a.mode == "llm" and not llm.available():
        print(f"Ollama is not answering at {llm.HOST}; falling back to rules.")
    s, trace = run(trip, mode=a.mode)
    print("\n" + "=" * 62)
    if s.plan and s.critic_verdict == "APPROVE":
        print(f"PROPOSED: wake {s.plan['wake_time']:%H:%M} | leave "
              f"{s.plan['depart_time']:%H:%M} | critic: APPROVE (human still decides)")
    else:
        print(f"NO PLAN OFFERED. Critic verdict: {s.critic_verdict}. {s.question or ''}")
    print("Trace saved to", save_trace(trace, a.label))


if __name__ == "__main__":
    main()
