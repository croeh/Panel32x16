#!/usr/bin/env python3
"""
MCP23017 Dual-Expander Steuerung & Monitor für Raspberry Pi
============================================================

PORT-ZUORDNUNG AM MCP23017:
- PORT A (GPA0 .. GPA7, Pin 0 .. 7) = INPUT  (Eingänge, Ground-aktiv: LOW = "set", HIGH = "not set")
- PORT B (GPB0 .. GPB7, Pin 0 .. 7) = OUTPUT (Ausgänge, aktiv = HIGH / 1, inaktiv = LOW / 0)

Funktionsübersicht:
- Pin-Zählung: Alle Pins starten bei 0 (Pin 0 bis Pin 7).
- I2C-Bus-Scan: Beim Programmstart wird der konfigurierte I2C-Bus (0x03..0x77)
  gescannt und alle gefundenen Adressen werden übersichtlich aufgelistet.
- Dual-Expander-Unterstützung: Unterstützt Expander 1 (z. B. 0x27) und optional
  einen zweiten Expander (z. B. 0x20). Bei beiden ist PORT A = INPUT (mit Pull-ups &
  Interrupt) und PORT B = OUTPUT (initial auf LOW).
- Interrupt-Verarbeitung: Bei Signaländerung an PORT A (INPUT) wird der Status
  aller 8 Input-Pins (0..7) inklusive Funktionsbeschreibung ausgegeben.
- Pin-Funktionsnamen: Für jeden Pin (0..7) an PORT A (INPUT) und PORT B (OUTPUT)
  – getrennt für Expander 1 und Expander 2 – lässt sich in der Konfiguration eine
  Funktion (z. B. "Uhr start", "Timeout") hinterlegen.

Betriebsmodi (Kommandozeilen-Argumente):
- Standardmodus (ohne Parameter):
  Schaltet die OUTPUT-Ports (PORT B, Pin 0..7) nacheinander durch; jeder Output
  ist für genau 1 Sekunde aktiv (HIGH) und geht danach auf LOW.
- Einzelner Ausgang (-out <Pin>, optional --expander <1|2>):
  Aktiviert gezielt nur den angegebenen OUTPUT-Port (PORT B, Pin 0..7).
- Nur Eingänge lesen (--input-only / -in):
  Liest/überwacht ausschließlich die INPUT-Ports (PORT A), ohne OUTPUT-Ports
  (PORT B) zu setzen oder durchzuschalten.
- Input steuert Output (--mirror / -m):
  Wenn ein INPUT-Port (PORT A, Pin n) aktiv wird ("set" / LOW), wird der
  zugehörige OUTPUT-Port (PORT B, Pin n) auf HIGH gesetzt (bei "not set" / HIGH
  wieder auf LOW).

Beenden & Aufräumen:
- Mit Strg+C werden alle OUTPUT-Ports (PORT B) auf LOW gesetzt sowie GPIO und
  I2C-Bus sauber freigegeben.
"""

import argparse
import threading
import time
from smbus2 import SMBus
import RPi.GPIO as GPIO

# --- Konfiguration: I2C & Interrupt ---
I2C_BUS = 1					 # I2C Bus 1
EXPANDER_1_ADDRESS = 0x27	   # Adresse Expander 1
EXPANDER_2_ADDRESS = None	   # Optional: Adresse Expander 2 (z. B. 0x20) oder None

INT_PIN_EXPANDER_1 = 17		 # BCM GPIO-Pin am Pi für INTA von Expander 1
INT_PIN_EXPANDER_2 = None	   # Optional: eigener BCM GPIO-Pin für Expander 2 (None = geteilt/Polling)
BOUNCE_TIME_MS = 100			# Entprellzeit in ms für GPIO-Interrupts

