# W.H.I.M.S. — Wiring Harness Integrity Monitoring System

**A two-Pico wire harness tester that tells you exactly which wire is lying to you.**

Plug in a harness, press **TEST**, and in a couple of seconds W.H.I.M.S. checks every circuit end to end. You get a big **PASS**, or it names the exact wire that's open, crossed, shorted, stuck or acting flaky. The result shows on a little OLED screen on the bench and on a live web page you can pull up on your phone. No laptop, no app store, no cable to the office.

The name came to me on a whim. The tester itself came from years of chasing harness faults with a meter and a flashlight at two in the morning, thinking, "there has to be a better way." This is the better way.

> Built at home by Joseph Overberg, **The Wired Watchman**, a maintenance tech with almost 30 years of turning wrenches and writing code.
>
> 🌐 Website: [thewiredwatchman.com](https://thewiredwatchman.com/?utm_source=claude_duet&utm_campaign=github_whims&utm_medium=github)
> ▶️ YouTube: [@TheWiredWatchman](https://youtube.com/@TheWiredWatchman?utm_source=claude_duet&utm_campaign=github_whims&utm_medium=github)
>
> If this saves you a night of chasing a broken wire, come say hi on the channel. I'm Joseph, The Wired Watchman. Click to subscribe.

<!-- PHOTO: finished tester on the bench, OLED showing PASS (docs/images/hero.jpg) -->
![W.H.I.M.S. on the bench](docs/images/hero.jpg)

---

## What it does

- **Tests 18 circuits per scan, two full scans per test.** If the two scans disagree, the circuit is flagged as intermittent. That's the loose crimp that passes on Monday and fails on Tuesday.
- **Names the fault, not just "bad."** Every circuit comes back as one of these:

| Result | OLED | What it saw | Usual suspect |
|---|---|---|---|
| OK | OK | Signal arrived on the right pin and nowhere else | A good wire |
| OPEN | OPN | Signal arrived nowhere | Broken wire, pushed-back pin, connector not seated |
| WRONG | WRG | Signal arrived on a different pin | Wire crossed to the wrong cavity |
| SHORT | SHT | Signal arrived on the right pin *and* another one | Two wires touching |
| STUCK | STK | Pin was low before the test even started | Wire shorted to ground |
| INTERMITTENT | INT | Scan 1 and scan 2 disagree | Loose crimp, cracked strand, bad terminal |
| CE | CE | Card A didn't answer | Link wire loose or Card A not powered |

- **Shows you where the signal actually landed** for WRONG and SHORT faults, so you know which pin to go look at.
- **OLED screen with four pages:** a connector box grid, all 18 circuits in two columns, system info, and the top three failures from the last 50 tests.
- **Built-in Wi-Fi web page.** Card B makes its own network. Join it from your phone, open `http://192.168.4.1`, and you get a live connector map, a start button, test history and a CSV download. Controls sit behind a PIN, so nobody starts a test by accident.
- **Keeps history through power loss.** The last 50 tests are saved in two alternating slots with a checksum, so a power cut in the middle of a write can't wreck the log.
- **English and Japanese** on both the screen and the web page.
- **A few easter eggs,** because a tool you use all day should make you smile at least once. You'll find them.

## How it works (the short version)

Two Raspberry Pi Pico 2 W boards split the job:

- **Card A, the driver,** holds all its outputs HIGH, then pulls one wire LOW at a time when Card B asks. It also reads the TEST and PAGE buttons.
- **Card B, the checker,** runs the show. It tells Card A which circuit to drive, reads every input at the far end of the harness three times, and decides if the right pin (and only the right pin) went LOW. It runs the OLED and the web page too.
- The two cards talk over a three-wire UART link at 115200 baud. Card B waits up to 50 ms for each reply. If Card A hears nothing for 5 seconds, it lets go of every output on its own.

Want the long version? See [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).

## Parts list

| Qty | Part | Notes |
|---|---|---|
| 2 | Raspberry Pi Pico 2 W | Card A (driver) and Card B (checker) |
| 1 | SSD1309 OLED, 128x64, SPI | Wired to Card B |
| 2 | Momentary push buttons | TEST and PAGE, wired to Card A |
| 1 | Normally open switch (optional) | Language toggle on Card B |
| 1 | TP4056 USB-C charger module | With battery protection, OUT+ and OUT- pads |
| 1 | 3.7 V LiPo cell, about 2000 mAh | Check the plug polarity with a meter first |
| 2 | Schottky diodes, 1N5819 or SS14 (recommended) | One in each Pico's VSYS feed |
| 19 | 220–470 Ω resistors (optional) | In series with Card A outputs |
| 1 | Test fixture | Mating connectors for your harness, wired to the Picos |
| — | Hookup wire, headers, enclosure | Whatever you have on the shelf |

## Wiring

The full pin-by-pin tables are in [docs/WIRING.md](docs/WIRING.md). The quick version:

- **UART link:** Card A GP0 → Card B GP1, Card B GP0 → Card A GP1, plus a common ground.
- **Card A outputs O1–O19:** GP3–GP16 and GP18–GP22. Circuit N is driven on output N.
- **Card A buttons:** TEST on GP26, PAGE on GP27, each to GND (internal pull-ups).
- **Card B inputs I1–I19:** GP4–GP16, GP18, GP19, GP21, GP22, GP26, GP27. Circuit N is read on input N.
- **OLED on Card B:** D0/SCK = GP2, D1/MOSI = GP3, CS = GP17, DC = GP20, VCC = 3V3 (pin 36), GND = pin 38.
- **Power:** TP4056 OUT+ through a diode to VSYS (pin 39) on each card, OUT- to GND (pin 38).

<!-- PHOTO: inside the box, both Picos and the OLED wired up (docs/images/wiring.jpg) -->
![Inside the tester](docs/images/wiring.jpg)

## Setup

1. **Flash MicroPython** for the Pico 2 W onto both boards (grab the current UF2 from micropython.org).
2. **Card A:** copy `firmware/card_a/main.py` onto the board as `main.py`. That's it, no extra files.
3. **Card B:** copy `firmware/card_b/main.py` as `main.py` and `firmware/card_b/ssd1309.py` as `ssd1309.py`.
4. **Change the defaults before you use it.** Near the top of `firmware/card_b/main.py`:
   - `CONTROL_PIN` is the web page unlock PIN.
   - `AP_SSID` and `AP_PASSWORD` are the Wi-Fi network name and password (8 characters or more).
5. **Match the netlist to your harness.** The `CIRCUITS` table in Card B's `main.py` is an example from the 18-circuit harness this was first built for. Each row says which controller-side pin goes to which far-end pin. Edit it for your own harness and fixture.
6. Power up, join the **WHIMS-Tester** network from your phone, open `http://192.168.4.1`, plug in a harness and press **TEST**.

I use Thonny to copy files to the Picos, but any MicroPython tool works.

<!-- PHOTO: phone showing the web page connector map (docs/images/webpage.jpg) -->
![Web page on a phone](docs/images/webpage.jpg)

## Safety first

- **Test unpowered harnesses only.** Unplug the harness from the vehicle, machine or bench supply before testing. The Pico pins are 3.3 V, and a 12 V or 24 V supply will turn your tester into a paperweight.
- **This is a continuity tester, not an ohmmeter.** A wire either connects or it doesn't. A corroded or nearly broken wire that still conducts will pass. (Broken-strand detection is on the wish list for the next version.)
- **Change the PIN and Wi-Fi password** before the tester leaves your bench.

## What's next

- A next-generation version that tries to catch broken strands inside the insulation before they fail.
- A proper enclosure with good buttons.
- More harness layouts.

Follow along on [YouTube](https://youtube.com/@TheWiredWatchman?utm_source=claude_duet&utm_campaign=github_whims&utm_medium=github) and at [thewiredwatchman.com](https://thewiredwatchman.com/?utm_source=claude_duet&utm_campaign=github_whims&utm_medium=github).

## Credits and license

- W.H.I.M.S. firmware and design © 2026 Joseph V. Overberg, released under the [MIT License](LICENSE).
- The SSD1309 OLED driver is [micropython-ssd1309](https://github.com/rdagger/micropython-ssd1309) by rdagger, also MIT licensed. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

*"Passion in Creativity."*
