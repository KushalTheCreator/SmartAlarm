# WakeAlert ESP32 clock -- MicroPython firmware
#
# The device is deliberately dumb. It does not plan, call traffic APIs, or talk
# to the agents. It reads one approved decision record from Supabase and obeys
# it, with four safety rules baked in:
#
#   1. FAIL SAFE, NOT SILENT. No network, no record, stale record -> it still
#      rings, at fallback_wake_at (or DEFAULT_FALLBACK). An alarm that fails by
#      staying quiet is worse than a dumb alarm.
#   2. EARLIER IS AUTOMATIC, LATER NEEDS A HUMAN. A record that moves the alarm
#      earlier is applied at once. A record that moves it LATER is ignored
#      unless the server marked allow_later, which the Streamlit app only sets
#      after a human presses Approve.
#   3. FRESHNESS. Every record carries expires_at. A stale plan is ignored:
#      traffic data from 9pm must not drive a 7am alarm.
#   4. ONE WAY. The device only ever does HTTPS GET. It sends no location, no
#      telemetry, and exposes no port. Nothing can tell it to run anything.
#
# Hardware: a bare ESP32 dev board is enough (onboard LED + BOOT button).
# Optional, auto-detected if wired: passive buzzer on BUZZER_PIN, SSD1306 OLED
# on I2C (SDA=21, SCL=22).

import json
import time

import machine
import network
import ntptime

try:
    import urequests as requests
except ImportError:  # one-time: import mip; mip.install("urequests")
    requests = None

import config

LED_PIN = 2           # onboard LED on most ESP32 dev boards
BUTTON_PIN = 0        # the BOOT button: dismiss / snooze
BUZZER_PIN = 25       # optional passive buzzer

POLL_SECONDS = 300            # ask the server every 5 minutes
NTP_RESYNC_SECONDS = 3600     # clock drift correction every hour
RING_MAX_SECONDS = 600
# A wake time this far in the past is history, not a pending alarm. Keeping a
# small window means a plan that lands a few minutes late still rings; beyond
# it the clock reverts to its fallback instead of pointing at yesterday for
# ever, which is what it used to do once an alarm had been dismissed.
STALE_WAKE_SECONDS = 1800        # ring for at most 10 minutes
STATE_FILE = "last_plan.json"

led = machine.Pin(LED_PIN, machine.Pin.OUT)
button = machine.Pin(BUTTON_PIN, machine.Pin.IN, machine.Pin.PULL_UP)

try:
    buzzer = machine.PWM(machine.Pin(BUZZER_PIN), freq=2000, duty=0)
except Exception:
    buzzer = None

oled = None
try:
    import ssd1306
    _i2c = machine.SoftI2C(scl=machine.Pin(22), sda=machine.Pin(21))
    if _i2c.scan():
        oled = ssd1306.SSD1306_I2C(128, 64, _i2c)
except Exception:
    oled = None


# ----------------------------------------------------------------- utilities
def log(*parts):
    print("[wakealert]", *parts)


def show(line1, line2="", line3=""):
    """Status on the OLED when present; always on serial."""
    log(line1, "|", line2, "|", line3)
    if not oled:
        return
    try:
        oled.fill(0)
        oled.text(line1[:16], 0, 4)
        oled.text(line2[:16], 0, 24)
        oled.text(line3[:16], 0, 44)
        oled.show()
    except Exception as exc:
        log("oled error:", exc)


def us_eastern_offset(utc_seconds):
    """UTC offset for America/New_York: -4 in EDT, -5 in EST.

    US rule: DST from the 2nd Sunday in March to the 1st Sunday in November,
    switching at 07:00 UTC. Computed, not hard-coded, so it survives the year.
    """
    year = time.localtime(utc_seconds)[0]

    def nth_sunday(month, nth):
        t = time.mktime((year, month, 1, 7, 0, 0, 0, 0))
        weekday = time.localtime(t)[6]          # Monday = 0 ... Sunday = 6
        first_sunday = 1 + ((6 - weekday) % 7)
        return time.mktime((year, month, first_sunday + 7 * (nth - 1),
                            7, 0, 0, 0, 0))

    return -4 if nth_sunday(3, 2) <= utc_seconds < nth_sunday(11, 1) else -5