# --- Register-Adressen des MCP23017 (IOCON.BANK = 0) ---
# PORT A = INPUT | PORT B = OUTPUT
IODIRA = 0x00   # PORT A (INPUT) Richtung: 0xFF = alle Pins als Eingang
IODIRB = 0x01   # PORT B (OUTPUT) Richtung: 0x00 = alle Pins als Ausgang
GPINTENA = 0x04 # PORT A (INPUT) Interrupt-on-Change aktivieren
INTCONA = 0x08  # PORT A (INPUT) Interrupt Control: 0x00 = Vergleich mit vorherigem Wert
GPPUA = 0x0C	# PORT A (INPUT) Pull-up Widerstände: 0xFF = aktiv
GPIOA = 0x12	# PORT A (INPUT) aktueller Pin-Zustand
INTFA = 0x0E	# PORT A (INPUT) Interrupt Flag Register
INTCAPA = 0x10  # PORT A (INPUT) gespeicherter Zustand beim Interrupt
OLATB = 0x15	# PORT B (OUTPUT) Output Latch Register (Ausgangszustand)

# --- Konfiguration: Funktionsnamen pro Pin (Pin 0 bis Pin 7) ---
# PORT A = INPUT (Eingänge) | PORT B = OUTPUT (Ausgänge)
PIN_FUNCTIONS = {
	1: {
		"name": "Expander 1",
		"PORT_A_INPUT": {
			0: "Input 0",
			1: "Input 1",
			2: "Input 2",
			3: "Input 3",
			4: "Input 4",
			5: "Input 5",
			6: "Input 6",
			7: "Input 7",
		},
		"PORT_B_OUTPUT": {
			0: "Output 0",
			1: "Output 1",
			2: "Output 2",
			3: "Output 3",
			4: "Output 4",
			5: "Output 5",
			6: "Output 6",
			7: "Output 7",
		},
	},
	2: {
		"name": "Expander 2",
		"PORT_A_INPUT": {
			0: "Exp2 Input 0",
			1: "Exp2 Input 1",
			2: "Exp2 Input 2",
			3: "Exp2 Input 3",
			4: "Exp2 Input 4",
			5: "Exp2 Input 5",
			6: "Exp2 Input 6",
			7: "Exp2 Input 7",
		},
		"PORT_B_OUTPUT": {
			0: "Exp2 Output 0",
			1: "Exp2 Output 1",
			2: "Exp2 Output 2",
			3: "Exp2 Output 3",
			4: "Exp2 Output 4",
			5: "Exp2 Output 5",
			6: "Exp2 Output 6",
			7: "Exp2 Output 7",
		},
	},
}

# Laufzeit-Zustände
bus = None
active_expanders = {}	   # {expander_id: address}
port_b_output_states = {}   # {expander_id: int (0x00..0xFF)} -> PORT B (OUTPUT)
last_port_a_input_states = {} # {expander_id: int (0x00..0xFF)} -> PORT A (INPUT)
state_lock = threading.Lock()
mirror_mode = False


def scan_i2c_bus(i2c_bus_num):
	"""Scannt den I2C-Bus von 0x03 bis 0x77 und gibt gefundene Adressen aus."""
	found = []
	with SMBus(i2c_bus_num) as scan_bus:
		for addr in range(0x03, 0x78):
			try:
				scan_bus.read_byte(addr)
				found.append(addr)
			except OSError:
				pass

	print(f"=== I2C-Scan auf Bus {i2c_bus_num} ===")
	if found:
		adress_liste = ", ".join(f"0x{a:02X}" for a in found)
		print(f"Erkannte I2C-Adressen ({len(found)}): {adress_liste}")
	else:
		print("Keine I2C-Geräte erkannt.")
	print("=================================")
	return found


def write_port_b_output(exp_id, new_state):
	"""Schreibt den 8-Bit-Zustand von PORT B (OUTPUT) auf den angegebenen Expander."""
	addr = active_expanders[exp_id]
	port_b_output_states[exp_id] = new_state & 0xFF
	bus.write_byte_data(addr, OLATB, port_b_output_states[exp_id])


