# Build A -- standalone WakeAlert clock, step by step

Six stages. Each one ends in something you can see, so a failure tells you
exactly which stage broke it. Do them in order; stage 1 needs no wiring.

Pins used throughout (set in `main.py`):

| Part | ESP32 pin |
|---|---|
| OLED SDA | GPIO 21 |
| OLED SCL | GPIO 22 |
| OLED VCC | 3V3 (**not** 5V) |
| OLED GND | GND |
| Buzzer signal | GPIO 25 |
| Buzzer VCC / GND | 3V3 / GND |
| Dismiss button | onboard BOOT (GPIO 0) |
| Onboard LED | GPIO 2 |

---

## Stage 1 -- flash MicroPython (20 min, no wiring)

Plug the board in with the USB cable, nothing else connected.

```powershell
pip install esptool mpremote
```

pip warns that the Scripts folder is not on PATH, which means the bare names
`esptool` and `mpremote` will not be found. Rather than fight PATH, call them
as modules: `python -m esptool`, `python -m mpremote`. Every command below
already does.

Find the port. The board shows up as a Silicon Labs CP210x or a WCH CH340:

```powershell
Get-PnpDevice -Class Ports -Status OK | Select-Object Name, InstanceId
```

If no COM port appears, the USB-serial driver is missing. This is the
normal first-time state on Windows, not a fault. Diagnose it:

```powershell
Get-PnpDevice | Where-Object { $_.Status -ne 'OK' } |
  Select-Object Status, Class, FriendlyName
```

A line reading `Error  CP2102 USB to UART Bridge Controller` means the board
and cable are fine and only the driver is missing. Confirm with:

```powershell
Get-PnpDevice -FriendlyName "CP2102*" |
  Select-Object Status, Problem, ProblemDescription | Format-List
```

`Code 28` = no driver installed. Download the CP210x Universal Windows Driver
from Silicon Labs, extract the zip, then from an **Administrator** PowerShell:

```powershell
pnputil /add-driver "C:\path\to\CP210x_Universal_Windows_Driver\silabser.inf" /install
```

For a CH340 chip instead, the driver comes from WCH. Note that an *empty*
problem-device list plus a lit LED on the board points at a charge-only USB
cable rather than a driver.

Download the current stable firmware for the plain ESP32:

```powershell
cd $HOME\Downloads
curl.exe -o esp32.bin https://www.micropython.org/resources/firmware/ESP32_GENERIC-20260824-v1.29.0.bin
```

Erase and write (replace `COM4` with your port):

```powershell
python -m esptool --port COM4 erase-flash
python -m esptool --port COM4 --baud 460800 write-flash 0x1000 esp32.bin
```

If `erase-flash` is rejected, you have esptool v4: use `erase_flash` and
`write_flash` instead. If the write fails partway, drop `--baud 460800`.
If it says "Failed to connect", hold the **BOOT** button while the write
starts, then release it.

**Confirm it worked.** Open a REPL:

```powershell
# (already installed in stage 1)
python -m mpremote connect COM4
```

Press Enter; you should get `>>>`. Type:

```python
import sys; sys.implementation
```

You should see `v1.29.0`. Exit the REPL with **Ctrl-]**.

Stage 1 is done when the REPL answers. That is the whole board proven working.

---

## Stage 2 -- wiring (15 min)

First: **does your board have header pins soldered on?** If the holes along
the edges are bare, the jumper wires have nothing to grip and you need those
pins soldered before anything else. A dev board without headers cannot be
wired with Dupont jumpers at all.

With headers on, use a breadboard and the female-to-female jumpers for the
modules. Six wires total:

```
OLED  VCC --- 3V3        Buzzer  VCC --- 3V3
OLED  GND --- GND        Buzzer  GND --- GND
OLED  SDA --- GPIO 21    Buzzer  S   --- GPIO 25
OLED  SCL --- GPIO 22
```

Two things that cost people an evening:

- **OLED on 3V3, never 5V.** The SSD1306 modules tolerate it but the I2C
  lines then sit at 5V and the ESP32's pins do not like that.
- **Nothing on GPIO 0, 2, 12 or 15.** Those are strapping pins: a module
  holding one at the wrong level at power-up stops the board booting, and it
  looks like a dead board. GPIO 0 is already the BOOT button.

---

## Stage 3 -- bring-up test (10 min)

Copy the test over and run it:

```powershell
cd $HOME\Desktop\smart_alarm\wakealert2\hardware\esp32
python -m mpremote connect COM4 fs cp bringup.py :bringup.py
python -m mpremote connect COM4 exec "import bringup"
```

Five checks print PASS or FAIL. Expected on the first run: everything passes
except `OLED-text`, because the driver is not installed yet.

Reading the failures:

| Failure | Almost always means |
|---|---|
| `I2C addresses found: []` | a loose wire, or OLED VCC not connected |
| answers at `0x3d` not `0x3c` | fine -- pass `addr=0x3d` in `main.py` |
| Buzzer silent, no error | you have an **active** buzzer, not a passive one |
| Button never pressed | you pressed EN/RST instead of BOOT |

Do not go on until the first four pass. `main.py` deliberately works without
a screen or buzzer, so a fault left here becomes a clock that silently never
rings.

---

## Stage 4 -- device libraries (10 min)

The driver install needs the board online, so connect Wi-Fi from the REPL:

```powershell
python -m mpremote connect COM4
```

```python
import network
w = network.WLAN(network.STA_IF); w.active(True)
w.connect("your-ssid", "your-password")
w.isconnected()          # run again after a few seconds; want True
import mip
mip.install("ssd1306")
```

**You may not need any of this.** MicroPython 1.29 freezes both `requests`
and `urequests` into the firmware already -- check with `help('modules')`
before installing anything. Only `ssd1306` is genuinely missing, and only
the screen needs it.

If `mip.install` fails with `ECONNRESET` (the TLS handshake to
micropython.org is flaky on an ESP32), skip the network entirely. A copy of
the driver sits in this folder, verified against a simulated I2C bus; push
it over the USB cable instead:

```powershell
python -m mpremote connect COM3 fs cp ssd1306.py :ssd1306.py
```

2.4 GHz networks only -- the ESP32 has no 5 GHz radio. University networks
with a login page will not work; use a phone hotspot or home Wi-Fi.

Re-run the bring-up test. `OLED-text` should now pass and you should see
`WakeAlert` and `07:12` on the screen. **That is the moment to take a
screenshot or photo for your presentation.**

---

## Stage 5 -- Supabase (20 min)

The clock never talks to an LLM or to TomTom. It reads one row. That is the
whole security argument: the device holds a read-only key and nothing else.

1. supabase.com -> new project (free tier).
2. SQL editor, run:

```sql
create table wake_plans (
  id               bigserial primary key,
  device_id        text      not null,
  -- These four are NAIVE LOCAL WALL TIME, deliberately. The firmware's
  -- parse_iso() reads them as Eastern local and converts to UTC itself.
  -- Do NOT use timestamptz here: Postgres would reinterpret the digits and
  -- the alarm would land hours off.
  wake_at          timestamp not null,
  depart_at        timestamp,
  fallback_wake_at timestamp,
  expires_at       timestamp not null,
  allow_later      boolean   not null default false,
  approved_by      text,
  reason           text,
  -- ordering only, so a real timestamptz is correct here
  created_at       timestamptz not null default now()
);

alter table wake_plans enable row level security;

-- The clock may read, and only read. Writes need the service_role key,
-- which bypasses RLS and never leaves the laptop.
create policy "device reads plans" on wake_plans
  for select using (true);

-- REQUIRED, and easy to miss. Creating a table does NOT let the API roles
-- touch it, and an RLS policy only narrows access you already have -- it
-- never grants any. Without these you get HTTP 401 with
--   "permission denied for table wake_plans"
-- which reads like a bad key but is nothing to do with the key.
grant select on public.wake_plans to anon;
grant select, insert, update, delete on public.wake_plans to service_role;
grant usage, select on sequence public.wake_plans_id_seq to service_role;
```

