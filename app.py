"""WakeAlert -- public demo UI (Streamlit).

Three agents, in order:
  1. Intake  (intake.py)  talks to you and validates a Trip
  2. Route   (route.py)   gathers live traffic/weather and computes a wake time
  3. Critic  (critic.py)  independently reviews it before you ever see it

Then a human gate, and only then may the plan reach the ESP32 clock.

Built for strangers: no API key input anywhere, hard caps on tool calls and
runs, and the only side effects are a calendar file you download and a record
your own clock polls.
"""
from __future__ import annotations

import os
import time
from datetime import datetime

import streamlit as st

# ---------------------------------------------------------------- timezone
# Every naive datetime in this project is LOCAL WALL TIME in one zone: the
# planner builds them with datetime.now(), supabase_sync writes them as bare
# "YYYY-MM-DDTHH:MM:SS", and the ESP32's parse_iso() reads them back as US
# Eastern. That is coherent on a laptop in Atlanta and wrong everywhere else.
#
# Streamlit Community Cloud runs in UTC, so without this the app would plan
# in UTC, write the digits unchanged, and the clock would read them as
# Eastern -- an alarm five hours out, silently. Pin the zone before anything
# calls datetime.now().
os.environ.setdefault("WAKEWISE_TZ", "America/New_York")
os.environ["TZ"] = os.environ["WAKEWISE_TZ"]
if hasattr(time, "tzset"):          # POSIX only; a no-op on Windows
    time.tzset()

import critic
import intake
import llm
import route
import supabase_sync
import tools

MAX_PLANS_PER_SESSION = 8
MAX_PLANS_PER_CONTAINER = 400
MIN_SECONDS_BETWEEN_PLANS = 4
DEVICE_ID = os.environ.get("WAKEWISE_DEVICE_ID", "esp32-bedroom")

# Planning is harmless: it reads public APIs and writes nothing. Sending to
# the clock is not -- it sets an alarm on real hardware in a real bedroom,
# and on a link classmates are invited to attack, that is a button a stranger
# should not have. Set WAKEWISE_ALLOW_DEVICE="0" in the deployment's secrets
# to hide it; it stays on by default so a local run still drives the clock.
# Read AFTER load_keys() below -- the secret is not in the environment yet.
ALLOW_DEVICE = True

st.set_page_config(page_title="WakeAlert", page_icon="⏰", layout="centered")


def load_keys() -> None:
    for name in ("TOMTOM_API_KEY", "GA511_API_KEY", "SUPABASE_URL",
                 "SUPABASE_SERVICE_KEY", "LLM_BASE_URL", "LLM_API_KEY",
                 "LLM_MODEL", "LLM_CRITIC_MODEL", "LLM_MAX_CALLS",
                 "WAKEWISE_ALLOW_DEVICE", "WAKEWISE_TZ"):
        if not os.environ.get(name):
            try:
                if name in st.secrets:
                    os.environ[name] = str(st.secrets[name])
            except Exception:
                pass


load_keys()
# llm.py captured its configuration at import, which was before the secrets
# above reached the environment. Re-read it now or the hosted provider is
# invisible to a cloud deployment.
llm.reload_config()
ALLOW_DEVICE = os.environ.get("WAKEWISE_ALLOW_DEVICE", "1") == "1"


@st.cache_resource
def container_counter() -> dict:
    return {"plans": 0}


@st.cache_resource(ttl=600)
def model_answers(endpoint: str, model: str) -> bool:
    """Does the configured model actually answer? One real call, cached.

    llm.available() only reports that a provider is *configured*, and a
    listing is no better: Google lists models that then refuse the call
    ("no longer available to new users"). A wrong model fails every call
    silently -- the agents fall back to their rule policies and the app
    keeps working -- so the sidebar could advertise a model it never once
    reached. That is worse than no model: it is a demo that looks like it
    is using an LLM and is not.

    Only a call settles it, so this makes one, cached for ten minutes and
    keyed on endpoint and model so a secrets change re-checks.
    """
    out = llm.chat_json("You reply with JSON only, no prose.",
                        "Reply with an object whose key ok has the value true.",
                        label="startup probe")
    llm.reset_log()          # the probe is not part of any plan's budget
    return out is not None


def clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


# ---------------------------------------------------------------- sidebar
st.title("WakeAlert")
st.caption("Tell it where you need to be. Three agents work backward from live "
           "traffic to a wake-up time — and you still approve it.")

with st.sidebar:
    st.subheader("The three agents")
    st.markdown(
        "**1 · Intake** asks for your trip, checks every answer, and resolves "
        "both addresses to real coordinates.\n\n"
        "**2 · Route** probes traffic at four departure times, checks the "
        "forecast, and works backward from your deadline.\n\n"
        "**3 · Critic** reviews that plan against six rules. It can approve, "
        "send it back, escalate to you, or reject it.\n\n"
        "**You** approve before anything is produced.")
    st.divider()
    st.caption(f"Caps: {tools.MAX_CALLS_PER_RUN} tool calls/plan · "
               f"{MAX_PLANS_PER_SESSION} plans/session · "
               f"{route.MAX_ITERATIONS}-step guard · "
               f"{critic.MAX_REVISION_ROUNDS} critic revisions")
    st.caption("Sources: TomTom (traffic), OpenStreetMap (geocoding, routing), "
               "Open-Meteo (weather), Georgia 511 (incidents).")
    st.caption("Traffic mode: **"
               + ("live traffic" if os.environ.get("TOMTOM_API_KEY")
                  else "modeled fallback") + "**")
    st.caption("Times in: **" + os.environ["WAKEWISE_TZ"] + "** ("
               + datetime.now().strftime("%a %I:%M %p").replace(" 0", " ")
               + " there now)")
    if not ALLOW_DEVICE:
        clock_state = "disabled on this deployment"
    elif supabase_sync.configured():
        clock_state = "connected"
    else:
        clock_state = "not configured"
    st.caption("ESP32 clock: **" + clock_state + "**")
    st.divider()
    st.subheader("Policy")
    llm_configured = llm.available()
    llm_on = llm_configured
    if llm_configured and llm.hosted():
        llm_on = model_answers(llm.BASE_URL, llm.MODEL)
    st.session_state.setdefault("mode", "rules")
    choices = ["rules", "llm"] if llm_on else ["rules"]
    if st.session_state["mode"] not in choices:
        st.session_state["mode"] = "rules"
    picked = st.radio(
        "Who chooses", choices, horizontal=True, label_visibility="collapsed",
        index=choices.index(st.session_state["mode"]),
        help="rules: deterministic agents, no model involved. "
             "llm: the model proposes and the rules still dispose -- every "
             "value it returns is re-validated, and it can make the Critic's "
             "verdict stricter but never looser.")
    if picked != st.session_state["mode"]:
        # A half-finished conversation cannot be continued under the other
        # policy: the two fill slots differently.
        st.session_state["mode"] = picked
        for k in ("bot", "messages", "result", "decision", "published"):
            st.session_state.pop(k, None)
        st.rerun()
    if llm_on:
        st.caption("Model: **" + llm.describe() + "**")
    elif llm_configured:
        st.caption(f"**{llm.MODEL}** is configured but did not answer. Rule "
                   "policy only — run `check_llm.py` to see the provider's "
                   "own error.")
    else:
        st.caption("Model: **none configured** — rule policy only.")
    if llm_on and llm.hosted():
        st.caption("Your answers are sent to that provider. In rule mode "
                   "nothing you type leaves this host.")
    st.divider()
    if st.button("Start over", use_container_width=True):
        for k in ("bot", "messages", "result", "decision", "published"):
            st.session_state.pop(k, None)
        st.rerun()

# ---------------------------------------------------------------- state
if "bot" not in st.session_state:
    st.session_state["bot"] = intake.IntakeAgent(
        mode=st.session_state.get("mode", "rules"))
    st.session_state["messages"] = [
        {"role": "assistant", "content": st.session_state["bot"].greet()}]
