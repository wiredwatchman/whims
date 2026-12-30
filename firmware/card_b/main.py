# W.H.I.M.S. - CARD B (Harness Test Station)
# Author: Joseph V Overberg
# "Passion in Creativity"
#
# Save this file on Card B as main.py.
# Save the SSD1309 driver on Card B as ssd1309.py.
#
# Wiring (same as the bench build):
#  UART: Card B GP0 (pin 1, TX) -> Card A GP1 (pin 2, RX)
#        Card B GP1 (pin 2, RX) <- Card A GP0 (pin 1, TX)
#  GND:  Card B pin 3 -> Card A pin 3, and OLED GND (pin 38)
#  OLED: D0 = GP2 (pin 4), D1 = GP3 (pin 5), CS = GP17 (pin 22),
#        DC = GP20 (pin 26), VCC = pin 36 (3V3). RES not wired.
#  Inputs I1..I18 = GP4..GP16, GP18, GP19, GP21, GP22, GP26
#
# Optional Card B language switch: normally open GP28 (34) to GND (e.g. 38).
# Web footer: hold left, right or center to reveal PIN prompt. PIN stays on server.
# Operation:
#  TEST button            : scan the harness (idle check, then two passes)
#  PAGE button            : turn the OLED page only (results are kept)
#                            page 1 = box grid (OLED)
#                            page 2 = all 18 circuits, two columns of nine (OLED)
#                            page 3 = System / Info / Branding
#                            page 4 = top three failures in last 50 valid tests
#  Web footer: hold for PIN. Unlocking alone never starts a test.
#  Shift counts are independent of persistent failure history.
#  A passing harness plays a celebration the first time page 2 is shown.
#  Any button press skips the splash or the celebration.
#  8 PAGE presses in 2 s  : improved matrix effect on the OLED
#  TEST + PAGE together  : surprise on the web page
#  Both buttons on page 3 : briefly reveal the AP password
#
# Access point: AP_SSID / AP_PASSWORD (set below), page at http://192.168.4.1

import _thread
import gc
import json
import math
import network
import socket
import framebuf
import time
from machine import Pin, UART, SPI
from random import randint, choice
from ssd1309 import Display

# ================================================== netlist
# EXAMPLE NETLIST: this is the 18-circuit harness the tester was first built
# for. Edit the rows below to match your own harness and test fixture.
# (cid, signal, ECU svg id, far connector svg id, Card A output no., Card B input no.)
# Fixture default: circuit N is driven on output N and read on input N.
CIRCUITS = [
    ("C01", "IG",  "ecu-6",  "mol-3",  1,  1),
    ("C02", "VC",  "ecu-2",  "mol-6",  2,  2),
    ("C03", "MSW",  "ecu-15", "mol-9",  3,  3),
    ("C04", "ECUB", "ecu-13", "mol-2",  4,  4),
    ("C05", "LIN",  "ecu-1",  "mol-4",  5,  5),
    ("C06", "+B",  "ecu-4",  "mol-7",  6,  6),
    ("C07", "GND",  "ecu-12", "mol-8",  7,  7),
    ("C08", "SA-", "ecu-19", "sna-1",  8,  8),
    ("C09", "SA+", "ecu-11", "sna-2",  9,  9),
    ("C10", "VCA",  "ecu-7",  "sna-4", 10, 10),
    ("C11", "SAS",  "ecu-16", "sna-5", 11, 11),
    ("C12", "E1",  "ecu-17", "sna-6", 12, 12),
    ("C13", "SB-", "ecu-18", "snb-1", 13, 13),
    ("C14", "SB+", "ecu-10", "snb-2", 14, 14),
    ("C15", "VCB",  "ecu-3",  "snb-4", 15, 15),
    ("C16", "SBS",  "ecu-8",  "snb-5", 16, 16),
    ("C17", "E2",  "ecu-9",  "snb-6", 17, 17),
    ("C18", "ECUE", "ecu-5",  "mol-1", 18, 18),
]
N = len(CIRCUITS)
IN_TO_CID = {c[5]: c[0] for c in CIRCUITS}
SHORT = {"OPEN": "OPN", "WRONG": "WRG", "SHORT": "SHT", "STUCK": "STK",
        "INTERMITTENT": "INT", "CE": "CE"}
FAR_NAME = {"mol": "MOL", "sna": "SNA", "snb": "SNB"}
FAR_SHORT = {"mol": "MO", "sna": "SA", "snb": "SB"}

# Set True to get the old behaviour back (PAGE also wipes the results).
PAGE_CLEARS_RESULTS = False

# Per-circuit labels, worked out once.
ECU_NUM = [int(c[2].split("-")[1]) for c in CIRCUITS]
FAR_LABEL = ["%s %s" % (FAR_NAME.get(c[3].split("-")[0], "?"), c[3].split("-")[1]) for c in CIRCUITS]
FAR_SH = ["%s%s" % (FAR_SHORT.get(c[3].split("-")[0], "??"), c[3].split("-")[1]) for c in CIRCUITS]
ROW_LEFT = ["%02d %-4s" % (ECU_NUM[i], c[1][:4]) for i, c in enumerate(CIRCUITS)]

# ================================================== pins
UART_TX = 0
UART_RX = 1
IN_GPIO = list(range(4, 17)) + [18, 19, 21, 22, 26, 27]  # I1..I19

CONTROL_PIN = "1234"  # CHANGE THIS: web page unlock PIN
AP_SSID = "WHIMS-Tester"       # Wi-Fi network name
AP_PASSWORD = "changeme123"   # CHANGE THIS: 8+ characters for WPA2
LANG_GPIO = 28          # None disables physical language input
lang_key = Pin(LANG_GPIO, Pin.IN, Pin.PULL_UP) if LANG_GPIO is not None else None
lang_raw = lang_stable = lang_key.value() if lang_key else 1
lang_since = time.ticks_ms()
remote_lock = _thread.allocate_lock()
pending = None
ready = False
busy = False
last_web = None
denied = None

uart = UART(0, baudrate=115200, tx=Pin(UART_TX), rx=Pin(UART_RX))
ins = [Pin(g, Pin.IN, Pin.PULL_UP) for g in IN_GPIO]
spi = SPI(0, baudrate=4000000, polarity=0, phase=0, sck=Pin(2), mosi=Pin(3))
d = Display(spi=spi, cs=Pin(17, Pin.OUT), dc=Pin(20, Pin.OUT),
            rst=None, width=128, height=64)

# ================================================== shared state
S = {
    "jp": False,
    "page": 1,
    "mode": "idle",          # idle | scanning | done
    "step": 0,
    "results": None,        # list of result dicts, None when cleared
    "cls": ["open"] * N,    # per circuit: ok | open | fault
    "stuck": [],
    "passes": 0,
    "ce": 0,
    "egg": 0,                # bumps on TEST + PAGE together
    "scroll": 0,
    "celebrate": False,      # a fresh pass waiting to be celebrated on page 2
    "good": 0,              # passing tests since power-on
    "bad": 0,                # failing tests since power-on
    "last_t": None,          # ticks_ms when the last test finished
    "show_pass": False,      # temporarily show AP password on page 3
    "show_pass_until": 0,
}
BLINK = [False]
events = []
press_times = []
rx_buf = b""


# ================================================== UART
def read_lines():
    global rx_buf
    if uart.any():
        rx_buf += uart.read()
    lines = []
    while b"\n" in rx_buf:
        line, rx_buf = rx_buf.split(b"\n", 1)
        try:
            lines.append(line.decode().strip())
        except UnicodeError:
            pass
    return lines


def send_wait(cmd):
    """Send a command and wait up to 50 ms for the ack 'D'. Button events are queued."""
    uart.write((cmd + "\n").encode())
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < 50:
        ok = False
        for line in read_lines():
            if line == "D":
                ok = True
            elif line.startswith("E:"):
                events.append(line)
        if ok:
            return True
        time.sleep_us(300)
    S["ce"] += 1
    return False


# ================================================== test logic
def sample_low():
    """1-based input numbers that read low on all 3 samples."""
    hits = [0] * len(ins)
    for _ in range(3):
        for i, p in enumerate(ins):
            if p.value() == 0:
                hits[i] += 1
        time.sleep_us(200)
    return [i + 1 for i, h in enumerate(hits) if h == 3]


def classify(c, lows):
    exp = c[5]
    others = sorted(x for x in lows if x != exp)
    if exp in lows:
        return ("SHORT", others) if others else ("OK", [])
    if others:
        return ("WRONG", others)
    return ("OPEN", [])


def landed_name(x):
    """Card B input number -> the real far-end pin it reads, e.g. 'MOL 6 (VC)'."""
    for i, c in enumerate(CIRCUITS):
        if c[5] == x:
            return "%s (%s)" % (FAR_LABEL[i], c[1])
    return "Card B input %d (spare)" % x


def land_id(x):
    """Card B input number -> far-end drawing id, e.g. 'mol-6' ('' if spare)."""
    for c in CIRCUITS:
        if c[5] == x:
            return c[3]
    return ""


def landed_short(x):
    """Card B input number -> 3-character pin for OLED page 2, e.g. 'MO6'."""
    for i, c in enumerate(CIRCUITS):
        if c[5] == x:
            return FAR_SH[i]
    return "I%02d" % x


def far_parts(fid):
    kind, num = fid.split("-")
    return kind, num


def scan_pass(stuck, progress):
    out = []
    for idx, c in enumerate(CIRCUITS):
        if send_wait("S %02d" % c[4]):
            time.sleep_ms(1)
            st, others = classify(c, set(sample_low()))
        else:
            st, others = "CE", []
        if c[5] in stuck:
            st = "STUCK"
        out.append((st, others))
        if progress:
            S["step"] = idx + 1
            S["cls"][idx] = "ok" if st == "OK" else ("open" if st == "OPEN" else "fault")
            redraw()
    send_wait("I")  # release every output
    return out


def combine(p1, p2):
    final = []
    for i, c in enumerate(CIRCUITS):
        s1, o1 = p1[i]
        s2, o2 = p2[i]
        if s1 != s2:
            st, others = "INTERMITTENT", o1
        else:
            st, others = s1, o1
        kind, num = far_parts(c[3])
        if st == "OK":
            cls = "ok"
        elif st == "OPEN":
            cls = "open"
        else:
            cls = "fault"
        final.append({
            "cid": c[0],
            "signal": c[1],
            "ecu_num": int(c[2].split("-")[1]),
            "far_label": "%s %s" % (FAR_NAME.get(kind, kind.upper()), num),
            "far_short": "%s%s" % (FAR_SHORT.get(kind, "??"), num),
            "status": st,
            "detail": ", ".join(landed_name(x) for x in o1),
            "land_short": landed_short(o1[0]) if o1 else "",
            "land_ids": [land_id(x) for x in o1 if land_id(x)],
            "cls": cls,
        })
    return final


# Rolling history. Each valid scan has one row. Empty row = pass.
# One byte per bad circuit: high bits = zero-based index, low 3 bits = fault.
# Use separate slots so a torn write leaves the last good snapshot intact.
import binascii
HFILES = ("whims0.dat", "whims1.dat")
TYPES = ("OPEN", "WRONG", "SHORT", "STUCK", "INTERMITTENT")
H = (0, [], [0] * N, [])  # sequence, immutable-by-convention rows, totals, ranking
slot = -1
storage = "ok"
skipped = False
reset_id = 0


def digest(data):
    a = b = 0
    for v in data:
        a = (a + v) % 255
        b = (b + a) % 255
    return "%04x" % (256 * b + a)


def snapshot(seq, rows):
    totals = [0] * N
    for row in rows:
        for v in row:
            totals[v >> 3] += 1
    order = [i for i in range(N) if totals[i]]
    order.sort(key=lambda i: (-totals[i], ECU_NUM[i]))
    return seq, rows, totals, order


def read_slot(i):
    with open(HFILES[i], "rb") as f:
        data = f.read(1100)
    if len(data) >= 1100 or digest(data[4:]) != data[:4].decode():
        raise ValueError("checksum")
    tag, seq, body = data[4:].split(b":", 2)
    if tag != b"W1" or not body.endswith(b"\xff"):
        raise ValueError("format")
    rows = body[:-1].split(b"\xff")[1:]
    if not body.startswith(b"\xff") or len(rows) > 50 or int(seq) < len(rows):
        raise ValueError("length")
    for row in rows:
        prev = -1
        for v in row:
            if not prev < (v >> 3) < N or (v & 7) >= len(TYPES):
                raise ValueError("fault")
            prev = v >> 3
    return snapshot(int(seq), rows)


def load_history():
    global H, slot, storage
    for i in range(2):
        try:
            item = read_slot(i)
            if slot < 0 or item[0] > H[0]:
                H, slot = item, i
        except OSError as e:
            if not e.args or e.args[0] != 2:
                storage = "read"
        except Exception:
            storage = "read"
    if storage == "read" and slot < 0:
        storage = "corrupt"


def save_history(rows):
    global H, slot, storage
    # Once full, an unchanged window (e.g. 50 consecutive passes)
    # needs no new flash write. Retry if the prior write failed.
    if rows == H[1] and storage == "ok" and rows:
        return
    nxt = snapshot(H[0] + 1, rows)
    target = 1 if slot == 0 else 0
    try:
        payload = ("W1:%d:" % nxt[0]).encode() + b"\xff" + b"".join([r + b"\xff" for r in rows])
        data = digest(payload).encode() + payload
        with open(HFILES[target], "wb") as f:
            if f.write(data) != len(data):
                raise OSError("short write")
        slot = target
        storage = "ok"
    except Exception as e:
        print("History RAM only", e)
        storage = "ram"
    H = nxt


