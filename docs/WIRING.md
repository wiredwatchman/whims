# Wiring

Everything here matches the firmware in `firmware/`. Pin numbers in brackets are physical Pico header pins.

## Card A (driver)

| Function | Pico 2 W pin |
|---|---|
| UART TX | GP0 (1) → Card B GP1 |
| UART RX | GP1 (2) ← Card B GP0 |
| GND | pin 3, common with Card B |
| TEST button | GP26 to GND (internal pull-up) |
| PAGE button | GP27 to GND (internal pull-up) |
| Power | VSYS (39) and GND (38), see Power below |

### Card A outputs

Outputs idle HIGH (3.3 V) and pull LOW one at a time. A 220–470 Ω series resistor on each output is optional but kind to the Pico.

| Output | GPIO |
|---|---|
| O1 | GP3 |
| O2 | GP4 |
| O3 | GP5 |
| O4 | GP6 |
| O5 | GP7 |
| O6 | GP8 |
| O7 | GP9 |
| O8 | GP10 |
| O9 | GP11 |
| O10 | GP12 |
| O11 | GP13 |
| O12 | GP14 |
| O13 | GP15 |
| O14 | GP16 |
| O15 | GP18 |
| O16 | GP19 |
| O17 | GP20 |
| O18 | GP21 |
| O19 | GP22 |

O19 is a spare.

## Card B (checker)

| Function | Pico 2 W pin |
|---|---|
| UART TX | GP0 (1) → Card A GP1 |
| UART RX | GP1 (2) ← Card A GP0 |
| GND | pin 3 to Card A pin 3, and OLED GND (38) |
| OLED D0 / SCK | GP2 (4) |
| OLED D1 / MOSI | GP3 (5) |
| OLED CS | GP17 (22) |
| OLED DC | GP20 (26) |
| OLED VCC | 3V3 OUT (36) |
| OLED RES | not wired |
| Language switch (optional) | GP28 (34) to GND, normally open |
| Power | VSYS (39) and GND (38), see Power below |

### Card B inputs

All inputs use the Pico's internal pull-ups, so a LOW means the signal really travelled through the harness.

| Input | GPIO |
|---|---|
| I1 | GP4 |
| I2 | GP5 |
| I3 | GP6 |
| I4 | GP7 |
| I5 | GP8 |
| I6 | GP9 |
| I7 | GP10 |
| I8 | GP11 |
| I9 | GP12 |
| I10 | GP13 |
| I11 | GP14 |
| I12 | GP15 |
| I13 | GP16 |
| I14 | GP18 |
| I15 | GP19 |
| I16 | GP21 |
| I17 | GP22 |
| I18 | GP26 |
| I19 | GP27 |

I19 is a spare.

## Example netlist

This is the 18-circuit harness the tester was first built for: a 19-pin controller-side connector, a Molex 9-pin and two 6-pin sensor connectors (called Sensor A and Sensor B here). Circuit N is always driven on Card A output N and read on Card B input N, so the fixture does the routing. Change the `CIRCUITS` table in `firmware/card_b/main.py` to match your own harness.

| Circuit | Card A output | Controller pin | Signal | Far end | Card B input |
|---|---|---|---|---|---|
| C01 | O1 (GP3) | 6 | IG | Molex 9-pin pin 3 | I1 (GP4) |
| C02 | O2 (GP4) | 2 | VC | Molex 9-pin pin 6 | I2 (GP5) |
| C03 | O3 (GP5) | 15 | MSW | Molex 9-pin pin 9 | I3 (GP6) |
| C04 | O4 (GP6) | 13 | ECUB | Molex 9-pin pin 2 | I4 (GP7) |
| C05 | O5 (GP7) | 1 | LIN | Molex 9-pin pin 4 | I5 (GP8) |
| C06 | O6 (GP8) | 4 | +B | Molex 9-pin pin 7 | I6 (GP9) |
| C07 | O7 (GP9) | 12 | GND | Molex 9-pin pin 8 | I7 (GP10) |
| C08 | O8 (GP10) | 19 | SA- | Sensor A (SNA) 6-pin pin 1 | I8 (GP11) |
| C09 | O9 (GP11) | 11 | SA+ | Sensor A (SNA) 6-pin pin 2 | I9 (GP12) |
| C10 | O10 (GP12) | 7 | VCA | Sensor A (SNA) 6-pin pin 4 | I10 (GP13) |
| C11 | O11 (GP13) | 16 | SAS | Sensor A (SNA) 6-pin pin 5 | I11 (GP14) |
| C12 | O12 (GP14) | 17 | E1 | Sensor A (SNA) 6-pin pin 6 | I12 (GP15) |
| C13 | O13 (GP15) | 18 | SB- | Sensor B (SNB) 6-pin pin 1 | I13 (GP16) |
| C14 | O14 (GP16) | 10 | SB+ | Sensor B (SNB) 6-pin pin 2 | I14 (GP18) |
| C15 | O15 (GP18) | 3 | VCB | Sensor B (SNB) 6-pin pin 4 | I15 (GP19) |
| C16 | O16 (GP19) | 8 | SBS | Sensor B (SNB) 6-pin pin 5 | I16 (GP21) |
| C17 | O17 (GP20) | 9 | E2 | Sensor B (SNB) 6-pin pin 6 | I17 (GP22) |
| C18 | O18 (GP21) | 5 | ECUE | Molex 9-pin pin 1 | I18 (GP26) |

Controller pin 14, Sensor A pin 3, Sensor B pin 3 and Molex pin 5 are not tested in this example.

## Power

| From | To | Note |
|---|---|---|
| USB-C 5 V supply | TP4056 USB-C input | Charges the battery |
| TP4056 B+ | Battery + (red) | Check polarity with a meter first |
| TP4056 B- | Battery - (black) | |
| TP4056 OUT+ | Diode D1, then Card A VSYS (39) | 1N5819 or SS14 recommended |
| TP4056 OUT+ | Diode D2, then Card B VSYS (39) | 1N5819 or SS14 recommended |
| TP4056 OUT- | Card A GND (38) and Card B GND (38) | Common ground |

- Put the load on OUT+ and OUT-, not on B+ and B-, so the charger's battery protection stays in the circuit.
- The diodes stop USB plugged into a Pico from pushing power back into the charger. They drop about 0.3 V, which VSYS doesn't mind.
- Never connect the battery to VBUS (40) or to a 3V3 pin.

## Safety

Test unpowered harnesses only. Nothing on the harness may be connected to a vehicle, machine or bench supply while it's on the tester.