def set_output_pin(exp_id, pin, active, reason="Status"):
	"""Setzt einen einzelnen PORT B OUTPUT-Pin (0..7) auf HIGH (active=True) oder LOW (active=False)."""
	if exp_id not in active_expanders:
		return
	if not (0 <= pin <= 7):
		raise ValueError(f"Ungültiger Pin {pin}. Erlaubt sind Pin 0 bis Pin 7.")

	mask = 1 << pin
	func_desc = PIN_FUNCTIONS[exp_id]["PORT_B_OUTPUT"].get(pin, f"Pin {pin}")
	exp_name = PIN_FUNCTIONS[exp_id]["name"]

	with state_lock:
		current = port_b_output_states[exp_id]
		if active:
			updated = current | mask
			status_str = "HIGH (aktiv)"
		else:
			updated = current & ~mask
			status_str = "LOW (inaktiv)"

		if updated != current:
			write_port_b_output(exp_id, updated)
			print(f"[{reason}] {exp_name} | PORT B OUTPUT GPB{pin} ({func_desc}) -> {status_str}")


def clear_all_outputs():
	"""Setzt alle PORT B OUTPUT-Ports aller aktiven Expander auf LOW (0x00)."""
	with state_lock:
		for exp_id in list(active_expanders.keys()):
			try:
				write_port_b_output(exp_id, 0x00)
			except Exception as exc:
				print(f"Warnung beim Zurücksetzen von PORT B (OUTPUT) an {PIN_FUNCTIONS[exp_id]['name']}: {exc}")


def format_all_inputs(exp_id, port_a_val):
	"""Formatiert den Status aller 8 PORT A INPUT-Pins (0..7) mit Funktionsbeschreibung."""
	parts = []
	for pin in range(8):
		# Ground active: LOW (0) = "set", HIGH (1) = "not set"
		is_set = not bool(port_a_val & (1 << pin))
		state_text = "set" if is_set else "not set"
		func_name = PIN_FUNCTIONS[exp_id]["PORT_A_INPUT"].get(pin, f"Pin {pin}")
		parts.append(f"GPA{pin} [INPUT: {func_name}]: {state_text}")
	return " | ".join(parts)


def process_expander_interrupt(exp_id):
	"""Liest Interrupt-Flags und PORT A (INPUT)-Zustand eines Expanders und verarbeitet Änderungen."""
	if exp_id not in active_expanders:
		return

	addr = active_expanders[exp_id]
	exp_name = PIN_FUNCTIONS[exp_id]["name"]

	with state_lock:
		int_flags = bus.read_byte_data(addr, INTFA)
		# Lesen von INTCAPA löscht den Interrupt am MCP23017; aktueller Wert über GPIOA
		_ = bus.read_byte_data(addr, INTCAPA)
		current_a = bus.read_byte_data(addr, GPIOA)

		if int_flags == 0 and current_a == last_port_a_input_states.get(exp_id, current_a):
			return

		changed_mask = int_flags if int_flags != 0 else (current_a ^ last_port_a_input_states.get(exp_id, current_a))
		last_port_a_input_states[exp_id] = current_a

		print(f"\n--- Signaländerung an {exp_name} (0x{addr:02X}) | PORT A (INPUT) ---")
		print(f"Geänderte Input-Pins (Hex): 0x{changed_mask:02X}, PORT A Rohwert (Hex): 0x{current_a:02X}")
		print(format_all_inputs(exp_id, current_a))

		for pin in range(8):
			bit_mask = 1 << pin
			is_set = not bool(current_a & bit_mask)
			in_func_name = PIN_FUNCTIONS[exp_id]["PORT_A_INPUT"].get(pin, f"Pin {pin}")

			if changed_mask & bit_mask:
				state_str = "set" if is_set else "not set"
				print(f"  -> PORT A INPUT GPA{pin} ({in_func_name}) getoggelt: {state_str}")

			if mirror_mode:
				out_func_name = PIN_FUNCTIONS[exp_id]["PORT_B_OUTPUT"].get(pin, f"Pin {pin}")
				if is_set:
					new_b = port_b_output_states[exp_id] | bit_mask
					if new_b != port_b_output_states[exp_id]:
						write_port_b_output(exp_id, new_b)
						print(f"  -> [Mirror] INPUT GPA{pin} ({in_func_name}) 'set' => OUTPUT GPB{pin} ({out_func_name}) HIGH")
				else:
					new_b = port_b_output_states[exp_id] & ~bit_mask
					if new_b != port_b_output_states[exp_id]:
						write_port_b_output(exp_id, new_b)
						print(f"  -> [Mirror] INPUT GPA{pin} ({in_func_name}) 'not set' => OUTPUT GPB{pin} ({out_func_name}) LOW")


