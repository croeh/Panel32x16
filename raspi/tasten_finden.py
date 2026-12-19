#!/usr/bin/env python3
"""
tasten_finden.py - Taster und Taster-LEDs an den MCP23017-Expandern identifizieren.

Verkabelung: Port A = Taster-Eingänge (gegen GND, interne Pull-ups), Port B = LED-Ausgänge.
Das Skript fragt nacheinander nach jedem Taster ("Drücke: ..."), erkennt Expander und Bit,
sucht danach die zugehörige LED und speichert alles in tasten.json (neben diesem Skript).
Bedienpult1.py liest diese Datei - nach einer Umverdrahtung einfach erneut ausführen.

Aufruf (Bedienpult1.py darf nicht laufen, RESET also in den Schlafzustand):
    python3 ~/tasten_finden.py
"""

import json
import os
import select
import sys
import time

from smbus2 import SMBus

I2C_BUS = 1
SCAN_ADDRESSES = range(0x20, 0x28)       # mögliche MCP23017-Adressen
IODIRA, IODIRB, GPPUA, GPIOA, OLATB = 0x00, 0x01, 0x0C, 0x12, 0x15
POLL_SEC = 0.02
DEBOUNCE_SEC = 0.05
PRESS_TIMEOUT_SEC = 7.0                  # kein Druck erkannt -> weiter zum nächsten Taster
TIMEOUT = "timeout"
OUTFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tasten.json")

# Reihenfolge der Abfrage: (Schlüssel in tasten.json, Text für den Bediener)
BUTTONS = [
	("clock_run",  "Spielzeit START/TIMEOUT"),
	("pen1_1",     "Strafzeit links (Team 1) - Taster 1"),
	("pen1_2",     "Strafzeit links (Team 1) - Taster 2"),
	("pen2_1",     "Strafzeit rechts (Team 2) - Taster 1"),
	("pen2_2",     "Strafzeit rechts (Team 2) - Taster 2"),
	("shot_reset", "Shot Clock RESET"),
	("shot_run",   "Shot Clock RUN/PAUSE"),
]


def bedienpult_running() -> bool:
	for pid in filter(str.isdigit, os.listdir("/proc")):
		try:
			with open(f"/proc/{pid}/cmdline", "rb") as f:
				if b"Bedienpult1.py" in f.read():
					return True
		except OSError:
			pass
	return False


def stdin_line_ready() -> bool:
	return bool(select.select([sys.stdin], [], [], 0)[0])


class Expanders:
	def __init__(self):
		self.bus = SMBus(I2C_BUS)
		self.addrs = []
		for addr in SCAN_ADDRESSES:
			try:
				self.bus.read_byte_data(addr, GPIOA)
				self.addrs.append(addr)
			except OSError:
				pass
		self.led_state = {a: 0 for a in self.addrs}
		self.active_low = False
		for a in self.addrs:
			self.bus.write_byte_data(a, IODIRA, 0xFF)   # Port A Eingänge
			self.bus.write_byte_data(a, GPPUA, 0xFF)    # Pull-ups
			self.bus.write_byte_data(a, IODIRB, 0x00)   # Port B Ausgänge
		self.all_leds_off()

	def read_all(self) -> dict:
		return {a: self.bus.read_byte_data(a, GPIOA) for a in self.addrs}

	def write_leds(self, addr, value):
		self.led_state[addr] = value & 0xFF
		out = (~value & 0xFF) if self.active_low else value
		self.bus.write_byte_data(addr, OLATB, out)

	def all_leds_off(self):
		for a in self.addrs:
			self.write_leds(a, 0x00)

	def led_only(self, addr, bit):
		self.all_leds_off()
		self.write_leds(addr, 1 << bit)

	def wait_press(self, timeout=None):
		"""Wartet auf genau einen gedrückten Taster. Rückgabe (addr, bit), None bei Enter
		oder TIMEOUT, wenn innerhalb von timeout Sekunden nichts erkannt wurde."""
		deadline = time.monotonic() + timeout if timeout else None
		stuck_reported = False
		# erst warten, bis alles losgelassen ist
		while True:
			low = [(a, b) for a, v in self.read_all().items() for b in range(8) if not v & (1 << b)]
			if not low:
				break
			if not stuck_reported:
				print(f"   Eingang dauerhaft LOW: {fmt_list(low)} - warte, bis er losgelassen ist ...")
				stuck_reported = True
			if stdin_line_ready():
				sys.stdin.readline()
				return None
			if deadline and time.monotonic() >= deadline:
				return TIMEOUT
			time.sleep(POLL_SEC)
		while True:
			if deadline and time.monotonic() >= deadline:
				return TIMEOUT
			if stdin_line_ready():
				sys.stdin.readline()
				return None
			states = self.read_all()
			pressed = [(a, b) for a, v in states.items() for b in range(8) if not v & (1 << b)]
			if pressed:
				time.sleep(DEBOUNCE_SEC)
				states = self.read_all()
				pressed = [(a, b) for a, v in states.items() for b in range(8) if not v & (1 << b)]
				if len(pressed) == 1:
					hit = pressed[0]
					while not (self.read_all()[hit[0]] >> hit[1]) & 1:
						time.sleep(POLL_SEC)                  # warten bis losgelassen
					time.sleep(DEBOUNCE_SEC)
					return hit
				if len(pressed) > 1:
					print(f"   Mehrere Eingänge gleichzeitig LOW: {fmt_list(pressed)} - bitte nur einen Taster drücken.")
					while any(v != 0xFF for v in self.read_all().values()):
						time.sleep(POLL_SEC)
			time.sleep(POLL_SEC)


