#!/usr/bin/env python3
"""
Bedienpult.py - Kanu-Polo Bedienpult Software (Raspberry Pi Zero)
Kernfunktionen: 
I2C-Port-Expander (MCP23017), 
Taster/LEDs, 
Flankenerkennung, 
Spiellogik
ILI9341 Display
"""

import math
import time
import datetime
import configparser
import json
import os
import signal
import subprocess
import sys
import threading
from smbus2 import SMBus
import RPi.GPIO as GPIO
from gpiozero import RotaryEncoder, Button
import argparse

# --- GPIO-Belegung (BCM) ---
LED_PANEL_OFF_PIN = 22       # Schalter gegen GND: LOW = alle WS2812 LEDs am Panel aus (interner Pull-up)
BACKLIGHT_PIN = 18           # ILI9341 Hintergrundbeleuchtung
BACKLIGHT_ACTIVE_LOW = False # False = HIGH schaltet das Backlight ein (wie in ili941_test.py)

# --- Drehgeber für die Spielphase (siehe incrementalgeber.py) ---
ENCODER_PIN_A = 14           # a/b getauscht (14, 15), damit Rechtsdrehen vorwärts zählt
ENCODER_PIN_B = 15
ENCODER_BUTTON_PIN = 13      # Taster im Drehregler (gegen GND, interner Pull-up): bestätigt Rückfragen

# --- Seitentausch der Toranzeige ---
#   "manual": in der Halbzeitpause im Auswahlfenster "Seiten wechseln"
#   "auto"  : ab der Halbzeitpause automatisch getauscht
SIDE_SWAP_MODE = "manual"

LOCKED_HINT_SEC = 2      # so lange steht der Hinweis, wenn der Drehregler bei laufender Uhr gedrückt wird
PANEL_HINT_SEC = 2       # Hinweis "Steuerung über das Bedienpanel startet" zu Beginn einer Halbzeit
PANEL_HINT_STEPS = 8     # Stufen des abnehmenden Balkens (ein Bild braucht auf dem Pi Zero rund 0,28 s)
SUMMARY_AFTER_SEC = 5    # Phase 1: so lange ohne Eingabe am Drehregler, dann erscheint "Spiel Einstellung"
START_MARQUEE_TEXT = "+++ {}: Spiel über das Bedienpult starten +++"   # {} = Halbzeit
MARQUEE_PX_PER_SEC = 60  # Laufschrift statt "Strafzeiten", bis die Uhr in der Halbzeit läuft
DIALOG_TIMEOUT_SEC = 10  # Auswahlfenster schließt nach dieser Zeit ohne Eingabe (nicht in der Pause)
HALF_END_MENU_SEC = 5    # so lange nach Ablauf einer Halbzeit (ohne Eingabe) erscheint das nächste Menü

# --- Taster am I/O-Expander (Port A = Taster, Port B = Taster-LEDs) ---
# Belegung kommt aus tasten.json (erzeugt von tasten_finden.py) - nach Umverdrahtung dort neu erkennen
BUTTON_MAP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tasten.json")
BUTTON_NAMES = {
	"clock_run":  "Spielzeit START/TIMEOUT",
	"pen1_1":     "Strafzeit links (Team 1) - Taster 1",
	"pen1_2":     "Strafzeit links (Team 1) - Taster 2",
	"pen2_1":     "Strafzeit rechts (Team 2) - Taster 1",
	"pen2_2":     "Strafzeit rechts (Team 2) - Taster 2",
	"shot_reset": "Shot Clock RESET",
	"shot_run":   "Shot Clock RUN/PAUSE",
}
PENALTY_SEC = 90                 # Dauer einer Strafzeit
PENALTY_MAX_SEC = 120            # höchster Wert beim Korrigieren einer Strafzeit
FAST_TURN_GAP_SEC = 0.12         # Rastungen dichter als das gelten als schnelles Drehen ...
FAST_TURN_AFTER = 5              # ... nach so vielen schnellen Rastungen ...
FAST_TURN_STEP = 3               # ... ändert jede Rastung eine Strafzeit um so viele Sekunden
PENALTY_CLEAR_HOLD_SEC = 1.0     # Strafzeit-Taster bei laufender Strafzeit so lange halten -> Strafzeit gelöscht
LED_BLINK_HALF_PERIOD_SEC = 0.5  # Taster-LEDs blinken mit 1 Hz
SHOT_RESET_FLASH_SEC = 0.3       # RESET-LED leuchtet kurz zur Bestätigung

# --- Drehregler-Taster halten: Menü (nur Phase 1) bzw. Herunterfahren (immer) ---
MENU_HOLD_SEC = 0.5              # so lange halten -> Einstellungsmenü
SHUTDOWN_COUNTDOWN_AFTER_SEC = 3.0  # ab hier Countdown auf dem Display; kürzere Drücke zählen als normaler Druck
SHUTDOWN_HOLD_SEC = 8.0          # 3 s + 5 s Countdown -> Pi fährt herunter (wie in watchdog.py)
# Erlaubt per sudo-Regel aus setup.sh (Schritt shutdown); Neustart des Pi nur per Stromreset
SHUTDOWN_CMD = ["sudo", "-n", "/usr/sbin/shutdown", "-h", "now"]

# --- Phasen-LEDs (sternförmig um den Drehgeber) an einem zweiten MCP23017 ---
PHASE_LED_EXPANDER_ADDR = 0x26  # Port B Bit 0..4 = Phase 1..5; fehlt der Expander, läuft alles ohne LEDs

# --- Spielzustand im RAM (/dev/shm = tmpfs): überlebt Neustart der Software, nicht des Pi ---
STATE_FILE = "/dev/shm/kanupolo_state.json"

# --- Einstellungsmenü (Phase 1): Schlüssel, Beschriftung, Auswahl, Standard, Einheit ---
SETTINGS = (
	("half_min", "Halbzeit", (2, 5, 7, 10), 10, "min"),
	("shot_sec", "Shot Clock", (30, 40, 50, 60), 60, "s"),
)
# Zuletzt gewählte Werte auf der SD-Karte: sie gelten auch nach Strom aus für die nächsten Spiele.
# Teamnamen gehören nicht dazu - jedes neue Spiel beginnt mit "Team 1" / "Team 2".
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Einstellungen.ini")
SETTINGS_SECTION = "Einstellungen"
MENU_TIMEOUT_SEC = 30            # Menü schließt nach dieser Zeit ohne Eingabe
EDIT_TIMEOUT_SEC = 120           # ebenso, während ein Name eingegeben wird

# --- Spielphasen ---
PHASE_PREP, PHASE_FIRST_HALF, PHASE_BREAK, PHASE_SECOND_HALF, PHASE_END = 1, 2, 3, 4, 5
PHASE_NAMES = {
	PHASE_PREP: "Vorbereitung",
	PHASE_FIRST_HALF: "1. Halbzeit",
	PHASE_BREAK: "Halbzeitpause",
	PHASE_SECOND_HALF: "2. Halbzeit",
	PHASE_END: "Spielende",
}
GAME_PHASES = (PHASE_FIRST_HALF, PHASE_SECOND_HALF)  # nur hier wirken Start/Stop, Tore, Timeout, Strafen

# luma.lcd imports für das ILI9341 Display
from luma.core.interface.serial import spi
from luma.core.render import canvas
from luma.lcd.device import ili9341
from PIL import ImageFont

from PIL import ImageFont
from scoreboard_udp import start_for_controller  #Es werden UDP daten an das Panel geschickt

from simulation import SimulationRunner
from teamnamen import Keyboard, LETTERS, NameEditor, NameStore, is_valid
from wlan import WlanManager          # WLAN im Hintergrund, verbindet gespeicherte Netze selbst
from general_setup import GeneralSetupMenu
from webanzeige import start_web      # Spielstand live im Browser



class MCP23017Controller:
	"""Steuert die I2C-Port-Expander (MCP23017) für Schalter, Taster und LEDs[cite: 5]."""
	# Register-Adressen des MCP23017 (Bank 0)[cite: 5]
	IODIRA = 0x00
	IODIRB = 0x01
	GPPUA  = 0x0C
	GPPUB  = 0x0D
	GPIOA  = 0x12
	GPIOB  = 0x13
	OLATA  = 0x14
	OLATB  = 0x15
	INTCONA = 0x08
	GPINTENA = 0x04
	INTFA  = 0x0E
	INTCAPA = 0x10

	def __init__(self, bus_id=1, addresses=[0x27]):
		self.bus_id = bus_id
		self.addresses = addresses
		self.bus = None
		self.initialize_bus()
		#i2cdetect -y 1 # I2C Bus abfragen

	def initialize_bus(self):
		"""Initialisiert den I2C-Bus und konfiguriert Port A (Eingänge mit Pull-ups) und Port B (Ausgänge)[cite: 5]."""
		try:
			self.bus = SMBus(self.bus_id)
			for addr in self.addresses:
				# Port A als Eingang konfigurieren (Schalter & Taster)[cite: 5]
				self.bus.write_byte_data(addr, self.IODIRA, 0xFF)
				# Interne Pull-up-Widerstände für Port A aktivieren (Taster schalten gegen GND)[cite: 5]
				self.bus.write_byte_data(addr, self.GPPUA, 0xFF)
				# Port B als Ausgang konfigurieren (Taster-LEDs)[cite: 5]
				self.bus.write_byte_data(addr, self.IODIRB, 0x00)
				# LEDs initial ausschalten
				self.bus.write_byte_data(addr, self.OLATB, 0x00)
			print("MCP23017 Port-Expander erfolgreich initialisiert.")
		except Exception as e:
			print(f"Fehler bei der I2C/MCP23017-Initialisierung: {e}")

	def read_port_a(self, device_index=0):
		"""Liest den Zustand aller Schalter/Taster an Port A[cite: 5]."""
		if not self.bus:
			return 0xFF  # Standard: HIGH (durch Pull-ups, da ungedrückt)
		try:
			return self.bus.read_byte_data(self.addresses[device_index], self.GPIOA)
		except Exception as e:
			print(f"Fehler beim Lesen von Port A: {e}")
			return 0xFF

	def write_port_b(self, value, device_index=0):
		"""Steuert die LEDs an Port B (Ausgang)[cite: 5]."""
		if not self.bus:
			return
		try:
			self.bus.write_byte_data(self.addresses[device_index], self.OLATB, value)
		except Exception as e:
			print(f"Fehler beim Schreiben auf Port B: {e}")


class ButtonPanel:
	"""Taster und Taster-LEDs laut tasten.json. poll() liefert die neu gedrückten Taster
	(fallende Flanke), set_leds() schaltet die LEDs (nur bei Änderung auf den Bus)."""

	def __init__(self, path=BUTTON_MAP_FILE):
		self.buttons = {}            # key -> (addr, bit)
		self.leds = {}               # key -> (addr, bit)
		self.active_low = False
		try:
			with open(path, encoding="utf-8") as f:
				data = json.load(f)
			self.active_low = bool(data.get("leds_active_low", False))
			for key, e in data.get("buttons", {}).items():
				self.buttons[key] = (int(e["addr"], 16), int(e["bit"]))
				if "led_addr" in e:
					self.leds[key] = (int(e["led_addr"], 16), int(e["led_bit"]))
		except FileNotFoundError:
			print(f"Hinweis: {path} fehlt - Taster ohne Funktion. Mit 'python3 tasten_finden.py' erkennen.")
		except (OSError, ValueError, KeyError) as e:
			print(f"Fehler in {path}: {e} - Taster ohne Funktion.")
		missing = [BUTTON_NAMES[k] for k in BUTTON_NAMES if k not in self.buttons]
		if self.buttons and missing:
			print("Hinweis: nicht belegte Taster: " + ", ".join(missing))
		addrs = sorted({a for a, _ in self.buttons.values()} | {a for a, _ in self.leds.values()}) or [0x27]
		self.mcp = MCP23017Controller(bus_id=1, addresses=addrs)
		self.index = {a: i for i, a in enumerate(addrs)}
		self.bus_ok = True           # False = Expander antwortet unplausibel (I2C-Bus gestört)
		self.last_fault_msg = 0.0
		self.last_reinit = 0.0
		self.down_since = {}         # key -> Zeitpunkt des Drückens (solange gedrückt)
		self.last_ports = self.read_ports() or {a: 0xFF for a in self.index}
		self.candidate = dict(self.last_ports)  # Entprellung: neuer Zustand muss zweimal gleich gelesen werden
		self.led_out = {}            # addr -> zuletzt geschriebener Port-B-Wert
		self.set_leds({})

	def read_ports(self):
		"""Port A aller Expander lesen. Plausibilitätsprüfung: IODIRA muss 0xFF sein (alles Eingänge).
		Liest der Bus Unsinn (z. B. SDA hängt auf LOW -> alles 0x00), wird None geliefert."""
		ports = {}
		try:
			for a, i in self.index.items():
				if self.mcp.bus.read_byte_data(a, MCP23017Controller.IODIRA) != 0xFF:
					raise OSError(f"0x{a:02X}: IODIRA unplausibel")
				# Nach einem Reset (Strom kurz weg) fehlen die Pull-ups: offene Eingänge sähen wie Tastendrücke aus
				if self.mcp.bus.read_byte_data(a, MCP23017Controller.GPPUA) != 0xFF:
					raise OSError(f"0x{a:02X}: Einstellungen verloren")
				ports[a] = self.mcp.bus.read_byte_data(a, MCP23017Controller.GPIOA)
		except Exception as e:
			self._fault(e)
			return None
		if not self.bus_ok:
			print("[IO] Expander antwortet wieder plausibel - Taster aktiv.")
			self.bus_ok = True
			self.led_out = {}        # LEDs neu schreiben
		return ports

	def _fault(self, err):
		now = time.monotonic()
		if self.bus_ok or now - self.last_fault_msg > 10:
			print(f"[IO] FEHLER Taster-Expander ({err}) - Taster gesperrt. I2C-Verkabelung/Stromversorgung prüfen.")
			self.last_fault_msg = now
		self.bus_ok = False
		self.down_since.clear()
		if now - self.last_reinit > 2:   # Expander alle 2 s neu konfigurieren (falls er einen Reset hatte)
			self.last_reinit = now
			try:
				for a in self.index:
					self.mcp.bus.write_byte_data(a, MCP23017Controller.IODIRA, 0xFF)
					self.mcp.bus.write_byte_data(a, MCP23017Controller.GPPUA, 0xFF)
					self.mcp.bus.write_byte_data(a, MCP23017Controller.IODIRB, 0x00)
			except Exception:
				pass

	def poll(self) -> set:
		"""Neu gedrückte Taster seit dem letzten Aufruf (Taster schalten gegen GND).
		Ein neuer Zustand zählt erst, wenn er zweimal hintereinander gleich gelesen wurde."""
		was_ok = self.bus_ok
		ports = self.read_ports()
		if ports is None:
			return set()
		if not was_ok:               # nach einer Störung neu beginnen, nichts davon ist ein Tastendruck
			self.last_ports = self.candidate = ports
			return set()
		if ports != self.candidate:
			self.candidate = ports
			return set()
		pressed = set()
		now = time.monotonic()
		for key, (addr, bit) in self.buttons.items():
			mask = 1 << bit
			if self.last_ports[addr] & mask and not ports[addr] & mask:
				pressed.add(key)
				self.down_since[key] = now
			elif ports[addr] & mask:
				self.down_since.pop(key, None)
		for addr, value in ports.items():
			if value != self.last_ports[addr]:
				print(f"[IO] 0x{addr:02X} Port A: {value:08b}")
		self.last_ports = ports
		return pressed

	def held_seconds(self, key) -> float:
		"""Wie lange der Taster schon gedrückt ist (0 = nicht gedrückt)."""
		start = self.down_since.get(key)
		return time.monotonic() - start if start is not None else 0.0

	def set_leds(self, states: dict):
		"""states: key -> True/False. Nicht genannte LEDs sind aus."""
		values = {a: 0 for a in self.index}
		for key, on in states.items():
			if on and key in self.leds:
				addr, bit = self.leds[key]
				values[addr] |= 1 << bit
		if not self.bus_ok:
			return
		for addr, value in values.items():
			out = (~value & 0xFF) if self.active_low else value
			if self.led_out.get(addr) != out:
				self.mcp.write_port_b(out, self.index[addr])
				self.led_out[addr] = out

	def off(self):
		self.set_leds({})