def handle_gpio_interrupt(channel):
	"""Callback für Raspberry-Pi-Interrupt-Pin."""
	if channel == INT_PIN_EXPANDER_1:
		if INT_PIN_EXPANDER_2 is None:
			for exp_id in list(active_expanders.keys()):
				process_expander_interrupt(exp_id)
		else:
			process_expander_interrupt(1)
	elif channel == INT_PIN_EXPANDER_2:
		process_expander_interrupt(2)


def setup_mcp23017(exp_id, addr):
	"""Initialisiert einen MCP23017: PORT A = INPUT (Pull-up + Interrupt), PORT B = OUTPUT (LOW)."""
	# 1. PORT A als INPUT (0xFF)
	bus.write_byte_data(addr, IODIRA, 0xFF)
	# 2. Pull-ups für PORT A (INPUT) aktivieren (0xFF)
	bus.write_byte_data(addr, GPPUA, 0xFF)
	# 3. PORT B als OUTPUT (0x00)
	bus.write_byte_data(addr, IODIRB, 0x00)
	# 4. PORT B (OUTPUT) auf 0 (LOW) setzen
	port_b_output_states[exp_id] = 0x00
	bus.write_byte_data(addr, OLATB, 0x00)
	# 5. Interrupt-on-Change für PORT A (INPUT) aktivieren
	bus.write_byte_data(addr, INTCONA, 0x00)
	bus.write_byte_data(addr, GPINTENA, 0xFF)
	# 6. Puffer leeren & Anfangszustand von PORT A (INPUT) einlesen
	bus.read_byte_data(addr, INTFA)
	bus.read_byte_data(addr, INTCAPA)
	last_port_a_input_states[exp_id] = bus.read_byte_data(addr, GPIOA)

	exp_name = PIN_FUNCTIONS[exp_id]["name"]
	print(f"{exp_name} (0x{addr:02X}) initialisiert: PORT A = INPUT, PORT B = OUTPUT.")
	print(f"  Startzustand PORT A (INPUT): {format_all_inputs(exp_id, last_port_a_input_states[exp_id])}")


def parse_args():
	"""Parst die Kommandozeilenargumente."""
	parser = argparse.ArgumentParser(
		description="MCP23017 Steuerung & Input-Monitor (PORT A = INPUT, PORT B = OUTPUT, Pin-Zählung ab 0)."
	)
	parser.add_argument(
		"-out",
		"--out",
		type=int,
		choices=range(0, 8),
		metavar="PIN",
		help="Aktiviert gezielt nur den angegebenen PORT B OUTPUT-Pin (0 bis 7).",
	)
	parser.add_argument(
		"-in",
		"--input-only",
		action="store_true",
		help="Liest nur die PORT A INPUT-Ports ohne PORT B OUTPUT-Ports zu schalten.",
	)
	parser.add_argument(
		"-m",
		"--mirror",
		action="store_true",
		help="PORT A INPUT-Pin n (0..7) steuert direkt PORT B OUTPUT-Pin n (0..7) (LOW/'set' -> HIGH).",
	)
	parser.add_argument(
		"--expander",
		type=int,
		choices=[1, 2],
		default=1,
		help="Ziel-Expander (1 oder 2) für '-out' (Standard: 1).",
	)
	return parser.parse_args()