def fmt(addr, bit, port="A"):
	return f"0x{addr:02X}/{port}{bit}"


def fmt_list(items):
	return ", ".join(fmt(a, b) for a, b in items)


def ask(prompt, choices):
	while True:
		answer = input(prompt).strip().lower()
		if answer in choices:
			return answer
		print(f"   Bitte eine von: {'/'.join(choices)}")


def find_led(exp: Expanders, name, addr, bit, used_leds):
	"""Probiert zuerst das gleiche Bit auf Port B, danach die übrigen freien Ausgänge."""
	candidates = [(addr, bit)]
	candidates += [(addr, b) for b in range(8) if b != bit]
	candidates += [(a, b) for a in exp.addrs if a != addr for b in range(8)]
	for led_addr, led_bit in candidates:
		if (led_addr, led_bit) in used_leds:
			continue
		exp.led_only(led_addr, led_bit)
		answer = ask(f"   LED an {fmt(led_addr, led_bit, 'B')} eingeschaltet - leuchtet die LED von '{name}'? "
					 "(j = ja / n = nein, weiter / x = Taster hat keine LED): ", ("j", "n", "x"))
		exp.all_leds_off()
		if answer == "j":
			return led_addr, led_bit
		if answer == "x":
			return None
	print("   Keine passende LED gefunden.")
	return None


def main():
	if bedienpult_running():
		sys.exit("Bedienpult1.py läuft noch - bitte RESET in den Schlafzustand und erneut starten.")

	exp = Expanders()
	if not exp.addrs:
		sys.exit("Kein MCP23017 am I2C-Bus gefunden.")
	print("Gefundene Expander: " + ", ".join(f"0x{a:02X}" for a in exp.addrs))

	# LED-Polarität: alle Port-B-Ausgänge sind jetzt LOW
	answer = ask("\nAlle Port-B-Ausgänge sind jetzt LOW. Leuchten gerade die Taster-LEDs? (j/n): ", ("j", "n"))
	exp.active_low = answer == "j"
	exp.all_leds_off()
	print("LEDs leuchten bei " + ("LOW (active low)." if exp.active_low else "HIGH."))

	result = {"leds_active_low": exp.active_low, "buttons": {}}
	used_inputs, used_leds = {}, set()

	print("\nJetzt nacheinander die Taster drücken (kurz drücken, loslassen). "
		  f"Enter = überspringen, nach {PRESS_TIMEOUT_SEC:.0f} s ohne Druck geht es automatisch weiter.\n")
	not_found = []
	for key, name in BUTTONS:
		while True:
			print(f">> Drücke: {name}")
			hit = exp.wait_press(PRESS_TIMEOUT_SEC)
			if hit == TIMEOUT:
				print(f"   NICHT ERKANNT (kein Druck in {PRESS_TIMEOUT_SEC:.0f} s) - weiter.\n")
				not_found.append(name)
				break
			if hit is None:
				print("   übersprungen.\n")
				break
			if hit in used_inputs:
				print(f"   {fmt(*hit)} ist schon '{used_inputs[hit]}' - bitte den richtigen Taster drücken.")
				continue
			addr, bit = hit
			print(f"   erkannt: Expander 0x{addr:02X}, Eingang A{bit}")
			used_inputs[hit] = name
			led = find_led(exp, name, addr, bit, used_leds)
			entry = {"addr": f"0x{addr:02X}", "bit": bit}
			if led:
				used_leds.add(led)
				entry["led_addr"], entry["led_bit"] = f"0x{led[0]:02X}", led[1]
				print(f"   LED: {fmt(*led, 'B')}\n")
			else:
				print("   ohne LED.\n")
			result["buttons"][key] = entry
			break

	with open(OUTFILE, "w") as f:
		json.dump(result, f, indent=2)
		f.write("\n")
	print(f"Gespeichert: {OUTFILE}\n")
	for key, name in BUTTONS:
		e = result["buttons"].get(key)
		if e:
			led = f"LED {e['led_addr']}/B{e['led_bit']}" if "led_addr" in e else "keine LED"
			print(f"  {name:32s} Taster {e['addr']}/A{e['bit']}   {led}")
		else:
			print(f"  {name:32s} -- nicht belegt --")
	if not_found:
		print("\nNicht erkannt (Verdrahtung prüfen): " + ", ".join(not_found))

	# Kontrolle: jeder Druck schaltet die LED des Tasters um
	print("\nKontrolle: Taster drücken -> Name wird angezeigt und seine LED umgeschaltet. Enter = Ende.")
	by_input = {(int(e["addr"], 16), e["bit"]): (k, e) for k, e in result["buttons"].items()}
	names = dict(BUTTONS)
	while True:
		hit = exp.wait_press()
		if hit is None:
			break
		if hit not in by_input:
			print(f"   {fmt(*hit)}: nicht zugeordnet")
			continue
		key, e = by_input[hit]
		print(f"   {names[key]}")
		if "led_addr" in e:
			la = int(e["led_addr"], 16)
			exp.write_leds(la, exp.led_state[la] ^ (1 << e["led_bit"]))
	exp.all_leds_off()
	print("Fertig.")


if __name__ == "__main__":
	try:
		main()
	except KeyboardInterrupt:
		print("\nAbgebrochen - nichts gespeichert.")