def add_history(final, errors_before):
    global skipped, storage
    skipped = errors_before != S["ce"] or any(r["status"] == "CE" for r in final)
    if skipped:
        return
    try:
        row = bytearray()
        for i, r in enumerate(final):
            if r["status"] != "OK":
                row.append((i << 3) | TYPES.index(r["status"]))
        save_history(H[1][-49:] + [bytes(row)])
    except Exception as e:
        storage = "missed"
        print("History skipped", e)


def draw_page4():
    seq, rows, totals, order = H
    n = len(rows)
    jp = S["jp"]
    text6(2, 1, ("テスト " if jp else "LAST ") + "%d/50" % n)
    FB.hline(0, 10, 128, 1)
    tiny(2, 13, "ECU  SIGNAL    FAIL  RATE")
    if not order:
        tiny(2, 30, "NO FAILURES" if n else "NO CHECKS YET")
    for k, i in enumerate(order[:3]):
        pct = (totals[i] * 1000 + n // 2) // n
        tiny(2, 23 + 10*k, "%02d  %-5s    %2d    %3d.%d%%" %
            (ECU_NUM[i], CIRCUITS[i][1], totals[i], pct // 10, pct % 10))
    FB.hline(0, 52, 128, 1)
    msg = "TOP 3  /  PIN FAILURE RATE"
    if S["mode"] == "scanning":
        msg = "SCANNING %02d/%02d" % (S["step"], N)
    elif storage != "ok":
        msg = "CHECK STORAGE: " + storage.upper()
    elif skipped:
        msg = "COMMS ERROR - CHECK EXCLUDED"
    tiny(2, 56, msg)


def run_test():
    errors_before = S["ce"]
    S["mode"] = "scanning"
    S["results"] = None
    S["cls"] = ["open"] * N
    S["step"] = 0
    S["celebrate"] = False
    send_wait("I")
    stuck = sample_low()
    S["stuck"] = stuck
    p1 = scan_pass(stuck, True)
    p2 = scan_pass(stuck, False)
    final = combine(p1, p2)
    S["results"] = final
    S["cls"] = [r["cls"] for r in final]
    add_history(final, errors_before)
    S["passes"] += 1
    S["mode"] = "done"
    S["celebrate"] = not faults_of(final)
    if S["celebrate"]:
        S["good"] += 1
    else:
        S["bad"] += 1
    S["last_t"] = time.ticks_ms()
    del events[:]  # presses made during the scan are dropped


def clear_results():
    S["results"] = None
    S["cls"] = ["open"] * N
    S["stuck"] = []
    S["mode"] = "idle"
    S["step"] = 0
    S["celebrate"] = False


def faults_of(res):
    return [r for r in res if r["status"] != "OK"] if res else []


# ================================================== OLED drawing
def txt(x, y, s):
    if 0 <= x < 128 and 0 <= y <= 56:
        d.draw_text8x8(x, y, s)


def bold(x, y, s):
    """Thicker text for the splash: the same glyph drawn with 1 px offsets."""
    for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
        d.draw_text8x8(x + dx, y + dy, s)


def fault_row(r):
    return "E%02d %-4s %s %s" % (r["ecu_num"], r["signal"][:4],
                                SHORT.get(r["status"], "?"), r["far_short"])


# Approved OLED connector layout (claude/whims-oled-diagram.svg), 128 x 64 pixels.
OLED_OUTLINES = [
    (5, 5, 38, 22),      # SNA 6-pin, top left
    (45, 5, 38, 22),    # SNB 6-pin, top middle
    (85, 5, 35, 30),    # Molex 9-pin, top right
    (5, 36, 120, 26),    # ECU, across the bottom
]
OLED_TEETH_Y = (5, 14, 23)      # three saw teeth on the Molex's RIGHT edge, pointing right (matches the HTML key)
OLED_PINS = [
    ("sna-1", 9, 9, 6, 6), ("sna-2", 33, 9, 6, 6), ("sna-3", 9, 18, 6, 6),
    ("sna-4", 17, 18, 6, 6), ("sna-5", 25, 18, 6, 6), ("sna-6", 33, 18, 6, 6),
    ("snb-1", 49, 9, 6, 6), ("snb-2", 73, 9, 6, 6), ("snb-3", 49, 18, 6, 6),
    ("snb-4", 57, 18, 6, 6), ("snb-5", 65, 18, 6, 6), ("snb-6", 73, 18, 6, 6),
    ("mol-9", 90, 10, 6, 6), ("mol-6", 100, 10, 6, 6), ("mol-3", 110, 10, 6, 6),
    ("mol-8", 90, 18, 6, 6), ("mol-5", 100, 18, 6, 6), ("mol-2", 110, 18, 6, 6),
    ("mol-7", 90, 26, 6, 6), ("mol-4", 100, 26, 6, 6), ("mol-1", 110, 26, 6, 6),
    ("ecu-1", 37, 38, 10, 6), ("ecu-2", 51, 38, 10, 6), ("ecu-3", 65, 38, 10, 6),
    ("ecu-4", 9, 38, 10, 10), ("ecu-5", 23, 46, 10, 6), ("ecu-6", 37, 46, 10, 6),
    ("ecu-7", 51, 46, 10, 6), ("ecu-8", 65, 46, 10, 6), ("ecu-9", 79, 46, 10, 6),
    ("ecu-10", 93, 38, 10, 10), ("ecu-11", 107, 38, 10, 10),
    ("ecu-12", 9, 50, 10, 10), ("ecu-13", 23, 54, 10, 6), ("ecu-15", 51, 54, 10, 6),
    ("ecu-16", 65, 54, 10, 6), ("ecu-17", 79, 54, 10, 6),
    ("ecu-18", 93, 50, 10, 10), ("ecu-19", 107, 50, 10, 10),
]


def pin_states():
    """SVG pin id -> ok | open | fault, from the circuit results."""
    m = {}
    for i, c in enumerate(CIRCUITS):
        m[c[2]] = S["cls"][i]
        m[c[3]] = S["cls"][i]
    return m


def draw_page1():
    m = pin_states()
    for x, y, w, h in OLED_OUTLINES:
        d.draw_rectangle(x, y, w, h)
    for y in OLED_TEETH_Y:
        d.draw_line(120, y, 124, y + 4)
        d.draw_line(124, y + 4, 120, y + 9)
    for pid, x, y, w, h in OLED_PINS:
        cl = m.get(pid, "")
        if cl == "ok" or (cl == "fault" and BLINK[0]):
            d.fill_rectangle(x, y, w, h)    # solid = correct
        else:
            d.draw_rectangle(x, y, w, h)    # empty = open, or fault in its off phase


# ================================================== tiny 3x5 font (page 2)
# Each glyph is 5 rows of 3 bits (4 = left column, 1 = right column).
FONT35 = {
    "0": (7, 5, 5, 5, 7), "1": (2, 6, 2, 2, 7), "2": (7, 1, 7, 4, 7),
    "3": (7, 1, 3, 1, 7), "4": (5, 5, 7, 1, 1), "5": (7, 4, 7, 1, 7),
    "6": (7, 4, 7, 5, 7), "7": (7, 1, 1, 2, 2), "8": (7, 5, 7, 5, 7),
    "9": (7, 5, 7, 1, 7),
    "A": (2, 5, 7, 5, 5), "B": (6, 5, 6, 5, 6), "C": (3, 4, 4, 4, 3),
    "D": (6, 5, 5, 5, 6), "E": (7, 4, 6, 4, 7), "F": (7, 4, 6, 4, 4),
    "G": (3, 4, 5, 5, 3), "H": (5, 5, 7, 5, 5), "I": (7, 2, 2, 2, 7),
    "J": (1, 1, 1, 5, 2), "K": (5, 5, 6, 5, 5), "L": (4, 4, 4, 4, 7),
    "M": (5, 7, 7, 5, 5), "N": (6, 5, 5, 5, 5), "O": (2, 5, 5, 5, 2),
    "P": (6, 5, 6, 4, 4), "Q": (2, 5, 5, 7, 3), "R": (6, 5, 6, 5, 5),
    "S": (3, 4, 2, 1, 6), "T": (7, 2, 2, 2, 2), "U": (5, 5, 5, 5, 7),
    "V": (5, 5, 5, 5, 2), "W": (5, 5, 7, 7, 5), "X": (5, 5, 2, 5, 5),
    "Y": (5, 5, 2, 2, 2), "Z": (7, 1, 2, 4, 7),
    " ": (0, 0, 0, 0, 0), "+": (0, 2, 7, 2, 0), "-": (0, 0, 7, 0, 0),
    "/": (1, 1, 2, 4, 4), ".": (0, 0, 0, 0, 2), ":": (0, 2, 0, 2, 0),
    "!": (2, 2, 2, 0, 2), ">": (4, 2, 1, 2, 4), "<": (1, 2, 4, 2, 1),
    "#": (5, 7, 5, 7, 5), "?": (6, 1, 2, 0, 2), "=": (0, 7, 0, 7, 0),
    "%": (5, 1, 2, 4, 5), "*": (0, 5, 2, 5, 0),
}
_GLYPHS = {}
FB = d.monoFB          # draw straight into the display buffer (fast, clips itself)


def glyph(ch, inv):
    k = (ch, inv)
    g = _GLYPHS.get(k)
    if g is None:
        rows = FONT35.get(ch.upper()) or FONT35["?"]
        g = framebuf.FrameBuffer(bytearray(3), 3, 5, framebuf.MONO_VLSB)
        g.fill(1 if inv else 0)
        for yy in range(5):
            for xx in range(3):
                if rows[yy] & (4 >> xx):
                    g.pixel(xx, yy, 0 if inv else 1)
        _GLYPHS[k] = g
    return g


def tiny(x, y, s, inv=False):
    """3x5 text, 4 px per character. inv=True draws dark text (for a lit bar)."""
    key = 1 if inv else 0
    for ch in s:
        FB.blit(glyph(ch, inv), x, y, key)
        x += 4


def shine(pos, y0, y1, width=4, slope=2):
    """Flip pixels in a slanted band: a light glint sweeping across."""
    for yy in range(y0, y1):
        xs = pos + (y1 - 1 - yy) // slope
        for xx in range(xs, xs + width):
            if 0 <= xx < 128:
                FB.pixel(xx, yy, 1 - FB.pixel(xx, yy))


# ================================================== OLED page 2: all circuits
def row_info(i):
    """(code, is_bad) for circuit i on page 2."""
    res = S["results"]
    if res:
        st = res[i]["status"]
        return ("OK" if st == "OK" else SHORT.get(st, "?")), st != "OK"
    if S["mode"] == "scanning" and i < S["step"]:
        cl = S["cls"][i]
        return {"ok": "OK", "open": "OPN"}.get(cl, "BAD"), cl != "ok"
    return "--", False


def draw_row(i, code, inv):
    col, r = divmod(i, 9)
    x = 1 if col == 0 else 66
    y = 9 + r * 6
    if inv:
        FB.fill_rect(x - 1, y - 1, 62, 7, 1)
    # A bad wire that landed somewhere shows where: "06 IG  WRG>MO6".
    # Everything else shows the pin it should reach: "01 LIN  OK  MO4".
    res = S["results"]
    land = res[i].get("land_short", "") if (res and code != "OK") else ""
    if land:
        tiny(x, y, "%s %-3s>%s" % (ROW_LEFT[i], code, land), inv)
    else:
        tiny(x, y, "%s %-3s %s" % (ROW_LEFT[i], code, FAR_SH[i]), inv)


def draw_rows(limit=N, hilite=-1, force_ok=False):
    for i in range(limit):
        if force_ok:
            code, bad = "OK", False
        else:
            code, bad = row_info(i)
        draw_row(i, code, bad or i == hilite)
    for yy in range(9, 64, 2):
        FB.pixel(63, yy, 1)


def draw_page2():
    res = S["results"]
    if S["mode"] == "scanning":
        text6(1, 0, "テストチュウ") if S["jp"] else tiny(1, 1, "SCANNING %02d/%02d" % (S["step"], N))
        FB.rect(62, 0, 66, 7, 1)
        FB.fill_rect(64, 2, 62 * S["step"] // N, 3, 1)
        FB.hline(0, 7, 128, 1)
    elif res is None:
        text6(1, 0, "TEST テ゛ カイシ") if S["jp"] else tiny(1, 1, "READY - PRESS TEST")
        tiny(104, 1, "%02d" % N)
        tiny(113, 1, "CKT")
        FB.hline(0, 7, 128, 1)
    else:
        f = faults_of(res)
        FB.fill_rect(0, 0, 128, 7, 1)
        if not f:
            text6(4, 0, "リョウコウ %d/%d" % (N, N), True) if S["jp"] else tiny(4, 1, "PASS %02d/%02d  HARNESS GOOD" % (N, N), True)
            shine((S["scroll"] * 9) % 190 - 30, 0, 7, 4, 3)
        else:
            text6(4, 0, "フリョウ %d/%d" % (len(f), N), True) if S["jp"] else tiny(4, 1, "FAIL  %02d OF %02d NEED A LOOK" % (len(f), N), True)
    draw_rows()


# Tiny 8x8-ish sprites for password chase (1 = pixel on)
# Man walk frames (facing right)
MAN_F1 = [
    0b00111000,
    0b01111100,
    0b00111000,
    0b00010000,
    0b00111000,
    0b01010100,
    0b00101000,
    0b00101000,
]
MAN_F2 = [
    0b00111000,
    0b01111100,
    0b00111000,
    0b00010000,
    0b00111000,
    0b01010100,
    0b00101000,
    0b01000100,
]
# Tiny T-rex style dino (facing right) – two run frames
DINO_F1 = [
    0b00001100,
    0b00011110,
    0b00011100,
    0b00111100,
    0b01111110,
    0b00110100,
    0b00100100,
    0b01000100,
]
DINO_F2 = [
    0b00001100,
    0b00011110,
    0b00011100,
    0b00111100,
    0b01111110,
    0b00110100,
    0b01000100,
    0b00100100,
]

def blit_sprite(x, y, sprite, w=8):
    """Draw a simple 8-row vertical sprite at (x,y)."""
    for row, bits in enumerate(sprite):
        for col in range(w):
            if bits & (0x80 >> col):
                px = x + col
                py = y + row
                if 0 <= px < 128 and 0 <= py < 64:
                    # use the framebuffer if available, otherwise fall back
                    try:
                        FB.pixel(px, py, 1)
                    except:
                        d.draw_pixel(px, py) if hasattr(d, "draw_pixel") else None


def read_chip_temp():
    """Return approximate chip temperature in °C."""
    try:
        from machine import ADC
        sensor = ADC(4)
        reading = sensor.read_u16()
        voltage = reading * 3.3 / 65535
        temp = 27 - (voltage - 0.706) / 0.001721
        return round(temp, 1)
    except:
        return 0.0


def read_battery_v():
    """Return approximate VSYS voltage (battery) in volts."""
    try:
        from machine import ADC
        # ADC3 is VSYS/3 on Pico W / Pico 2 W
        adc = ADC(29)
        # enable the channel if needed
        reading = adc.read_u16()
        voltage = reading * 3.3 / 65535 * 3  # divider is /3
        return round(voltage, 2)
    except:
        return 0.0


# Five-bit rows, 6 pixel advance, 7 pixel line height.
FONT6 = {
    " ": [0x00,0x00,0x00,0x00,0x00,0x00],
    "0": (14,17,19,21,25,17,14),
    "1": (4,12,4,4,4,4,14),
    "2": (14,17,1,2,4,8,31),
    "3": (30,1,1,14,1,1,30),
    "4": (2,6,10,18,31,2,2),
    "5": (31,16,16,30,1,1,30),
    "6": (6,8,16,30,17,17,14),
    "7": (31,1,2,4,8,8,8),
    "8": (14,17,17,14,17,17,14),
    "9": (14,17,17,15,1,2,12),
    "V": (17,17,17,10,4),
    "?": (14,1,6,0,4),
    # Small katakana for operating messages. No external font needed.
    "テ": (14,0,31,4,8), "ス": (30,2,4,10,17), "ト": (8,8,14,9,8),
    "ハ": (0,10,10,10,17), "ー": (0,0,31,0,0), "ネ": (4,31,2,13,20),
    "セ": (8,31,9,8,7), "ツ": (21,21,1,2,12), "ク": (8,15,17,2,12),
    "ケ": (8,15,18,2,4), "ッ": (0,0,13,1,6), "カ": (8,31,9,9,18),
    "マ": (31,1,10,4,2), "チ": (6,8,31,4,8), "ュ": (0,0,14,2,31),
    "ウ": (4,31,17,1,6), "フ": (31,1,1,2,12), "リ": (9,9,9,1,6),
    "ョ": (0,7,3,1,7), "コ": (31,1,1,1,31), "ン": (16,9,1,2,28),
    "オ": (2,31,6,10,18), "ア": (31,1,6,4,8), "キ": (4,31,4,31,4),
    "イ": (1,2,12,20,4), "シ": (8,5,17,2,12),
    "ヒ": (16,19,28,16,15), "レ": (16,16,17,18,28), "ワ": (31,17,1,2,12),
    "ヨ": (31,1,31,1,31), "゛": (20,10,0,0,0), "゜": (8,20,8,0,0),
    "ソ": (17,9,1,2,12),
    "A": [0x0E,0x11,0x1F,0x11,0x11,0x00],
    "B": [0x1E,0x11,0x1E,0x11,0x1E,0x00],
    "C": [0x0E,0x11,0x10,0x11,0x0E,0x00],
    "D": [0x1E,0x11,0x11,0x11,0x1E,0x00],
    "E": [0x1F,0x10,0x1E,0x10,0x1F,0x00],
    "F": [0x1F,0x10,0x1E,0x10,0x10,0x00],
    "G": [0x0E,0x10,0x13,0x11,0x0E,0x00],
    "H": [0x11,0x11,0x1F,0x11,0x11,0x00],
    "I": [0x1C,0x08,0x08,0x08,0x1C,0x00],
    "L": [0x10,0x10,0x10,0x10,0x1F,0x00],
    "M": [0x11,0x1B,0x15,0x11,0x11,0x00],
    "N": [0x11,0x19,0x15,0x13,0x11,0x00],
    "O": [0x0E,0x11,0x11,0x11,0x0E,0x00],
    "P": [0x1E,0x11,0x1E,0x10,0x10,0x00],
    "R": [0x1E,0x11,0x1E,0x14,0x12,0x00],
    "S": [0x0F,0x10,0x0E,0x01,0x1E,0x00],
    "T": [0x1F,0x08,0x08,0x08,0x08,0x00],
    "U": [0x11,0x11,0x11,0x11,0x0E,0x00],
    "W": [0x11,0x11,0x15,0x1B,0x11,0x00],
    "Y": [0x11,0x11,0x0A,0x04,0x04,0x00],
    ".": [0x00,0x00,0x00,0x00,0x08,0x00],
    ":": [0x00,0x08,0x00,0x08,0x00,0x00],
    "-": [0x00,0x00,0x1F,0x00,0x00,0x00],
    "=": [0x00,0x1F,0x00,0x1F,0x00,0x00],
    ">": [0x08,0x04,0x02,0x04,0x08,0x00],
    "/": [0x01,0x02,0x04,0x08,0x10,0x00],
    "|": [0x08,0x08,0x08,0x08,0x08,0x00],
}

def text6(x, y, s, inv=False):
    for ch in s:
        rows = FONT6.get(ch, FONT6["?"])
        top = y if len(rows) == 7 else y + 1
        for row, bits in enumerate(rows):
            for col in range(5):
                if bits & (16 >> col):
                    FB.pixel(x + col, top + row, 0 if inv else 1)
        x += 6


def draw_page3():
    jp = S["jp"]
    d.draw_rectangle(0, 0, 128, 11)
    text6(34, 2, "W.H.I.M.S.")
    text6(2, 13, "ハーネス セツソ゛ク -> TEST" if jp else "PLUG HARNESS -> TEST")
    text6(2, 22, "PAGE = ケッカ | WEB" if jp else "PAGE = RESULTS | WEB")
    d.draw_hline(0, 31, 128)
    if S["results"] is not None:
        count = len(faults_of(S["results"]))
        if count:
            mode = ("フリョウ " if jp else "FAIL ") + "%d/%d" % (count, N)
        else:
            mode = "リョウコウ" if jp else "PASS"
    elif S["mode"] == "scanning":
        mode = "テストチュウ" if jp else "SCANNING"
    else:
        mode = "テストマチ" if jp else "IDLE"
    text6(2, 35, ("ケッカ: " if jp else "MODE: ") + mode)
    text6(2, 45, ("オント゛ " if jp else "TEMP ") + "%.1fC" % read_chip_temp())
    text6(2, 55, ("テ゛ンアツ " if jp else "BATT ") + "%.2fV" % read_battery_v())


def password_chase():
    """Fun animation: little man runs left->right chased by a dino, password below."""
    duration_ms = 7500
    t0 = time.ticks_ms()
    man_x = 0
    dino_x = -24

    while True:
        now = time.ticks_ms()
        elapsed = time.ticks_diff(now, t0)
        if elapsed >= duration_ms or man_x > 120:
            break

        progress = elapsed / duration_ms
        man_x = int(progress * 118)
        dino_x = man_x - 26

        d.clear_buffers()

        # Ground line
        d.draw_hline(0, 28, 128)

        # Little man (2-frame walk)
        frame = (elapsed // 120) % 2
        sprite = MAN_F1 if frame == 0 else MAN_F2
        blit_sprite(man_x, 16, sprite)

        # Dino chasing (2-frame run)
        dframe = (elapsed // 100) % 2
        dsprite = DINO_F1 if dframe == 0 else DINO_F2
        if dino_x > -12:
            blit_sprite(dino_x, 16, dsprite)

        # Password under the line
        FB.text(AP_PASSWORD, (128 - len(AP_PASSWORD) * 8) // 2, 36, 1)
        text6(22, 48, "AP ハ゜スワート゛" if S["jp"] else "AP PASSWORD")

        d.present()
        time.sleep_ms(40)

        # Early exit on any button
        if poll_buttons():
            return

    S["show_pass"] = False


def redraw():
    d.clear_buffers()
    if S["page"] == 1:
        draw_page1()
    elif S["page"] == 2:
        draw_page2()
    elif S["page"] == 3:
        draw_page3()
    else:
        draw_page4()
    d.present()


# ================================================== animation helpers
class Skip(Exception):
    """Raised inside an animation when a button is pressed."""
    pass


def language_edge():
    global lang_raw, lang_stable, lang_since
    if lang_key is None:
        return False
    now = time.ticks_ms()
    v = lang_key.value()
    if v != lang_raw:
        lang_raw, lang_since = v, now
    elif v != lang_stable and time.ticks_diff(now, lang_since) >= 40:
        lang_stable = v
        return v == 0
    return False


def web_press(ev):
    global pending, last_web
    now = time.ticks_ms()
    with remote_lock:
        if not ready or busy or pending or S["mode"] == "scanning":
            return False
        if last_web is not None and time.ticks_diff(now, last_web) < 650:
            return False
        pending, last_web = ev, now
        return True


def poll_buttons():
    """Queue any button events from Card A. True if a press came in."""
    got = False
    for line in read_lines():
        if line.startswith("E:"):
            events.append(line)
            got = True
    if language_edge():
        events.append("E:L")
        got = True
    return got or pending is not None


def frame(ms=30):
    d.present()
    if ms:
        time.sleep_ms(ms)
    if poll_buttons():
        raise Skip()


def contrast(v):
    d.write_cmd(0x81)          # SSD1309 wants the value as a command byte too
    d.write_cmd(v)


def hw_invert(on):
    d.write_cmd(0xA7 if on else 0xA6)


def make_big(s, scale):
    """Render s in the 8x8 font scaled up; returns (framebuffer, w, h)."""
    w = 8 * len(s)
    src = framebuf.FrameBuffer(bytearray(w), w, 8, framebuf.MONO_VLSB)
    src.fill(0)
    src.text(s, 0, 0, 1)
    W, H = w * scale, 8 * scale
    dst = framebuf.FrameBuffer(bytearray(W * ((H + 7) // 8)), W, H, framebuf.MONO_VLSB)
    dst.fill(0)
    for yy in range(8):
        for xx in range(w):
            if src.pixel(xx, yy):
                dst.fill_rect(xx * scale, yy * scale, scale, scale, 1)
    return dst, W, H


def thick_line(x0, y0, x1, y1):
    for ox in (-1, 0, 1):
        for oy in (-1, 0, 1):
            FB.line(x0 + ox, y0 + oy, x1 + ox, y1 + oy, 1)


def _star(r):
    a = randint(0, 359) * math.pi / 180
    return [math.cos(a), math.sin(a) * 0.55, float(r)]


# ================================================== splash
SUB = [((128 - 14 * 7) // 2, 32, "WIRING HARNESS"),
      ((128 - 15 * 7) // 2, 42, "INTEGRITY CHECK")]
BRAND = "WIRED WATCHMAN"
BRAND_X = (128 - len(BRAND) * 8) // 2
WIRE_Y = 29


def wire(pulse):
    """A dotted 'harness wire' under the title with a current pulse on it."""
    for x in range(0, 128, 3):
        FB.pixel(x, WIRE_Y, 1)
    if pulse is not None:
        FB.hline(pulse - 10, WIRE_Y, 10, 1)
        FB.fill_rect(pulse - 2, WIRE_Y - 1, 3, 3, 1)


def splash_base(big, bx, by, chars=99, brand_y=None, pulse=None):
    FB.fill(0)
    FB.blit(big, bx, by, 0)
    wire(pulse)
    k = chars
    for x, y, s in SUB:
        for i, ch in enumerate(s[:max(0, k)]):
            FB.text(ch, x + i * 7, y, 1)
        k -= len(s)
    if brand_y is not None:
        FB.text(BRAND, BRAND_X, brand_y, 1)


def splash():
    try:
        _splash()
    except Skip:
        pass
    finally:
        hw_invert(False)
        contrast(0xFF)
        FB.fill(0)
        d.present()


def _splash():
    big, bw, bh = make_big("WHIMS", 3)          # 120 x 24
    bx, by = (128 - bw) // 2, 3

    # 1. Warp drive: stars stream out of the centre while the screen fades up
    contrast(0x08)
    stars = [_star(randint(2, 40)) for _ in range(36)]
    for f in range(30):
        FB.fill(0)
        grow = 1.08 + f * 0.005
        for s in stars:
            r0 = s[2]
            s[2] = r0 * grow + 0.6
            x0, y0 = 64 + s[0] * r0, 32 + s[1] * r0
            x1, y1 = 64 + s[0] * s[2], 32 + s[1] * s[2]
            if x1 < -4 or x1 > 132 or y1 < -4 or y1 > 68:
                s[:] = _star(randint(1, 6))
            else:
                FB.line(int(x0), int(y0), int(x1), int(y1), 1)
        contrast(min(0xFF, 0x08 + f * 9))
        frame(20)
    contrast(0xFF)
    FB.fill(1)                                  # jump flash
    frame(40)

    # 2. Laser forge: a beam sweeps across and burns WHIMS into the screen
    sparks = []
    for beam in range(0, 136, 4):
        FB.fill(0)
        FB.blit(big, bx, by, 0)
        if beam < 128:
            FB.fill_rect(beam, 0, 128 - beam, 64, 0)
        FB.vline(beam, 0, 64, 1)
        for yy in range(0, 64, 2):
            FB.pixel(beam + 2, yy, 1)
        for _ in range(3):
            sparks.append([beam, randint(by, by + bh), randint(1, 4), randint(-3, 2), randint(4, 8)])
        for sp in sparks:
            sp[0] += sp[2]
            sp[1] += sp[3]
            sp[3] += 1
            sp[4] -= 1
            FB.pixel(sp[0], sp[1], 1)
        sparks = [sp for sp in sparks if sp[4] > 0]
        frame(15)

    # 3. Typewriter: the subtitle types out while current runs down the wire
    total = sum(len(s) for _, _, s in SUB)
    for k in range(total + 1):
        splash_base(big, bx, by, chars=k, pulse=(k * 9) % 140)
        j = k
        for x, y, s in SUB:
            if j < len(s):
                FB.fill_rect(x + j * 7, y, 6, 8, 1)    # block cursor
                break
            j -= len(s)
        frame(25)

    # 4. Shockwave rings from the title with a hard flash
    for i in range(12):
        splash_base(big, bx, by, pulse=(i * 12) % 140)
        r = 6 + i * 9
        FB.ellipse(64, 15, r, r * 3 // 5, 1)
        if r > 16:
            FB.ellipse(64, 15, r - 12, (r - 12) * 3 // 5, 1)
        hw_invert(i == 0)
        frame(25)
    hw_invert(False)

    # 5. The brand name rises, then a glint sweeps the whole screen
    for i in range(9):
        splash_base(big, bx, by, brand_y=64 - (10 * i) // 8, pulse=(i * 12) % 140)
        frame(30)
    for pos in range(-40, 150, 8):
        splash_base(big, bx, by, brand_y=54, pulse=(pos + 40) % 140)
        shine(pos, 0, 64, 6, 2)
        frame(15)

    # 6. Breathe: the glow pulses while current keeps flowing
    for i in range(36):
        splash_base(big, bx, by, brand_y=54, pulse=(i * 7) % 140)
        ph = i % 12
        contrast(0xFF - (ph if ph < 6 else 12 - ph) * 35)
        frame(35)
    contrast(0xFF)

    # 7. Old CRT power-off: squash to a line, then to a dot
    for h in (64, 44, 26, 12, 5, 2):
        FB.fill(0)
        FB.fill_rect(0, 32 - h // 2, 128, h, 1)
        frame(25)
    for w in (128, 90, 56, 28, 10, 4):
        FB.fill(0)
        FB.fill_rect(64 - w // 2, 31, w, 2, 1)
        frame(25)
    FB.fill(0)
    FB.fill_rect(63, 31, 2, 2, 1)
    frame(150)
    FB.fill(0)
    frame(150)


# ================================================== pass celebration (page 2)
CHECK_RING = [(64 + int(29 * math.cos(a * math.pi / 24)),
              32 + int(29 * math.sin(a * math.pi / 24))) for a in range(48)]
PASS_Y = (-24, -14, -4, 6, 14, 18, 14, 11, 12, 13, 12)
BURSTS = {0: (20, 10), 6: (108, 12), 12: (64, 4), 18: (34, 8), 24: (94, 6), 30: (60, 10)}


def draw_check(t):
    """Checkmark and its ring, drawn up to fraction t (0..1)."""
    for p in CHECK_RING[:int(len(CHECK_RING) * t)]:
        FB.fill_rect(p[0], p[1], 2, 2, 1)
    if t <= 0.35:
        u = t / 0.35
        thick_line(44, 32, int(44 + 12 * u), int(32 + 12 * u))
    else:
        thick_line(44, 32, 56, 44)
        u = (t - 0.35) / 0.65
        thick_line(56, 44, int(56 + 28 * u), int(44 - 28 * u))


def celebrate():
    try:
        _celebrate()
    except Skip:
        pass
    finally:
        hw_invert(False)
        contrast(0xFF)


def _celebrate():
    # 1. Roll call: every circuit ticks in, one after another
    for i in range(N + 1):
        FB.fill(0)
        tiny(1, 1, "VERIFYING %02d/%02d" % (i, N))
        FB.rect(70, 0, 58, 7, 1)
        FB.fill_rect(72, 2, 54 * i // N, 3, 1)
        FB.hline(0, 7, 128, 1)
        draw_rows(limit=i, hilite=i - 1, force_ok=True)
        frame(25)
    frame(200)

    # 2. A big checkmark draws itself inside a ring
    for f in range(1, 19):
        FB.fill(0)
        draw_check(f / 18)
        frame(18)

    # 3. Flash and shockwave
    for i in range(9):
        FB.fill(0)
        draw_check(1)
        r = 32 + i * 10
        FB.ellipse(64, 32, r, r, 1)
        FB.ellipse(64, 32, r + 3, r + 3, 1)
        hw_invert(i in (0, 2))
        frame(30)
    hw_invert(False)

    # 4. Fireworks while PASS drops in and bounces
    pas, pw, ph = make_big("PASS", 3)                # 96 x 24
    px = (128 - pw) // 2
    line1 = "ALL %d CIRCUITS GOOD" % N
    line2 = "HARNESS VERIFIED"
    parts = []
    for f in range(48):
        FB.fill(0)
        if f in BURSTS:
            cx, cy = BURSTS[f]
            off = randint(0, 30) / 100
            for k in range(16):
                a = k * math.pi / 8 + off
                sp = 1.4 + randint(0, 20) / 10
                parts.append([cx, cy, math.cos(a) * sp, math.sin(a) * sp * 0.8, randint(10, 17)])
        for p in parts:
            p[0] += p[2]
            p[1] += p[3]
            p[3] += 0.12
            p[4] -= 1
            if p[4] > 5:
                FB.fill_rect(int(p[0]), int(p[1]), 2, 2, 1)
            else:
                FB.pixel(int(p[0]), int(p[1]), 1)
        parts = [p for p in parts if p[4] > 0]
        FB.blit(pas, px, PASS_Y[f] if f < len(PASS_Y) else 12, 0)
        if f >= 12:
            n = (f - 12) * 2
            tiny((128 - len(line1) * 4) // 2, 44, line1[:n])
            tiny((128 - len(line2) * 4) // 2, 53, line2[:max(0, n - len(line1))])
        frame(28)

    # 5. Victory strobe, then a glint across PASS while the glow breathes
    for k in range(4):
        hw_invert(k % 2 == 0)
        frame(70)
    hw_invert(False)
    for i in range(26):
        FB.fill(0)
        FB.blit(pas, px, 12, 0)
        tiny((128 - len(line1) * 4) // 2, 44, line1)
        tiny((128 - len(line2) * 4) // 2, 53, line2)
        for _ in range(4):
            FB.pixel(randint(0, 127), randint(0, 40), 1)    # twinkles
        shine(-30 + i * 7, 10, 38, 5, 2)
        ph = i % 13
        contrast(0xFF - (ph if ph < 7 else 13 - ph) * 25)
        frame(35)
    contrast(0xFF)


# ================================================== easter egg
MCHARS = "0123456789ABCDEFXZ#$%&*+-=<>"


def matrix_egg():
    # Stronger, denser matrix rain for the 128x64
    drops = [[randint(0, 20), randint(-50, 0), randint(1, 4), randint(4, 10)] for _ in range(22)]
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < 6500:
        d.clear_buffers()
        for drop in drops:
            x = drop[0] * 6
            length = drop[3]
            for j in range(length):
                yy = drop[1] - j * 6
                if 0 <= yy <= 58:
                    # head is brighter (drawn last / solid)
                    d.draw_text8x8(x, yy, choice(MCHARS))
            drop[1] += drop[2]
            if drop[1] - length * 6 > 70:
                drop[0] = randint(0, 20)
                drop[1] = randint(-40, -5)
                drop[2] = randint(1, 4)
                drop[3] = randint(4, 11)
        d.present()
        time.sleep_ms(45)
        # allow early exit
        if poll_buttons():
            return
    d.clear_buffers()
    txt(8, 12, "Passion in Creativity")
    txt(16, 28, "Joseph V Overberg")
    txt(32, 48, "W.H.I.M.S")
    d.present()
    time.sleep_ms(2800)
    d.clear_buffers()
    d.present()


# ================================================== UI thread (core 1)
def page_press():
    now = time.ticks_ms()
    press_times.append(now)
    press_times[:] = [t for t in press_times if time.ticks_diff(now, t) < 2000]
    if len(press_times) >= 8:
        press_times[:] = []
        matrix_egg()
        redraw()
        return
    # Cycle 1 -> 2 -> 3 -> 4 -> 1
    S["page"] = S["page"] % 4 + 1
    if PAGE_CLEARS_RESULTS:
        clear_results()
    redraw()


def ui_task():
    global pending, busy, ready, reset_id, skipped
    try:
        ready = True
        splash()
        S["page"] = 1
        redraw()
        last_draw = 0
        while True:
            poll_buttons()
            # Only the UI core runs handlers. Merge simultaneous identical presses.
            with remote_lock:
                if pending:
                    if pending in ("RESET", "CLEAR", "TOP"):
                        events.insert(0, pending)
                    elif pending not in events:
                        events.append(pending)
                    pending = None
                busy = bool(events)
            while events:
                ev = events.pop(0)
                if ev == "E:T":
                    if S["mode"] != "scanning":
                        run_test()
                        redraw()
                elif ev == "E:P":
                    page_press()
                elif ev == "E:L":
                    S["jp"] = not S["jp"]
                    redraw()
                elif ev == "TOP":
                    S["page"] = 4
                    redraw()
                elif ev == "RESET":
                    S["passes"] = S["good"] = S["bad"] = 0
                    S["last_t"] = None
                    reset_id += 1
                elif ev == "CLEAR":
                    save_history([])
                    # Clear the older fallback too, after the new empty slot is safe.
                    if storage == "ok":
                        save_history([])
                    skipped = False
                    redraw()
                elif ev == "E:X":
                    S["egg"] += 1
                    if S["page"] == 3:
                        password_chase()
                        redraw()
            with remote_lock:
                busy = False
            if S["page"] == 2 and S["celebrate"] and not events:
                S["celebrate"] = False
                celebrate()
                redraw()
            now = time.ticks_ms()
            if time.ticks_diff(now, last_draw) >= 300:
                BLINK[0] = not BLINK[0]
                S["scroll"] += 1
                redraw()
                last_draw = now
            time.sleep_ms(20)
    except Exception as e:
        ready = False
        print("UI error:", e)


# ================================================== web (main thread)
def state_json():
    res = S["results"]
    circuits = []
    for i, c in enumerate(CIRCUITS):
        if res:
            st, det = res[i]["status"], res[i]["detail"]
        elif S["mode"] == "scanning" and i < S["step"]:
            st, det = {"ok": "OK", "open": "OPEN"}.get(S["cls"][i], "FAULT"), ""
        else:
            st, det = "-", ""
        circuits.append({"ecu": c[2], "far": c[3], "cls": S["cls"][i],
                        "cid": c[0], "signal": c[1], "ecu_num": ECU_NUM[i],
                        "far_label": FAR_LABEL[i], "status": st, "detail": det,
                        "land": res[i]["land_ids"] if res else []})
    return json.dumps({
        "jp": S["jp"],
        "page": S["page"],
        "mode": S["mode"],
        "step": S["step"],
        "n": N,
        "results": res is not None,
        "circuits": circuits,
        "nf": len(faults_of(res)),
        "rev": H[0], "storage": storage, "skip": skipped, "reset": reset_id,
        "egg": S["egg"],
        "tests": S["passes"],
        "good": S["good"],
        "bad": S["bad"],
        "last_age": (time.ticks_diff(time.ticks_ms(), S["last_t"]) // 1000
                    if S["last_t"] is not None else -1),
    })


def setup_ap():
    ap = network.WLAN(network.AP_IF)
    ap.config(essid=AP_SSID, password=AP_PASSWORD)
    ap.active(True)
    while not ap.active():
        pass
    print("AP up on", ap.ifconfig()[0])


def handle_client(cl):
    try:
        global denied
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = cl.recv(512)
            if not chunk or len(raw) + len(chunk) > 4096:
                return
            raw += chunk
        lines = raw.split(b"\r\n\r\n", 1)[0].decode().split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3:
            return
        method, path = parts[:2]
        code = "200 OK"
        if path.startswith("/key/"):
            ctype, body = "text/plain", ""
            ev = {"/key/T": "E:T", "/key/P": "E:P", "/key/L": "E:L",
                  "/key/U": "unlock", "/key/D": "data", "/key/H": "TOP",
                  "/key/R": "RESET", "/key/C": "CLEAR"}.get(path)
            now = time.ticks_ms()
            # A custom header disallows ordinary cross-site form submissions.
            if method != "POST" or not ev:
                code = "405 Method Not Allowed"
            elif denied is not None and time.ticks_diff(now, denied) < 2000:
                code = "429 Too Many Requests"
            elif not any(h.lower().startswith("x-whims:") and
                        h.split(":", 1)[1].strip() == CONTROL_PIN for h in lines[1:]):
                denied = now
                code = "403 Forbidden"
            elif ev == "unlock":
                body = "OK"
            elif ev == "data":
                snap = H
                ctype = "application/json"
                body = json.dumps({"rev": snap[0], "counts": snap[2],
                                  "types": TYPES, "storage": storage,
                                  "rows": [binascii.hexlify(r).decode() for r in snap[1]]})
            elif not web_press(ev):
                code = "409 Conflict"
            else:
                code = "202 Accepted"
        elif path.startswith("/state"):
            body = state_json()
            ctype = "application/json"
        elif path.startswith("/favicon"):
            body = ""
            ctype = "text/plain"
            code = "404 Not Found"
        else:
            body = HTML_PAGE
            ctype = "text/html; charset=utf-8"
        # Stream the large dashboard in small chunks to limit peak Pico heap use.
        if body is HTML_PAGE:
            cl.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n")
            for start in range(0, len(body), 2048):
                cl.sendall(body[start:start + 2048].encode())
            return
        b = body.encode()
        head = ("HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
                "Cache-Control: no-store\r\nConnection: close\r\n\r\n") % (code, ctype, len(b))
        cl.sendall(head.encode())
        if b:
            cl.sendall(b)
    except Exception as e:
        print("client error:", e)
    finally:
        try:
            cl.close()
        except Exception:
            pass


def main():
    load_history()
    setup_ap()
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(socket.getaddrinfo("0.0.0.0", 80)[0][-1])
    s.listen(4)
    s.settimeout(1.0)          # accept gives up after 1 s so the loop never stalls
    _thread.start_new_thread(ui_task, ())
    print("Ready")
    count = 0
    while True:
        try:
            cl, _ = s.accept()
        except OSError:
            continue
        cl.settimeout(2.0)
        handle_client(cl)
        count += 1
        if count % 50 == 0:
            gc.collect()


# ================================================== web page
HTML_PAGE = '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>W.H.I.M.S.</title>
<style>
*{box-sizing:border-box}
html,body{margin:0;min-height:100%}
body{background:#070b10;color:#e8e8e8;font-family:Arial,sans-serif;font-size:14px;padding:10px;overflow-x:hidden}
#bg{position:fixed;inset:0;width:100%;height:100%;z-index:0;pointer-events:none}
.wmk{position:fixed;inset:0;z-index:0;pointer-events:none;display:flex;flex-direction:column;justify-content:space-around;align-items:center;overflow:hidden}
.wmk div{font-size:22vw;font-weight:bold;letter-spacing:4vw;color:rgba(74,144,226,0.045);white-space:nowrap;line-height:1}
.box{position:relative;z-index:1;max-width:900px;margin:0 auto;background:rgba(18,24,32,0.78);backdrop-filter:blur(7px);-webkit-backdrop-filter:blur(7px);border:1px solid rgba(120,180,255,0.16);border-radius:14px;padding:14px;box-shadow:0 20px 60px rgba(0,0,0,0.6),inset 0 1px 0 rgba(255,255,255,0.05)}
.top{display:flex;justify-content:space-between;align-items:center;background:linear-gradient(135deg,rgba(31,38,46,0.95),rgba(20,40,60,0.9));border:1px solid rgba(74,144,226,0.25);border-radius:10px;padding:12px 16px}
.top h1{margin:0;font-size:17px;font-weight:bold;color:#9fd8f0}
.top .sub{margin-top:4px;font-size:10.5px;color:#6aa7e8;letter-spacing:0.4px}
.top .sub i{color:#8aa0b8}
.brand{font-size:26px;font-weight:bold;color:#4a90e2;letter-spacing:3px;text-shadow:0 0 18px rgba(74,144,226,0.55)}
.link{font-size:12px;color:#aaa;margin:8px 0 0;text-align:right}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#f97316;margin-right:6px;vertical-align:middle}
.dot.on{background:#3b82f6;box-shadow:0 0 8px #3b82f6;animation:beat 1.6s infinite}
@keyframes beat{50%{box-shadow:0 0 2px #3b82f6}}
.hero{display:flex;align-items:center;gap:16px;margin:10px 0;padding:12px 16px;border-radius:10px;background:rgba(31,38,46,0.85);border:1px solid rgba(120,180,255,0.12)}
.ring{width:74px;height:74px;flex:none;position:relative}
.ring svg{width:74px;height:74px;transform:rotate(-90deg)}
.ring circle{fill:none;stroke-width:7}
.ring .tr{stroke:rgba(255,255,255,0.08)}
.ring .pg{stroke:#64748b;stroke-linecap:round;transition:stroke-dashoffset .3s,stroke .3s}
.ring .num{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-weight:bold;font-size:17px;color:#fff}
.hero.scan .pg{stroke:#38bdf8}.hero.pass .pg{stroke:#22c55e}.hero.fail .pg{stroke:#ef4444}
.hero.pass .num{color:#4ade80}.hero.fail .num{color:#fca5a5}
#mode{font-size:17px;font-weight:bold;color:#9fd8f0}
.hero.pass #mode{color:#4ade80}.hero.fail #mode{color:#fca5a5}
#mode2{font-size:12px;color:#94a3b8;margin-top:4px}
.stats{display:flex;gap:8px;margin-bottom:10px}
.stat{flex:1;text-align:center;background:rgba(15,23,42,0.7);border:1px solid rgba(120,180,255,0.1);border-radius:8px;padding:6px 4px}
.stat b{display:block;font-size:18px;color:#e2e8f0}
.stat span{font-size:10.5px;color:#94a3b8;text-transform:uppercase;letter-spacing:0.6px}
.stat.g b{color:#4ade80}.stat.r b{color:#f87171}
.chips{display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap}
.chip{flex:1;min-width:120px;text-align:center;background:rgba(74,144,226,0.12);border-radius:6px;padding:6px;font-size:12px;color:#ddd}
.legend{font-size:12px;color:#bbb;margin-bottom:8px}
.sw{display:inline-block;width:11px;height:11px;border:2px solid #fff;margin:0 6px 0 14px;vertical-align:middle}
.sw:first-child{margin-left:0}
.sw.ok{background:#2e9e4f;border-color:#14532d}
.sw.bad{background:#d62828;border-color:#7f1d1d}
#svgWrap{position:relative;border-radius:10px;overflow:hidden;background:linear-gradient(180deg,#f4f6f8,#e6ebf0);border:1px solid rgba(120,180,255,0.35);box-shadow:0 10px 30px rgba(0,0,0,0.45),0 0 0 4px rgba(74,144,226,0.08)}
#svgWrap svg{width:100%;height:auto;display:block}
.sweep{position:absolute;top:0;bottom:0;width:90px;left:-90px;pointer-events:none;opacity:0;background:linear-gradient(90deg,transparent,rgba(56,189,248,0.25),rgba(14,165,233,0.55),transparent)}
.sweep.on{opacity:1;animation:sweep 1.4s linear infinite}
@keyframes sweep{from{left:-90px}to{left:100%}}
.ov-line{fill:none;stroke:#ff3b3b;stroke-width:4;stroke-dasharray:10 7;animation:march .6s linear infinite;filter:drop-shadow(0 0 4px #ff3b3b)}
.ov-open{stroke:#fbbf24;filter:drop-shadow(0 0 4px #fbbf24)}
@keyframes march{to{stroke-dashoffset:-17}}
.ov-hit{fill:none;stroke:#ff3b3b;stroke-width:3;animation:ping 1s ease-out infinite}
.ov-want{fill:none;stroke:#facc15;stroke-width:2.5;stroke-dasharray:5 4}
.ov-src{fill:none;stroke:#fff;stroke-width:3}
@keyframes ping{0%{stroke-opacity:1;stroke-width:5}100%{stroke-opacity:0.2;stroke-width:1}}
.ov-tag{font:bold 12px sans-serif;paint-order:stroke;stroke:#fff;stroke-width:4px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:6px;border-bottom:1px solid #3a4250}
th{color:#9fd8f0;font-weight:normal}
tr.tap{cursor:pointer}
tr.tap:hover td{background:rgba(239,68,68,0.10)}
tr.sel td{background:rgba(239,68,68,0.20)}
.OPEN{color:#fbbf24}
.WRONG,.SHORT,.STUCK,.INTERMITTENT,.CE,.FAULT{color:#f87171;font-weight:bold}
.OK{color:#4ade80}
.sect{margin:18px 0 8px;font-size:15px;font-weight:bold;color:#9fd8f0;border-bottom:1px solid #3a4250;padding-bottom:4px}
.sect small{font-weight:normal;color:#94a3b8;font-size:11px;margin-left:8px}
.status{margin-top:12px;padding:12px;border-radius:8px;text-align:center;font-size:14px}
.good{background:rgba(26,61,42,0.9);color:#4ade80;border:1px solid rgba(74,222,128,0.3)}
.bad{background:rgba(61,42,26,0.9);color:#fca5a5;border:1px solid rgba(252,165,165,0.3)}
.idle{color:#aaa;text-align:center;padding:24px;font-size:14px}
.note{font-size:12px;color:#94a3b8;margin-top:10px}
#wow{display:none;position:fixed;inset:0;background:rgba(0,0,0,0.82);z-index:99;align-items:center;justify-content:center;flex-direction:column;color:#facc15;font-size:22px;font-weight:bold;text-align:center}
#wow small{color:#fff;font-size:14px;font-weight:normal;margin-top:8px}
#cel{display:none;position:fixed;inset:0;z-index:90;align-items:center;justify-content:center;background:radial-gradient(circle,rgba(20,83,45,0.55),rgba(0,0,0,0.75));cursor:pointer}
#cel.on{display:flex}
#cel canvas{position:absolute;inset:0;width:100%;height:100%}
.wave{position:absolute;left:50%;top:50%;width:40px;height:40px;margin:-20px;border:4px solid #4ade80;border-radius:50%;opacity:0}
#cel.on .wave{animation:wave 1.6s ease-out forwards}
#cel.on .wave.b{animation-delay:.25s}#cel.on .wave.c{animation-delay:.5s}
@keyframes wave{0%{transform:scale(1);opacity:1}100%{transform:scale(40);opacity:0}}
.stamp{position:relative;text-align:center;color:#4ade80;border:5px solid #4ade80;border-radius:12px;padding:14px 26px;transform:rotate(-7deg);background:rgba(5,30,15,0.7);box-shadow:0 0 40px rgba(74,222,128,0.5)}
#cel.on .stamp{animation:slam .45s cubic-bezier(.2,1.6,.4,1) .35s both}
.stamp b{display:block;font-size:30px;letter-spacing:3px}
.stamp span{font-size:14px;color:#bbf7d0;letter-spacing:1px}
@keyframes slam{0%{transform:rotate(-7deg) scale(3);opacity:0}100%{transform:rotate(-7deg) scale(1);opacity:1}}
#vig{position:fixed;inset:0;z-index:80;pointer-events:none;opacity:0;box-shadow:inset 0 0 160px 40px rgba(239,68,68,0.85)}
#vig.on{animation:vig 1.3s ease-in-out 2}
@keyframes vig{50%{opacity:1}}
.pin rect,.pin circle{fill:#fff;stroke:#222;stroke-width:1.2}
@media (prefers-reduced-motion:reduce){.sweep.on,.ov-line,.ov-hit,.dot.on{animation:none}}
#controls,#summary,#ack{position:relative;z-index:4;max-width:900px;margin:12px auto}
#controls:not([hidden]){display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px}
#controls button,#auth button{background:#163047;color:#d9f4ff;border:1px solid #3f7797;border-radius:8px;padding:10px 3px;min-height:46px;font-weight:bold}
#controls button.warn{color:#ffc3ad;border-color:#a5614a}
#controls button:active{background:#226983}
#allWrap{overflow-x:auto}
#summary{border-left:3px solid #40ceb1;padding:12px;background:#0b1d2d;line-height:1.6}
#summary b{color:#83efd8}
#summary small{display:block;color:#c0d0df}
#summary i{display:block;height:4px;background:#ffa85b;border-radius:2px}
#ack{display:block;text-align:center;min-height:20px}
#pin{width:110px;font-size:18px}
</style>
</head>
<body>
<canvas id="bg"></canvas>
<div class="wmk"><div>WHIMS</div><div>WHIMS</div><div>WHIMS</div></div>
<div id="wow"><div>Circuit whisperer unlocked</div><small>The harness sings.</small></div>
<div id="cel"><canvas id="spk"></canvas><div class="wave"></div><div class="wave b"></div><div class="wave c"></div>
  <div class="stamp"><b>HARNESS VERIFIED</b><span id="celTxt">ALL 18 CIRCUITS GOOD</span></div></div>
<div id="vig"></div>
<div class="box">
  <div class="top">
    <div><h1>Wiring Harness Integrity Monitor</h1>
      <div class="sub">W.H.I.M.S. · Wiring Harness Integrity Monitoring System · <i>it came to me on a whim</i></div></div>
    <div class="brand">WIRED WATCHMAN</div>
  </div>
  <div class="link"><span class="dot" id="dot"></span><span id="linkTxt">Connecting</span></div>
  <div class="hero" id="hero">
    <div class="ring"><svg viewBox="0 0 74 74"><circle class="tr" cx="37" cy="37" r="31"/><circle class="pg" id="pg" cx="37" cy="37" r="31" stroke-dasharray="194.8" stroke-dashoffset="194.8"/></svg><div class="num" id="ringNum">--</div></div>
    <div><div id="mode">Connecting</div><div id="mode2"></div></div>
  </div>
  <div class="stats">
    <div class="stat"><b id="stT">0</b><span>Tests</span></div>
    <div class="stat g"><b id="stG">0</b><span>Pass</span></div>
    <div class="stat r"><b id="stB">0</b><span>Fail</span></div>
    <div class="stat"><b id="stL">-</b><span>Last test</span></div>
  </div>
  <div class="chips">
    <div class="chip">ECU 19-pin</div>
    <div class="chip">SNA 6-pin</div>
    <div class="chip">SNB 6-pin</div>
    <div class="chip">Molex 9-pin</div>
  </div>
  <div class="legend"><span class="sw ok"></span>OK<span class="sw"></span>Open (empty)<span class="sw bad"></span>Wrong or short (flashes)</div>

  <div id="svgWrap">
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 520" width="960" height="520" role="img">
<title>W.H.I.M.S. connector map</title>
<desc>Connector map of the ECU, SNA and SNB connectors and the Molex 9-pin, with live circuit status.</desc>
<style>
  .pin rect, .pin circle { fill:#fff; stroke:#222; stroke-width:1.2; }
  .pin.open rect, .pin.open circle { fill:none; }
  .pin.ok rect, .pin.ok circle { fill:#2e9e4f; stroke:#14532d; }
  .pin.fault rect, .pin.fault circle { fill:#d62828; stroke:#7f1d1d; animation: blink 0.5s steps(2, start) infinite; }
  .pin.gold rect, .pin.gold circle { fill:#facc15; stroke:#fff; }
  .pin.unused rect, .pin.unused circle { fill:#eee; stroke:#999; stroke-dasharray:3 2; }
  .pin.unmatched rect, .pin.unmatched circle { stroke:#e09f00; stroke-width:2.6; }
  .num { font: bold 11px sans-serif; fill:#111; }
  .pin.ok .num, .pin.fault .num { fill:#fff; }
  .sig { font: 7px sans-serif; fill:#333; }
  .pin.ok .sig, .pin.fault .sig { fill:#fff; }
  .shell { fill:#f7f7f2; stroke:#444; stroke-width:1.5; }
  .lbl { font: bold 12px sans-serif; fill:#111; }
  .title { font: bold 13px sans-serif; fill:#111; }
  .note { font: 11px sans-serif; fill:#444; }
  @keyframes blink { 50% { opacity:0.15; } }
</style>
<text class="title" x="20" y="28">Connector map (harness drawing)</text>
<text class="note" x="20" y="46">Pins paired by printed signal name. Amber outline = not matched on the drawing (confirm).</text>
<text class="lbl" x="40" y="136">Molex 9-pin</text>
<path class="shell" d="M40,150 L200,150 L240,178 L204,206 L240,234 L204,262 L240,290 L200,320 L40,320 Z"/>
<g id="mol-9" class="pin open " data-signal="MSW" data-link="ecu-15"><circle cx="75" cy="190" r="18"/><text class="num" x="75" y="194" text-anchor="middle">9</text><text class="sig" x="75" y="166" text-anchor="middle">MSW</text></g>
<g id="mol-6" class="pin open " data-signal="VC" data-link="ecu-2"><circle cx="125" cy="190" r="18"/><text class="num" x="125" y="194" text-anchor="middle">6</text><text class="sig" x="125" y="166" text-anchor="middle">VC</text></g>
<g id="mol-3" class="pin open " data-signal="IG" data-link="ecu-6"><circle cx="175" cy="190" r="18"/><text class="num" x="175" y="194" text-anchor="middle">3</text><text class="sig" x="175" y="166" text-anchor="middle">IG</text></g>
<g id="mol-8" class="pin open " data-signal="GND" data-link="ecu-12"><circle cx="75" cy="240" r="18"/><text class="num" x="75" y="244" text-anchor="middle">8</text><text class="sig" x="75" y="216" text-anchor="middle">GND</text></g>
<g id="mol-5" class="pin open unmatched" data-signal="LIN-G" data-link=""><circle cx="125" cy="240" r="18"/><text class="num" x="125" y="244" text-anchor="middle">5</text><text class="sig" x="125" y="216" text-anchor="middle">LIN-G</text></g>
<g id="mol-2" class="pin open " data-signal="ECUB" data-link="ecu-13"><circle cx="175" cy="240" r="18"/><text class="num" x="175" y="244" text-anchor="middle">2</text><text class="sig" x="175" y="216" text-anchor="middle">ECUB</text></g>
<g id="mol-7" class="pin open " data-signal="+B" data-link="ecu-4"><circle cx="75" cy="290" r="18"/><text class="num" x="75" y="294" text-anchor="middle">7</text><text class="sig" x="75" y="266" text-anchor="middle">+B</text></g>
<g id="mol-4" class="pin open " data-signal="LIN" data-link="ecu-1"><circle cx="125" cy="290" r="18"/><text class="num" x="125" y="294" text-anchor="middle">4</text><text class="sig" x="125" y="266" text-anchor="middle">LIN</text></g>
<g id="mol-1" class="pin open " data-signal="ECUE" data-link="ecu-5"><circle cx="175" cy="290" r="18"/><text class="num" x="175" y="294" text-anchor="middle">1</text><text class="sig" x="175" y="266" text-anchor="middle">ECUE</text></g>
<text class="lbl" x="290" y="104">ECU 19-pin</text>
<rect class="shell" x="290" y="130" width="328" height="138" rx="6"/>
<rect class="shell" x="425" y="122" width="20" height="10"/>
<rect class="shell" x="587" y="122" width="20" height="10"/>
<g id="ecu-1" class="pin open " data-signal="LIN" data-link="mol-4"><rect x="380" y="144" width="34" height="34" rx="2"/><text class="num" x="397.0" y="158.3" text-anchor="middle">1</text><text class="sig" x="397.0" y="174.0" text-anchor="middle">LIN</text></g>
<g id="ecu-2" class="pin open " data-signal="VC" data-link="mol-6"><rect x="418" y="144" width="34" height="34" rx="2"/><text class="num" x="435.0" y="158.3" text-anchor="middle">2</text><text class="sig" x="435.0" y="174.0" text-anchor="middle">VC</text></g>
<g id="ecu-3" class="pin open " data-signal="VCB" data-link="snb-4"><rect x="456" y="144" width="34" height="34" rx="2"/><text class="num" x="473.0" y="158.3" text-anchor="middle">3</text><text class="sig" x="473.0" y="174.0" text-anchor="middle">VCB</text></g>
<g id="ecu-4" class="pin open " data-signal="+B" data-link="mol-7"><rect x="304" y="144" width="34" height="53" rx="2"/><text class="num" x="321.0" y="166.2" text-anchor="middle">4</text><text class="sig" x="321.0" y="193.0" text-anchor="middle">+B</text></g>
<g id="ecu-5" class="pin open " data-signal="GND2" data-link="mol-1"><rect x="342" y="182" width="34" height="34" rx="2"/><text class="num" x="359.0" y="196.3" text-anchor="middle">5</text><text class="sig" x="359.0" y="212.0" text-anchor="middle">GND2</text></g>
<g id="ecu-6" class="pin open " data-signal="IG" data-link="mol-3"><rect x="380" y="182" width="34" height="34" rx="2"/><text class="num" x="397.0" y="196.3" text-anchor="middle">6</text><text class="sig" x="397.0" y="212.0" text-anchor="middle">IG</text></g>
<g id="ecu-7" class="pin open " data-signal="VCA" data-link="sna-4"><rect x="418" y="182" width="34" height="34" rx="2"/><text class="num" x="435.0" y="196.3" text-anchor="middle">7</text><text class="sig" x="435.0" y="212.0" text-anchor="middle">VCA</text></g>
<g id="ecu-8" class="pin open " data-signal="SBS" data-link="snb-5"><rect x="456" y="182" width="34" height="34" rx="2"/><text class="num" x="473.0" y="196.3" text-anchor="middle">8</text><text class="sig" x="473.0" y="212.0" text-anchor="middle">SBS</text></g>
<g id="ecu-9" class="pin open " data-signal="E2" data-link="snb-6"><rect x="494" y="182" width="34" height="34" rx="2"/><text class="num" x="511.0" y="196.3" text-anchor="middle">9</text><text class="sig" x="511.0" y="212.0" text-anchor="middle">E2</text></g>
<g id="ecu-10" class="pin open " data-signal="SB+" data-link="snb-2"><rect x="532" y="144" width="34" height="53" rx="2"/><text class="num" x="549.0" y="166.2" text-anchor="middle">10</text><text class="sig" x="549.0" y="193.0" text-anchor="middle">SB+</text></g>
<g id="ecu-11" class="pin open " data-signal="SA+" data-link="sna-2"><rect x="570" y="144" width="34" height="53" rx="2"/><text class="num" x="587.0" y="166.2" text-anchor="middle">11</text><text class="sig" x="587.0" y="193.0" text-anchor="middle">SA+</text></g>
<g id="ecu-12" class="pin open " data-signal="GND" data-link="mol-8"><rect x="304" y="201" width="34" height="53" rx="2"/><text class="num" x="321.0" y="223.2" text-anchor="middle">12</text><text class="sig" x="321.0" y="250.0" text-anchor="middle">GND</text></g>
<g id="ecu-13" class="pin open " data-signal="ECUB" data-link="mol-2"><rect x="342" y="220" width="34" height="34" rx="2"/><text class="num" x="359.0" y="234.3" text-anchor="middle">13</text><text class="sig" x="359.0" y="250.0" text-anchor="middle">ECUB</text></g>
<g id="ecu-14" class="pin open unused" data-signal="—" data-link=""><rect x="380" y="220" width="34" height="34" rx="2"/><text class="num" x="397.0" y="234.3" text-anchor="middle">14</text><text class="sig" x="397.0" y="250.0" text-anchor="middle">—</text></g>
<g id="ecu-15" class="pin open " data-signal="MSW" data-link="mol-9"><rect x="418" y="220" width="34" height="34" rx="2"/><text class="num" x="435.0" y="234.3" text-anchor="middle">15</text><text class="sig" x="435.0" y="250.0" text-anchor="middle">MSW</text></g>
<g id="ecu-16" class="pin open " data-signal="SAS" data-link="sna-5"><rect x="456" y="220" width="34" height="34" rx="2"/><text class="num" x="473.0" y="234.3" text-anchor="middle">16</text><text class="sig" x="473.0" y="250.0" text-anchor="middle">SAS</text></g>
<g id="ecu-17" class="pin open " data-signal="E1" data-link="sna-6"><rect x="494" y="220" width="34" height="34" rx="2"/><text class="num" x="511.0" y="234.3" text-anchor="middle">17</text><text class="sig" x="511.0" y="250.0" text-anchor="middle">E1</text></g>
<g id="ecu-18" class="pin open " data-signal="SB-" data-link="snb-1"><rect x="532" y="201" width="34" height="53" rx="2"/><text class="num" x="549.0" y="223.2" text-anchor="middle">18</text><text class="sig" x="549.0" y="250.0" text-anchor="middle">SB-</text></g>
<g id="ecu-19" class="pin open " data-signal="SA-" data-link="sna-1"><rect x="570" y="201" width="34" height="53" rx="2"/><text class="num" x="587.0" y="223.2" text-anchor="middle">19</text><text class="sig" x="587.0" y="250.0" text-anchor="middle">SA-</text></g>
<text class="lbl" x="670" y="56">SNA · 6-pin</text>
<rect class="shell" x="670" y="70" width="176" height="110" rx="6"/>
<rect class="shell" x="740" y="62" width="36" height="10"/>
<g id="sna-1" class="pin open " data-signal="SA-" data-link="ecu-19"><rect x="684" y="84" width="34" height="34" rx="2"/><text class="num" x="701.0" y="98.3" text-anchor="middle">1</text><text class="sig" x="701.0" y="114.0" text-anchor="middle">SA-</text></g>
<g id="sna-2" class="pin open " data-signal="SA+" data-link="ecu-11"><rect x="798" y="84" width="34" height="34" rx="2"/><text class="num" x="815.0" y="98.3" text-anchor="middle">2</text><text class="sig" x="815.0" y="114.0" text-anchor="middle">SA+</text></g>
<g id="sna-3" class="pin open unused" data-signal="—" data-link=""><rect x="684" y="132" width="34" height="34" rx="2"/><text class="num" x="701.0" y="146.3" text-anchor="middle">3</text><text class="sig" x="701.0" y="162.0" text-anchor="middle">—</text></g>
<g id="sna-4" class="pin open " data-signal="VCA" data-link="ecu-7"><rect x="722" y="132" width="34" height="34" rx="2"/><text class="num" x="739.0" y="146.3" text-anchor="middle">4</text><text class="sig" x="739.0" y="162.0" text-anchor="middle">VCA</text></g>
<g id="sna-5" class="pin open " data-signal="SAS" data-link="ecu-16"><rect x="760" y="132" width="34" height="34" rx="2"/><text class="num" x="777.0" y="146.3" text-anchor="middle">5</text><text class="sig" x="777.0" y="162.0" text-anchor="middle">SAS</text></g>
<g id="sna-6" class="pin open " data-signal="E1" data-link="ecu-17"><rect x="798" y="132" width="34" height="34" rx="2"/><text class="num" x="815.0" y="146.3" text-anchor="middle">6</text><text class="sig" x="815.0" y="162.0" text-anchor="middle">E1</text></g>
<text class="lbl" x="670" y="286">SNB · 6-pin</text>
<rect class="shell" x="670" y="300" width="176" height="110" rx="6"/>
<rect class="shell" x="740" y="292" width="36" height="10"/>
<g id="snb-1" class="pin open " data-signal="SB-" data-link="ecu-18"><rect x="684" y="314" width="34" height="34" rx="2"/><text class="num" x="701.0" y="328.3" text-anchor="middle">1</text><text class="sig" x="701.0" y="344.0" text-anchor="middle">SB-</text></g>
<g id="snb-2" class="pin open " data-signal="SB+" data-link="ecu-10"><rect x="798" y="314" width="34" height="34" rx="2"/><text class="num" x="815.0" y="328.3" text-anchor="middle">2</text><text class="sig" x="815.0" y="344.0" text-anchor="middle">SB+</text></g>
<g id="snb-3" class="pin open unused" data-signal="—" data-link=""><rect x="684" y="362" width="34" height="34" rx="2"/><text class="num" x="701.0" y="376.3" text-anchor="middle">3</text><text class="sig" x="701.0" y="392.0" text-anchor="middle">—</text></g>
<g id="snb-4" class="pin open " data-signal="VCB" data-link="ecu-3"><rect x="722" y="362" width="34" height="34" rx="2"/><text class="num" x="739.0" y="376.3" text-anchor="middle">4</text><text class="sig" x="739.0" y="392.0" text-anchor="middle">VCB</text></g>
<g id="snb-5" class="pin open " data-signal="SBS" data-link="ecu-8"><rect x="760" y="362" width="34" height="34" rx="2"/><text class="num" x="777.0" y="376.3" text-anchor="middle">5</text><text class="sig" x="777.0" y="392.0" text-anchor="middle">SBS</text></g>
<g id="snb-6" class="pin open " data-signal="E2" data-link="ecu-9"><rect x="798" y="362" width="34" height="34" rx="2"/><text class="num" x="815.0" y="376.3" text-anchor="middle">6</text><text class="sig" x="815.0" y="392.0" text-anchor="middle">E2</text></g>
<text class="lbl" x="40" y="456">Legend</text>
<g class="pin open"><rect x="40" y="468" width="18" height="18" rx="2"/></g>
<text class="note" x="66" y="481">No continuity (empty)</text>
<g class="pin ok"><rect x="250" y="468" width="18" height="18" rx="2"/></g>
<text class="note" x="276" y="481">Correct continuity (filled)</text>
<g class="pin fault"><rect x="460" y="468" width="18" height="18" rx="2"/></g>
<text class="note" x="486" y="481">Wrong landing or short (flashes)</text>
<g class="pin unused"><rect x="670" y="468" width="18" height="18" rx="2"/></g>
<text class="note" x="696" y="481">Not used on drawing</text>
<g class="pin open unmatched"><rect x="40" y="498" width="18" height="18" rx="2"/></g>
<text class="note" x="66" y="511">Molex pin 5 (LIN-G): jumper, not tested</text>
</svg>
    <div class="sweep" id="sweep"></div>
  </div>
  <div class="status good" id="goodBox" style="display:none">Good wiring harness</div>
  <div class="status bad" id="badBox" style="display:none"><span id="badText"></span></div>

  <div id="summary" hidden></div>
  <div class="sect">All circuits</div>
  <div id="allWrap"></div>

  <div class="note">This page always shows all circuits. Tap a failed row to locate it on the map. Shift counts reset at power off. History survives power off.</div>
</div>
<div id="controls" hidden>
<div id="disk" hidden style="grid-column:1/-1;color:#ffad87"></div>
<button id="test">TEST</button><button id="lang">EN / 日本語</button><button id="page">PAGE</button>
<button id="history">History</button><button id="download">Download CSV</button><button id="lock">Lock</button>
<button class="warn" id="reset">Reset counts</button><button class="warn" id="clear">Clear history</button><button id="hide">Live view</button>
</div>
<span id="ack" role="status" style="color:#9de"></span>
<div id="pad" style="position:relative;z-index:3;height:84px;touch-action:pan-y;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;display:flex;align-items:center;justify-content:center">
</div>
<dialog id="unlock" style="background:#102031;color:white;border:1px solid #678;border-radius:12px">
<form id="auth"><strong id="which"></strong> <label>PIN <input type="password" id="pin" inputmode="numeric" required maxlength="7" pattern="[0-9]{7}" autocomplete="off"></label>
<button type="submit">OK</button> <button type="button" onclick="$('unlock').close()">×</button></form></dialog>
<script>
var jp=false, secret="", action="", sending=false, timer, clearAck;
function say(en,ja){return jp?ja:en;}
function note(msg){
  clearTimeout(clearAck); $("ack").textContent=msg;
  clearAck=setTimeout(function(){$("ack").textContent="";},2400);
}
var data=null,showing=false,loading=false,seenReset=-1,epoch=0,nextRead=0;
function rate(d,i){return d.rows.length?(100*d.counts[i]/d.rows.length).toFixed(1)+"%":"-";}
function buttons(){
  var ids=["history","download","lock","reset","clear","hide"];
  var labels=jp?["履歴","CSV保存","ロック","回数リセット","履歴消去","現在の結果"]:["History","Download CSV","Lock","Reset counts","Clear history","Live view"];
  ids.forEach(function(k,i){$(k).textContent=labels[i];});
}
window.addEventListener("pagehide",lockPanel);
function live(){
  data=null;showing=false;("summary").innerHTML="";
  if(S){renderAll(S);translateRows();}
}
function lockPanel(){
  epoch++;secret="";live();("pad").style.display="flex";
}
function post(k,p){
  return fetch("/key/"+k,{method:"POST",headers:{"X-Whims":p},cache:"no-store"}).then(function(r){
    if(r.status===403){lockPanel();throw Error(say("Wrong PIN","PIN エラー"));}
    if(r.status===429)throw Error(say("Wait two seconds","2秒お待ちください"));
    if(!r.ok)throw Error(say("Busy. Try again.","しばらくお待ちください"));
    if(k==="U")return r.text().then(function(t){if(t!=="OK")throw Error("Check firmware");return r;});
    return r;
  });
}
function fail(e){note(e.message||say("Check connection","接続を確認"));}
$("auth").onsubmit=function(e){
  e.preventDefault();if(sending)return;
  var p=("pin").value="";$("unlock").close();sending=true;
  post("U",p).then(function(){
    secret=p;buttons();("pad").style.display="none";
    $("controls").scrollIntoView({block:"end"});note(say("Controls unlocked","ロック解除"));
  }).catch(fail).then(function(){sending=false;});
};
function command(k){
  if(!secret||sending)return;
  var token=epoch;sending=true;
  post(k,secret).then(function(){
    if(token!==epoch)return;
    if(k==="H"){showing=true;data=null;nextRead=0;readData(true);}
    if(k==="C"){live();note(say("Clear requested. Reopen History to verify.","消去要求済み。履歴を確認してください"));}
    if(k==="R")note(say("Count reset requested","回数リセット要求済み"));
    if(k==="T"||k==="P"||k==="L")note(k==="T"?"TEST":k==="P"?"PAGE":"EN / 日本語");
  }).catch(fail).then(function(){sending=false;});
}
$("test").onclick=function(){command("T");};
$("page").onclick=function(){command("P");};
$("lang").onclick=function(){command("L");};
$("history").onclick=function(){command("H");};
$("lock").onclick=lockPanel;
$("hide").onclick=live;
$("reset").onclick=function(){
  if(confirm(say("Reset shift counts only? Saved history will stay.","回数のみリセットしますか？履歴は残ります。")))command("R");
};
$("clear").onclick=function(){
  if(confirm(say("Erase the rolling history? Download first if needed. Shift counts will stay.","検査履歴を消去しますか？回数は残ります。")))command("C");
};
function readData(scroll){
  if(loading||!secret||!showing)return;
  loading=true;var token=epoch;
  post("D",secret).then(function(r){return r.json();}).then(function(d){
    if(token!==epoch||!showing)return;
    data=d;if(S){refreshHistory(S);renderAll(S);translateRows();}
    if(scroll)$("summary").scrollIntoView({block:"start"});
  }).catch(function(e){nextRead=Date.now()+3000;fail(e);}).then(function(){loading=false;});
}
function refreshHistory(s){
  if(!secret)return;
  $("disk").textContent=s.storage==="ok"?"":say("Check storage. History may be incomplete. ","保存状態を確認 ")+s.storage;
  $("disk").hidden=s.storage==="ok";
  buttons();
  if(!showing)return;
  var el=$("summary");el.hidden=false;
  if(!data||data.rev!==s.rev){
    el.textContent=say("Updating history…","履歴更新中");
    if(Date.now()>=nextRead)readData(false);
    return;
  }
  var h="<b>"+say("Last checks","検査履歴")+" · "+data.rows.length+"/50</b>";
  if(s.storage!=="ok")h+="<div style='color:#ffab91'>"+say("Check storage","保存状態を確認")+" "+s.storage+"</div>";
  if(s.skip)h+="<div>"+say("Last check excluded due to communication error","通信エラーのため前回の検査を除外")+"</div>";
  var order=data.counts.map(function(v,i){return i;}).filter(function(i){return data.counts[i];});
  order.sort(function(a,b){return data.counts[b]-data.counts[a]||s.circuits[a].ecu_num-s.circuits[b].ecu_num;});
  if(!order.length)h+="<div>"+(data.rows.length?say("No failures","異常なし"):say("No checks yet","未検査"))+"</div>";
  order.slice(0,3).forEach(function(i){
    var c=s.circuits[i],pct=rate(data,i);
    h+="<div>ECU "+c.ecu_num+" · "+c.signal+" → "+c.far_label+"   "+data.counts[i]+"/"+data.rows.length+" · <b>"+pct+"</b><i style='width:"+pct+"'></i></div>";
  });
  el.innerHTML=h+"<small>"+say("Each valid test counts, including retests. Swipe the table for rates.","再検査も含みます。表を横にスクロールすると異常率を表示します。")+"</small>";
}
function csvText(d,circuits){
  var rows=["Record,Window_check_oldest_first,Circuit,ECU_pin,Signal,Other_end,Fault,Failures,Checks,Failure_rate,Storage"];
  function fields(i){
    var c=circuits[i];
    return [c.cid,c.ecu_num,c.signal.charAt(0)==="+"?"'"+c.signal:c.signal,c.far_label];
  }
  circuits.forEach(function(c,i){
    rows.push(["Summary",""].concat(fields(i),["",d.counts[i],d.rows.length,rate(d,i),d.storage]).join(","));
  });
  d.rows.forEach(function(hex,n){
    for(var j=0;j<hex.length;j+=2){
      var v=parseInt(hex.slice(j,j+2),16);
      rows.push(["Fault",n+1].concat(fields(v>>3),[d.types[v&7],"","","",d.storage]).join(","));
    }
  });
  return rows.join("\\r\\n")+"\\r\\n";
}
$("download").onclick=function(){
  if(!secret||!S||sending)return;
  var token=epoch;sending=true;
  post("D",secret).then(function(r){return r.json();}).then(function(d){
    if(token!==epoch)return;
    var a=document.createElement("a");
    a.href=URL.createObjectURL(new Blob([csvText(d,S.circuits)],{type:"text/csv;charset=utf-8"}));
    a.download="WHIMS-"+d.rev+".csv";document.body.appendChild(a);a.click();a.remove();
    setTimeout(function(){URL.revokeObjectURL(a.href);},30000);
  }).catch(fail).then(function(){sending=false;});
};
(function(p){
  var x,y;
  function stop(){clearTimeout(timer);}
  p.oncontextmenu=function(e){e.preventDefault();};
  p.onpointerdown=function(e){
    stop();
    if(!e.isPrimary || e.button!==0 || sending)return;
    x=e.clientX;y=e.clientY;
    var b=p.getBoundingClientRect(), f=(x-b.left)/b.width;
    action=f<.25?"T":f>.75?"P":Math.abs(f-.5)<.12?"L":"";
    if(!action)return;
    p.setPointerCapture(e.pointerId);
    timer=setTimeout(function(){
      if(!secret){$("which").textContent="W.H.I.M.S."; ("pin").focus();}
    },800);
  };
  p.onpointermove=function(e){if(Math.abs(e.clientX-x)>12||Math.abs(e.clientY-y)>12)stop();};
  p.onpointerup=p.onpointercancel=p.onlostpointercapture=stop;
  window.addEventListener("blur",stop);
  document.addEventListener("visibilitychange",stop);
  $("unlock").onclose=function(){$("pin").value="";};
})($("pad"));
var words={
"Wiring Harness Integrity Monitor":"ワイヤーハーネス検査装置",
"Tests":"検査回数","Pass":"合格","Fail":"不合格","Last test":"前回の検査",
"Open (empty)":"断線（空欄）","Wrong or short (flashes)":"誤配線・短絡（点滅）",
"Legend":"凡例","No continuity (empty)":"導通なし（空欄）","Correct continuity (filled)":"正常（塗りつぶし）",
"Wrong landing or short (flashes)":"誤配線・短絡（点滅）","Not used on drawing":"未使用",
"Molex pin 5 (LIN-G): jumper, not tested":"Molex 5番 (LIN-G) はジャンパーのため検査対象外",
"Connector map (harness drawing)":"コネクタ図（ハーネス図）",
"Pins paired by printed signal name. Amber outline = not matched on the drawing (confirm).":"信号名で照合。オレンジの枠は図面未照合（要確認）。",
"Good wiring harness":"ハーネス正常","Fault list":"異常一覧","Tap a fault to see it on the map":"項目をタップすると図に表示します",
"All circuits":"全回路","HARNESS VERIFIED":"検査合格","Circuit":"回路","ECU pin":"ECU端子","Signal":"信号","Other end":"相手側","Result":"判定","Lands on":"実際の接続先",
"OPEN":"断線","SHORT":"短絡","WRONG":"誤配線","STUCK":"LOW固定","INTERMITTENT":"断続不良","CE":"通信エラー","FAULT":"異常",
"No results yet. Press TEST on the box.":"未検査です。本体のTESTを押してください。","No faults found.":"異常なし",
"should land here":"正しい接続先","lands here":"実際の接続先","OPEN: no continuity":"断線（導通なし）"
};
var fixed=[];
(function(){
  var w=document.createTreeWalker(document.querySelector(".box"),4),n;
  while((n=w.nextNode())){
    var k=n.nodeValue.trim();
    if(words[k])fixed.push([n,n.nodeValue,n.nodeValue.replace(k,words[k])]);
    else if(k.indexOf("This page always")===0)fixed.push([n,n.nodeValue,"異常のある行をタップすると図に表示します。電源を切ると回数はリセットされます。履歴は残ります。"]);
  }
})();
function language(on){
  if(jp===on)return;
  jp=on;document.documentElement.lang=jp?"ja":"en";
  fixed.forEach(function(a){a[0].nodeValue=a[jp?2:1];});
  document.querySelector(".stamp b").textContent=say("HARNESS VERIFIED","検査合格");
  clearOv();selCid=null;
}
function translateRows(){
  if(!jp)return;
  document.querySelectorAll("#allWrap th,td[class],.idle,.ov-tag").forEach(function(n){
    var t=n.textContent;
    if(words[t])n.textContent=words[t];
    else if(t.indexOf("Testing ")===0)n.textContent=t.replace("Testing ","検査中 ").replace(" of ","/");
  });
}
var lastEgg = null, wowUntil = 0, lastTests = null, S = null, selCid = null, ovl = null;
var NS = "http://www.w3.org/2000/svg";
function $(id) { return document.getElementById(id); }
function setLink(ok) {
  $("dot").className = ok ? "dot on" : "dot";
  $("linkTxt").textContent = ok ? say("Live","接続中") : say("No link to the box","未接続");
}
function setPin(id, cls) {
  if (Date.now() < wowUntil) return;
  var el = $(id);
  if (el) el.setAttribute("class", "pin " + cls);
}
function ago(s) {
  if (s < 0) return "-";
  if (s < 10) return "just now";
  if (s < 60) return s + " s ago";
  var m = Math.floor(s / 60);
  if (m < 60) return m + " min ago";
  return Math.floor(m / 60) + " h " + (m % 60) + " min ago";
}
function hero(s) {
  var h = $("hero"), frac = 0, num = "--", t = "Press TEST on the box to scan", t2 = "Ready", c = "";
  if (s.mode === "scanning") {
    c = "scan"; frac = s.step / s.n; num = s.step + "/" + s.n;
    t = "Testing " + s.step + " of " + s.n; t2 = "Scanning the harness, two passes";
  } else if (s.results) {
    var ok = s.n - s.nf; frac = ok / s.n; num = ok + "/" + s.n;
    if (s.nf) { c = "fail"; t = s.nf + " circuit(s) need attention"; t2 = "Tap a fault below to see it on the map"; }
    else { c = "pass"; t = "Pass: all " + s.n + " circuits OK"; t2 = "Good wiring harness"; }
  }
  if(jp){
    if(c==="scan"){t="検査中 "+num;t2="ハーネスを2回検査します";}
    else if(c==="fail"){t=s.nf+" 回路に異常";t2=words["Tap a fault to see it on the map"];}
    else if(c==="pass"){t="合格 全"+s.n+"回路正常";t2="ハーネス正常";}
    else {t="本体のTESTを押してください";t2="準備完了";}
  }
  h.className = "hero " + c;
  $("pg").style.strokeDashoffset = (194.8 * (1 - frac)).toFixed(1);
  $("ringNum").textContent = num;
  $("mode").textContent = t;
  $("mode2").textContent = t2;
  $("sweep").className = s.mode === "scanning" ? "sweep on" : "sweep";
}
function row(cells, cls) { return "<tr" + (cls ? " class='" + cls + "'" : "") + ">" + cells + "</tr>"; }
function renderAll(s) {
  var hist=secret && showing && data && data.rev===s.rev;
  var h = "<table><tr><th>Circuit</th><th>ECU pin</th><th>Signal</th><th>Other end</th><th>Result</th><th>Lands on</th>"+(hist?say("<th>Fails</th><th>Rate</th>","<th>異常数</th><th>異常率</th>"):"")+"</tr>";
  s.circuits.forEach(function (c,i) {
    var bad = s.results && c.status !== "OK";
    h += "<tr class='" + (bad ? "tap" : "") + (c.cid === selCid ? " sel" : "") + "' data-cid='" + c.cid + "'><td>" + c.cid + "</td><td>ECU " + c.ecu_num + "</td><td>" + c.signal + "</td><td>" + c.far_label +
        "</td><td class='" + c.status + "'>" + c.status + "</td><td>" + (c.detail || "-") + "</td>" +
        (hist?"<td>"+data.counts[i]+"</td><td>"+rate(data,i)+"</td>":"")+"</tr>";
  });
  $("allWrap").innerHTML = h + "</table>";
}
function center(id) {
  var el = $(id); if (!el) return null;
  var b = el.getBBox(); return { x: b.x + b.width / 2, y: b.y + b.height / 2, r: Math.max(b.width, b.height) / 2 + 5 };
}
function mk(tag, attrs, parent) {
  var e = document.createElementNS(NS, tag);
  for (var k in attrs) e.setAttribute(k, attrs[k]);
  parent.appendChild(e); return e;
}
function clearOv() { if (ovl) { ovl.parentNode.removeChild(ovl); ovl = null; } }
function showFault(cid) {
  clearOv();
  if (!S || !S.results || selCid === cid) { selCid = null; render(S); return; }
  var c = null;
  S.circuits.forEach(function (x) { if (x.cid === cid) c = x; });
  if (!c || c.status === "OK") return;
  selCid = cid;
  var svg = document.querySelector("#svgWrap svg");
  ovl = mk("g", {}, svg);
  var a = center(c.ecu), w = center(c.far);
  if (!a) return;
  mk("circle", { "class": "ov-src", cx: a.x, cy: a.y, r: a.r }, ovl);
  if (w) {
    mk("circle", { "class": "ov-want", cx: w.x, cy: w.y, r: w.r + 3 }, ovl);
    var tw = mk("text", { "class": "ov-tag", x: w.x, y: w.y + w.r + 16, "text-anchor": "middle", fill: "#a16207" }, ovl);
    tw.textContent = "should land here";
  }
  var targets = c.land && c.land.length ? c.land : [];
  if (!targets.length && w) {
    mk("path", { "class": "ov-line ov-open", d: curve(a, w) }, ovl);
    var to = mk("text", { "class": "ov-tag", x: (a.x + w.x) / 2, y: (a.y + w.y) / 2 - 14, "text-anchor": "middle", fill: "#b45309" }, ovl);
    to.textContent = "OPEN: no continuity";
  }
  targets.forEach(function (id) {
    var t = center(id); if (!t) return;
    mk("path", { "class": "ov-line", d: curve(a, t) }, ovl);
    mk("circle", { "class": "ov-hit", cx: t.x, cy: t.y, r: t.r }, ovl);
    var tt = mk("text", { "class": "ov-tag", x: t.x, y: t.y - t.r - 8, "text-anchor": "middle", fill: "#b91c1c" }, ovl);
    tt.textContent = "lands here";
  });
  render(S);
  $("svgWrap").scrollIntoView({ behavior: "smooth", block: "center" });
}
function curve(a, b) {
  var mx = (a.x + b.x) / 2, my = Math.min(a.y, b.y) - 60;
  return "M" + a.x + "," + a.y + " Q" + mx + "," + my + " " + b.x + "," + b.y;
}
function render(s) {
  if (!s) return;
  hero(s);
  $("stT").textContent = s.tests; $("stG").textContent = s.good; $("stB").textContent = s.bad;
  $("stL").textContent = jp && s.last_age>=0 ? (s.last_age<60?s.last_age+"秒前":Math.floor(s.last_age/60)+"分前") : ago(s.last_age);
  s.circuits.forEach(function (c) { setPin(c.ecu, c.cls); setPin(c.far, c.cls); });
  var good = s.results && s.nf === 0;
  var bad = s.results && s.nf > 0;
  $("goodBox").style.display = good ? "block" : "none";
  $("badBox").style.display = bad ? "block" : "none";
  $("badText").textContent = bad ? s.nf + " circuit(s) need attention. Tap a failed row to see it on the map." : "";
  refreshHistory(s);
  if(jp && bad)$("badText").textContent=s.nf+" 回路に異常。異常のある行をタップして確認してください。";
  renderAll(s);
  translateRows();
}
document.addEventListener("click", function (e) {
  var tr = e.target.closest ? e.target.closest("tr.tap") : null;
  if (tr) showFault(tr.getAttribute("data-cid"));
});
function surprise() {
  wowUntil = Date.now() + 4500;
  document.querySelectorAll("#svgWrap g[id]").forEach(function (el, i) {
    setTimeout(function () { el.setAttribute("class", "pin gold"); }, i * 40);
  });
  $("wow").style.display = "flex";
  setTimeout(function () { $("wow").style.display = "none"; wowUntil = 0; }, 4500);
}
/* ---- pass celebration: shockwaves, stamp, sparks */
var celT = null;
function celebrate(n) {
  var cel = $("cel"), cv = $("spk"), cx = cv.getContext("2d");
  $("celTxt").textContent = say("ALL " + n + " CIRCUITS GOOD","全"+n+"回路正常");
  cel.className = ""; void cel.offsetWidth; cel.className = "on";
  cv.width = innerWidth; cv.height = innerHeight;
  var P = [], cols = ["#4ade80", "#facc15", "#fb923c", "#e2e8f0", "#38bdf8"];
  function burst(x, y) {
    for (var i = 0; i < 60; i++) {
      var a = Math.random() * 6.283, v = 2 + Math.random() * 7;
      P.push({ x: x, y: y, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 2, l: 60 + Math.random() * 40, c: cols[i % cols.length] });
    }
  }
  burst(cv.width / 2, cv.height / 2);
  setTimeout(function () { burst(cv.width * 0.25, cv.height * 0.35); }, 450);
  setTimeout(function () { burst(cv.width * 0.75, cv.height * 0.3); }, 800);
  var t0 = performance.now();
  (function step(t) {
    cx.clearRect(0, 0, cv.width, cv.height);
    P.forEach(function (p) {
      p.x += p.vx; p.y += p.vy; p.vy += 0.15; p.vx *= 0.99; p.l--;
      if (p.l > 0) { cx.globalAlpha = Math.min(1, p.l / 30); cx.fillStyle = p.c; cx.fillRect(p.x, p.y, 3, 3); }
    });
    cx.globalAlpha = 1;
    if (t - t0 < 3600 && cel.className === "on") requestAnimationFrame(step);
  })(t0);
  clearTimeout(celT);
  celT = setTimeout(function () { cel.className = ""; }, 4000);
}
$("cel").addEventListener("click", function () { this.className = ""; });
function failPulse() { var v = $("vig"); v.className = ""; void v.offsetWidth; v.className = "on"; }
/* ---- circuit-board background with running current */
(function () {
  var cv = $("bg"), cx = cv.getContext("2d"), still = document.createElement("canvas"), T = [], P = [];
  var calm = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  function build() {
    var W = cv.width = still.width = innerWidth, H = cv.height = still.height = innerHeight, g = 22;
    var sc = still.getContext("2d"); sc.clearRect(0, 0, W, H);
    T = []; var n = Math.round(W * H / 16000);
    for (var i = 0; i < n; i++) {
      var x = Math.round(Math.random() * W / g) * g, y = Math.round(Math.random() * H / g) * g, pts = [[x, y]];
      var dirs = [[1, 0], [0, 1], [-1, 0], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]], d = dirs[Math.floor(Math.random() * 4)];
      for (var k = 0; k < 3 + Math.floor(Math.random() * 4); k++) {
        var len = (2 + Math.floor(Math.random() * 6)) * g; x += d[0] * len; y += d[1] * len; pts.push([x, y]);
        d = dirs[Math.floor(Math.random() * 8)];
      }
      var L = 0; for (k = 1; k < pts.length; k++) L += Math.hypot(pts[k][0] - pts[k - 1][0], pts[k][1] - pts[k - 1][1]);
      T.push({ p: pts, L: L });
      sc.strokeStyle = "rgba(56,140,200,0.13)"; sc.lineWidth = 2; sc.beginPath(); sc.moveTo(pts[0][0], pts[0][1]);
      for (k = 1; k < pts.length; k++) sc.lineTo(pts[k][0], pts[k][1]);
      sc.stroke();
      sc.fillStyle = "rgba(200,140,60,0.22)";
      [pts[0], pts[pts.length - 1]].forEach(function (q) { sc.beginPath(); sc.arc(q[0], q[1], 3.5, 0, 6.283); sc.fill(); });
    }
    P = []; for (i = 0; i < Math.min(28, T.length); i++) P.push({ t: T[Math.floor(Math.random() * T.length)], d: Math.random() * 400, v: 1.2 + Math.random() * 2 });
    cx.clearRect(0, 0, W, H); cx.drawImage(still, 0, 0);
  }
  function at(tr, d) {
    var p = tr.p;
    for (var k = 1; k < p.length; k++) {
      var s = Math.hypot(p[k][0] - p[k - 1][0], p[k][1] - p[k - 1][1]);
      if (d <= s) { var f = d / s; return [p[k - 1][0] + (p[k][0] - p[k - 1][0]) * f, p[k - 1][1] + (p[k][1] - p[k - 1][1]) * f]; }
      d -= s;
    }
    return null;
  }
  var last = 0;
  function frame(t) {
    requestAnimationFrame(frame);
    if (t - last < 33 || document.hidden) return;
    last = t;
    cx.clearRect(0, 0, cv.width, cv.height); cx.drawImage(still, 0, 0);
    var hot = S && S.mode === "scanning";
    P.forEach(function (p) {
      p.d += p.v * (hot ? 2.5 : 1);
      var q = at(p.t, p.d);
      if (!q) { p.t = T[Math.floor(Math.random() * T.length)]; p.d = 0; return; }
      var gr = cx.createRadialGradient(q[0], q[1], 0, q[0], q[1], 9);
      gr.addColorStop(0, hot ? "rgba(125,211,252,0.9)" : "rgba(96,165,250,0.6)"); gr.addColorStop(1, "rgba(96,165,250,0)");
      cx.fillStyle = gr; cx.fillRect(q[0] - 9, q[1] - 9, 18, 18);
    });
  }
  build(); addEventListener("resize", build);
  if (!calm) requestAnimationFrame(frame);
})();
function poll() {
  fetch("/state", { cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (s) {
      language(s.jp);
      setLink(true);
      if (lastTests !== null && s.tests !== lastTests) { clearOv(); selCid = null; }
      if (s.mode === "scanning") { clearOv(); selCid = null; }
      S = s;
      render(s);
      if (lastTests === null || lastTests > s.tests || seenReset !== s.reset) {lastTests = s.tests; seenReset=s.reset;}
      else if (s.tests !== lastTests && s.results) {
        lastTests = s.tests;
        if (s.nf) failPulse(); else celebrate(s.n);
      }
      if (lastEgg === null) { lastEgg = s.egg; }
      else if (s.egg !== lastEgg) { lastEgg = s.egg; surprise(); }
    })
    .catch(function () { setLink(false); })
    .then(function () { setTimeout(poll, S && S.mode==="scanning" ? 250 : 650); });
}
poll();
</script>
</body>
</html>
'''

main()
