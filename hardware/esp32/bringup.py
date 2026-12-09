"""Bring-up test -- prove each part works BEFORE running the real firmware.

Why this exists: main.py auto-detects the OLED and buzzer and carries on
without them. That is the right behaviour for an alarm clock (a dead screen
should not stop it ringing) but it is the wrong behaviour for debugging,
because a wiring mistake looks like "working fine, just quiet". This script
is the opposite: it reports every part loudly, one at a time.

Run it from the REPL:
    import bringup

No Wi-Fi and no libraries are required. If ssd1306 is not installed yet the
I2C scan still proves the screen is alive; install the driver and re-run to
see text on it.
"""
import time

import machine

LED_PIN = 2        # onboard blue LED on most DevKit V1 boards
BUTTON_PIN = 0     # the BOOT button
BUZZER_PIN = 25    # passive buzzer signal
SDA_PIN = 21
SCL_PIN = 22

results = {}


def report(name, ok, detail=""):
    results[name] = ok
    print("{:<10} {:<5} {}".format(name, "PASS" if ok else "FAIL", detail))


print("\n=== WakeAlert ESP32 bring-up ===\n")

# ---------------------------------------------------------------- 1. LED
# Proves the board runs code at all. Watch the board: the small LED next to
# the USB socket should blink five times.
try:
    led = machine.Pin(LED_PIN, machine.Pin.OUT)
    for _ in range(5):
        led.value(1); time.sleep(0.15)
        led.value(0); time.sleep(0.15)
    report("LED", True, "blinked 5x on GPIO%d -- did you see it?" % LED_PIN)
except Exception as exc:
    report("LED", False, repr(exc))

# ---------------------------------------------------------------- 2. I2C
# The single most useful test. 0x3C (60) means the OLED is powered and both
# data lines reach it. An empty list is almost always wiring, not a dead screen.
found = []
try:
    i2c = machine.SoftI2C(scl=machine.Pin(SCL_PIN), sda=machine.Pin(SDA_PIN))
    found = i2c.scan()
    print("           I2C addresses found:", [hex(a) for a in found])
    if 0x3C in found:
        report("OLED-bus", True, "SSD1306 answering at 0x3c")
    elif 0x3D in found:
        report("OLED-bus", True, "answering at 0x3d -- pass addr=0x3d to SSD1306_I2C")
    elif found:
        report("OLED-bus", False, "something on the bus, but not an SSD1306")
    else:
        report("OLED-bus", False,
               "nothing on the bus: check VCC->3V3, GND->GND, "
               "SDA->GPIO%d, SCL->GPIO%d" % (SDA_PIN, SCL_PIN))
except Exception as exc:
    report("OLED-bus", False, repr(exc))

# ---------------------------------------------------------------- 3. OLED text
if 0x3C in found or 0x3D in found:
    try:
        import ssd1306
        addr = 0x3C if 0x3C in found else 0x3D
        oled = ssd1306.SSD1306_I2C(128, 64, i2c, addr=addr)
        oled.fill(0)
        oled.text("WakeAlert", 0, 0)
        oled.text("bring-up OK", 0, 16)
        oled.text("07:12", 0, 40)
        oled.show()
        report("OLED-text", True, "look at the screen: 'WakeAlert' + '07:12'")
    except ImportError:
        report("OLED-text", False,
               "ssd1306 not installed yet -- expected at this stage")
    except Exception as exc:
        report("OLED-text", False, repr(exc))
else:
    report("OLED-text", False, "skipped, bus scan found no screen")

# ---------------------------------------------------------------- 4. Buzzer
# A PASSIVE buzzer (KY-006) needs a PWM frequency to make any sound at all;
# silence here with correct wiring usually means you have an ACTIVE buzzer,
# which wants a plain high level instead.
try:
    buz = machine.PWM(machine.Pin(BUZZER_PIN), freq=2000, duty=0)
    for freq in (1500, 2000, 2500):
        buz.freq(freq)
        buz.duty(512)
        time.sleep(0.2)
        buz.duty(0)
        time.sleep(0.1)
    buz.deinit()
    report("Buzzer", True, "three rising beeps on GPIO%d -- did you hear them?"
           % BUZZER_PIN)
except Exception as exc:
    report("Buzzer", False, repr(exc))

# ---------------------------------------------------------------- 5. Button
# BOOT is pulled up, so it reads 1 released and 0 pressed. This is how the
# alarm gets dismissed, so it is worth proving.
try:
    btn = machine.Pin(BUTTON_PIN, machine.Pin.IN, machine.Pin.PULL_UP)
    print("           Press and hold the BOOT button now (10s)...")
    pressed = False
    deadline = time.time() + 10
    while time.time() < deadline:
        if btn.value() == 0:
            pressed = True
            break
        time.sleep(0.05)
    report("Button", pressed,
           "BOOT read as pressed" if pressed else "never saw a press in 10s")
except Exception as exc:
    report("Button", False, repr(exc))

# ---------------------------------------------------------------- summary
print("\n=== summary ===")
bad = [k for k, v in results.items() if not v]
if not bad:
    print("All five checks passed. Safe to deploy config.py and main.py.")
else:
    print("Still failing:", ", ".join(bad))
    print("Fix these before deploying main.py -- it hides missing hardware "
          "on purpose, so a fault here becomes a silent alarm later.")
