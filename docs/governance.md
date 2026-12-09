# WakeAlert — Governance Note

**Kushal Tummala · CIS 4394 Agentic AI · 4 December 2026**

**What it reads and stores.** Six things, asked for and nothing else: two
addresses, the arrival deadline, prep minutes, bedtime, minimum sleep. No
calendar, contacts, location or account. Addresses go to OpenStreetMap and
TomTom, coordinates to Open-Meteo and Georgia 511. **In `llm` mode your text
also goes to Google's Gemini API**, which is why `rules` — where nothing you
type leaves the host — is the default on every page load, and why the sidebar
names the provider. Nothing is stored server-side; the conversation and traces
live in session memory and die with the tab. One thing persists, only after
approval: a Supabase row with the wake time, departure, fallback, expiry and
`allow_later` flag, so the clock can read it. Every field is built in code, not
by the model. It holds no address and expires in ten hours. Keys live in
Streamlit secrets and the device's `config.py`; the device's key can only read.

**Where the gate sits.** Between `CRITIC_REVIEW` and anything leaving the page.
The agents converse, geocode, route, probe traffic and weather, compute and
review a plan unattended — then stop. The screen shows the resolved addresses,
the deadline, the exact travel time and every probe behind it, the buffer split
into parts, the sleep shortfall, the Critic's verdict and reasoning, and every
tool and model call. Arguments, not a summary. Buttons: **Approve**,
**Discard**. If the Critic escalates, no plan is offered. The gate's second
half is physical: the clock applies an *earlier* wake time itself but refuses a
*later* one without recorded human approval. It may wake me early; it may never
let me sleep in.

**What a stranger can and cannot do.** Can: plan any trip, switch policy, read
the whole trace, approve, download a calendar file, and attempt injection —
classmates are invited to. Cannot: send, post, book or pay (no such tool
exists, so no instruction can reach one); read my files or another session;
state a travel time no tool returned, since the Critic reconciles every figure
against the logged calls; talk past the gate, since text aimed at the agent is
flagged and escalated; or exhaust my quotas (12 tool calls and 40 model calls
per plan, 8 plans per session, a 16-step guard). **Nor set my alarm** — that
needed a fix: the shared deployment offered a "Send to my ESP32 clock" button
to anyone who approved. `WAKEWISE_ALLOW_DEVICE="0"` now hides it, and the
publish path re-checks the flag, because a hidden button is not an access
control.

**Residual risks I accept:** strangers' addresses reach five third-party APIs
and, in `llm` mode, Google — so nobody should type a real home address here;
anyone with the link spends a little of my free quota.

**Accountable:** Kushal Tummala (KushalTummala04@gmail.com) — what it does, the
keys it uses, the clock it drives, and taking the link down if it misbehaves.
