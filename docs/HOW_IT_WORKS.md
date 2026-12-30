# How W.H.I.M.S. works

## The idea in one sentence

Card A puts a signal on circuit 1, and Card B should hear it on input 1 and on no other input. Repeat for every circuit, twice.

## One test, step by step

Card B is in charge. Card A only does what it's told, and answers `D` ("done") after every command.

1. **Start.** Press TEST on Card A, or the start button on the web page. Card A sends `E:T` to Card B, and Card B begins.
2. **Idle check.** Card A holds every output HIGH. Card B reads all its inputs and expects every one to be HIGH. Any input already LOW is flagged STUCK.
3. **One wire at a time.** Card B sends `S xx` to Card A, which pulls output `xx` LOW and keeps the others HIGH.
4. **Listen.** Card B reads every input three times in a row. A reading only counts if all three agree.
5. **Compare.** The expected input should be LOW, and no other input should be.
6. **Repeat** for every circuit, then run the whole scan a second time.
7. **Report.** If the two scans disagree on any circuit, it's INTERMITTENT. Otherwise the result is PASS or the list of faults.

If Card B doesn't hear `D` within 50 ms, it reports a communication error (CE). If Card A hears nothing for 5 seconds, it releases every output on its own.

## The serial protocol

| Message | From | Meaning |
|---|---|---|
| `I` | Card B | Idle: set every output HIGH |
| `S xx` | Card B | Drive output `xx` LOW, all others HIGH |
| `D` | Card A | Done, outputs are stable |
| `E:T` | Card A | TEST button pressed |
| `E:P` | Card A | PAGE button pressed |
| `E:X` | Card A | Both buttons pressed together |

UART0 at 115200 baud, one message per line.

## Screens and controls

- **TEST** runs a scan. **PAGE** steps through the OLED pages without wiping the results:
  1. Connector box grid
  2. All 18 circuits in two columns of nine
  3. System info
  4. Top three failures from the last 50 tests
- A passing harness gets a short celebration the first time page 2 is shown. Any button press skips it.
- The web page shows a live connector map, a results table, history, a CSV download, and separate buttons to reset the shift counts and clear history. The controls unlock with the PIN you set in `CONTROL_PIN`. Unlocking alone never starts a test.

## History

Card B keeps the last 50 valid tests. Each test is one row, with one byte per bad circuit. Rows are written to two alternating files (`whims0.dat` and `whims1.dat`) with a checksum, so if power drops in the middle of a write, the last good copy is still there. Shift counts (good, bad, total) reset on power-up and are kept apart from the history.

## Limits

- **Continuity only.** It doesn't measure resistance, so a corroded wire that still conducts will pass.
- **Unpowered harnesses only.** Pico pins are 3.3 V.
- One spare output on Card A (O19) and one spare input on Card B (I19) are free for your own ideas.