class PhaseLeds:
	"""5 Phasen-LEDs an Port B eines zweiten MCP23017 (Bit 0..4 = Phase 1..5).
	Ist der Expander nicht vorhanden, wird das einmal gemeldet und danach nichts mehr versucht."""

	def __init__(self, address=PHASE_LED_EXPANDER_ADDR, bus_id=1):
		self.address = address
		self.bus = None
		self._last = None
		try:
			bus = SMBus(bus_id)
			bus.write_byte_data(address, MCP23017Controller.IODIRB, 0x00)  # Port B = Ausgänge
			bus.write_byte_data(address, MCP23017Controller.OLATB, 0x00)   # alle LEDs aus
			self.bus = bus
			print(f"Phasen-LED-Expander 0x{address:02X} initialisiert.")
		except Exception as e:
			print(f"Hinweis: Phasen-LED-Expander 0x{address:02X} nicht gefunden – Phase nur auf dem Display ({e}).")

	def show(self, phase: int):
		"""Schaltet die LED der Phase ein (0 = alle aus). Schreibt nur bei Änderung."""
		if self.bus is None:
			return
		value = (1 << (phase - 1)) if 1 <= phase <= 5 else 0
		if value == self._last:
			return
		try:
			self.bus.write_byte_data(self.address, MCP23017Controller.OLATB, value)
			self._last = value
		except Exception as e:
			print(f"Fehler beim Schalten der Phasen-LEDs, LEDs deaktiviert: {e}")
			self.bus = None


class PhaseEncoder:
	"""Drehgeber mit Taster. Zählt Rastungen und Tastendrücke (gpiozero ruft aus eigenem Thread)."""

	def __init__(self):
		self.device = None
		self.button = None
		self._lock = threading.Lock()
		self._pending = 0      # noch nicht abgeholte Rastungen (+ rechts, - links)
		self._presses = 0      # noch nicht abgeholte kurze Tastendrücke
		self._press_start = None  # Zeitpunkt des Herunterdrückens (für langes Halten)
		self._consumed = False    # dieser Druck hat schon etwas ausgelöst (Menü) und zählt nicht mehr
		try:
			self.device = RotaryEncoder(ENCODER_PIN_A, ENCODER_PIN_B, bounce_time=0.005)
			self.device.when_rotated_clockwise = lambda: self._add(1)
			self.device.when_rotated_counter_clockwise = lambda: self._add(-1)
			print(f"Drehgeber an GPIO{ENCODER_PIN_A}/{ENCODER_PIN_B} initialisiert.")
		except Exception as e:
			print(f"Hinweis: Drehgeber konnte nicht initialisiert werden: {e}")
		try:
			self.button = Button(ENCODER_BUTTON_PIN, pull_up=True, bounce_time=0.05)
			self.button.when_pressed = self._down
			self.button.when_released = self._up
		except Exception as e:
			print(f"Hinweis: Drehregler-Taster (GPIO{ENCODER_BUTTON_PIN}) nicht verfügbar: {e}")

	def _add(self, step: int):
		with self._lock:
			self._pending += step

	def _down(self):
		with self._lock:
			self._press_start = time.monotonic()
			self._consumed = False

	def _up(self):
		"""Ein Druck zählt erst beim Loslassen - und nur, wenn er kurz war.
		So bestätigt langes Halten (Herunterfahren) nicht nebenbei eine Rückfrage."""
		with self._lock:
			if self._press_start is not None and not self._consumed and \
					time.monotonic() - self._press_start < SHUTDOWN_COUNTDOWN_AFTER_SEC:
				self._presses += 1
			self._press_start = None

	def consume(self):
		"""Den aktuellen Druck verbrauchen: Das Loslassen zählt dann nicht mehr als Tastendruck."""
		with self._lock:
			self._consumed = True

	def held_seconds(self) -> float:
		"""Wie lange der Taster gerade gehalten wird (0 = nicht gedrückt)."""
		with self._lock:
			start = self._press_start
		return time.monotonic() - start if start is not None else 0.0

	def take(self) -> tuple[int, bool]:
		"""Liefert (Rastungen seit dem letzten Aufruf, wurde gedrückt?)."""
		with self._lock:
			steps, self._pending = self._pending, 0
			pressed, self._presses = self._presses > 0, 0
		return steps, pressed

	def close(self):
		for dev in (self.device, self.button):
			if dev is not None:
				dev.close()
		self.device = self.button = None


