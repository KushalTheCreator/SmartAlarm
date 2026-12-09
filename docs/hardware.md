# WakeAlert on real hardware — ESP32 clock

The agents stay in the cloud. The device is deliberately dumb: it reads one
approved record and obeys it. Nothing is pushed into your bedroom, and the
device only ever makes outbound HTTPS GETs.

```
Streamlit app ──POST (service key)──> Supabase row ──GET (anon key)──> ESP32 ──> LED/buzzer
   human presses Approve                  wake_at                     polls 5 min
```

## 1. What you need

**You already have everything for a working build:** a bare ESP32 is enough.
The onboard LED is the alarm and the BOOT button dismisses it.

Optional, to make it a real bedside clock (about $12 total):

| Part | Why | Pins |
|---|---|---|
| SSD1306 OLED, 128×64, I²C | shows the time and the wake time | VCC→3V3, GND→GND, SDA→21, SCL→22 |
| Passive buzzer module | something you can actually hear | VCC→3V3, GND→GND, I/O→25 |
| Pushbutton (optional) | a dismiss button that isn't BOOT | one leg→0, other→GND |

The firmware detects both at boot. Nothing wired, nothing breaks.

## 2. Supabase (5 minutes)

1. supabase.com → new project (free tier).
2. SQL Editor → run:

```sql
create table wake_plans (
  id bigserial primary key,
  device_id text not null,
  wake_at timestamp not null,
  depart_at timestamp,
  fallback_wake_at timestamp,
  expires_at timestamp not null,
  allow_later boolean default false,
  approved_by text,
  reason text,
  created_at timestamptz default now()
);

alter table wake_plans enable row level security;

-- the clock may read, and only read
create policy "device reads" on wake_plans for select to anon using (true);
```

3. Project Settings → API. Copy the **anon** key (goes on the device) and the
   **service_role** key (stays in Streamlit secrets, never on the device).
4. In Streamlit Cloud → Settings → Secrets, add:

```toml
SUPABASE_URL = "https://xxxx.supabase.co"
SUPABASE_SERVICE_KEY = "eyJ...service-role..."
```

## 3. Flash the board (10 minutes)

1. Install **Thonny** (thonny.org).
2. Plug in the ESP32. Thonny → Tools → Options → Interpreter → MicroPython (ESP32),
   pick the COM port, click **Install or update MicroPython**, flash it.
3. Shell tab, once, to fetch the HTTP library:

```python
import mip
mip.install("urequests")
```

   For the optional OLED also run `mip.install("ssd1306")`.
4. Copy `hardware/esp32/config.py.example` to `config.py`, fill in your Wi-Fi
   and Supabase anon key, and save **to the device**.
5. Save `hardware/esp32/main.py` to the device as `main.py`. It runs on boot.

Watch the serial output: `[wakealert] wifi connected`, then `poll: first plan
accepted`, then a status line each 30 seconds.

**2.4 GHz only.** ESP32 cannot join a 5 GHz network — the single most common
reason a board "won't connect."

## 4. The four safety rules, in the firmware

1. **Fail safe, not silent.** No network or no record → it still rings, at
   `fallback_wake_at`, or `DEFAULT_FALLBACK` if there is nothing at all.
2. **Earlier is automatic, later needs a human.** An earlier wake time applies
   at once. A later one is ignored unless the record carries `allow_later`,
   which the app sets only when a person pressed Approve. This is the human
   gate expressed physically: the agent may wake you early on its own, never
   late.
3. **Freshness.** Records carry `expires_at`; a stale plan is ignored.
4. **One way.** GET only. No ports, no telemetry, no remote commands.

## 5. Testing it without waiting for 7am

```python
# Thonny shell, with main.py stopped
import main
main.wifi_connect(); main.sync_clock()
print(main.fetch_plan())                 # the record the server is serving
print(main.accept(main.fetch_plan(), None))
main.ring({"reason": "test"})            # BOOT dismisses it
```

To test rule 2, approve a plan in the app, then approve a *later* one and watch
the serial log say it is keeping the earlier alarm.

## 6. Reusing an alarm clock you already own

Three ways, in the order I'd pick them.

**A. Let the ESP32 switch something loud (recommended).** Keep your clock as a
clock. Have the ESP32 drive a smart plug with a local API (Shelly, Tasmota) or
a relay module running a *low-voltage* radio or lamp. One HTTP call or one GPIO
pin, no mains wiring, nothing opened.

**B. Press the clock's buttons electronically.** Solder an optocoupler or small
transistor across each button contact (hour, minute, alarm-set) and have the
ESP32 "press" them. People do this, and it works, but it is open-loop: the
device cannot read the clock's current setting, so one missed press leaves the
alarm silently wrong. For a graded project I would not stake the demo on it.

**C. Gate the clock's speaker.** Set the clock's alarm to the earliest time the
agent could ever pick, and put a relay in series with its speaker so the sound
stays disconnected until the real wake time. Clever, but most clocks stop their
alarm after 5–10 minutes, so a later wake time simply never rings.

**Safety:** do not open or rewire anything that plugs into a wall outlet.
Mains voltage is the one part of this project that can hurt you. Battery-powered
clocks and certified smart plugs are the safe surfaces.
