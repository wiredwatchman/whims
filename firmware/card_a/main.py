# W.H.I.M.S. - CARD A (Output Driver + Buttons)
# Author: Joseph V Overberg
# "Passion in Creativity"
#
# Save this file on the Card A Pico 2 W as main.py
# No extra driver file is required.
#
# Wiring (Pico pin numbers):
#  UART: Card A GP0 (TX) -> Card B GP1 (RX)
#        Card A GP1 (RX) <- Card B GP0 (TX)
#  GND:  common with Card B
#  Outputs O1..O19 on: GP3-16, GP18-22
#  Buttons (to GND, internal pull-up):
#    TEST  = GP26
#    PAGE  = GP27
#
# Button events sent to Card B:
#  E:T  = TEST pressed
#  E:P  = PAGE pressed
#  E:X  = both buttons pressed together
#
# Protocol:
#  Receives "I" or "S xx" from Card B
#  Always replies with "D" once the outputs are stable
#  Fail-safe: releases all outputs if no command for 5 seconds

from machine import Pin, UART
import time

# --------------------------------------------------
# Pin map
# --------------------------------------------------
UART_TX = 0
UART_RX = 1

OUT_GPIO = list(range(3, 17)) + [18, 19, 20, 21, 22]  # O1 .. O19
BTN_TEST_GP = 26
BTN_PAGE_GP = 27

# Timing
PAIR_MS    = 70      # presses closer than this = both-buttons event
DEBOUNCE_MS = 18
STARTUP_MS  = 300    # ignore buttons for a short time after power-on
SAFETY_MS  = 5000    # release outputs if Card B goes silent

# --------------------------------------------------
# Hardware
# --------------------------------------------------
outs = [Pin(g, Pin.OUT, value=1) for g in OUT_GPIO]  # all high at boot
btn  = {
    "T": Pin(BTN_TEST_GP, Pin.IN, Pin.PULL_UP),
    "P": Pin(BTN_PAGE_GP, Pin.IN, Pin.PULL_UP),
}

try:
    led = Pin("LED", Pin.OUT)
except:
    led = Pin(25, Pin.OUT)

uart = UART(0, baudrate=115200, tx=Pin(UART_TX), rx=Pin(UART_RX))

# --------------------------------------------------
# State
# --------------------------------------------------
prev    = {"T": 1, "P": 1}
pending  = None          # (name, timestamp) waiting to see if pair arrives
buf      = b""
last_cmd = time.ticks_ms()
led_state = False
last_led  = 0
boot_t    = time.ticks_ms()

def all_high():
    for p in outs:
        p.value(1)

def led_heartbeat(active=False):
    global led_state, last_led
    now = time.ticks_ms()
    interval = 120 if active else 800
    if time.ticks_diff(now, last_led) >= interval:
        led_state = not led_state
        led.value(led_state)
        last_led = now

# --------------------------------------------------
# Main loop
# --------------------------------------------------
print("W.H.I.M.S Card A – Joseph V Overberg")
print("Passion in Creativity")

# Short startup lock so we don't send phantom button events
while time.ticks_diff(time.ticks_ms(), boot_t) < STARTUP_MS:
    led_heartbeat(True)
    time.sleep_ms(20)

all_high()
print("Card A ready – outputs released")

while True:
    now = time.ticks_ms()
    active = False

    # ---------- Buttons ----------
    for name in ("T", "P"):
        v = btn[name].value()
        if v == 0 and prev[name] == 1:          # falling edge
            time.sleep_ms(DEBOUNCE_MS)
            if btn[name].value() == 0:          # confirmed
                if pending is None:
                    pending = (name, time.ticks_ms())
                elif pending[0] != name and time.ticks_diff(time.ticks_ms(), pending[1]) < PAIR_MS:
                    uart.write(b"E:X\n")
                    pending = None
                    active = True
        prev[name] = v

    if pending is not None and time.ticks_diff(now, pending[1]) >= PAIR_MS:
        uart.write(("E:%s\n" % pending[0]).encode())
        pending = None
        active = True

    # ---------- Commands from Card B ----------
    if uart.any():
        buf += uart.read()
        last_cmd = time.ticks_ms()
        active = True

    while b"\n" in buf:
        line, buf = buf.split(b"\n", 1)
        try:
            parts = line.decode().strip().split()
        except UnicodeError:
            continue
        if not parts:
            continue

        all_high()
        if parts[0] == "S" and len(parts) == 2:
            try:
                n = int(parts[1])
            except ValueError:
                n = 0
            if 1 <= n <= 19:
                outs[n - 1].value(0)

        # Always acknowledge
        uart.write(b"D\n")
        last_cmd = time.ticks_ms()
        active = True

    # ---------- Safety ----------
    if time.ticks_diff(time.ticks_ms(), last_cmd) > SAFETY_MS:
        all_high()

    led_heartbeat(active)
    time.sleep_ms(2)
