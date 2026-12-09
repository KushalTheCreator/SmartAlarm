"""WakeAlert -- Gradio UI with local Ollama agents and a public share link.

Run:
    pip install gradio
    ollama serve                       # in another terminal, if not already running
    $env:SHARE="1"; python app_gradio.py          # Windows PowerShell
    SHARE=1 python3 app_gradio.py                 # macOS / Linux

The terminal prints:  Running on public URL: https://xxxx.gradio.live

Optional environment variables:
    OLLAMA_MODEL=llama3.2:3b     which model the agents use
    WAKEWISE_MODE=llm|rules      default policy mode
    TOMTOM_API_KEY=...           live traffic (without it, a documented model)
    SUPABASE_URL / SUPABASE_SERVICE_KEY   to publish to the ESP32 clock
"""
from __future__ import annotations

import os
import time as _time
from datetime import datetime

import gradio as gr

# Naive datetimes here are local wall time in ONE zone, which the ESP32
# firmware reads back as US Eastern. Pin it so a machine in another zone
# does not quietly hand the clock a wake time hours out. See app.py.
os.environ.setdefault("WAKEWISE_TZ", "America/New_York")
os.environ["TZ"] = os.environ["WAKEWISE_TZ"]
if hasattr(_time, "tzset"):
    _time.tzset()

import critic
import intake
import llm
import route
import supabase_sync
import tools

DEVICE_ID = os.environ.get("WAKEWISE_DEVICE_ID", "esp32-bedroom")

# A public share link means strangers can press Approve. Planning is harmless
# -- it reads public APIs and writes nothing. Sending to the clock is not: it
# sets an alarm on real hardware in a real bedroom. So the device control is
# OFF whenever the app is shared, unless switched on deliberately.
SHARE = os.environ.get("SHARE", "0") == "1"
ALLOW_DEVICE = os.environ.get(
    "WAKEWISE_ALLOW_DEVICE", "0" if SHARE else "1") == "1"
DEFAULT_MODE = os.environ.get("WAKEWISE_MODE", "llm")
MAX_PLANS_PER_SESSION = 8


def clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


def mode_banner(mode: str) -> str:
    if mode == "rules":
        return "**Policy: rules.** Deterministic agents, no model involved."
    if llm.available():
        found = ", ".join(llm.models()[:4]) or "none listed"
        return (f"**Policy: {llm.MODEL} via Ollama.** Reachable at {llm.HOST}. "
                f"Installed: {found}")
    return (f"**Policy: llm, but Ollama is not answering at {llm.HOST}.** "
            "Every agent falls back to its rule policy, which is why the app "
            "still works.")


def new_session(mode: str):
    bot = intake.IntakeAgent(mode=("llm" if mode.startswith("llm") else "rules"))
    first = bot.greet()
    return (bot, None, [{"role": "assistant", "content": first}],
            gr.update(visible=False), "", "", mode_banner(bot.mode), 0)


def chat(message: str, history: list, bot: intake.IntakeAgent, result,
         mode: str, plans: int):
    """One conversational turn; plans as soon as the Intake agent hands off."""
    policy = "llm" if mode.startswith("llm") else "rules"
    if bot is None:
        bot = intake.IntakeAgent(mode=policy)
        history = [{"role": "assistant", "content": bot.greet()}]

    history = list(history) + [{"role": "user", "content": message}]
    if not bot.state.done:
        history.append({"role": "assistant", "content": bot.step(message)})

    if bot.state.done and bot.state.trip and result is None:
        if plans >= MAX_PLANS_PER_SESSION:
            history.append({"role": "assistant",
                            "content": "Session limit reached. Press Start over."})
            return history, bot, result, gr.update(visible=False), "", "", plans
        llm.reset_log()
        state, trace = route.run(bot.state.trip, verbose=False, mode=policy)
        result = {"state": state, "trace": trace, "calls": list(tools.CALL_LOG),
                  "model_calls": list(llm.CALL_LOG)}
        plans += 1
        history.append({"role": "assistant", "content": summary_text(result)})
        return (history, bot, result,
                gr.update(visible=state.critic_verdict == "APPROVE"),
                detail_text(result), trace_text(result), plans)
    return history, bot, result, gr.update(visible=False), "", "", plans