def main():
	global bus, mirror_mode

	args = parse_args()
	mirror_mode = args.mirror

	# 1. I2C-Bus scannen und erkannte Adressen auflisten
	detected_addrs = scan_i2c_bus(I2C_BUS)

	bus = SMBus(I2C_BUS)
	GPIO.setmode(GPIO.BCM)
	# Zu Beginn einmal aufräumen, falls dieser Prozess bereits Kanäle gesetzt hatte
	GPIO.cleanup()
	GPIO.setmode(GPIO.BCM)
	gpio_ready = False

	try:
		# 2. Aktive Expander bestimmen und initialisieren
		if EXPANDER_1_ADDRESS is not None:
			if EXPANDER_1_ADDRESS in detected_addrs:
				active_expanders[1] = EXPANDER_1_ADDRESS
				setup_mcp23017(1, EXPANDER_1_ADDRESS)
			else:
				print(f"Warnung: Expander 1 (0x{EXPANDER_1_ADDRESS:02X}) nicht auf dem I2C-Bus gefunden.")

		if EXPANDER_2_ADDRESS is not None:
			if EXPANDER_2_ADDRESS in detected_addrs:
				active_expanders[2] = EXPANDER_2_ADDRESS
				setup_mcp23017(2, EXPANDER_2_ADDRESS)
			else:
				print(f"Warnung: Expander 2 (0x{EXPANDER_2_ADDRESS:02X}) nicht auf dem I2C-Bus gefunden.")

		if not active_expanders:
			raise RuntimeError("Keiner der konfigurierten MCP23017-Expander wurde gefunden.")

		# 3. Interrupt-Pins am Raspberry Pi einrichten
		int_pins_registered = set()
		for pin in (INT_PIN_EXPANDER_1, INT_PIN_EXPANDER_2):
			if pin is not None and pin not in int_pins_registered:
				GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
				gpio_ready = True
				GPIO.add_event_detect(
					pin,
					GPIO.FALLING,
					callback=handle_gpio_interrupt,
					bouncetime=BOUNCE_TIME_MS,
				)
				int_pins_registered.add(pin)

		# 4. Betriebsmodus starten
		print("\nProgramm läuft. Mit Strg+C beenden.")

		if args.out is not None:
			if args.expander not in active_expanders:
				raise ValueError(f"Expander {args.expander} ist nicht aktiv/verfügbar.")
			set_output_pin(args.expander, args.out, True, reason="CLI -out")
			while True:
				if INT_PIN_EXPANDER_2 is None and 2 in active_expanders:
					process_expander_interrupt(2)
				time.sleep(0.2)

		elif args.input_only:
			print("Modus: Nur PORT A (INPUT) lesen (--input-only).")
			while True:
				for exp_id in list(active_expanders.keys()):
					process_expander_interrupt(exp_id)
				time.sleep(0.1)

		elif args.mirror:
			print("Modus: PORT A (INPUT) steuert PORT B (OUTPUT) (--mirror).")
			while True:
				for exp_id in list(active_expanders.keys()):
					process_expander_interrupt(exp_id)
				time.sleep(0.1)

		else:
			print("Modus: Durchlaufendes Schalten von PORT B (OUTPUT) (je 1 Sekunde aktiv).")
			while True:
				for exp_id in list(active_expanders.keys()):
					for pin in range(8):
						set_output_pin(exp_id, pin, True, reason="Sequenz")
						time.sleep(1.0)
						set_output_pin(exp_id, pin, False, reason="Sequenz")

	except KeyboardInterrupt:
		print("\nSkript wird beendet (Strg+C)...")
	except Exception as exc:
		print(f"\nUnerwarteter Fehler / Absturz abgefangen: {exc}")
		print(f"\n!!! alles anderen Hauptporzesse (Bedienpanel.py) müssen beendet werden")
	finally:
		clear_all_outputs()
		if gpio_ready:
			try:
				GPIO.cleanup()
			except Exception as cleanup_exc:
				print(f"Warnung bei GPIO.cleanup(): {cleanup_exc}")
		if bus is not None:
			try:
				bus.close()
			except Exception as bus_exc:
				print(f"Warnung beim Schließen des I2C-Bus: {bus_exc}")
		print("Alle PORT B (OUTPUT)-Ausgänge auf LOW gesetzt und Ressourcen freigegeben.")

if __name__ == "__main__":
	main()
