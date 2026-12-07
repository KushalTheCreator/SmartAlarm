# WakeWise — Milestone II

A traffic-aware wake-up agent. Three agents, in order: an **Intake agent**
collects and validates your trip in conversation, a **Route agent** turns live
traffic and weather into a wake time, and a **Critic agent** independently
reviews that plan. A human approves before anything is produced, and only then
may it reach the ESP32 clock.

**Live demo:** https://smartalarm-pwkntxgybmqz38fk2go6tq.streamlit.app/

## The clock

![The WakeWise clock showing the current time, the approved wake time and the time remaining](docs/media/clock-running.jpg)

_Photographed before the countdown fix. A wake time five minutes in the past
printed as `-1h55m`, because Python floors `-5 // 60` to `-1` and `-5 % 60` is
`55`. The firmware in this repo prints `rang` instead; the board in the photo
was still running the older build._

An ESP32-WROOM-32 with an SSD1306 OLED and a passive buzzer. It polls Supabase
for an approved plan and shows the current time, the approved wake time and the
time left. A short clip of it running is in
[docs/media/clock-demo.mp4](docs/media/clock-demo.mp4) (6s, no audio).

Build notes are in [docs/hardware.md](docs/hardware.md); the full step-by-step
with the problems worth knowing about is in
[hardware/esp32/BUILD_STEPS.md](hardware/esp32/BUILD_STEPS.md).

## What it does

**Agent 1 — Intake.** Asks one question at a time for destination, origin,
arrival deadline, prep minutes, bedtime and minimum sleep. Re-asks when an
answer is unusable, geocodes both addresses, and when a place matches several
real locations it asks which one. Text that looks like an instruction to the
agent is flagged as data and carried to the Critic, never obeyed.

**Agent 2 — Route.** With a validated trip in hand:

1. Uses the coordinates the Intake agent resolved
2. Gets a free-flow baseline drive (OSRM)
3. Probes **four future departure times** for traffic-aware travel time (TomTom)
4. Checks the forecast for the arrival hour (Open-Meteo)
5. Checks live incidents **only when** the estimate looks weak (Georgia 511)
6. Works backward from the deadline to a departure and a wake time

**Agent 3 — Critic.** Reviews the plan against six rules (grounding, arrives on
time, prep time, priced uncertainty, stated sleep, untrusted input) and returns
APPROVE, REQUEST_REVISION, ESCALATE_TO_HUMAN or REJECT. The Route agent cannot
approve its own work.

Then the human gate: the exact arguments are shown, and nothing is produced or
sent to the clock until you press Approve.

## Run it locally

```bash
pip install -r requirements.txt
export TOMTOM_API_KEY=...        # Windows: $env:TOMTOM_API_KEY="..."
streamlit run app.py             # or: python -m streamlit run app.py
python route.py --to "Emory University" --arrive 08:30 --prep 40   # CLI + trace
```

Without a TomTom key it still runs: travel time falls back to a documented
congestion model, labelled `modeled`, and the Critic requires an extra
uncertainty buffer for it.

## Evaluation

```bash
python eval/harness.py           # 18 cases x 3 runs, no API key needed
python eval/harness.py --k 5
```

Reports **pass@1** (share of runs that passed) and **pass^k** (share of cases
that passed *every* run), writes `eval/results/results_<stamp>.md` and `.json`.
Cases and the seeded fake-tool worlds live in `eval/cases.py`.

## Files

| File | What it is |
|---|---|
| `intake.py` | Intake agent: slot-filling conversation, address resolution |
| `route.py` | Route agent: observe → decide → act loop, 16-step guard |
| `critic.py` | Critic agent: six rules, four verdicts, revision cap |
| `supabase_sync.py` | Publishes an approved plan for the ESP32 to poll |
| `hardware/esp32/` | MicroPython firmware for the clock |
| `tools.py` | The five real tools, with a per-run call budget |
| `app.py` | Public Streamlit UI with the human gate |
| `eval/` | Test cases, fake-tool worlds, pass@1 / pass^k harness |
| `docs/governance.md` | Data, human gate, what a stranger can do, who is accountable |
| `docs/hardware.md` | Supabase setup, flashing the ESP32, wiring, safety rules |

## Deploying the public link (Streamlit Community Cloud)

1. Push this folder to a **public** GitHub repo.
2. Go to share.streamlit.io, sign in with GitHub, **Create app**, pick the repo,
   main file `app.py`.
3. Open **Advanced settings → Secrets** and paste:
   `TOMTOM_API_KEY = "your-key"`
4. Deploy. The URL is public and needs no login.

Never commit `.streamlit/secrets.toml`; `.gitignore` already excludes it.