def summary_text(res: dict) -> str:
    st = res["state"]
    if st.critic_verdict == "APPROVE" and st.plan:
        p = st.plan
        return (f"**Wake at {clock(p['wake_time'])}** — leave at "
                f"{clock(p['depart_time'])}.\n\n"
                f"Drive {p['travel_min_used']:.0f} min + {p['buffer_min']} min buffer "
                f"({'live traffic' if p['data_quality'] == 'live_traffic' else 'modeled'}). "
                "Nothing happens until you approve it below.")
    if st.critic_verdict == "ESCALATE_TO_HUMAN":
        return f"**The Critic escalated this to you.**\n\n> {st.critic_why}"
    if st.critic_verdict == "REJECT":
        return f"**The Critic rejected the plan.**\n\n> {st.critic_why}"
    last = res["trace"][-1] if res["trace"] else None
    detail = st.question or (f"The run ended on {last['selected_action']}: "
                             f"{last['reason']}" if last else "no steps ran")
    return f"**No plan produced.** {detail}"


def detail_text(res: dict) -> str:
    st, calls = res["state"], res["calls"]
    if not st.plan:
        return ""
    p = st.plan
    probes = ", ".join(f"{q['travel_min']:.1f}" for q in st.probes)
    lines = [
        "### The arguments behind this plan",
        f"- From **{(st.trip.origin_label or st.trip.origin)[:70]}**",
        f"- To **{(st.trip.dest_label or st.trip.destination)[:70]}**",
        f"- Arrive by **{clock(st.trip.arrive_by)}**, prep **{st.trip.prep_minutes} min**, "
        f"minimum sleep **{st.trip.min_sleep_hours} h**",
        f"- Travel used: **{p['travel_min_used']:.2f} min** (probes: {probes})",
        f"- Buffer parts: `{p['buffer_parts']}`",
        f"- Sleep shortfall: **{p['sleep_shortfall_min']} min**",
        f"- Critic: **{st.critic_verdict}** — {st.critic_why}",
        f"- Tool calls: **{len(calls)}** · model calls: **{len(res['model_calls'])}**",
    ]
    if st.critic_state.llm_explanation:
        lines.append(f"- Model's words: _{st.critic_state.llm_explanation}_")
    if st.trip.flagged_text:
        lines.append("- ⚠️ Text in your answers looked like an instruction to the "
                     "agent. It was carried as data and never acted on.")
    return "\n".join(lines)


def trace_text(res: dict) -> str:
    st, trace = res["state"], res["trace"]
    out = ["### Agent 1 · Intake",
           "`" + " → ".join(t["selected_action"] for t in
                            getattr(st, "intake_trace", []) or []) + "`"
           if getattr(st, "intake_trace", None) else "",
           "### Agents 2 and 3 · Route and Critic",
           "`" + " → ".join(t["selected_action"] for t in trace) + "`", ""]
    for t in trace:
        who = "Critic" if t["agent"] == "critic" else "Route"
        out.append(f"**{t['step']}. {who} · {t['selected_action']}** — {t['reason']}  \n"
                   f"{t['result']}")
    if res["model_calls"]:
        out += ["", "### Model calls"]
        for c in res["model_calls"]:
            out.append(f"- `{c.get('label')}` · {c.get('model')} · "
                       f"{c.get('seconds', '?')}s · ok={c.get('ok')}"
                       + (f" · {c.get('error')}" if c.get("error") else ""))
    if res["calls"]:
        out += ["", "### Tool calls"]
        for i, c in enumerate(res["calls"], 1):
            out.append(f"{i}. `{c['url']}` — {c['status']}")
    return "\n".join(x for x in out if x)