def local_now():
    utc = time.time()
    return time.localtime(utc + us_eastern_offset(utc) * 3600)


def hhmm(t):
    """12-hour clock: a bedside display should read the way people speak.

    t[3] is the hour 0-23. Midnight and noon are the two that catch people
    out: hour 0 and hour 12 both map to 12, as AM and PM respectively.
    """
    h = t[3] % 12 or 12
    return "%d:%02d %s" % (h, t[4], "AM" if t[3] < 12 else "PM")


def parse_iso(stamp):
    """Parse '2026-11-27T07:15:00' (local wall time) into epoch seconds UTC."""
    if not stamp:
        return None
    try:
        date_part, _, time_part = stamp.partition("T")
        y, mo, d = [int(x) for x in date_part.split("-")]
        time_part = time_part.replace("Z", "").split("+")[0].split(".")[0]
        bits = [int(x) for x in time_part.split(":")]
        while len(bits) < 3:
            bits.append(0)
        naive = time.mktime((y, mo, d, bits[0], bits[1], bits[2], 0, 0))
        return naive - us_eastern_offset(naive) * 3600
    except Exception as exc:
        log("bad timestamp", stamp, exc)
        return None


# ----------------------------------------------------------------- wifi/time
def wifi_connect(timeout=20):
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if wlan.isconnected():
        return True
    show("Connecting", config.WIFI_SSID)
    wlan.connect(config.WIFI_SSID, config.WIFI_PASSWORD)
    deadline = time.time() + timeout
    while not wlan.isconnected() and time.time() < deadline:
        led.value(not led.value())
        time.sleep(0.25)
    led.value(0)
    log("wifi", "connected" if wlan.isconnected() else "FAILED")
    return wlan.isconnected()


def sync_clock():
    try:
        ntptime.settime()
        log("ntp ok, utc", time.localtime())
        return True
    except Exception as exc:
        log("ntp failed:", exc)
        return False


# ----------------------------------------------------------------- the record
def save_plan(plan):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(plan, f)
    except Exception as exc:
        log("could not save plan:", exc)


def load_plan():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return None


def fetch_plan():
    """One HTTPS GET for the newest approved record for this device."""
    if requests is None:
        log("urequests missing: run  import mip; mip.install('urequests')")
        return None
    url = ("%s/rest/v1/%s?device_id=eq.%s&order=created_at.desc&limit=1"
           % (config.SUPABASE_URL, config.SUPABASE_TABLE, config.DEVICE_ID))
    headers = {"apikey": config.SUPABASE_ANON_KEY,
               "Authorization": "Bearer " + config.SUPABASE_ANON_KEY,
               "Accept": "application/json"}
    r = None
    try:
        r = requests.get(url, headers=headers)
        if r.status_code != 200:
            log("server said", r.status_code)
            return None
        rows = r.json()
        return rows[0] if rows else None
    except Exception as exc:
        log("fetch failed:", exc)
        return None
    finally:
        if r:
            try:
                r.close()
            except Exception:
                pass


def accept(new_plan, current):
    """Safety rules 2 and 3 live here. Returns (plan_to_use, why)."""
    if not new_plan:
        return current, "no record from server"

    expires = parse_iso(new_plan.get("expires_at"))
    if expires and time.time() > expires:
        return current, "record expired, ignoring"

    new_wake = parse_iso(new_plan.get("wake_at"))
    if not new_wake:
        return current, "record has no usable wake_at"

    if not current:
        return new_plan, "first plan accepted"

    old_wake = parse_iso(current.get("wake_at"))
    if old_wake is None or new_wake <= old_wake:
        return new_plan, "earlier (or equal) wake time, applied automatically"

    if new_plan.get("allow_later"):
        return new_plan, "later wake time, but a human approved the change"

    return current, ("later wake time WITHOUT human approval -- keeping the "
                     "earlier alarm")


