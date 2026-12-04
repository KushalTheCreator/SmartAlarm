"""Fire the alarm right now, for rehearsal and demos.

    python -m mpremote connect COM3 run testring.py

This calls the REAL ring() out of main.py, so what you see on the screen and
hear from the buzzer is exactly what happens at wake-up time -- not a
lookalike written for the demo. Importing main does not start the polling
loop: main.py guards that behind `if __name__ == "__main__"`, and this
import runs it under the name "main" instead.

The ring is shortened to 20 seconds so a rehearsal does not cost you ten
minutes of buzzing. The real alarm keeps RING_MAX_SECONDS at 600.
"""
import main

main.RING_MAX_SECONDS = 20

print("Ringing now. Press BOOT to dismiss, or wait 20s.")
main.ring({"reason": "manual test, not a real plan"})
print("Dismissed. The clock is unaffected; reset the board to resume polling.")