def approve(res: dict, send_to_clock: bool):
    if not res or not res["state"].plan:
        return "Nothing to approve."
    if send_to_clock and not ALLOW_DEVICE:
        # Belt as well as braces: the checkbox is hidden when sharing, but a
        # hidden control is not an access control.
        send_to_clock = False
    st = res["state"]
    p = st.plan
    msg = [f"Approved. Set an alarm for **{clock(p['wake_time'])}**."]
    if send_to_clock:
        if not supabase_sync.configured():
            msg.append("The ESP32 clock is not configured on this machine "
                       "(SUPABASE_URL / SUPABASE_SERVICE_KEY are unset).")
        else:
            # allow_later=True: a human approved THIS time, so the clock may
            # move the alarm later as well as earlier.
            out = supabase_sync.publish_plan(p, st.trip, DEVICE_ID, allow_later=True)
            msg.append("Sent to the clock; it polls within 5 minutes."
                       if out.get("ok") else f"Could not reach the clock: {out.get('error')}")
    return "\n\n".join(msg)


with gr.Blocks(title="WakeAlert") as demo:
    bot_state = gr.State(None)
    result_state = gr.State(None)
    plans_state = gr.State(0)

    gr.Markdown("# WakeAlert\nThree agents — Intake, Route, Critic — work backward "
                "from when you must arrive to when you should wake up. "
                "A human approves before anything is produced.")
    banner = gr.Markdown(mode_banner(DEFAULT_MODE))

    with gr.Row():
        mode = gr.Radio(["llm (Ollama)", "rules"],
                        value="llm (Ollama)" if DEFAULT_MODE == "llm" else "rules",
                        label="Policy", scale=2)
        restart = gr.Button("Start over", scale=1)

    chatbot = gr.Chatbot(height=380,
                         value=[{"role": "assistant",
                                 "content": "Tell me where you need to be, and when."}])
    msg = gr.Textbox(placeholder="e.g. I have a 9am lecture at Georgia State and "
                                 "need 40 minutes to get ready",
                     label=None, submit_btn=True)

    detail = gr.Markdown()
    with gr.Group(visible=False) as gate:
        gr.Markdown("### Human approval required")
        send = gr.Checkbox(label="Also send to my ESP32 clock", value=False,
                           visible=ALLOW_DEVICE)
        if not ALLOW_DEVICE:
            gr.Markdown("_Shared link: planning only. Sending to the physical "
                        "clock is disabled, because it would set an alarm on "
                        "someone else's hardware._")
        with gr.Row():
            approve_btn = gr.Button("Approve", variant="primary")
            discard_btn = gr.Button("Discard")
        gate_out = gr.Markdown()

    with gr.Accordion("Execution trace", open=False):
        trace_md = gr.Markdown()

    msg.submit(chat,
               [msg, chatbot, bot_state, result_state, mode, plans_state],
               [chatbot, bot_state, result_state, gate, detail, trace_md, plans_state]
               ).then(lambda: "", None, msg)
    approve_btn.click(approve, [result_state, send], gate_out)
    discard_btn.click(lambda: "Discarded. Nothing was saved or sent.", None, gate_out)
    restart.click(new_session, [mode],
                  [bot_state, result_state, chatbot, gate, detail, trace_md,
                   banner, plans_state])
    mode.change(lambda m: mode_banner("llm" if m.startswith("llm") else "rules"),
                [mode], [banner])

    gr.Markdown("_Demo for CIS 4394 (Agentic AI), Georgia State University. "
                "Nothing is emailed, booked or posted; the only side effect is a "
                "record your own clock polls._")

if __name__ == "__main__":
    share = SHARE
    print(f"Policy mode: {DEFAULT_MODE} · model: {llm.describe()}")
    print(f"Share link: {share} · device control: "
          f"{'ON' if ALLOW_DEVICE else 'OFF (shared link)'}")
    try:
        demo.launch(share=share, theme=gr.themes.Soft(),
                    server_name="0.0.0.0" if share else "127.0.0.1")
    except TypeError:
        demo.launch(share=share, server_name="0.0.0.0" if share else "127.0.0.1")