def wake_target(plan):
    """What time do we actually ring? Never returns None (rule 1)."""
    fresh = time.time() - STALE_WAKE_SECONDS
    if plan:
        t = parse_iso(plan.get("wake_at"))
        if t and t > fresh:
            return t, "plan"
        t = parse_iso(plan.get("fallback_wake_at"))
        if t and t > fresh:
            return t, "plan fallback"
    # nothing usable: the next occurrence of DEFAULT_FALLBACK local time
    utc = time.time()
    lt = time.localtime(utc + us_eastern_offset(utc) * 3600)
    hh, mm = [int(x) for x in config.DEFAULT_FALLBACK.split(":")]
    naive = time.mktime((lt[0], lt[1], lt[2], hh, mm, 0, 0, 0))
    target = naive - us_eastern_offset(naive) * 3600
    if target <= utc:
        target += 86400
    return target, "DEFAULT_FALLBACK"


# ----------------------------------------------------------------- ringing
def beep(on):
    led.value(1 if on else 0)
    if buzzer:
        try:
            buzzer.duty(512 if on else 0)
        except Exception:
            pass


def ring(plan):
    show("WAKE UP", hhmm(local_now()), "BOOT = dismiss")
    reason = (plan or {}).get("reason", "")
    if reason:
        log("why this time:", reason)
    started = time.time()
    while time.time() - started < RING_MAX_SECONDS:
        if button.value() == 0:                  # BOOT pressed: dismissed
            beep(False)
            show("Dismissed", hhmm(local_now()))
            time.sleep(1)
            return
        beep(True)
        time.sleep(0.25)
        beep(False)
        time.sleep(0.25)
    beep(False)
    show("Alarm ended", hhmm(local_now()))


# ----------------------------------------------------------------- main loop
def main():
    show("WakeAlert", "starting...")
    plan = load_plan()
    if plan:
        log("restored saved plan from flash")

    online = wifi_connect()
    if online:
        sync_clock()
    last_ntp = time.time()
    last_poll = 0
    rang_for = None

    while True:
        now = time.time()

        if now - last_ntp > NTP_RESYNC_SECONDS:
            if wifi_connect(10) and sync_clock():
                last_ntp = now

        if now - last_poll > POLL_SECONDS:
            last_poll = now
            if wifi_connect(10):
                fresh = fetch_plan()
                plan, why = accept(fresh, plan)
                log("poll:", why)
                if plan:
                    save_plan(plan)
            else:
                log("poll skipped: offline, keeping the last known plan")

        target, source = wake_target(plan)
        lt = local_now()
        mins_left = int((target - now) / 60)

        if now >= target and rang_for != target:
            rang_for = target
            ring(plan)
        elif int(now) % 30 == 0:
            tl = time.localtime(target + us_eastern_offset(target) * 3600)
            if mins_left < 0:
                # Negative minutes through "%dh%02dm" print nonsense: Python
                # floors -5 // 60 to -1 and -5 % 60 to 55, so a target five
                # minutes past reads "-1h55m".
                left = "rang"
            else:
                left = "%dh%02dm" % (mins_left // 60, mins_left % 60)
            show(hhmm(lt), "wake " + hhmm(tl), left + " " + source[:6])

        led.value(1)
        time.sleep(0.05)      # heartbeat blink: the device is alive
        led.value(0)
        time.sleep(0.95)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Never die quietly: an alarm clock that crashed looks the same as one
        # that is waiting. Blink fast forever so the failure is visible.
        log("FATAL:", exc)
        while True:
            led.value(not led.value())
            time.sleep(0.1)