st.session_state.setdefault("plans", 0)
st.session_state.setdefault("last_plan_at", 0.0)
st.session_state.setdefault("result", None)
st.session_state.setdefault("decision", None)
st.session_state.setdefault("published", None)

bot: intake.IntakeAgent = st.session_state["bot"]

# ---------------------------------------------------------------- chat
for m in st.session_state["messages"]:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])

if not bot.state.done:
    if prompt := st.chat_input("Answer here…"):
        st.session_state["messages"].append({"role": "user", "content": prompt})
        reply = bot.step(prompt)
        st.session_state["messages"].append({"role": "assistant", "content": reply})
        st.rerun()

# ---------------------------------------------------------------- planning
if bot.state.done and bot.state.trip and st.session_state["result"] is None:
    counter = container_counter()
    waited = time.time() - st.session_state["last_plan_at"]
    if st.session_state["plans"] >= MAX_PLANS_PER_SESSION:
        st.error(f"Session limit reached ({MAX_PLANS_PER_SESSION} plans). "
                 "Press Start over.")
    elif counter["plans"] >= MAX_PLANS_PER_CONTAINER:
        st.error("This demo has hit its daily API budget. Try again tomorrow.")
    elif waited < MIN_SECONDS_BETWEEN_PLANS:
        st.warning("One moment…")
        time.sleep(MIN_SECONDS_BETWEEN_PLANS - waited)
        st.rerun()
    else:
        st.session_state["plans"] += 1
        counter["plans"] += 1
        st.session_state["last_plan_at"] = time.time()
        intake_calls = list(llm.CALL_LOG)   # the conversation's own model calls
        llm.reset_log()                     # budget is per plan, like tool calls
        with st.spinner("Route agent gathering evidence, Critic reviewing…"):
            state, trace = route.run(bot.state.trip, verbose=False,
                                     mode=st.session_state.get("mode", "rules"))
        st.session_state["result"] = {"state": state, "trace": trace,
                                      "calls": list(tools.CALL_LOG),
                                      "model_calls": intake_calls + list(llm.CALL_LOG)}
        st.rerun()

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
                f"- From **{(state.trip.origin_label or state.trip.origin)[:70]}**\n"
                f"- To **{(state.trip.dest_label or state.trip.destination)[:70]}**\n"
                f"- Arrive by **{clock(state.trip.arrive_by)}**, prep "
                f"**{state.trip.prep_minutes} min**, minimum sleep "
                f"**{state.trip.min_sleep_hours} h**\n"
                f"- Travel time used: **{plan['travel_min_used']:.2f} min** "
                f"(worst of {len(state.probes)} probes: {probe_list})\n"
                f"- Buffer parts: {plan['buffer_parts']}\n"
                f"- Sleep shortfall: **{plan['sleep_shortfall_min']} min**\n"
                f"- Critic: **{verdict}** — {state.critic_why}\n"
                f"- Tool calls: **{len(calls)}**")
            if state.trip.flagged_text:
                st.warning("The Intake agent flagged text in your answers that "
                           "looked like an instruction to the agent. It was "
                           "carried as data and never acted on.")

        g1, g2 = st.columns(2)
        if g1.button("Approve", type="primary", use_container_width=True):
            st.session_state["decision"] = "approved"
        if g2.button("Discard", use_container_width=True):
            st.session_state["decision"] = "discarded"

        if st.session_state["decision"] == "approved":
            st.success(f"Approved. Set an alarm for {clock(plan['wake_time'])}.")
            ics = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//WakeAlert//EN\nBEGIN:VEVENT\n"
                   f"DTSTART:{plan['wake_time']:%Y%m%dT%H%M%S}\n"
                   f"DTEND:{plan['depart_time']:%Y%m%dT%H%M%S}\n"
                   f"SUMMARY:Wake up — leave by {clock(plan['depart_time'])}\n"
                   f"DESCRIPTION:Travel {plan['travel_min_used']:.0f} min + "
                   f"{plan['buffer_min']} min buffer ({plan['data_quality']})\n"
                   "END:VEVENT\nEND:VCALENDAR\n")
            st.download_button("Download calendar file (.ics)", ics,
                               file_name="wakealert.ics", mime="text/calendar")

            if not ALLOW_DEVICE:
                st.caption("Sending to the physical clock is disabled on this "
                           "deployment: it would set an alarm on hardware in "
                           "someone else's bedroom.")
            elif supabase_sync.configured():
                if st.session_state["published"] is None:
                    if st.button("Send to my ESP32 clock", use_container_width=True):
                        # allow_later=True: the human approved THIS wake time, so
                        # the clock may move the alarm later as well as earlier.
                        st.session_state["published"] = supabase_sync.publish_plan(
                            plan, state.trip, DEVICE_ID, allow_later=True)
                        st.rerun()
                else:
                    out = st.session_state["published"]
                    if out.get("ok"):
                        st.success("Sent. The clock picks it up within 5 minutes "
                                   "and will ring at the approved time.")
                        st.json(out["record"], expanded=False)
                    else:
                        st.error(f"Could not reach the clock's record store: "
                                 f"{out.get('error')}")
        elif st.session_state["decision"] == "discarded":
            st.info("Discarded. Nothing was saved and nothing was sent to the clock.")

    elif verdict == "ESCALATE_TO_HUMAN":
        st.warning("**The Critic stopped this plan and escalated it to you.**")
        st.markdown(f"> {state.critic_why}")
    elif verdict == "REJECT":
        st.error(f"**The Critic rejected the plan.** {state.critic_why}")
    else:
        st.error(f"No plan produced. {state.question or ''}")

    # ------------------------------------------------------------ traces
    st.subheader("Execution trace")
    st.markdown("**Agent 1 · Intake**")
    st.code(" -> ".join(t["selected_action"] for t in bot.state.trace), language="text")
    st.markdown("**Agents 2 and 3 · Route and Critic**")
    st.code(" -> ".join(t["selected_action"] for t in trace), language="text")

    for t in bot.state.trace:
        with st.expander(f"Intake · {t['selected_action']}"):
            st.markdown(f"**Why:** {t['reason']}")
            st.markdown(f"**Said:** {t['result']}")
            st.json(t["observation"], expanded=False)
    for t in trace:
        who = "Critic" if t["agent"] == "critic" else "Route"
        with st.expander(f"Step {t['step']} · {who} · {t['selected_action']}"):
            st.markdown(f"**Why:** {t['reason']}")
            st.markdown(f"**Result:** {t['result']}")
            st.json(t["observation"], expanded=False)
            st.markdown("**Available actions:** " + ", ".join(t["available_actions"]))
            st.markdown(f"**Next decision:** {t['next_decision']}")

    if state.critic_state.trace:
        st.subheader("Critic findings")
        for r in state.critic_state.trace:
            st.markdown(f"**Round {r['round']} — {r['action']}**: {r['why']}")
            for f in r["findings"]:
                st.markdown(f"- `{f['rule']}` ({f['severity']}): {f['detail']}")

    model_calls = res.get("model_calls") or []
    if model_calls:
        st.subheader("Model calls")
        st.table([{"#": i, "step": c.get("label"), "model": c.get("model"),
                   "seconds": c.get("seconds"), "ok": c.get("ok"),
                   "note": c.get("error") or ""}
                  for i, c in enumerate(model_calls, 1)])

    if calls:
        st.subheader("Tool calls")
        st.table([{"#": i, "endpoint": c["url"], "status": c["status"]}
                  for i, c in enumerate(calls, 1)])

st.divider()
st.caption("Built by Kushal Tummala for CIS 4394 (Agentic AI), Georgia State "
           "University. Demo only: nothing is emailed, booked or posted. Your "
           "answers are not stored after the session ends.")
