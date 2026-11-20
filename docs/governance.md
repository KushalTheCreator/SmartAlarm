# WakeWise — Governance Note

**Kushal Tummala · CIS 4394 Agentic AI · Milestone II**

## What the agent reads and stores

It reads six things, all of them given by the person using it: the two
addresses, the arrival deadline, prep minutes, expected bedtime, and minimum
sleep. It sends the two addresses to OpenStreetMap, OSRM, and TomTom, and the
destination's coordinates to Open-Meteo and Georgia 511. It reads nothing else:
no calendar, no contacts, no location from the device, no account anywhere.

It stores nothing server-side. Inputs, the plan, and the trace live in the
Streamlit session in memory and are gone when the tab closes or the app
restarts. The CLI version writes traces to `outputs/` on my own laptop; the
deployed app writes no files. The only thing that leaves the page is a calendar
file the user downloads themselves. API keys live in Streamlit Cloud's secrets
store, read as environment variables, and never appear in the UI, the repo, or
a trace.

## Where the human gate sits

The gate is between **CRITIC_REVIEW** and anything the person acts on. The
Planner may geocode, route, probe traffic, check weather and incidents, compute
a plan, and hand it to the Critic, all unattended. When the Critic returns
APPROVE, the agent stops and hands the decision to the human.

The screen at that gate shows the proposed wake and departure times, the exact
travel time used and every probe it came from, the buffer broken into its parts
(variance, weather, data quality, incidents, critic revisions), the sleep
shortfall in minutes, the Critic's verdict with its reasoning, and the list of
every tool call made. It shows the arguments, not a summary. The buttons are
**Approve**, **Edit buffer**, and **Discard**; nothing is produced until one is
pressed, and an edit sends the plan back through the Critic rather than around
it. If the Critic escalates instead of approving, no plan is offered for
approval at all — it only explains why.

## What a stranger with the link can and cannot do

**Can:** plan any trip between any two public addresses, see the full reasoning
trace and tool log, press Approve, and download a calendar file. Try to break
it, including prompt injection through the address fields; classmates are
invited to.

**Cannot:** send mail, post anything, book, pay, cancel, or change any record
anywhere. There is no such tool in the agent, so there is no instruction that
can call one. Cannot read my files, keys, or anyone else's session. Cannot make
the agent claim a travel time no tool returned: the Critic reconciles every
figure against the logged responses and rejects plans that do not match.
Cannot talk the agent past its gate: text that tries to is flagged as
`untrusted-input` and the run escalates to a human instead of approving.
Cannot run up my API bill without limit: 12 tool calls per run, 10 runs per
session, 400 per container, a 4-second gap between runs, a 16-step planner
guard, and at most 2 critic revision rounds.

The residual risks I accept: the addresses a stranger types are sent to those
five third-party APIs, so the demo should not be given a real home address;
anyone with the link can spend a small slice of my free TomTom quota; and
Streamlit Community Cloud sees the traffic.

## Accountable person

**Kushal Tummala** (KushalTummala04@gmail.com) is responsible for this agent:
for what it does, for the keys it uses, and for taking the link down if it
misbehaves. Issues found during the Week 12 session go to me, and I will log
them for the Milestone III security review.
