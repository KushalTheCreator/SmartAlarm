"""WakeWise -- public demo UI (Streamlit).

Deployed publicly, so it is built for strangers:
  * No API key input anywhere in the UI. Keys come from st.secrets / env only.
  * Hard caps: tool calls per run, planning runs per session, runs per container.
  * The only side effect anyone can cause is a calendar file they download
    themselves. Nothing is emailed, posted, booked or deleted.
  * The human gate shows the actual arguments -- every figure and the tool log --
    not a summary.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, time as dtime, timedelta

import streamlit as st

import agent
import critic
import tools

MAX_RUNS_PER_SESSION = 10
MAX_RUNS_PER_CONTAINER = 400          # protects the free API quota from the internet
MIN_SECONDS_BETWEEN_RUNS = 4

st.set_page_config(page_title="WakeWise", page_icon="⏰", layout="centered")


# ---------------------------------------------------------------- secrets
def load_keys() -> None:
    """Keys live in st.secrets or the environment. Never in the UI."""
    for name in ("TOMTOM_API_KEY", "GA511_API_KEY"):
        if not os.environ.get(name):
            try:
                if name in st.secrets:
                    os.environ[name] = str(st.secrets[name])
            except Exception:              # no secrets file configured
                pass


load_keys()


@st.cache_resource
def container_counter() -> dict:
    return {"runs": 0}


def clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


# ---------------------------------------------------------------- header
st.title("WakeWise")
st.caption("Tell it when you must arrive. Two agents work backward from live traffic "
           "and weather to a wake-up time — and a human still approves it.")

with st.sidebar:
    st.subheader("How it works")
    st.markdown(
        "**Planner agent** gathers evidence and proposes a wake time.\n\n"
        "**Critic agent** independently reviews it against six rules and can "
        "approve, send it back, escalate to you, or reject it.\n\n"
        "**You** approve or discard the result. Nothing is scheduled without that.")
    st.divider()
    st.caption(f"Caps: {tools.MAX_CALLS_PER_RUN} tool calls/run · "
               f"{MAX_RUNS_PER_SESSION} runs/session · "
               f"{agent.MAX_ITERATIONS}-step planner guard · "
               f"{critic.MAX_REVISION_ROUNDS} critic revisions")
    st.caption("Data sources: TomTom (traffic), OpenStreetMap (geocoding + routing), "
               "Open-Meteo (weather), Georgia 511 (incidents).")
    live = "live traffic" if os.environ.get("TOMTOM_API_KEY") else "modeled fallback"
    st.caption(f"Traffic mode on this deployment: **{live}**")

st.session_state.setdefault("runs", 0)
st.session_state.setdefault("last_run_at", 0.0)
st.session_state.setdefault("result", None)
st.session_state.setdefault("decision", None)

# ---------------------------------------------------------------- inputs
col1, col2 = st.columns(2)
with col1:
    origin = st.text_input("Leaving from", "126 Vanira Ave SE, Atlanta, GA 30315",
                           max_chars=120)
    arrive_t = st.time_input("I must arrive by", dtime(9, 0))
    prep = st.number_input("Minutes to get ready", 0, 240, 45, step=5)
with col2:
    destination = st.text_input("Going to", "Georgia State University, Atlanta, GA",
                                max_chars=120)
    bedtime_t = st.time_input("I expect to fall asleep at", dtime(23, 30))
    min_sleep = st.number_input("Minimum sleep (hours)", 0.0, 12.0, 7.0, step=0.5)

go = st.button("Plan my wake-up time", type="primary", use_container_width=True)

# ---------------------------------------------------------------- run
if go:
    counter = container_counter()
    waited = time.time() - st.session_state["last_run_at"]
    if st.session_state["runs"] >= MAX_RUNS_PER_SESSION:
        st.error(f"Session limit reached ({MAX_RUNS_PER_SESSION} runs). "
                 "Reload the page to start a new session.")
    elif counter["runs"] >= MAX_RUNS_PER_CONTAINER:
        st.error("This demo has hit its daily API budget. Try again tomorrow.")
    elif waited < MIN_SECONDS_BETWEEN_RUNS:
        st.warning(f"Easy — wait {MIN_SECONDS_BETWEEN_RUNS - waited:.0f}s between runs.")
    else:
        st.session_state["runs"] += 1
        counter["runs"] += 1
        st.session_state["last_run_at"] = time.time()
        st.session_state["decision"] = None
        trip = agent.build_trip(origin, destination,
                                f"{arrive_t.hour:02d}:{arrive_t.minute:02d}", int(prep),
                                f"{bedtime_t.hour:02d}:{bedtime_t.minute:02d}",
                                float(min_sleep))
        with st.spinner("Planner gathering evidence, Critic reviewing…"):
            state, trace = agent.run(trip, verbose=False)
        st.session_state["result"] = {
            "state": state, "trace": trace,
            "calls": list(tools.CALL_LOG),
            "label": datetime.now().strftime("%Y%m%d_%H%M%S")}

# ---------------------------------------------------------------- result
res = st.session_state.get("result")
if res:
    state, trace, calls = res["state"], res["trace"], res["calls"]
    plan, verdict = state.plan, state.critic_verdict

    if verdict == "APPROVE" and plan:
        st.subheader("Proposed — your approval required")
        st.info(f"**Wake at {clock(plan['wake_time'])}**, leave at "
                f"{clock(plan['depart_time'])}.")
        a, b, c = st.columns(3)
        a.metric("Drive time used", f"{plan['travel_min_used']:.0f} min")
        b.metric("Safety buffer", f"{plan['buffer_min']} min")
        c.metric("Data quality",
                 "live traffic" if plan["data_quality"] == "live_traffic" else "modeled")

        probe_list = ", ".join(f"{p['travel_min']:.1f}" for p in state.probes)
        with st.container(border=True):
            st.markdown("**The exact arguments behind this plan**")
            st.markdown(
                f"- Arrive by **{clock(state.trip.arrive_by)}**, "
                f"prep **{state.trip.prep_minutes} min**, "
                f"minimum sleep **{state.trip.min_sleep_hours} h**\n"
                f"- Travel time used: **{plan['travel_min_used']:.2f} min** "
                f"(worst of {len(state.probes)} probes: "
                f"{probe_list})\n"
                f"- Buffer parts: {plan['buffer_parts']}\n"
                f"- Sleep shortfall: **{plan['sleep_shortfall_min']} min**\n"
                f"- Critic verdict: **{verdict}** — {state.critic_why}\n"
                f"- Tool calls made: **{len(calls)}**")

        g1, g2, g3 = st.columns(3)
        if g1.button("Approve", type="primary", use_container_width=True):
            st.session_state["decision"] = "approved"
        if g2.button("Edit buffer", use_container_width=True):
            st.session_state["decision"] = "edit"
        if g3.button("Discard", use_container_width=True):
            st.session_state["decision"] = "discarded"

        d = st.session_state.get("decision")
        if d == "approved":
            st.success(f"You approved it. Set an alarm for {clock(plan['wake_time'])}. "
                       "WakeWise does not set alarms, send messages, or change anything "
                       "outside this page.")
            ics = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//WakeWise//EN\nBEGIN:VEVENT\n"
                   f"DTSTART:{plan['wake_time']:%Y%m%dT%H%M%S}\n"
                   f"DTEND:{plan['depart_time']:%Y%m%dT%H%M%S}\n"
                   f"SUMMARY:Wake up — leave by {clock(plan['depart_time'])}\n"
                   f"DESCRIPTION:Travel {plan['travel_min_used']:.0f} min + "
                   f"{plan['buffer_min']} min buffer ({plan['data_quality']})\n"
                   "END:VEVENT\nEND:VCALENDAR\n")
            st.download_button("Download calendar file (.ics)", ics,
                               file_name="wakewise.ics", mime="text/calendar")
        elif d == "edit":
            st.warning("Edit the buffer, then re-run. The Critic reviews the new plan "
                       "from scratch — your edit cannot skip its checks.")
            st.slider("Extra buffer minutes", 0, 60, 10, key="extra_buffer_pending")
            st.caption("Re-run with a later bedtime or more prep time to apply.")
        elif d == "discarded":
            st.info("Discarded. Nothing was saved.")

    elif verdict == "ESCALATE_TO_HUMAN":
        st.warning("**The Critic stopped this plan and escalated it to you.**")
        st.markdown(f"> {state.critic_why}")
        if plan:
            st.caption(f"The plan it was reviewing: wake {clock(plan['wake_time'])}, "
                       f"leave {clock(plan['depart_time'])}, buffer "
                       f"{plan['buffer_min']} min. Not offered for approval.")
    elif verdict == "REJECT":
        st.error(f"**The Critic rejected the plan.** {state.critic_why}")
    else:
        st.error(f"No plan produced. {state.question or ''}")

    # ------------------------------------------------------------ trace
    st.subheader("Execution trace")
    st.code(" -> ".join(t["selected_action"] for t in trace), language="text")
    for t in trace:
        who = "🔎 Critic" if t["agent"] == "critic" else "🧭 Planner"
        with st.expander(f"Step {t['step']} · {who} · {t['selected_action']}"):
            st.markdown(f"**Why:** {t['reason']}")
            st.markdown(f"**Result:** {t['result']}")
            st.markdown("**Observation**")
            st.json(t["observation"], expanded=False)
            st.markdown("**Available actions:** " + ", ".join(t["available_actions"]))
            st.markdown(f"**Next decision:** {t['next_decision']}")

    if state.critic_state.trace:
        st.subheader("Critic findings")
        for r in state.critic_state.trace:
            st.markdown(f"**Round {r['round']} — {r['action']}**: {r['why']}")
            for f in r["findings"]:
                st.markdown(f"- `{f['rule']}` ({f['severity']}): {f['detail']}")

    if calls:
        st.subheader("Tool calls")
        st.table([{"#": i, "endpoint": c["url"], "status": c["status"]}
                  for i, c in enumerate(calls, 1)])

st.divider()
st.caption("Built by Kushal Tummala for CIS 4394 (Agentic AI), Georgia State University. "
           "Demo only: no alarms are set and no data leaves this page except the "
           "calendar file you choose to download. Inputs are not stored after your "
           "session ends.")