class TimeCorrection:
	"""Menü "Zeiten korrigieren" (Timeout in einer Halbzeit): Spielzeit (Minuten und Sekunden getrennt),
	Shot Clock und die vier Strafzeiten, darunter die Knöpfe Abbrechen und Übernehmen. Geändert wird eine
	Kopie, erst "Übernehmen" schreibt sie zurück; "Abbrechen" und 30 s ohne Eingabe verwerfen sie.
	Die Shot Clock lässt sich bei jeder Restspielzeit einstellen, höchstens auf die Restspielzeit.
	Ändert sie sich, startet sie zusammen mit der Spielzeit."""

	ROWS = 5                          # sichtbare Zeilen, die Liste rollt mit
	APPLY, CANCEL = "Übernehmen", "Abbrechen"

	def __init__(self, controller):
		c = self.c = controller
		self.minutes, self.seconds = divmod(c.time_remaining, 60)
		self._shot = None if c.shot_off else c.shot_clock       # None = "--"
		self._shot_touched = False        # Shot Clock wurde von Hand verstellt
		left, right = (2, 1) if c.sides_swapped else (1, 2)     # wie auf dem Display: linkes Team zuerst
		self.penalties = {(t, s): c.penalty_remaining(t, s) for t in (left, right) for s in (1, 2)}
		self.values = ["min", "sec", "shot", *self.penalties]   # Zeilen mit einem Wert
		self.items = [*self.values, self.CANCEL, self.APPLY]    # die letzten beiden sind Knöpfe
		self.row = 0
		self.editing = False
		self.shot_started = False         # nach "Übernehmen": Shot Clock geändert, startet mit der Spielzeit
		self._start = self._state()
		self._last_input = time.monotonic()
		self._last_step = 0.0
		self._fast_run = 0

	def _state(self) -> tuple:
		return (self.total(), self.shot(), *self.penalties.values())

	@property
	def dirty(self) -> bool:
		return self._state() != self._start

	def total(self) -> int:
		return self.minutes * 60 + self.seconds

	def shot(self):
		"""Shot Clock passend zur eingestellten Spielzeit, None = "--"."""
		total, value = self.total(), self._shot
		if total == 0:
			return None
		if value is None:                 # aus: wieder an, sobald genug Spielzeit übrig ist
			return self.c.shot_clock_max if total > self.c.shot_clock_max else None
		if value == 0 and self._shot_touched and total <= self.c.shot_clock_max:
			return None                   # ganz heruntergedreht: "--" wie nach RESET
		return min(value, total)

	def _step_size(self, item) -> int:
		"""Strafzeiten: beim schnellen Drehen nach FAST_TURN_AFTER Rastungen in FAST_TURN_STEP-Sekunden-Schritten."""
		now = time.monotonic()
		self._fast_run = self._fast_run + 1 if now - self._last_step < FAST_TURN_GAP_SEC else 1
		self._last_step = now
		if isinstance(item, tuple) and self._fast_run > FAST_TURN_AFTER:
			return FAST_TURN_STEP
		return 1

	def _change(self, item, direction: int):
		step = self._step_size(item) * direction
		limit = self.c.game_duration_sec
		if item == "min":
			self.minutes = max(0, min(limit // 60, self.minutes + step))
			self.seconds = min(self.seconds, limit - self.minutes * 60)
		elif item == "sec":
			self.seconds = max(0, min(59, limit - self.minutes * 60, self.seconds + step))
		elif item == "shot":
			self._shot = max(0, min(self.c.shot_clock_max, self.total(), (self.shot() or 0) + step))
			self._shot_touched = True
		else:
			self.penalties[item] = max(0, min(PENALTY_MAX_SEC, self.penalties[item] + step))

	def update(self, steps: int, pressed: bool) -> str:
		"""Liefert "" (offen), APPLY oder CANCEL."""
		now = time.monotonic()
		if steps or pressed:
			self._last_input = now
		elif now - self._last_input > MENU_TIMEOUT_SEC:
			print("[LOG] Zeiten korrigieren: 30 s ohne Eingabe - nichts geändert.")
			return self.CANCEL
		item = self.items[self.row]
		if self.editing:
			for _ in range(abs(steps)):
				self._change(item, 1 if steps > 0 else -1)
			if pressed:
				self.editing = False
			return ""
		if steps:
			row = max(0, min(len(self.items) - 1, self.row + steps))
			if self.row < len(self.values) <= row and self.dirty:
				row = len(self.items) - 1     # von oben kommend: nach einer Änderung gleich "Übernehmen"
			self.row = row
			item = self.items[row]
		if not pressed:
			return ""
		if item == self.APPLY:
			self.apply()
			return self.APPLY
		if item == self.CANCEL:
			print("[LOG] Zeiten korrigieren abgebrochen - nichts geändert.")
			return self.CANCEL
		if item == "shot" and self.total() == 0:
			return ""                     # keine Spielzeit: nichts einzustellen
		self.editing = True
		self._fast_run = 0
		return ""

	def apply(self):
		c = self.c
		old = (c.time_remaining, c.shot_clock, c.shot_off)
		shot = self.shot()
		c.time_remaining = self.total()
		c.shot_off, c.shot_clock = shot is None, shot or 0
		if not shot:
			c.shot_running = False
		elif shot != self._start[1]:
			c.shot_running = self.shot_started = True   # zählt erst, wenn die Spielzeit läuft
		for (t, s), v in self.penalties.items():
			setattr(c, f"penalty_team{t}_{s}", v)
		pens = ", ".join(f"{c.team_name(t)}/{s} {v}s" for (t, s), v in self.penalties.items())
		print(f"[LOG] Zeiten korrigiert: Spielzeit {old[0]}s -> {c.time_remaining}s, Shot Clock "
			  f"{'--' if old[2] else old[1]} -> {'--' if c.shot_off else c.shot_clock}, Strafzeiten {pens}.")

	def _row(self, item):
		"""(Text, Wert, durchgestrichen?, Farbe, Wert mit Rahmen?)"""
		if item == "min":
			label, value = "Spielzeit Min.", f"{self.minutes:02d}"
		elif item == "sec":
			label, value = "Spielzeit Sek.", f"{self.seconds:02d}"
		elif item == "shot":
			label, value = "Shot Clock", "--" if self.shot() is None else f"{self.shot()} s"
		else:
			t, s = item
			v = self.penalties[item]
			label, value = f"{self.c.team_name(t)} Strafe {s}", f"{v} s" if v else "--"
		if self.editing and item == self.items[self.row]:
			value = f"< {value} >"
		return (label, value, False, GOOD, True)

	def view(self):
		first = max(0, min(self.row - self.ROWS // 2, len(self.values) - self.ROWS))
		rows = tuple(self._row(i) for i in self.values[first:first + self.ROWS])
		button = self.row - len(self.values) if self.row >= len(self.values) else None
		if self.editing:
			hint = "Drehen = ändern, Drücken = fertig"
		elif button is not None:
			hint = ("Änderungen verwerfen", "Änderungen übernehmen")[button]
		else:
			hint = f"Drehen = wählen, Drücken = OK   ({self.row + 1}/{len(self.values)})"
		return ("summary", "Zeiten korrigieren", rows, button, (self.CANCEL, self.APPLY), hint,
				self.row - first if button is None else None, self.editing)


class PhaseSelector:
	"""Wechselt die Spielphase über das Menü der Phase. Eine Rastung oder ein kurzer Druck öffnet es,
	Drehen wählt, Drücken bestätigt. Unten können zwei Knöpfe stehen (vorige / nächste Phase).
	In Phase 1 erscheint stattdessen die Übersicht "Spiel Einstellung" mit den Knöpfen Ändern und
	-> 1. Halbzeit und darüber der Zeile "General Setup" (z. B. WLAN), nach SUMMARY_AFTER_SEC auch von selbst.
	HALF_END_MENU_SEC nach Ablauf der 1. Halbzeit beginnt die Halbzeitpause, nach Ablauf der 2. Halbzeit
	öffnet ihr Menü - nur einmal und erst wieder, wenn die Uhr inzwischen gelaufen ist.
	Vor "Spiel abbrechen", "Spiel beenden" und "<- Einstellungen" im laufenden Spiel wird nachgefragt."""

	SWAP, CANCEL, RESET, CORRECT = "swap", "cancel", "reset", "correct"   # Aktionen neben den Phasennummern
	ASK_ABORT, ASK_END, ASK_SETUP, NO, SETUP = "ask_abort", "ask_end", "ask_setup", "no", "setup"

	def __init__(self, controller):
		self.c = controller
		self._known_phase = controller.phase
		self.title = ""
		self.options = []                # [(Text, Aktion)] des offenen Auswahlfensters, leer = zu
		self.buttons = 0                 # so viele Einträge am Ende von options sind Knöpfe
		self.question = ()               # Textzeilen einer Nachfrage mit Nein / Ja
		self._end_armed = False          # Uhr lief: nach ihrem Ablauf erscheint das nächste Menü
		self.index = 0
		self._last_input = 0.0
		self.summary = False             # True = Übersicht "Spiel Einstellung" wird gezeigt
		self.summary_button = SUMMARY_CHANGE   # darin gewählt: Zeile General Setup / Ändern / Übernehmen
		self.menu_requested = False      # True = "Ändern" gedrückt, Hauptschleife öffnet das Menü
		self.setup_requested = False     # True = "General Setup" gedrückt, Hauptschleife öffnet es
		self.setup_info = lambda: ""     # Wert der Zeile General Setup (WLAN-Status), setzt die Hauptschleife
		self.correction = None           # offenes Menü "Zeiten korrigieren"
		self.notice = False              # Auswahlfenster ist ein Hinweis mit OK
		self.notice_lines = ()
		self._idle_since = time.monotonic()   # letzte Eingabe (für SUMMARY_AFTER_SEC)
		self.back_to_panel = False       # True = Korrektur beendet, Hauptschleife zeigt den Bedienpanel-Hinweis
		self.blocked = False             # True = bedient, obwohl gesperrt (Uhr läuft)

	def show_summary(self, button: int = None):
		"""button: Vorauswahl (SUMMARY_SETUP = Zeile General Setup, SUMMARY_CHANGE, SUMMARY_APPLY), Standard "Ändern"."""
		self.summary, self.summary_button = True, SUMMARY_CHANGE if button is None else button

	def touch(self):
		"""Eingabe außerhalb des Auswahlfensters (Menü, Frage nach dem letzten Spiel): Wartezeit neu starten."""
		self._idle_since = time.monotonic()

	def close(self):
		"""Auswahlfenster und Zusammenfassung schließen, ohne etwas zu ändern."""
		self.summary = False
		self.options = []
		self.correction = None
		self.notice = False

	def _open(self, title: str, options: list, notice: bool = False, buttons: list = (), index: int = 0,
			  question: tuple = ()):
		"""notice = Hinweis, der mit OK quittiert werden muss (schließt nicht nach DIALOG_TIMEOUT_SEC)."""
		self.title, self.options, self.index, self.notice = title, [*options, *buttons], index, notice
		self.buttons, self.question = len(buttons), question
		self._last_input = time.monotonic()

	def _open_phase_dialog(self):
		c = self.c
		buttons, index = [], 0           # oben steht der harmlose Eintrag, er ist meist vorgewählt
		if c.phase == PHASE_FIRST_HALF:
			options = [("Zurück zum Spiel", self.CANCEL), ("Zeiten korrigieren", self.CORRECT)]
			if c.needs_reset_confirm():
				options.append(("Spiel abbrechen", self.ASK_ABORT))
				buttons = [("\u2190 Einstellungen", self.ASK_SETUP), ("\u2192 Halbzeitpause", PHASE_BREAK)]
			else:                        # vor dem Anpfiff geht nichts verloren: keine Nachfrage
				options.append(("\u2192 Halbzeitpause", PHASE_BREAK))
				buttons = [("\u2190 Einstellungen", self.SETUP), ("\u2192 1. Halbzeit", self.CANCEL)]
			if c.time_remaining == 0:    # abgelaufen: die Uhr startet nicht mehr
				index = len(options) + 1
		elif c.phase == PHASE_BREAK:
			options = [("Menü verlassen", self.CANCEL)]
			if SIDE_SWAP_MODE == "manual":
				options.append(("Seiten wechseln", self.SWAP))
			options.append(("Spiel abbrechen", self.ASK_ABORT))
			buttons = [("\u2190 1. Halbzeit", PHASE_FIRST_HALF), ("\u2192 2. Halbzeit", PHASE_SECOND_HALF)]
			# Seiten wechseln ist zuerst dran, danach geht es mit der 2. Halbzeit weiter
			swap_first = SIDE_SWAP_MODE == "manual" and not c.sides_swapped
			index = 1 if swap_first else len(options) + 1
		elif c.phase == PHASE_SECOND_HALF:
			options = [("Zurück zum Spiel", self.CANCEL), ("Zeiten korrigieren", self.CORRECT),
					   ("Spiel abbrechen", self.ASK_ABORT)]
			buttons = [("\u2190 Halbzeitpause", PHASE_BREAK), ("\u2192 Spiel beenden", self.ASK_END)]
			if c.time_remaining == 0:    # abgelaufen: die Uhr startet nicht mehr
				index = len(options) + 1
		else:
			options = [("Menü verlassen", self.CANCEL)]
			buttons = [("\u2190 2. Halbzeit", PHASE_SECOND_HALF), ("\u2192 Neues Spiel", PHASE_PREP)]
		self._open(PHASE_NAMES[c.phase], options, buttons=buttons, index=index)

	def _ask(self, title: str, question: tuple, action):
		"""Nachfrage mit den Knöpfen Nein (vorgewählt) und Ja."""
		self._open(title, [], buttons=[("Nein", self.NO), ("Ja", action)], question=question)

	@property
	def _stays_open(self) -> bool:
		"""Pausenmenü und das Menü nach Ablauf der 2. Halbzeit schließen nicht von selbst."""
		c = self.c
		return self.notice or (not self.question and (
			c.phase == PHASE_BREAK or (c.phase == PHASE_SECOND_HALF and c.time_remaining == 0)))

	def _half_end(self):
		"""Halbzeit abgelaufen und nichts offen: nach HALF_END_MENU_SEC ohne Eingabe weiter."""
		c = self.c
		if not self._end_armed or c.phase not in GAME_PHASES or c.time_remaining > 0 \
				or time.monotonic() - self._idle_since < HALF_END_MENU_SEC:
			return
		self._end_armed = False
		if c.phase == PHASE_FIRST_HALF:
			c.set_phase(PHASE_BREAK, "Halbzeit abgelaufen")   # update() öffnet das Pausenmenü
		else:
			self._open_phase_dialog()

	def _execute(self, action):
		c = self.c
		self.options = []
		if self.notice:
			self.back_to_panel = True               # Shot-Clock-Hinweis quittiert: zurück ins Spiel
		self.notice = False
		if action == self.SWAP:
			c.sides_swapped = not c.sides_swapped
			print(f"[LOG] Toranzeige {'getauscht' if c.sides_swapped else 'wieder normal'}.")
			self._open_phase_dialog()     # offen lassen, "-> 2. Halbzeit" ist als Nächstes dran
		elif action == self.CORRECT:
			self.correction = TimeCorrection(c)
		elif action == self.ASK_ABORT:
			self._ask("Spiel abbrechen", ("Spiel wirklich", "abbrechen?"), self.RESET)
		elif action == self.ASK_SETUP:   # wie abbrechen, aber mit den Teamnamen zurück in die Einstellungen
			self._ask("Einstellungen", ("Spiel wirklich", "abbrechen?"), self.SETUP)
		elif action == self.ASK_END:
			self._ask("Spiel beenden", ("Spiel wirklich", "beenden?"), PHASE_END)
		elif action == self.NO:
			self._open_phase_dialog()     # zurück in das Menü, aus dem gefragt wurde
		elif action == self.RESET:
			c.set_phase(PHASE_PREP, "Drehgeber, bestätigt")
		elif action == self.SETUP:
			c.set_phase(PHASE_PREP, "Drehgeber", keep_names=True)
			self.show_summary()
		elif action != self.CANCEL:
			c.set_phase(action, "Drehgeber")

	def update(self, steps: int, pressed: bool, enabled: bool):
		c = self.c
		if c.phase != self._known_phase:      # von außen geändert (Simulation, übernommenes Spiel)
			self.close()
		self.blocked = bool(steps or pressed) and not enabled
		busy = self.view() is not None        # ein Menü war offen: danach zählt die Wartezeit neu
		if c.is_running:
			self._end_armed = True
		if not enabled:
			self.close()
		elif self.summary:
			if steps:                         # links herum: General Setup, Ändern, Übernehmen
				self.summary_button = max(SUMMARY_SETUP, min(SUMMARY_APPLY, self.summary_button + steps))
			if pressed:
				self.summary = False
				if self.summary_button == SUMMARY_CHANGE:
					self.menu_requested = True
				elif self.summary_button == SUMMARY_SETUP:
					self.setup_requested = True
				else:
					c.set_phase(PHASE_FIRST_HALF, "Drehgeber, bestätigt")
		elif self.correction is not None:
			result = self.correction.update(steps, pressed)
			if result:
				started = self.correction.shot_started
				self.correction = None
				self.back_to_panel = not started        # sonst erst nach OK auf den Shot-Clock-Hinweis
				if started:
					self._open("Hinweis", [("OK", self.CANCEL)], notice=True)
					self.notice_lines = (f"Shot Clock geändert: {c.shot_clock} s", "Sie startet nach dem",
										 "Timeout automatisch", "mit der Spielzeit.")
		elif self.options:
			if steps or pressed:
				self._last_input = time.monotonic()
			elif not self._stays_open and time.monotonic() - self._last_input > DIALOG_TIMEOUT_SEC:
				if self.question and c.phase == PHASE_BREAK:
					self._open_phase_dialog()     # gilt als Nein, das Pausenmenü bleibt offen
				else:
					self.close()
			if steps:
				index = max(0, min(len(self.options) - 1, self.index + steps))
				first_button = len(self.options) - self.buttons
				if c.phase == PHASE_BREAK and self.index < first_button <= index:
					index = len(self.options) - 1     # von oben kommend: gleich "-> 2. Halbzeit"
				self.index = index
			if pressed:
				self._execute(self.options[self.index][1])
		elif steps or pressed:                # öffnet nur, wählt noch nichts aus
			if c.phase == PHASE_PREP:
				self.show_summary()
			else:
				self._open_phase_dialog()
		elif c.phase == PHASE_PREP and time.monotonic() - self._idle_since >= SUMMARY_AFTER_SEC:
			self.show_summary()                # Phase 1: nach 5 s ohne Eingabe von selbst
		else:
			self._half_end()
		entered = c.phase != self._known_phase
		if entered and c.phase == PHASE_BREAK and enabled:
			self._open_phase_dialog()          # die Pause beginnt immer mit ihrem Menü
		waiting = c.phase == PHASE_PREP or (c.phase in GAME_PHASES and c.time_remaining == 0)
		if steps or pressed or entered or not waiting or (busy and c.phase in GAME_PHASES):
			self._idle_since = time.monotonic()
		self._known_phase = c.phase

	def view(self):
		"""Inhalt für DisplayManager.render_menu, None = nichts offen."""
		if self.summary:
			return summary_view(self.c, self.summary_button, self.setup_info())
		if self.correction is not None:
			return self.correction.view()
		if self.options and self.notice:
			return ("notice", self.title, self.notice_lines, "OK")
		if self.options:
			hint = "Drehen = wählen, Drücken = OK"
			count = len(self.options) - self.buttons
			rows = tuple((text, "") for text, _a in self.options[:count])
			buttons = tuple(text for text, _a in self.options[count:])
			button = self.index - count if self.index >= count else None
			if self.question:
				return ("ask", self.title, self.question, button, buttons, hint)
			if self.c.phase == PHASE_BREAK:
				hint = f"Seiten gewechselt: {'JA' if self.c.sides_swapped else 'NEIN'}"
			return ("summary", self.title, rows, button, buttons, hint, self.index if button is None else None, False)
		return None


class ResumePrompt:
	"""Frage nach einem Neustart der Software: letztes Spiel übernehmen?
	Die Software startet immer in Phase 1. Gab es ein begonnenes, nicht beendetes Spiel, wird gefragt:
	Drehen wählt (links = JA, rechts = NEIN), Drücken bestätigt. Bis zur Antwort bleibt die
	Sicherung unangetastet - auch ein weiterer Neustart verliert nichts."""

	def __init__(self, controller):
		self.c = controller
		self.data = None      # gespeichertes Spiel, solange die Frage offen ist
		self.yes = True
		self.info = ""
		data = controller.read_state()
		if data is None:
			return
		saved = ScoreboardController()
		if saved.apply_state(data) and saved.needs_reset_confirm():
			self.data = data
			left, right = saved.score_team1, saved.score_team2
			if saved.sides_swapped:
				left, right = right, left
			clock = "" if saved.phase not in GAME_PHASES else \
				f", {saved.time_remaining // 60:02d}:{saved.time_remaining % 60:02d}"
			self.info = f"{PHASE_NAMES[saved.phase]}, Stand {left}:{right}{clock}"
			print(f"[LOG] Letztes Spiel gefunden ({self.info}). Übernehmen? Drehregler: drehen = wählen, drücken = OK.")

	@property
	def active(self) -> bool:
		return self.data is not None

	def update(self, steps: int, pressed: bool) -> bool:
		"""Liefert True, wenn die Frage gerade beantwortet wurde."""
		if steps:
			self.yes = steps < 0
		if not pressed:
			return False
		if self.yes:
			self.c.apply_state(self.data)
			print(f"[LOG] Letztes Spiel übernommen: {self.info} (Uhr steht).")
		else:
			print("[LOG] Letztes Spiel verworfen - neues Spiel in Phase 1.")
		self.data = None
		return True

	def prompt_lines(self):
		choice = "[ JA ]     nein" if self.yes else "  ja     [ NEIN ]"
		return ["Spiel übernehmen?", choice, self.info, "Drehen = wählen, Drücken = OK"]


class SettingsMenu:
	"""Einstellungsmenü in Phase 1, aufgebaut wie die Übersicht "Spiel Einstellung": Team links, Team rechts,
	Halbzeit, Shot Clock, darunter die Knöpfe Abbrechen und Übernehmen. Drehen wählt die Zeile, Drücken
	öffnet den Wert; dann ändert Drehen den Wert und Drücken übernimmt ihn, die Markierung geht zur
	nächsten Zeile. Geändert wird ein Entwurf: erst "Übernehmen" setzt ihn, "Abbrechen", Esc oder
	30 s ohne Eingabe verwerfen ihn. Unten angekommen ist "Übernehmen" markiert, wenn sich etwas
	geändert hat, sonst "Abbrechen".
	Teamnamen: Liste der bekannten Namen (TeamNamen.ini) oder neue Eingabe, per Drehregler oder
	USB-Tastatur. Auf der Tastatur gelten Pfeiltasten = drehen, Enter = drücken, Esc = zurück.
	Drücken auf einen Namen zeigt: Übernehmen / Umbenennen / Löschen / Zurück (Tastatur auch F2 / Entf)."""

	TEAM_KEYS = ("name1", "name2")
	KEYS = (*TEAM_KEYS, *(key for key, *_ in SETTINGS))   # Reihenfolge der Zeilen
	CANCEL_ROW, APPLY_ROW = len(KEYS), len(KEYS) + 1       # die beiden Knöpfe unten
	NEW_NAME = "Neu eingeben"
	USE, RENAME, DELETE, BACK = "Übernehmen", "Umbenennen", "Löschen", "Zurück"
	SIDES = {1: "Team links", 2: "Team rechts"}   # Team 1 spielt in der 1. Halbzeit links
	LIST_ROWS = 5                 # so viele Namen passen gleichzeitig auf das Display

	def __init__(self, controller, store=None, keyboard=None):
		self.c = controller
		self.store = store or NameStore()
		self.keyboard = keyboard or Keyboard()
		self.active = False
		self.row = 0
		self.choice = None        # Index des Werts bzw. Namens, solange er geändert wird
		self.names = []           # Auswahlliste der Teamnamen
		self.editor = None        # NameEditor, solange ein Name eingegeben wird
		self.actions = []         # Möglichkeiten für den gewählten Namen
		self.action = None        # Index darin, solange sie angezeigt werden
		self.renaming = None      # alter Name, solange er im Editor umbenannt wird
		self.closed_by = ""       # Grund des letzten Schließens
		self.draft = {}           # Werte, die gerade bearbeitet werden (erst "Übernehmen" setzt sie)
		self._last_input = 0.0

	@property
	def team(self) -> int:
		"""Team der gewählten Zeile (1/2), 0 = keine Team-Zeile."""
		return self.row + 1 if self.row < len(self.TEAM_KEYS) else 0

	@property
	def setting(self):
		"""SETTINGS-Eintrag der gewählten Zeile, None = keine Einstellungs-Zeile."""
		i = self.row - len(self.TEAM_KEYS)
		return SETTINGS[i] if 0 <= i < len(SETTINGS) else None

	@property
	def dirty(self) -> bool:
		return any(self.draft[k] != self.c.settings[k] for k in self.KEYS)

	@property
	def taken(self) -> str:
		"""Name des anderen Teams - für das gewählte Team gesperrt. Leer = Standardname, sperrt nichts."""
		return self.draft[self.TEAM_KEYS[2 - self.team]]

	def _next_row(self):
		"""Nach einer Änderung eine Zeile weiter; bei den Knöpfen den passenden wählen."""
		self.row += 1
		if self.row >= self.CANCEL_ROW:
			self.row = self.APPLY_ROW if self.dirty else self.CANCEL_ROW

	def _is_taken(self, index: int) -> bool:
		return index >= 2 and self.names[index] == self.taken   # 0 = Neu eingeben, 1 = Standardname

	def open(self):
		self.active, self.row, self.choice, self.editor = True, 0, None, None
		self.action = self.renaming = None
		self.draft = {k: self.c.settings[k] for k in self.KEYS}
		self._last_input = time.monotonic()
		self.keyboard.open()
		print(f"[LOG] Menü geöffnet (Tastatur {'angeschlossen' if self.keyboard.connected else 'nicht gefunden'}).")

	def close(self, reason: str):
		self.active, self.choice, self.editor = False, None, None
		self.closed_by = reason
		self.action = self.renaming = None
		self.keyboard.close()
		print(f"[LOG] Menü geschlossen ({reason}).")

	def update(self, steps: int, pressed: bool):
		keys = self.keyboard.read()
		now = time.monotonic()
		if steps or pressed or keys:
			self._last_input = now
		elif now - self._last_input > (EDIT_TIMEOUT_SEC if self.editor is not None else MENU_TIMEOUT_SEC):
			self.close("keine Eingabe")
			return
		if steps:
			self._turn(steps)
		if pressed:
			self._press()
		for key in keys:
			if not self.active:
				break
			self._key(key)

	@property
	def on_name(self) -> bool:
		"""In der Namensliste steht die Auswahl auf einem gespeicherten Namen."""
		return bool(self.active and self.team and self.editor is None and self.action is None
					and self.choice is not None and self.choice >= 2)

	def _open_actions(self, selected: str = ""):
		"""Möglichkeiten für den gewählten Namen. Gehört er dem anderen Team, fehlt "Übernehmen"."""
		self.actions = [self.USE, self.RENAME, self.DELETE, self.BACK]
		if self._is_taken(self.choice):
			self.actions.remove(self.USE)
		self.action = self.actions.index(selected) if selected else 0

	def _start_rename(self):
		old = self.names[self.choice]
		self.action, self.renaming = None, old
		# Trägt ein Team diesen Namen, darf er nicht zum Namen des anderen Teams werden
		taken = ""
		for key, other in (self.TEAM_KEYS, self.TEAM_KEYS[::-1]):
			if self.draft[key] == old:
				taken = self.draft[other]
		self.editor = NameEditor(old, taken)

	def _replace_name(self, old: str, new: str):
		"""Teams, die den alten Namen tragen, bekommen den neuen ("" = Standardname). Liste neu laden.
		Die Namensliste ändert sich sofort und dauerhaft - deshalb auch die schon gesetzten Namen anpassen."""
		for key in self.TEAM_KEYS:
			if self.draft[key] == old:
				self.draft[key] = new
			if self.c.settings[key] == old:
				self.c.change_setting(key, new)
		self._load_names()
		self.choice = self.names.index(new) if new in self.names else min(self.choice, len(self.names) - 1)

	def _load_names(self):
		self.names = [self.NEW_NAME, f"Team {self.team}"] + self.store.load()

	def _press_action(self):
		name, action = self.names[self.choice], self.actions[self.action]
		self.action = None
		if action == self.USE:
			self._set_name(name)
		elif action == self.RENAME:
			self._start_rename()
		elif action == self.DELETE:
			self.store.remove(name)
			self._replace_name(name, "")

	def _key(self, key: str):
		if self.editor is not None:
			self.editor.key(key)
			self._check_editor()
		elif self.action is not None and key == "ESC":
			self.action = None
		elif key in ("RENAME", "DELETE"):
			if self.on_name:
				if key == "RENAME":
					self._start_rename()
				else:
					self._open_actions(self.DELETE)   # Enter bestätigt
		elif key == "UP":
			self._turn(-1)
		elif key == "DOWN":
			self._turn(1)
		elif key == "ENTER":
			self._press()
		elif key == "ESC":
			if self.choice is None:
				self.close("Abbrechen")
			self.choice = None
		elif self.team and self.action is None and len(key) == 1 and key in LETTERS:
			self.editor = NameEditor(key, self.taken)   # auf einer Team-Zeile einfach lostippen

	def _turn(self, steps: int):
		if self.editor is not None:
			self.editor.turn(steps)
		elif self.action is not None:
			self.action = max(0, min(len(self.actions) - 1, self.action + steps))
		elif self.choice is None:
			row = max(0, min(self.APPLY_ROW, self.row + steps))
			if self.row < self.CANCEL_ROW <= row and self.dirty:
				row = self.APPLY_ROW        # von oben kommend: nach einer Änderung gleich "Übernehmen"
			self.row = row
		else:
			count = len(self.names) if self.team else len(self.setting[2])
			self.choice = max(0, min(count - 1, self.choice + steps))

	def _press(self):
		if self.editor is not None:
			self.editor.press()
			self._check_editor()
		elif self.action is not None:
			self._press_action()
		elif self.row == self.CANCEL_ROW:
			self.close("Abbrechen")
		elif self.row == self.APPLY_ROW:
			self._apply()
			self.close("Übernehmen")
		elif self.team:
			self._press_team()
		else:
			key, label, choices, _default, unit = self.setting
			if self.choice is None:
				self.choice = choices.index(self.draft[key])
			else:
				self.draft[key] = choices[self.choice]
				self.choice = None
				self._next_row()

	def _apply(self):
		"""Entwurf übernehmen: Zeiten kommen auf die SD-Karte, Namen nur in dieses Spiel."""
		for key in self.KEYS:
			if self.draft[key] != self.c.settings[key]:
				self.c.change_setting(key, self.draft[key])
		names = f"{self.c.team_name(1)} - {self.c.team_name(2)}"
		print("[LOG] Einstellungen übernommen: " + ", ".join(
			f"{label} {self.c.settings[key]} {unit}" for key, label, _c, _d, unit in SETTINGS) + f", {names}")

	def _press_team(self):
		if self.choice is None:
			self._load_names()
			current = self.draft[self.TEAM_KEYS[self.team - 1]]
			self.choice = self.names.index(current) if current in self.names[2:] else 0
		elif self.choice == 0:
			self.editor = NameEditor(taken=self.taken)
		elif self.choice == 1:
			self._set_name("")
		else:
			self._open_actions()

	def _check_editor(self):
		result = self.editor.result
		if result is None:
			return
		self.editor = None
		if self.renaming is not None:
			old, self.renaming = self.renaming, None
			if result and result != old:           # leer oder Abbruch: Name bleibt
				self.store.rename(old, result)
				self._replace_name(old, result)
			return
		if result is not False:
			if result:
				self.store.add(result)
			self._set_name(result)

	def _set_name(self, name: str):
		self.draft[self.TEAM_KEYS[self.team - 1]] = name
		self.choice = None
		self._next_row()

	def view(self):
		"""Inhalt für DisplayManager.render_menu, None = Menü zu."""
		if not self.active:
			return None
		if self.editor is not None:
			e = self.editor
			keyboard_hint = "Tastatur: tippen, Enter = fertig" if self.keyboard.connected else "keine Tastatur angeschlossen"
			title = f"{self.renaming} umbenennen" if self.renaming else f"Name für {self.SIDES[self.team]}"
			return ("edit", title, e.text, e.options()[e.index],
					"Drehen = Zeichen, Drücken = übernehmen",
					f"{e.taken} ist schon vergeben" if e.refused else keyboard_hint, e.refused)
		if self.action is not None:
			name = self.names[self.choice]
			hint = "Drehen = wählen, Drücken = OK"
			if self.USE not in self.actions:
				hint = f"{name} ist schon {self.SIDES[3 - self.team]}\n" + hint
			return ("list", name, tuple((a, "") for a in self.actions), self.action, False, hint)
		if self.team and self.choice is not None:
			first = max(0, min(self.choice - self.LIST_ROWS // 2, len(self.names) - self.LIST_ROWS))
			rows = tuple((self.names[i], "", self._is_taken(i))
						 for i in range(first, min(first + self.LIST_ROWS, len(self.names))))
			return ("list", f"{self.SIDES[self.team]} wählen", rows, self.choice - first, False,
					f"Drehen = wählen, Drücken = OK   ({self.choice + 1}/{len(self.names)})")
		editing = self.choice is not None
		rows = [(self.SIDES[t], self.draft[key] or f"Team {t}", False, GOOD if self.draft[key] else "red", True)
				for t, key in ((1, "name1"), (2, "name2"))]
		for i, (key, label, choices, _default, unit) in enumerate(SETTINGS, start=len(self.TEAM_KEYS)):
			value = f"{choices[self.choice] if editing and i == self.row else self.draft[key]} {unit}"
			rows.append((label, f"< {value} >" if editing and i == self.row else value, False, GOOD, True))
		button = self.row - self.CANCEL_ROW if self.row >= self.CANCEL_ROW else None
		hint = "Drehen = ändern, Drücken = übernehmen" if editing else (
			"Änderungen verwerfen" if self.row == self.CANCEL_ROW else
			"Änderungen übernehmen" if self.row == self.APPLY_ROW else "Drehen = wählen, Drücken = OK")
		return ("summary", "Einstellung ändern", tuple(rows), button, ("Abbrechen", "Übernehmen"), hint,
				self.row if button is None else None, editing)


GOOD = "#22dd44"   # Grün für eingestellte Werte (PIL-"green" ist auf dem Display zu dunkel)
ON_YELLOW = {GOOD: "#005a10", "red": "#c00000"}   # dieselben Farben, lesbar auf gelbem Grund


# Auswahl in der Übersicht, links herum: Zeile "General Setup", Knopf Ändern, Knopf -> 1. Halbzeit
SUMMARY_SETUP, SUMMARY_CHANGE, SUMMARY_APPLY = 0, 1, 2
SUMMARY_BUTTONS = ("Ändern", "\u2192 1. Halbzeit")
SUMMARY_HINTS = ("WLAN: {} - weitere Einstellungen", "Einstellung ändern", "weiter zur 1. Halbzeit")


def summary_view(controller, button: int, setup_info: str = ""):
	"""Übersicht "Spiel Einstellung" vor der 1. Halbzeit (siehe PhaseSelector.summary).
	Werte grün; ein Team ohne eigenen Namen ("Team 1" / "Team 2") rot, damit es auffällt.
	Ganz unten die Zeile "General Setup"; ist sie gewählt, steht der WLAN-Status im Hinweis."""
	c = controller
	rows = [(side, c.team_name(t), False, GOOD if (c.name1, c.name2)[t - 1] else "red")
			for side, t in (("Team links", 1), ("Team rechts", 2))]   # 1. Halbzeit: Seiten normal
	rows += [(label, f"{c.settings[key]} {unit}", False, GOOD) for key, label, _c, _d, unit in SETTINGS]
	rows.append(("General Setup", ""))
	on_setup = button == SUMMARY_SETUP
	return ("summary", "Spiel Einstellung", tuple(rows), None if on_setup else button - SUMMARY_CHANGE,
			SUMMARY_BUTTONS, SUMMARY_HINTS[button].format(setup_info), len(rows) - 1 if on_setup else None, False)


class ScoreboardController:
	"""Zentrale Logik-Klasse zur Verwaltung des Spiel- und Zeitstatus[cite: 12]."""

	def __init__(self):
		self.settings = {key: default for key, _l, _c, default, _u in SETTINGS}  # Werte aus dem Menü
		self.settings.update(name1="", name2="")   # Teamnamen, leer = "Team 1" / "Team 2"
		self.score_team1 = 0
		self.score_team2 = 0
		# Werte des aktuellen Spiels (bei "Spiel übernehmen" die des alten Spiels)
		self.game_duration_sec = self.settings["half_min"] * 60
		self.shot_clock_max = self.settings["shot_sec"]
		self.name1 = self.name2 = ""
		self.time_remaining = self.game_duration_sec
		self.is_running = False   # Countdown läuft; steht er in einer Halbzeit, ist Timeout (is_timeout)
		self.current_half = 1
		self.phase = PHASE_PREP   # Spielphase 1..5 (Drehgeber bzw. Simulation)
		self.sides_swapped = False  # Toranzeige getauscht (Seitenwechsel), siehe SIDE_SWAP_MODE
		self.half_clocks = {}       # verlassene Halbzeiten: Phase (Text) -> [Restzeit, Shot Clock, Shot Clock aus?]
		self.game_started = False   # Uhr lief in diesem Spiel schon einmal
		self.game_finished = False  # Phase 5 (Spielende) wurde erreicht
		self.leds_enabled = True  # False = Panel-LEDs aus (aktiv-Byte im UDP-Telegramm = 0)

		# Strafzeiten in Sekunden
		self.penalty_team1_1 = 0
		self.penalty_team1_2 = 0
		self.penalty_team2_1 = 0
		self.penalty_team2_2 = 0

		# Shot Clock (Display und Panel)
		self.shot_clock = self.shot_clock_max
		self.shot_off = False       # True = "--": RESET bei Restspielzeit <= shot_clock_max
		self.shot_running = False

		# Flag für Simulationsmodus
		self.simulation_active = False

		#Simulation des Spielablaufes 
		self.simulation_active = False
		self.time_scale = 1.0	  # >1 = Simulation läuft schneller
		self._tick_accum = 0.0
		# monotonic statt time(): Die Pi-Uhr springt, wenn sie nach dem Start per Netzwerk gestellt wird
		self.last_tick = time.monotonic()

	@property
	def is_timeout(self) -> bool:
		"""Timeout = Countdown steht in einer Halbzeit. Pause, Stopp und Timeout sind derselbe Zustand."""
		return self.phase in GAME_PHASES and not self.is_running

	@property
	def game_state_mode(self) -> int:
		"""Alter Name der Spielphase (Kompatibilität)."""
		return self.phase

	# --- Einstellungen aus dem Menü (im RAM, überstehen einen Neustart der Software) ---
	def load_settings(self, path: str = SETTINGS_FILE):
		"""Liest die zuletzt gewählten Werte. Fehlt die Datei oder ein Wert, gilt der Standard aus SETTINGS."""
		cfg = configparser.ConfigParser()
		try:
			cfg.read(path, encoding="utf-8-sig")
		except (configparser.Error, UnicodeDecodeError) as e:
			print(f"[LOG] {path} nicht lesbar ({e}) - Standardwerte.")
		for key, _label, choices, _default, _unit in SETTINGS:
			value = cfg.get(SETTINGS_SECTION, key, fallback="").strip()
			if value.isdigit() and int(value) in choices:
				self.settings[key] = int(value)
		self.apply_settings()
		self.reset_clocks()
		print("[LOG] Einstellungen: " + ", ".join(f"{l} {self.settings[k]} {u}" for k, l, _c, _d, u in SETTINGS)
			  + f", {self.team_name(1)} - {self.team_name(2)}")

	def team_name(self, team: int) -> str:
		return (self.name1 if team == 1 else self.name2) or f"Team {team}"

	def change_setting(self, key: str, value, path: str = SETTINGS_FILE):
		"""Neuer Wert gilt sofort. Zeiten kommen auf die SD-Karte, Teamnamen nur in dieses Spiel."""
		changed = self.settings.get(key) != value
		self.settings[key] = value
		if changed and key in {k for k, *_ in SETTINGS}:
			self._write_settings(path)
		self.apply_settings()
		self.reset_clocks()

	def apply_settings(self):
		self.game_duration_sec = self.settings["half_min"] * 60
		self.shot_clock_max = self.settings["shot_sec"]
		self.name1, self.name2 = self.settings["name1"], self.settings["name2"]

	def reset_clocks(self):
		self.time_remaining = self.game_duration_sec
		self.shot_clock = self.shot_clock_max
		self.shot_off = False

	def reset_game(self):
		"""Setzt Spielstand, Uhrzeit und Strafzeiten komplett zurück (= Phase 1)."""
		self.score_team1 = 0
		self.score_team2 = 0
		self.reset_clocks()
		self.is_running = False
		self.current_half = 1
		self.phase = PHASE_PREP
		self.sides_swapped = False
		self.half_clocks = {}
		self.game_started = False
		self.game_finished = False
		self.penalty_team1_1 = 0
		self.penalty_team1_2 = 0
		self.penalty_team2_1 = 0
		self.penalty_team2_2 = 0
		self.shot_running = False
		print("[LOG] Spielstand und Uhrzeit zurückgesetzt.")

	def set_phase(self, new_phase: int, source: str = "", keep_names: bool = False):
		"""Wechselt die Spielphase und führt die zugehörigen Aktionen aus.
		Einzige Stelle für Phasenwechsel - genutzt von Drehgeber, Reset-Taster und Simulation.
		  1 Vorbereitung : komplettes Zurücksetzen (keep_names: Teamnamen bleiben)
		  2 1. Halbzeit  : Uhr auf volle Halbzeitlänge (Tore bleiben); war die Halbzeit in diesem Spiel
		                   schon einmal dran, kommen ihre alte Restzeit und Shot Clock zurück (ebenso 4)
		  3 Pause        : Uhr gestoppt, Panel zeigt --:--, Seitentausch (SIDE_SWAP_MODE)
		  4 2. Halbzeit  : Uhr auf volle Halbzeitlänge, Strafzeiten laufen weiter
		  5 Spielende    : Uhr gestoppt, Zeit 00:00, Endstand"""
		new_phase = max(PHASE_PREP, min(PHASE_END, int(new_phase)))
		old_phase = self.phase
		if new_phase == PHASE_PREP:
			if not keep_names:
				self.settings.update(name1="", name2="")   # neues Spiel: wieder "Team 1" / "Team 2"
			self.apply_settings()   # neues Spiel: Werte aus dem Menü
			self.reset_game()
		else:
			if new_phase == old_phase:
				return
			if old_phase in GAME_PHASES:    # neues dict: state_dict() muss die Änderung erkennen
				self.half_clocks = {**self.half_clocks,
									str(old_phase): [self.time_remaining, self.shot_clock, self.shot_off]}
			self.phase = new_phase
			self.is_running = False
			self.shot_running = False
			if new_phase in (PHASE_FIRST_HALF, PHASE_SECOND_HALF):
				self.reset_clocks()
				if str(new_phase) in self.half_clocks:
					self.time_remaining, self.shot_clock, self.shot_off = self.half_clocks[str(new_phase)]
			self.game_finished = new_phase == PHASE_END
			if new_phase == PHASE_FIRST_HALF:
				self.current_half = 1
				self.sides_swapped = False      # 1. Halbzeit: Seiten normal
			elif new_phase == PHASE_SECOND_HALF:
				self.current_half = 2
			elif new_phase == PHASE_END:
				self.time_remaining = 0
			else:                           # Pause
				self.current_half = 1
			if SIDE_SWAP_MODE == "auto" and new_phase >= PHASE_BREAK:
				self.sides_swapped = True
		via = f" ({source})" if source else ""
		print(f"[LOG] Phase {old_phase} -> {new_phase}: {PHASE_NAMES[new_phase]}{via}")

	def needs_reset_confirm(self) -> bool:
		"""Rückfrage vor dem Zurücksetzen nur, wenn es etwas zu verlieren gibt.
		Nach Spielende (Phase 5 erreicht) gilt das Spiel als abgeschlossen: keine Rückfrage."""
		if self.game_finished:
			return False
		penalties = (self.penalty_team1_1, self.penalty_team1_2, self.penalty_team2_1, self.penalty_team2_2)
		return (self.score_team1, self.score_team2) != (0, 0) or self.game_started or any(penalties)

	# --- Spielzustand im RAM sichern / laden ---
	PERSIST_FIELDS = (
		"phase", "score_team1", "score_team2", "time_remaining", "current_half",
		"game_duration_sec", "sides_swapped", "game_started", "game_finished",
		"penalty_team1_1", "penalty_team1_2", "penalty_team2_1", "penalty_team2_2",
		"shot_clock", "shot_running", "shot_off", "shot_clock_max", "name1", "name2", "half_clocks",
	)

	def state_dict(self) -> dict:
		return {name: getattr(self, name) for name in self.PERSIST_FIELDS}

	def save_state(self, path: str = STATE_FILE):
		self._write_json(path, self.state_dict())

	def _write_settings(self, path: str):
		"""Schreibt atomar und mit fsync: Ein Stromausfall darf die Datei auf der SD-Karte nicht beschädigen."""
		tmp = f"{path}.tmp"
		try:
			with open(tmp, "w", encoding="utf-8") as f:
				f.write("; Bedienpult: zuletzt gewählte Einstellungen, gelten für die nächsten Spiele\n"
						f"[{SETTINGS_SECTION}]\n")
				for key, label, choices, _default, unit in SETTINGS:
					f.write(f"; {label} in {unit}: {', '.join(map(str, choices))}\n{key} = {self.settings[key]}\n")
				f.flush()
				os.fsync(f.fileno())
			os.replace(tmp, path)
		except OSError as e:
			print(f"Einstellungen konnten nicht gespeichert werden: {e}")

	@staticmethod
	def _write_json(path: str, data: dict):
		"""Schreibt atomar (erst Temp-Datei, dann umbenennen)."""
		tmp = f"{path}.tmp"
		try:
			with open(tmp, "w", encoding="utf-8") as f:
				json.dump(data, f)
			os.replace(tmp, path)
		except OSError as e:
			print(f"Fehler beim Speichern von {path}: {e}")

	@staticmethod
	def read_state(path: str = STATE_FILE):
		"""Liest einen gespeicherten Zustand, ohne ihn zu übernehmen. None = keiner vorhanden/lesbar."""
		try:
			with open(path, encoding="utf-8") as f:
				data = json.load(f)
			if not isinstance(data, dict):
				raise ValueError("unerwarteter Inhalt")
			return data
		except FileNotFoundError:
			return None
		except (OSError, ValueError) as e:
			print(f"{path} nicht lesbar, wird ignoriert: {e}")
			return None

	def apply_state(self, data: dict) -> bool:
		"""Übernimmt einen gelesenen Zustand. Der Countdown steht danach immer (Timeout)."""
		try:
			values = {name: type(getattr(self, name))(data[name]) for name in self.PERSIST_FIELDS if name in data}
		except (TypeError, ValueError) as e:
			print(f"Gespeicherter Spielzustand unbrauchbar, starte neu: {e}")
			return False
		for name, value in values.items():
			setattr(self, name, value)
		self.phase = max(PHASE_PREP, min(PHASE_END, self.phase))
		self.is_running = False
		return True

	def toggle_start_stop(self):
		"""Startet den Countdown bzw. hält ihn an (= Timeout)."""
		if not self.is_running and self.time_remaining <= 0:
			print("[LOG] Zeit ist abgelaufen (00:00) - weiter mit dem Drehregler.")
			return
		self.is_running = not self.is_running
		if self.is_running:
			self.game_started = True
		print("[LOG] Spielzeit läuft." if self.is_running else "[LOG] Timeout: Spielzeit angehalten.")

	def goal_team1(self):
		"""Erhöht den Torzähler für Mannschaft 1 (Max 99)[cite: 7, 8]."""
		if self.score_team1 < 99:
			self.score_team1 += 1
			print(f"[LOG] Tor Team 1! Neuer Stand: {self.score_team1}:{self.score_team2}")

	def goal_team2(self):
		"""Erhöht den Torzähler für Mannschaft 2 (Max 99)[cite: 7, 8]."""
		if self.score_team2 < 99:
			self.score_team2 += 1
			print(f"[LOG] Tor Team 2! Neuer Stand: {self.score_team1}:{self.score_team2}")

	def trigger_penalty_team1(self):
		"""Aktiviert eine Strafzeit für Team 1 (z. B. 90 Sekunden)."""
		duration = 90
		if self.penalty_team1_1 == 0:
			self.penalty_team1_1 = duration
		else:
			self.penalty_team1_2 = duration
		print(f"[LOG] Strafzeit für Team 1 aktiviert ({duration}s).")

	def trigger_penalty_team2(self):
		"""Aktiviert eine Strafzeit für Team 2 (z. B. 90 Sekunden)[cite: 3]."""
		duration = 90
		if self.penalty_team2_1 == 0:
			self.penalty_team2_1 = duration
		else:
			self.penalty_team2_2 = duration
		print(f"[LOG] Strafzeit für Team 2 aktiviert ({duration}s).")

	def penalty_remaining(self, team: int, slot: int) -> int:
		return getattr(self, f"penalty_team{team}_{slot}")

	def trigger_penalty(self, team: int, slot: int):
		"""Strafzeit an einem bestimmten Platz (Team 1/2, Taster 1/2) starten."""
		setattr(self, f"penalty_team{team}_{slot}", PENALTY_SEC)
		print(f"[LOG] Strafzeit Team {team}/{slot} aktiviert ({PENALTY_SEC}s).")

	def clear_penalty(self, team: int, slot: int):
		"""Laufende Strafzeit vorzeitig beenden (Taster 1 s halten)."""
		setattr(self, f"penalty_team{team}_{slot}", 0)
		print(f"[LOG] Strafzeit Team {team}/{slot} gelöscht.")

	@property
	def shot_ticking(self) -> bool:
		"""Shot Clock zählt gerade wirklich (RUN und Spielzeit läuft)."""
		return self.shot_running and self.is_running and self.shot_clock > 0 and not self.shot_off

	def shot_clock_reset(self):
		"""Auf den eingestellten Wert setzen. Ist höchstens noch so viel Spielzeit übrig, geht die Shot Clock aus ("--")."""
		if self.time_remaining <= self.shot_clock_max:
			self.shot_off = True
			self.shot_running = False
			self.shot_clock = 0
			print(f"[LOG] Shot Clock aus (--): nur noch {self.time_remaining}s Spielzeit.")
			return
		self.shot_clock = self.shot_clock_max
		print(f"[LOG] Shot Clock zurückgesetzt ({self.shot_clock_max}s).")

	def toggle_shot_clock(self):
		if self.shot_off:
			print("[LOG] Shot Clock ist aus (--) - ohne Funktion bis zur nächsten Halbzeit.")
			return
		if not self.shot_running and self.shot_clock == 0:
			print("[LOG] Shot Clock steht auf 0 - erst RESET.")
			return
		self.shot_running = not self.shot_running
		print(f"[LOG] Shot Clock {'RUN' if self.shot_running else 'PAUSE'}.")

	def update(self):
		"""Aktualisiert Spielzeit und Strafzeiten sekündlich im Hintergrund."""
		"""Aktualisiert Spielzeit und Strafzeiten sekündlich (skaliert mit time_scale)."""

		now = time.monotonic()
		self._tick_accum += (now - self.last_tick) * self.time_scale
		self.last_tick = now

		if self._tick_accum < 1.0:
			return

		int_delta = int(self._tick_accum)
		self._tick_accum -= int_delta

		if self.is_running:
			# Bei 00:00 steht der Countdown immer - sonst bliebe der Drehregler gesperrt
			self.time_remaining = max(0, self.time_remaining - int_delta)
			if self.time_remaining == 0:
				self.is_running = False
				print("[LOG] Spielzeit abgelaufen!")

			self.penalty_team1_1 = max(0, self.penalty_team1_1 - int_delta)
			self.penalty_team1_2 = max(0, self.penalty_team1_2 - int_delta)
			self.penalty_team2_1 = max(0, self.penalty_team2_1 - int_delta)
			self.penalty_team2_2 = max(0, self.penalty_team2_2 - int_delta)

			# Shot Clock läuft nur zusammen mit der Spielzeit
			if self.shot_running and self.shot_clock > 0:
				self.shot_clock = max(0, self.shot_clock - int_delta)
				if self.shot_clock == 0:
					self.shot_running = False
					print("[LOG] Shot Clock abgelaufen!")

class CachedFont(ImageFont.FreeTypeFont):
	"""Schrift, die sich fertig berechnete Texte merkt. Das Berechnen ist auf dem Pi Zero der teuerste Teil
	eines Bildes, und von Bild zu Bild ändern sich nur wenige Texte."""
	MAX_TEXTS = 200

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self._masks, self._lengths = {}, {}

	@classmethod
	def load(cls, name: str, size: int):
		"""Nur truetype() sucht die Datei auch in den Schriftordnern des Systems."""
		return cls(ImageFont.truetype(name, size).path, size)

	def _cached(self, cache: dict, func, args, kwargs):
		key = (args, tuple(sorted(kwargs.items())))
		if key not in cache:
			if len(cache) >= self.MAX_TEXTS:
				cache.pop(next(iter(cache)))        # ältesten Eintrag verwerfen
			cache[key] = func(*args, **kwargs)
		return cache[key]

	def getmask2(self, *args, **kwargs):
		return self._cached(self._masks, super().getmask2, args, kwargs)

	def getlength(self, *args, **kwargs):
		return self._cached(self._lengths, super().getlength, args, kwargs)


class DisplayManager:
	"""Verwaltet das Rendering auf dem ILI9341 TFT-Grafikdisplay via luma.lcd[cite: 5]."""

	def __init__(self):
		self.device = None
		try:
			self.serial = spi(port=0, device=0, gpio_DC=25, gpio_RST=27)
			self.device = ili9341(self.serial, width=320, height=240, rotate=0,
								  gpio_LIGHT=BACKLIGHT_PIN, active_low=BACKLIGHT_ACTIVE_LOW)
			self.device.backlight(True)

			try:
				self.font_small = CachedFont.load("DejaVuSans-Bold.ttf", 12)
				self.font_mid 	= CachedFont.load("DejaVuSans-Bold.ttf", 22)
				self.font_large	= CachedFont.load("DejaVuSans-Bold.ttf", 38)
				self.font_xlarge = CachedFont.load("DejaVuSans-Bold.ttf", 45)
				self.font_button = CachedFont.load("DejaVuSans-Bold.ttf", 19)   # Knöpfe, wenn font_mid zu breit ist
				self.font_narrow = CachedFont.load("DejaVuSans-Bold.ttf", 15)   # ... und wenn auch das nicht passt
			except Exception:
				self.font_small = self.font_mid = self.font_large = self.font_xlarge = ImageFont.load_default()
				self.font_button = self.font_narrow = self.font_mid

			print("ILI9341 Display erfolgreich initialisiert.")
		except Exception as e:
			print(f"Hinweis: Display konnte nicht initialisiert werden (evtl. Simulation): {e}")

	def shutdown(self):
		"""Schaltet Backlight und Display aus (Display OFF + Sleep In)."""
		if not self.device:
			return
		try:
			self.device.backlight(False)
			self.device.hide()			# ILI9341 DISPOFF (0x28)
			self.device.command(0x10)	# ILI9341 SLPIN - Controller in den Schlafmodus
			self.device.persist = True	# luma soll beim Beenden nichts mehr ans Display senden
			print("ILI9341 Display und Backlight ausgeschaltet.")
		except Exception as e:
			print(f"Fehler beim Ausschalten des Displays: {e}")

	@staticmethod
	def signature(controller: ScoreboardController, prompt=None, menu=None, marquee=None):
		"""Alles, was auf dem Display zu sehen ist. Nur wenn sich das ändert, wird neu gezeichnet.
		Eine Laufschrift ändert sich dauernd: dann wird gezeichnet, so schnell das Display kann."""
		c = controller
		scroll = (marquee, time.monotonic()) if marquee and not menu else None
		return (scroll, datetime.datetime.now().strftime("%H:%M"), c.time_remaining, c.phase, c.is_running, c.is_timeout,
				c.current_half, c.sides_swapped, c.score_team1, c.score_team2,
				c.penalty_team1_1, c.penalty_team1_2, c.penalty_team2_1, c.penalty_team2_2,
				c.name1, c.name2, c.shot_clock, c.shot_off, c.shot_ticking, tuple(prompt) if prompt else None, menu)

	def render_menu(self, menu):
		"""Menü, Namenseingabe Zusammenfassung und Auswahlfenster über das ganze Display.
		("list", Titel, Zeilen, gewählte Zeile oder None, wird geändert?, Hinweis) oder
		("summary", Titel, Zeilen, gewählter Button, Buttons, Hinweis[, gewählte Zeile, wird geändert?]) oder
		("ask", Titel, Textzeilen, gewählter Button, Buttons, Hinweis) - Nachfrage oder
		("edit", Titel, Text, gewähltes Zeichen, Hinweis, Hinweis, Fehler?) oder
		("textedit", Titel, Text, gewählte Auswahl, Zeichengruppe, Zähler, Hinweis, Hinweis, Fehler?) oder
		("hint", Titel, Zeilen, Balkenstufe 1..PANEL_HINT_STEPS) oder
		("qr", Zeilen des QR-Codes, Textzeilen rechts daneben) oder
		("notice", Titel, Zeilen, Button) - Hinweis, der mit dem Button quittiert wird.
		Eine Zeile ist (Text, Wert) oder (Text, Wert, durchgestrichen?[, Farbe des Werts[, Rahmen?]]).
		Mit Rahmen = änderbarer Wert: nur er ist gelb umrandet, gewählt gelb gefüllt, nicht die ganze Zeile."""
		with canvas(self.device) as draw:
			draw.rectangle((0, 0, 320, 240), fill="black")
			if menu[0] == "qr":
				_kind, code, lines = menu
				size = 236 // (len(code) + 8)              # 4 Felder weißer Rand ringsum sind vorgeschrieben
				side = size * (len(code) + 8)
				top = (240 - side) // 2
				draw.rectangle((0, top, side - 1, top + side - 1), fill="white")
				for y, row in enumerate(code):
					for x, dark in enumerate(row):
						if dark:
							left, up = (x + 4) * size, top + (y + 4) * size
							draw.rectangle((left, up, left + size - 1, up + size - 1), fill="black")
				for i, line in enumerate(lines):
					draw.text((side + 6, 20 + i * 24), line, fill="white" if i else "yellow", font=self.font_small)
				return
			draw.text((15, 8), menu[1], fill="yellow", font=self.font_mid)
			draw.line((10, 38, 310, 38), fill="gray")
			if menu[0] == "notice":
				_kind, _title, lines, button = menu
				wide = any(draw.textlength(line, font=self.font_mid) > 304 for line in lines)
				font = self.font_button if wide else self.font_mid
				for i, line in enumerate(lines):
					draw.text((160 - draw.textlength(line, font=font) / 2, 50 + i * 30), line, fill="white", font=font)
				draw.rectangle((86, 182, 234, 213), fill="yellow", outline="yellow", width=2)
				draw.text((160 - draw.textlength(button, font=self.font_mid) / 2, 184), button, fill="black", font=self.font_mid)
				return
			if menu[0] == "hint":
				_kind, _title, lines, level = menu
				for i, line in enumerate(lines):
					draw.text((160 - draw.textlength(line, font=self.font_mid) / 2, 75 + i * 34), line,
							  fill="white", font=self.font_mid)
				draw.rectangle((20, 170, 300, 194), outline="yellow", width=2)
				draw.rectangle((24, 174, 24 + 272 * level // PANEL_HINT_STEPS, 190), fill="yellow")
				return
			if menu[0] == "textedit":
				# Freier Text (WLAN): bis zu drei Zeilen, bei längerem Text die letzten drei
				_kind, _title, text, choice, group, counter, hint, hint2, error = menu
				font = self.font_mid
				lines, line = [], ""
				for ch in text + "_":
					if draw.textlength(line + ch, font=font) > 296:
						lines.append(line)
						line = ""
					line += ch
				lines.append(line)
				for i, part in enumerate(lines[-3:]):
					draw.text((12, 46 + i * 26), part, fill="yellow", font=font)
				draw.rectangle((8, 128, 312, 166), outline="yellow", width=2)
				draw.text((18, 134), group, fill="white", font=font)
				draw.text((26 + draw.textlength(group, font=font), 141), counter, fill="gray", font=self.font_small)
				value = f"< {choice} >"
				draw.text((302 - draw.textlength(value, font=font), 134), value, fill="yellow", font=font)
				draw.text((15, 190), hint, fill="white", font=self.font_small)
				draw.text((15, 212), hint2, fill="red" if error else "white", font=self.font_small)
				return
			if menu[0] == "edit":
				_kind, _title, text, char, hint, hint2, error = menu
				draw.text((18, 55), text + "_", fill="yellow", font=self.font_xlarge)
				draw.rectangle((8, 125, 312, 163), outline="yellow", width=2)
				draw.text((18, 130), "Zeichen", fill="white", font=self.font_mid)
				value = f"< {char} >"
				draw.text((302 - draw.textlength(value, font=self.font_mid), 130), value, fill="yellow", font=self.font_mid)
				draw.text((15, 190), hint, fill="white", font=self.font_small)
				draw.text((15, 212), hint2, fill="red" if error else "white", font=self.font_small)
				return
			_kind, _title, rows, selected, editing, hint = menu[:6]   # "summary" kann zwei Werte mehr haben
			if menu[0] == "ask":
				for i, line in enumerate(rows):
					draw.text((160 - draw.textlength(line, font=self.font_mid) / 2, 75 + i * 34), line,
							  fill="white", font=self.font_mid)
				rows = ()
			if menu[0] in ("summary", "ask"):
				# zwei Buttons nebeneinander, Breite nach Textlänge (304 px Platz, 8 px Abstand)
				for font in (self.font_mid, self.font_button, self.font_narrow):   # zu eng: kleinere Schrift
					widths = [draw.textlength(t, font=font) for t in editing]
					if (296 - sum(widths)) / len(editing) >= 12:
						break
				spare = (296 - sum(widths)) / len(editing)
				x = 8
				for i, text in enumerate(editing):
					w, on = widths[i] + spare, i == selected
					draw.rectangle((x, 182, x + w, 213), fill="yellow" if on else "black", outline="yellow", width=2)
					top, bottom = draw.textbbox((0, 0), text, font=font)[1::2]
					draw.text((x + (w - widths[i]) / 2, 197 - (top + bottom) / 2), text,   # mittig im Knopf
							  fill="black" if on else "yellow", font=font)
					x += w + 8
				selected, editing = (menu[6], menu[7]) if len(menu) > 6 else (None, False)
			pitch = 27 if menu[0] == "summary" and len(rows) > 4 else 34   # über den Knöpfen ist nur Platz für 4 x 34
			for i, (label, value, *extra) in enumerate(rows):
				struck = extra[:1]                   # Zeile durchgestrichen?
				y = 45 + i * pitch
				active = i == selected
				boxed = len(extra) > 2 and extra[2]
				value_w = draw.textlength(value, font=self.font_mid)
				if boxed:
					draw.rectangle((294 - value_w, y - 2, 312, y + min(29, pitch - 4)),
								   fill="yellow" if active else "black", outline="yellow", width=2)
				elif active:
					draw.rectangle((8, y - 2, 312, y + min(29, pitch - 4)), fill="black" if editing else "yellow", outline="yellow", width=2)
				color = "white" if not active else ("yellow" if editing else "black")
				value_color = extra[1] if len(extra) > 1 and not active else color
				if boxed:
					color = "white"
					value_color = ON_YELLOW.get(extra[1], "black") if active else extra[1]
				if any(struck):
					color = "black" if active else "gray"
				room = 302 - value_w - (16 if value else 0) - 18     # Text darf den Wert nicht überdecken
				if draw.textlength(label, font=self.font_mid) > room:
					while label and draw.textlength(label + "\u2026", font=self.font_mid) > room:
						label = label[:-1]
					label += "\u2026"
				draw.text((18, y), label, fill=color, font=self.font_mid)
				if any(struck):
					draw.line((14, y + 14, 22 + draw.textlength(label, font=self.font_mid), y + 14), fill=color, width=3)
				draw.text((302 - value_w, y), value, fill=value_color, font=self.font_mid)
			lines = hint.split("\n")
			for i, line in enumerate(lines):
				draw.text((15, 219 - 18 * (len(lines) - 1 - i)), line, fill="white", font=self.font_small)

	def render(self, controller: ScoreboardController, prompt=None, menu=None, marquee=None):
		"""Zeichnet die Darstellung auf das Display. prompt: Textzeilen einer Rückfrage (Kasten in der Mitte).
		marquee: Laufschrift an der Stelle der Überschrift "Strafzeiten"."""
		if not self.device:
			return
		if menu:
			self.render_menu(menu)
			return

		now_str = datetime.datetime.now().strftime("%H:%M")
		minutes = controller.time_remaining // 60
		seconds = controller.time_remaining % 60
		if controller.phase in (PHASE_PREP, PHASE_BREAK):
			time_str = "--:--"  # wie auf dem Panel
		else:
			time_str = f"{minutes:02d}:{seconds:02d}"


		if controller.is_timeout:
			status_str = "TIMEOUT"
		elif controller.is_running:
			status_str = "LÄUFT"
		else:
			status_str = ""  # Phase 1, 3, 5: keine Spielzeit

		with canvas(self.device) as draw:
			draw.rectangle((0, 0, 320, 240), fill="black")

			# Halbzeit, Status mit Spielphase, Uhrzeit
			line1 = f"Halbzeit {controller.current_half} | Status: Phase {controller.phase} {status_str} | {now_str}"
			draw.text((10, 10), line1, fill="white", font=self.font_small)
			draw.line((10, 32, 310, 32), fill="gray")

			# Teams links/rechts - bei Seitentausch wie auf dem Panel vertauscht
			left_team, right_team = (2, 1) if controller.sides_swapped else (1, 2)
			score = {1: controller.score_team1, 2: controller.score_team2}
			draw.text((15, 30), f"{controller.team_name(left_team)}:", fill="red", font=self.font_mid)
			right_label = f"{controller.team_name(right_team)}:"  # rechtsbündig, damit breite Namen passen
			draw.text((317 - draw.textlength(right_label, font=self.font_mid), 30), right_label, fill="red", font=self.font_mid)

			# Ergebnisse
			draw.text((35, 70), f"{score[left_team]:02d}", fill="green", font=self.font_large)
			draw.text((240, 70), f"{score[right_team]:02d}", fill="green", font=self.font_large)


			countdown_line = f"{time_str}"
			draw.text((120, 100), countdown_line, fill="yellow", font=self.font_xlarge)

			# Aktive Strafzeiten (Spalten folgen dem Seitentausch)
			pen = {
				1: (controller.penalty_team1_1, controller.penalty_team1_2),
				2: (controller.penalty_team2_1, controller.penalty_team2_2),
			}
			if marquee:
				width = draw.textlength(marquee, font=self.font_mid)
				x = int(320 - (time.monotonic() * MARQUEE_PX_PER_SEC) % (320 + width))   # ganze Pixel: CachedFont; von rechts nach links
				draw.text((x, 145), marquee, fill="yellow", font=self.font_mid)
			else:
				draw.text((80, 145), "Strafzeiten", fill="grey", font=self.font_mid)
			draw.line((10, 170, 310, 170), fill="gray")

			draw.text((15, 180), f"{pen[left_team][0]}s", fill="white", font=self.font_mid)
			for row, value in ((180, f"{pen[right_team][0]}s"), (200, f"{pen[right_team][1]}s")):   # rechtsbündig
				draw.text((305 - draw.textlength(value, font=self.font_mid), row), value, fill="white", font=self.font_mid)
			draw.text((15, 200), f"{pen[left_team][1]}s", fill="white", font=self.font_mid)

			# Shot Clock unten in der Mitte (cyan = läuft, weiß = Pause, rot = abgelaufen oder "--")
			shot_color = "red" if controller.shot_clock == 0 else ("cyan" if controller.shot_ticking else "white")
			label = "Shot Clock"
			draw.text((160 - draw.textlength(label, font=self.font_small) / 2, 176), label,
					  fill=shot_color, font=self.font_small)
			shot_str = "--" if controller.shot_off else f"{controller.shot_clock:02d}"
			draw.text((160 - draw.textlength(shot_str, font=self.font_mid) / 2, 192), shot_str,
					  fill=shot_color, font=self.font_mid)

			# Rückfrage (Zurücksetzen / Toranzeige tauschen) als Kasten über allem
			if prompt:
				draw.rectangle((8, 60, 312, 180), fill="black", outline="yellow", width=3)
				draw.text((20, 72), prompt[0], fill="yellow", font=self.font_mid)
				rows = (110, 135, 160) if len(prompt) <= 3 else (102, 134, 154)
				for i, line in enumerate(prompt[1:]):
					draw.text((20, rows[i]), line, fill="white", font=self.font_small if i else self.font_mid)

PENALTY_KEYS = ("pen1_1", "pen1_2", "pen2_1", "pen2_2")


def penalty_target(controller: ScoreboardController, key: str):
	"""Strafzeit-Taster -> (Team, Platz). Die Taster "pen1_*" sitzen auf der Seite von Team 1
	(links), "pen2_*" auf der Seite von Team 2. Nach dem Seitentausch gehört die linke Seite
	Team 2 - die Taster wechseln dann wie Display und Panel mit."""
	side, slot = int(key[3]), int(key[5])
	team = (3 - side) if controller.sides_swapped else side
	return team, slot


class DisplayThread(threading.Thread):
	"""Zeichnet das Display im Hintergrund - und nur, wenn sich etwas geändert hat.
	Ein Bild braucht auf dem Pi Zero über 100 ms. Liefe das in der Hauptschleife, würden
	Taster und LEDs entsprechend träge reagieren."""

	def __init__(self, display: DisplayManager, controller: ScoreboardController):
		super().__init__(name="display", daemon=True)
		self.display = display
		self.controller = controller
		self.prompt = None              # von der Hauptschleife gesetzt
		self.menu = None                # ebenso: SettingsMenu.view()
		self.marquee = None             # ebenso: Laufschrift oder None
		self._stop_evt = threading.Event()
		self._times = []

	def run(self):
		last = None
		while not self._stop_evt.is_set():
			prompt, menu, marquee = self.prompt, self.menu, self.marquee
			try:
				sig = DisplayManager.signature(self.controller, prompt, menu, marquee)
				if sig != last:
					t0 = time.perf_counter()
					self.display.render(self.controller, prompt, menu, marquee)
					last = sig
					if len(self._times) < 20:
						self._times.append(time.perf_counter() - t0)
						if len(self._times) == 20:
							print(f"[PERF] Display: Ø {sum(self._times) / 20 * 1000:.0f} ms je Bild "
								  "(läuft im Hintergrund, Taster bleiben schnell)")
			except Exception as e:
				print(f"Fehler beim Zeichnen des Displays: {e}")
				time.sleep(1)
			# Laufschrift: höchstens etwa 8 Bilder/s, damit Taster und Drehregler genug Rechenzeit behalten
			self._stop_evt.wait(0.08 if marquee and not menu else 0.02)

	def stop(self):
		self._stop_evt.set()
		self.join(timeout=2)


def hint_view(title: str, lines: tuple, rest: float, duration: float):
	"""Hinweis mit abnehmendem Balken (rest von duration Sekunden übrig), None = abgelaufen."""
	if rest <= 0:
		return None
	return ("hint", title, lines, min(PANEL_HINT_STEPS, math.ceil(rest / duration * PANEL_HINT_STEPS)))


def panel_hint_view(rest: float):
	"""Hinweis zu Beginn einer Halbzeit."""
	return hint_view("Bedienpanel", ("Steuerung über das", "Bedienpanel startet"), rest, PANEL_HINT_SEC)


def locked_hint_view(rest: float):
	"""Hinweis, wenn der Drehregler bei laufender Uhr gedrückt wird."""
	return hint_view("Uhr läuft", ("Aktion nur möglich,", 'wenn "Time out"'), rest, LOCKED_HINT_SEC)


def handle_hardware_inputs(panel: ButtonPanel, controller: ScoreboardController, ui: dict):
	"""Taster am Expander auswerten. Alle Taster wirken nur in Phase 2 und 4 (Halbzeiten).
	Strafzeit-Taster: Druck startet die Strafzeit (90 s); läuft sie schon, löscht 1 s Halten sie."""
	pressed = panel.poll()
	clear_armed = ui.setdefault("penalty_clear_armed", set())

	# Halten eines Strafzeit-Tasters bei laufender Strafzeit -> Strafzeit löschen
	for key in list(clear_armed):
		if panel.held_seconds(key) == 0.0:
			clear_armed.discard(key)                  # vor Ablauf losgelassen
		elif panel.held_seconds(key) >= PENALTY_CLEAR_HOLD_SEC:
			clear_armed.discard(key)
			controller.clear_penalty(*penalty_target(controller, key))

	if not pressed:
		return
	if controller.phase not in GAME_PHASES:
		names = ", ".join(BUTTON_NAMES.get(k, k) for k in sorted(pressed))
		print(f"[LOG] Taster gesperrt in Phase {controller.phase} ({PHASE_NAMES[controller.phase]}): {names}")
		return
	for key in sorted(pressed):
		if key == "clock_run":
			controller.toggle_start_stop()
		elif key in PENALTY_KEYS:
			team, slot = penalty_target(controller, key)
			if controller.penalty_remaining(team, slot) > 0:
				clear_armed.add(key)                   # erst nach 1 s Halten löschen
				print(f"[LOG] Strafzeit Team {team}/{slot} läuft - {PENALTY_CLEAR_HOLD_SEC:.0f} s halten zum Löschen.")
			else:
				controller.trigger_penalty(team, slot)
		elif key == "shot_reset":
			controller.shot_clock_reset()
			ui["shot_reset_flash_until"] = time.monotonic() + SHOT_RESET_FLASH_SEC
		elif key == "shot_run":
			controller.toggle_shot_clock()


def button_led_states(controller: ScoreboardController, ui: dict) -> dict:
	"""LED-Verhalten der Taster:
	  Spielzeit START/TIMEOUT: leuchtet, wenn die Zeit läuft; blinkt bei Timeout / nicht gestartet
	  Strafzeiten         : leuchten, solange die Strafzeit läuft (Seitentausch beachtet)
	  Shot Clock RESET    : leuchtet kurz nach einem Reset
	  Shot Clock RUN/PAUSE: blinkt, solange sie zählt; leuchtet bei PAUSE (auch wenn die Spielzeit steht); aus bei "--"
	Außerhalb der Halbzeiten (Phase 1, 3, 5) sind Spielzeit- und Shot-Clock-LEDs aus."""
	now = time.monotonic()
	blink = int(now / LED_BLINK_HALF_PERIOD_SEC) % 2 == 0
	in_game = controller.phase in GAME_PHASES
	pen = {key: controller.penalty_remaining(*penalty_target(controller, key)) > 0 for key in PENALTY_KEYS}
	return {
		"clock_run":  in_game and (controller.is_running or blink),
		**pen,
		"shot_reset": now < ui.get("shot_reset_flash_until", 0.0),
		"shot_run":   in_game and not controller.shot_off and (blink if controller.shot_ticking else True),
	}


def main(sim_file=None):
	sys.stdout.reconfigure(line_buffering=True)  # Meldungen sofort ins Protokoll, nicht erst beim Beenden
	print("Starte Kanu-Polo Bedienpult (mit GPIO/MCP23017 Support)...")

	panel = ButtonPanel()
	button_ui = {}   # z. B. Zeitpunkt für das kurze Aufleuchten der Shot-Clock-RESET-LED
	phase_leds = PhaseLeds()
	encoder = PhaseEncoder()
	controller = ScoreboardController()
	controller.load_settings()
	display = DisplayManager()

	# Spielzustand im RAM: nur im Normalbetrieb, damit eine Simulation kein echtes Spiel überschreibt
	persist = sim_file is None
	resume = ResumePrompt(controller) if persist else None  # Start immer in Phase 1, ggf. mit Frage
	last_saved_state = controller.state_dict()
	selector = PhaseSelector(controller)
	menu = SettingsMenu(controller)
	wlan = WlanManager()                  # startet sofort; verbindet gespeicherte Netze automatisch
	web = start_web(controller)           # Web-Anzeige http://<IP>:8080 (läuft auch in der Simulation)
	setup_menu = GeneralSetupMenu(wlan, menu.keyboard, web)   # eine Tastatur für beide Menüs
	selector.setup_info = setup_menu.status_text           # WLAN-Status in der Zeile "General Setup"
	shutdown_requested = False

	# Simulation (optional) vorbereiten - lädt Config/Events und überschreibt Spielzeit
	sim = None
	if sim_file:
		sim = SimulationRunner(sim_file, controller)
		sim.start()
	last_blocked_msg = 0.0
	locked_hint_until = 0.0
	panel_hint_until = 0.0
	panel_hint_phase = controller.phase   # zuletzt gesehene Phase, erkennt den Beginn einer Halbzeit
	start_marquee = False                 # Laufschrift "Spiel über das Bedienpult starten"

	udp_sender = start_for_controller(controller)  # UDP-Daten ans Panel (läuft auch in der Simulation)

	GPIO.setmode(GPIO.BCM)
	GPIO.setup(17, GPIO.IN, pull_up_down=GPIO.PUD_UP)
	GPIO.setup(LED_PANEL_OFF_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)

	# watchdog.py beendet das Programm per SIGTERM -> wie Strg+C behandeln, damit finally läuft
	def _on_sigterm(signum, frame):
		raise SystemExit(0)
	signal.signal(signal.SIGTERM, _on_sigterm)

	display_thread = DisplayThread(display, controller)  # Display zeichnet im Hintergrund
	display_thread.start()

	try:
		while True:
			# 1. Spiellogik aktualisieren
			controller.update()

			# 1b. LED-Schalter: LOW = alle LEDs am Panel aus
			leds_on = GPIO.input(LED_PANEL_OFF_PIN) == GPIO.HIGH
			if leds_on != controller.leds_enabled:
				controller.leds_enabled = leds_on
				print(f"[LOG] Panel-LEDs {'eingeschaltet' if leds_on else 'ausgeschaltet'} (GPIO{LED_PANEL_OFF_PIN}).")

			# 2. Simulation einen Schritt weiterschalten (statt echter Taster)
			if sim is not None:
				if not sim.step():
					sim = None  # Simulation fertig -> Hardware wieder aktiv

			# 3. Hardware-Eingänge
			if not controller.simulation_active:
				handle_hardware_inputs(panel, controller, button_ui)
			else:
				# Zustand mitlesen, damit nach der Simulation keine "Phantom-Flanken" entstehen
				panel.poll()

			# 3b. Drehgeber: Menü, Phase wechseln und Rückfragen (nicht in der Simulation, nicht bei laufender Uhr)
			steps, pressed = encoder.take()
			encoder_enabled = not controller.simulation_active and not controller.is_running
			if (resume is not None and resume.active) or menu.active or setup_menu.active:
				selector.touch()            # Phase 1: Übersicht erst 5 s nach der letzten Eingabe
			if resume is not None and resume.active:
				if resume.update(steps, pressed):
					controller.save_state()
					last_saved_state = controller.state_dict()
			elif menu.active:
				menu.update(steps, pressed)
				if not menu.active and menu.closed_by in ("Übernehmen", "Abbrechen") and controller.phase == PHASE_PREP:
					# übernommen: Start ist vorgewählt
					selector.show_summary(SUMMARY_CHANGE if menu.closed_by == "Abbrechen" else SUMMARY_APPLY)
			elif setup_menu.active:
				setup_menu.update(steps, pressed)
				if not setup_menu.active and setup_menu.closed_by == "Zurück" and controller.phase == PHASE_PREP:
					selector.show_summary(SUMMARY_SETUP)
			elif controller.phase == PHASE_PREP and encoder_enabled \
					and MENU_HOLD_SEC <= encoder.held_seconds() < SHUTDOWN_COUNTDOWN_AFTER_SEC:
				encoder.consume()           # das Loslassen soll im Menü nichts auswählen
				selector.close()
				menu.open()
			else:
				selector.update(steps, pressed, encoder_enabled)
				if selector.back_to_panel:
					selector.back_to_panel = False
					if controller.phase in GAME_PHASES and not controller.is_running:
						panel_hint_until = time.monotonic() + PANEL_HINT_SEC
				if selector.menu_requested:
					selector.menu_requested = False
					menu.open()
				if selector.setup_requested:
					selector.setup_requested = False
					setup_menu.open()
			if selector.blocked and not controller.simulation_active:
				now = time.monotonic()
				if pressed:
					locked_hint_until = now + LOCKED_HINT_SEC
				if now - last_blocked_msg > 2.0:
					last_blocked_msg = now
					print("[LOG] Phasenwechsel gesperrt: Uhr läuft.")

			# 3c. Halbzeit betreten (oder Spiel übernommen): ab jetzt gelten die Taster am Panel
			if controller.phase != panel_hint_phase:
				start_marquee = controller.phase in GAME_PHASES     # Laufschrift, bis die Uhr läuft
				panel_hint_phase = controller.phase
				if controller.phase in GAME_PHASES and not controller.simulation_active:
					panel_hint_until = time.monotonic() + PANEL_HINT_SEC
				else:
					panel_hint_until = 0.0
			if controller.is_running:
				panel_hint_until = 0.0      # Anpfiff: Spielzeit sofort zeigen
				start_marquee = False
			show_marquee = start_marquee and controller.time_remaining > 0 and not controller.simulation_active
			display_thread.marquee = START_MARQUEE_TEXT.format(PHASE_NAMES[controller.phase]) if show_marquee else None

			# 4. Taster-LEDs und Phasen-LEDs
			panel.set_leds(button_led_states(controller, button_ui))
			phase_leds.show(controller.phase)

			# 4b. Spielzustand im RAM sichern (nur bei Änderung)
			if persist and not resume.active:
				current_state = controller.state_dict()
				if current_state != last_saved_state:
					controller.save_state()
					last_saved_state = current_state

			# 5a. Herunterfahren: Drehregler-Taster lange halten (Countdown auf dem Display)
			held = encoder.held_seconds()
			if held >= SHUTDOWN_HOLD_SEC:
				print("[LOG] Drehregler-Taster gehalten – fahre den Pi herunter.")
				shutdown_requested = True
				break
			prompt = resume.prompt_lines() if resume is not None and resume.active else None
			if held >= SHUTDOWN_COUNTDOWN_AFTER_SEC:
				if menu.active:
					menu.close("Herunterfahren")
				if setup_menu.active:
					setup_menu.close("Herunterfahren")
				selector.close()
				locked_hint_until = panel_hint_until = 0.0   # Countdown nicht verdecken
				rest = int(SHUTDOWN_HOLD_SEC - held) + 1
				prompt = [f"Herunterfahren in {rest} s", "Taster halten", "(Loslassen = Abbruch)"]

			# 5b. Display
			display_thread.prompt = prompt
			now = time.monotonic()
			if not controller.is_running:
				locked_hint_until = 0.0     # Timeout gedrückt: Hinweis sofort weg
			display_thread.menu = (menu.view() or setup_menu.view() or selector.view() or locked_hint_view(locked_hint_until - now)
								   or panel_hint_view(panel_hint_until - now))

			time.sleep(0.02)

	except KeyboardInterrupt:
		print("\nProgramm durch Benutzer beendet.")
	finally:
		udp_sender.stop_and_blank()  # Panel-LEDs (Matrix + 7-Segment) ausschalten
		display_thread.stop()        # erst Zeichnen beenden, dann Display ausschalten
		display.shutdown()
		phase_leds.show(0)           # Phasen-LEDs aus
		panel.off()                  # Taster-LEDs aus
		menu.keyboard.close()
		wlan.stop()
		web.stop()
		encoder.close()
		GPIO.cleanup()
		print("GPIOs freigegeben.")
		if shutdown_requested:
			shutdown_pi()


def force_backlight_off():
	"""Backlight-Pin direkt (ohne ihn zu belegen) auf AUS setzen. Nach GPIO.cleanup() ist er
	sonst ein offener Eingang und das Backlight leuchtet über den Pull-up des Moduls."""
	level = "dh" if BACKLIGHT_ACTIVE_LOW else "dl"
	subprocess.run(["/usr/bin/pinctrl", "set", str(BACKLIGHT_PIN), "op", level], check=False)


def shutdown_pi():
	force_backlight_off()
	result = subprocess.run(SHUTDOWN_CMD, capture_output=True, text=True)
	if result.returncode == 0:
		print("Pi wird heruntergefahren. Einschalten nur per Stromreset.")
	else:
		print(f"Herunterfahren nicht erlaubt ({result.stderr.strip()}) – "
			  "einmal 'sudo ~/setup.sh shutdown' ausführen.")


if __name__ == "__main__":
	parser = argparse.ArgumentParser(description="Kanu-Polo Bedienpult")
	parser.add_argument("--sim", metavar="DATEI", default=None,
						help="JSON-Simulationsdatei; ohne Angabe läuft der normale Betrieb")
	args = parser.parse_args()
	main(sim_file=args.sim)