Verify before touching the board, from PowerShell:

```powershell
$pub = "<your sb_publishable_ key>"
Invoke-RestMethod -Uri "<your project url>/rest/v1/wake_plans?select=*&limit=1" -Headers @{apikey=$pub}
```

Empty output means success. `Invoke-RestMethod` hides the response body on an
error, which is what makes this hard to debug -- every failure looks like a
bare 401. To see the real message, run the same request from the browser
console on any page, where `fetch` shows you the body:

```js
const key = "<your sb_publishable_ key>";
const r = await fetch("<your project url>/rest/v1/wake_plans?select=*&limit=1",
                      {headers: {apikey: key}});
console.log(r.status, await r.text());
```

A note on the new key format: Supabase replaced the `anon` / `service_role`
JWTs with `sb_publishable_` / `sb_secret_` keys (legacy retires early 2027).
The docs disagree with themselves about whether to also send
`Authorization: Bearer`; testing both against this project gave byte-identical
responses, so it makes no difference here and `main.py` can keep sending both.

Verify it matches the writer before moving on:

| `supabase_sync.py` writes | column |
|---|---|
| `device_id` | text |
| `wake_at` | timestamp |
| `depart_at` | timestamp |
| `fallback_wake_at` | timestamp |
| `expires_at` | timestamp |
| `allow_later` | boolean |
| `approved_by` | text |
| `reason` | text |

A missing column makes the POST fail with HTTP 400 and the app will say
"Could not reach the clock", which looks like a network fault but is not.

**Known limitation, worth saying in the governance note:** `using (true)`
means anyone holding the anon key can read every device's plans. For a
bedroom clock in a class project that is an acceptable trade, and it is the
reason the record contains a wake time and nothing else -- no address, no
route, no account. Tightening it would mean per-device auth on the board.

3. Project Settings -> API. Copy both keys.
4. On the board, `config.py` gets the **anon** key only:

```powershell
cd $HOME\Desktop\smart_alarm\wakealert2\hardware\esp32
copy config.py.example config.py
notepad config.py
```

Fill in Wi-Fi, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `DEVICE_ID`.
`config.py` is gitignored -- keep it that way.

5. The laptop gets the **service_role** key, in the environment only:

```powershell
$env:SUPABASE_URL="https://xxxx.supabase.co"
$env:SUPABASE_SERVICE_KEY="eyJ..."
```

---

## Stage 6 -- deploy and test end to end (20 min)

```powershell
python -m mpremote connect COM4 fs cp config.py :config.py
python -m mpremote connect COM4 fs cp main.py :main.py
python -m mpremote connect COM4 reset
python -m mpremote connect COM4            # watch it boot
```

The screen should show the time within about 30 seconds of power-up.

Now the real test. Start the Gradio app, plan a trip, approve it with
**Also send to my ESP32 clock** ticked. The clock polls every 5 minutes, so
wait up to that long and watch the screen change.

To see it ring without waiting until morning, ask for an arrival time about
fifteen minutes out. The buzzer sounds, the screen says `WAKE UP`, and BOOT
dismisses it.

### The four firmware rules worth saying out loud in the demo

1. **Fail safe.** No usable row, or no Wi-Fi? It rings at `DEFAULT_FALLBACK`.
   A clock that does nothing when the cloud is down is worse than a dumb one.
2. **Earlier is automatic, later needs a human.** A plan that wakes you
   *earlier* is applied on its own. A plan that wakes you *later* is only
   applied when `allow_later` is set, which the app sets only after you press
   Approve. The agents can never quietly give you less margin.
3. **Plans expire.** A row older than 10 hours is ignored, so a stale plan
   from last week cannot fire.
4. **The device holds no secrets worth stealing.** Read-only anon key, no
   model, no API keys. Everything that could cost money or be injected stays
   on the laptop.
