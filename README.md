# WakeWise — Milestone II

A traffic-aware wake-up agent. Tell it when you must arrive; a **Planner agent**
gathers live evidence and proposes a wake time, a **Critic agent** independently
reviews it, and a human approves before anything is produced.

**Live demo:** _paste your Streamlit Cloud URL here_

## What it does

1. Geocodes both addresses (OpenStreetMap Nominatim)
2. Gets a free-flow baseline drive (OSRM)
3. Probes **four future departure times** for traffic-aware travel time (TomTom)
4. Checks the forecast for the arrival hour (Open-Meteo)
5. Checks live incidents **only when** the estimate looks weak (Georgia 511)
6. Works backward from the deadline to a departure and a wake time
7. Hands the plan to the Critic, which approves, sends it back, escalates to the
   human, or rejects it
8. Shows you the arguments and waits for your decision

## Run it locally

```bash
pip install -r requirements.txt
export TOMTOM_API_KEY=...        # Windows: $env:TOMTOM_API_KEY="..."
streamlit run app.py             # or: python -m streamlit run app.py
python agent.py --to "Emory University" --arrive 08:30 --prep 40   # CLI + trace
```

Without a TomTom key it still runs: travel time falls back to a documented
congestion model, labelled `modeled`, and the Critic requires an extra
uncertainty buffer for it.

## Evaluation

```bash
python eval/harness.py           # 13 cases x 3 runs, no API key needed
python eval/harness.py --k 5
```

Reports **pass@1** (share of runs that passed) and **pass^k** (share of cases
that passed *every* run), writes `eval/results/results_<stamp>.md` and `.json`.
Cases and the seeded fake-tool worlds live in `eval/cases.py`.

## Files

| File | What it is |
|---|---|
| `agent.py` | Planner agent: observe → decide → act loop, 16-step guard |
| `critic.py` | Critic agent: six rules, four verdicts, revision cap |
| `tools.py` | The five real tools, with a per-run call budget |
| `app.py` | Public Streamlit UI with the human gate |
| `eval/` | Test cases, fake-tool worlds, pass@1 / pass^k harness |
| `docs/governance.md` | Data, human gate, what a stranger can do, who is accountable |

## Deploying the public link (Streamlit Community Cloud)

1. Push this folder to a **public** GitHub repo.
2. Go to share.streamlit.io, sign in with GitHub, **Create app**, pick the repo,
   main file `app.py`.
3. Open **Advanced settings → Secrets** and paste:
   `TOMTOM_API_KEY = "your-key"`
4. Deploy. The URL is public and needs no login.

Never commit `.streamlit/secrets.toml`; `.gitignore` already excludes it.
