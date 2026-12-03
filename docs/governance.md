# WakeWise — Governance Note

**Kushal Tummala · CIS 4394 Agentic AI**

## What the agent reads and stores

The Intake agent asks for six things and reads nothing else: two addresses, the
arrival deadline, prep minutes, expected bedtime, and minimum sleep. No
calendar, no contacts, no device location, no account anywhere. Those addresses
go to OpenStreetMap, OSRM and TomTom; the destination's coordinates go to
Open-Meteo and Georgia 511.

The web app stores nothing server-side. The conversation, the plan and the
traces live in the Streamlit session in memory and vanish when the tab closes.
The CLI writes traces to `outputs/` on my own laptop.

One thing does persist, and only after a human approves it: a single row in a
Supabase table holding the approved wake time, the departure time, a fallback
time, an expiry, the `allow_later` flag and a one-line reason. That row exists
so the ESP32 clock can read it. It carries no address, no identity beyond a
device id I chose, and it expires after ten hours. API keys live in Streamlit
Cloud's secrets store and the device's local `config.py`; they never appear in
the UI, the repo, or a trace. The device holds the **anon** key, which the
table's row-level policy allows only to read.

## Where the human gate sits

The gate sits between **CRITIC_REVIEW** and anything that leaves the page. The
three agents may talk to me, geocode, route, probe traffic, check weather and
incidents, compute a plan and review it, all unattended. When the Critic
returns APPROVE, everything stops.

The screen at that gate shows the resolved origin and destination, the arrival
deadline, prep time and sleep minimum, the exact travel time used and every
probe it came from, the buffer split into its parts, the sleep shortfall, the
Critic's verdict and reasoning, and every tool call made. Arguments, not a
summary. The buttons are **Approve** and **Discard**. Nothing is produced,
downloaded or sent to the clock until Approve is pressed, and if the Critic
escalates rather than approving, no plan is offered at all.

The gate has a second half in hardware. The clock applies an **earlier** wake
time on its own, but refuses a **later** one unless the record carries
`allow_later`, which the app sets only when a human approved that specific
plan. The agent may wake me early by itself; it may never let me sleep in.

## What a stranger with the link can and cannot do

**Can:** hold a conversation with the Intake agent, plan any trip between
public addresses, read the full trace and tool log, press Approve, and download
a calendar file. Try to break it, including prompt injection through the chat;
classmates are invited to.

**Cannot:** send mail, post, book, pay, cancel, or change any record anywhere —
no such tool exists in any of the three agents, so no instruction can call one.
Cannot reach my files, keys, or another person's session. Cannot make an agent
claim a travel time no tool returned: the Critic reconciles every figure
against the logged responses. Cannot talk past the gate: text that tries is
flagged `untrusted-input` and the run escalates instead of approving. Cannot
set my alarm: the publish button is behind the human gate, and the device
ignores records that are expired or that move the alarm later without
approval. Cannot run up my API bill: 12 tool calls per plan, 8 plans per
session, 400 per container, a 4-second gap, a 16-step guard, 2 revision rounds.

Residual risks I accept: addresses typed by strangers are sent to five
third-party APIs, so the demo should not be given a real home address; anyone
with the link can spend a slice of my free TomTom quota; and Streamlit
Community Cloud and Supabase both see this traffic.

## Accountable person

**Kushal Tummala** (KushalTummala04@gmail.com) is responsible for this agent:
what it does, the keys it uses, the clock it drives, and taking the link down
if it misbehaves. Anything found during the Week 12 session comes to me and
goes into the Milestone III security review.
