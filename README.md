# WakeAlert — a smart alarm clock that checks traffic

Tell WakeAlert where you need to be and when. It checks live traffic and the
weather, works out what time you should wake up, and — once you approve —
sets a real alarm clock on your nightstand.

**[Try the live demo](https://smartalarm-pwkntxgybmqz38fk2go6tq.streamlit.app/)** ·
[How it works](#how-it-works) ·
[Run it yourself](#run-it-yourself) ·
[Build the clock](#build-the-clock) ·
[Testing](#testing) ·
[Repo map](#repo-map)

![The WakeAlert clock on a nightstand](docs/media/clock-running.jpg)

<sub>An early photo — the bottom line shows an old countdown bug that has since
been fixed. A [short clip of the clock running](docs/media/clock-demo.mp4) is
also in the repo.</sub>

---

## How it works

```mermaid
flowchart LR
    A[You describe<br/>your trip] --> B[Intake agent<br/>checks your answers]
    B --> C[Route agent<br/>checks traffic and weather]
    C --> D[Critic agent<br/>reviews the plan]
    D --> E{You approve?}
    E -- yes --> F[ESP32 clock<br/>rings on time]
    E -- no --> G[Nothing is sent]
```

Three AI agents each do one job, and a person always has the final say:

| Step | What happens |
|---|---|
| **1. Intake** | Asks for your destination, starting point, arrival time, how long you need to get ready, and how much sleep you want. Re-asks if an answer doesn't make sense. |
| **2. Route** | Checks traffic at four different departure times, the weather forecast, and live incidents, then works backward from your deadline to a wake-up time. |
| **3. Critic** | Independently double-checks the plan against six rules (are the numbers real, do you arrive on time, is there enough buffer…). It can approve, send it back, or flag it for you. |
| **4. You** | See exactly what the plan is based on and press **Approve**. Nothing reaches the clock until you do. |

---

## Run it yourself

```bash
pip install -r requirements.txt
streamlit run app.py
```

That's enough to try it. For live traffic, add a free
[TomTom](https://developer.tomtom.com/) key first:

```bash
export TOMTOM_API_KEY=your-key          # Windows: $env:TOMTOM_API_KEY="your-key"
```

Without a key it still works, using an estimated traffic model, and says so on
screen. To put it online yourself, see [docs/deploy.md](docs/deploy.md).

---

## Build the clock

A few inexpensive parts:

| Part | Connects to |
|---|---|
| ESP32 dev board (ESP32-WROOM-32) | your computer over USB |
| SSD1306 OLED screen, 128×64, I²C | SDA → GPIO 21, SCL → GPIO 22 |
| Passive buzzer module | I/O → GPIO 25 |

The board's own **BOOT** button turns the alarm off. Screen and buzzer are
optional — with neither, the onboard LED flashes instead.

- **Quick guide:** [docs/hardware.md](docs/hardware.md)
- **Full step-by-step, including every problem I hit:** [hardware/esp32/BUILD_STEPS.md](hardware/esp32/BUILD_STEPS.md)

The clock is built to fail safe: if Wi-Fi or the server is down, it still
rings at a default time. A new plan can always move your alarm earlier, but
it only moves it later if you approved it.

---

## Testing

```bash
python eval/harness.py
```

Runs 18 test scenarios (3 of them try to trick the agents) three times each.
No API keys needed.

| Mode | Right on the first try | Right every time |
|---|---|---|
| Rules only | 98.1% | 94.4% |
| AI model | 87.0% | 83.3% |

Both modes resisted all three trick scenarios. Full write-up:
[docs/evaluation.md](docs/evaluation.md).

---

## Repo map

```
├── app.py               ← the web app (start here)
├── intake.py            ← agent 1: asks about your trip
├── route.py             ← agent 2: traffic, weather, wake-up time
├── critic.py            ← agent 3: double-checks the plan
├── tools.py             ← connections to TomTom, maps and weather
├── llm.py               ← optional AI model connection
├── supabase_sync.py     ← sends an approved plan to the clock
├── hardware/esp32/      ← code that runs on the clock
├── eval/                ← the 18 test scenarios
└── docs/                ← guides, safety notes, photos
```

**Docs:** [hardware](docs/hardware.md) · [testing](docs/evaluation.md) ·
[safety & privacy](docs/governance.md) · [deploying](docs/deploy.md)

---

## Built with

Python · Streamlit · MicroPython · Supabase · Google Gemini (optional)

Data from [TomTom](https://developer.tomtom.com/) (traffic),
[OpenStreetMap](https://www.openstreetmap.org/) (addresses and routes),
[Open-Meteo](https://open-meteo.com/) (weather) and
[Georgia 511](https://511ga.org/) (incidents).

---

Built by **Kushal Tummala** for CIS 4394 (Agentic AI), Georgia State University, Fall 2026.
