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

import time
import datetime
import signal
from smbus2 import SMBus
import RPi.GPIO as GPIO
import argparse

# --- GPIO-Belegung (BCM) ---
LED_PANEL_OFF_PIN = 22       # Schalter gegen GND: LOW = alle WS2812 LEDs am Panel aus (interner Pull-up)
BACKLIGHT_PIN = 18           # ILI9341 Hintergrundbeleuchtung
BACKLIGHT_ACTIVE_LOW = False # False = HIGH schaltet das Backlight ein (wie in ili941_test.py)

# luma.lcd imports für das ILI9341 Display
from luma.core.interface.serial import spi
from luma.core.render import canvas
from luma.lcd.device import ili9341
from PIL import ImageFont

from PIL import ImageFont
from scoreboard_udp import start_for_controller  #Es werden UDP daten an das Panel geschickt

from simulation import SimulationRunner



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


class ScoreboardController:
	"""Zentrale Logik-Klasse zur Verwaltung des Spiel- und Zeitstatus[cite: 12]."""

	def __init__(self, game_duration_minutes=7):
		self.score_team1 = 0
		self.score_team2 = 0
		self.game_duration_sec = game_duration_minutes * 60
		self.time_remaining = self.game_duration_sec
		self.is_running = False
		self.is_timeout = False
		self.current_half = 1
		self.game_state_mode = 1  # Stufe 1-5 (Spielablauf-Schalter)
		self.leds_enabled = True  # False = Panel-LEDs aus (aktiv-Byte im UDP-Telegramm = 0)

		# Strafzeiten in Sekunden
		self.penalty_team1_1 = 0
		self.penalty_team1_2 = 0
		self.penalty_team2_1 = 0
		self.penalty_team2_2 = 0

		# Flag für Simulationsmodus
		self.simulation_active = False
		self.last_tick = time.time()

		#Simulation des Spielablaufes 
		self.simulation_active = False
		self.time_scale = 1.0	  # >1 = Simulation läuft schneller
		self._tick_accum = 0.0
		self.last_tick = time.time()


	def reset_game(self):
		"""Setzt Spielstand, Uhrzeit und Strafzeiten komplett zurück."""
		self.score_team1 = 0
		self.score_team2 = 0
		self.time_remaining = self.game_duration_sec
		self.is_running = False
		self.is_timeout = False
		self.current_half = 1
		self.penalty_team1_1 = 0
		self.penalty_team1_2 = 0
		self.penalty_team2_1 = 0
		self.penalty_team2_2 = 0
		print("[LOG] Spielstand und Uhrzeit zurückgesetzt.")

	def toggle_start_stop(self):
		"""Schaltet den Countdown ein und aus[cite: 2]."""
		if self.is_timeout:
			print("[LOG] Start nicht möglich: Spiel befindet sich im Timeout.")
			return
		self.is_running = not self.is_running
		print(f"[LOG] Spielzeit {'gestartet' if self.is_running else 'gestoppt'}.")

	def goal_team1(self):
		"""Erhöht den Torzähler für Mannschaft 1 (Max 19)[cite: 7, 8]."""
		if self.score_team1 < 19:
			self.score_team1 += 1
			print(f"[LOG] Tor Team 1! Neuer Stand: {self.score_team1}:{self.score_team2}")

	def goal_team2(self):
		"""Erhöht den Torzähler für Mannschaft 2 (Max 19)[cite: 7, 8]."""
		if self.score_team2 < 19:
			self.score_team2 += 1
			print(f"[LOG] Tor Team 2! Neuer Stand: {self.score_team1}:{self.score_team2}")

	def toggle_timeout(self):
		"""Aktiviert oder beendet das Timeout."""
		self.is_timeout = not self.is_timeout
		if self.is_timeout:
			self.is_running = False
			print("[LOG] Timeout aktiviert. Uhr angehalten.")
		else:
			print("[LOG] Timeout beendet.")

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

	def update(self):
		"""Aktualisiert Spielzeit und Strafzeiten sekündlich im Hintergrund."""
		"""Aktualisiert Spielzeit und Strafzeiten sekündlich (skaliert mit time_scale)."""

		now = time.time()
		self._tick_accum += (now - self.last_tick) * self.time_scale
		self.last_tick = now

		if self._tick_accum < 1.0:
			return

		int_delta = int(self._tick_accum)
		self._tick_accum -= int_delta

		if self.is_running and not self.is_timeout:
			if self.time_remaining > 0:
				self.time_remaining -= int_delta
				if self.time_remaining <= 0:
					self.time_remaining = 0
					self.is_running = False
					print("[LOG] Spielzeit abgelaufen!")

			self.penalty_team1_1 = max(0, self.penalty_team1_1 - int_delta)
			self.penalty_team1_2 = max(0, self.penalty_team1_2 - int_delta)
			self.penalty_team2_1 = max(0, self.penalty_team2_1 - int_delta)
			self.penalty_team2_2 = max(0, self.penalty_team2_2 - int_delta)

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
				self.font_small = ImageFont.truetype("DejaVuSans-Bold.ttf", 12)
				self.font_mid 	= ImageFont.truetype("DejaVuSans-Bold.ttf", 22)
				self.font_large	= ImageFont.truetype("DejaVuSans-Bold.ttf", 38)
				self.font_xlarge = ImageFont.truetype("DejaVuSans-Bold.ttf", 45)
			except Exception:
				self.font_small = ImageFont.load_default()
				self.font_large = ImageFont.load_default()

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

	def render(self, controller: ScoreboardController):
		"""Zeichnet die Darstellung auf das Display."""
		if not self.device:
			return

		now_str = datetime.datetime.now().strftime("%H:%M")
		minutes = controller.time_remaining // 60
		seconds = controller.time_remaining % 60
		time_str = f"{minutes:02d}:{seconds:02d}"


		if controller.is_timeout:
			status_str = "TIMEOUT"
		elif controller.is_running:
			status_str = "LÄUFT"
		else:
			status_str = "GESTOPPT"

		with canvas(self.device) as draw:
			draw.rectangle((0, 0, 320, 240), fill="black")

			# Halbzeit, Spielablauf-Modus, Uhrzeit
			line1 = f"Halbzeitz {controller.current_half} | Status: {status_str} | Modus: {controller.game_state_mode} | {now_str}"
			draw.text((10, 10), line1, fill="white", font=self.font_small)
			draw.line((10, 32, 310, 32), fill="gray")

			# Team 1 & 2 Line Name
			header_line = f"Team 1:"
			draw.text((15, 30), header_line, fill="red", font=self.font_mid)
			header_line = f"Team 2:"
			draw.text((220, 30), header_line, fill="red", font=self.font_mid)

			 # Team 1 & 2 Ergebnisse
			score_line = f"{controller.score_team1:02d}"
			draw.text((35, 70), score_line, fill="green", font=self.font_large)
			score_line = f"{controller.score_team2:02d}"
			draw.text((240, 70), score_line, fill="green", font=self.font_large)


			countdown_line = f"{time_str}"
			draw.text((120, 100), countdown_line, fill="yellow", font=self.font_xlarge)

			#  Aktive Strafzeiten[cite: 3, 5]
			pen_t1_1 = f"{controller.penalty_team1_1}s"
			pen_t1_2 = f"{controller.penalty_team1_2}s"
			pen_t2_1 = f"{controller.penalty_team2_1}s"
			pen_t2_2 = f"{controller.penalty_team2_2}s"

			draw.text((80, 145), "Strafzeiten", fill="grey", font=self.font_mid)
			draw.line((10, 170, 310, 170), fill="gray")

			draw.text((15, 180), pen_t1_1, fill="white", font=self.font_mid)
			draw.text((220, 180), pen_t2_1, fill="white", font=self.font_mid)
			draw.text((15, 200), pen_t1_2, fill="white", font=self.font_mid)
			draw.text((220, 200), pen_t2_2, fill="white", font=self.font_mid)

def handle_hardware_inputs(mcp: MCP23017Controller, controller: ScoreboardController, last_state: int):
	"""Liest Port A des MCP23017 aus und erkennt fallende Flanken (Taster gedrückt gegen GND)."""
	current_state = mcp.read_port_a(0)
	# Nur bei Änderung ausgeben, damit das Terminal für Eingaben (z. B. LED_bright 2) frei bleibt
	if current_state != last_state:
		print(f"[IO] Port A: {current_state} ({current_state:08b})")
	# Flankenerkennung: Bit war vorher HIGH (1) und ist jetzt LOW (0)
	changed = current_state ^ last_state
	pressed = changed & ~current_state

	if pressed != 0:
		# Bit 0: Start/Stop-Taster
		if pressed & (1 << 7):
			controller.toggle_start_stop()

		# Bit 1: Spiel-Reset-Taster[cite: 3]
		if pressed & (1 << 1):
			controller.reset_game()

		# Bit 2: Tor Mannschaft 1
		if pressed & (1 << 2):
			controller.goal_team1()

		# Bit 3: Tor Mannschaft 2
		if pressed & (1 << 3):
			controller.goal_team2()

		# Bit 4: Timeout-Taster[cite: 3, 7]
		if pressed & (1 << 4):
			controller.toggle_timeout()

		# Bit 5: Strafzeit Mannschaft 1[cite: 3]
		if pressed & (1 << 5):
			controller.trigger_penalty_team1()

		# Bit 6: Strafzeit Mannschaft 2[cite: 3]
		if pressed & (1 << 6):
			controller.trigger_penalty_team2()

	return current_state



def main(sim_file=None):
	print("Starte Kanu-Polo Bedienpult (mit GPIO/MCP23017 Support)...")

	mcp = MCP23017Controller(bus_id=1, addresses=[0x27])
	controller = ScoreboardController(game_duration_minutes=7)
	display = DisplayManager()

	# Simulation (optional) vorbereiten - lädt Config/Events und überschreibt Spielzeit
	sim = None
	if sim_file:
		sim = SimulationRunner(sim_file, controller)
		sim.start()

	udp_sender = start_for_controller(controller)  # UDP-Daten ans Panel (läuft auch in der Simulation)

	GPIO.setmode(GPIO.BCM)
	GPIO.setup(17, GPIO.IN, pull_up_down=GPIO.PUD_UP)
	GPIO.setup(LED_PANEL_OFF_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)

	# watchdog.py beendet das Programm per SIGTERM -> wie Strg+C behandeln, damit finally läuft
	def _on_sigterm(signum, frame):
		raise SystemExit(0)
	signal.signal(signal.SIGTERM, _on_sigterm)

	last_port_state = mcp.read_port_a(0)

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
				last_port_state = handle_hardware_inputs(mcp, controller, last_port_state)
			else:
				# Zustand mitlesen, damit nach der Simulation keine "Phantom-Flanken" entstehen
				last_port_state = mcp.read_port_a(0)

			# 4. Taster-LEDs
			led_mask = 0x01 if not controller.is_running else 0x00
			mcp.write_port_b(led_mask, 0)

			# 5. Display
			display.render(controller)

			time.sleep(0.05)

	except KeyboardInterrupt:
		print("\nProgramm durch Benutzer beendet.")
	finally:
		udp_sender.stop_and_blank()  # Panel-LEDs (Matrix + 7-Segment) ausschalten
		display.shutdown()
		GPIO.cleanup()
		print("GPIOs freigegeben.")


if __name__ == "__main__":
	parser = argparse.ArgumentParser(description="Kanu-Polo Bedienpult")
	parser.add_argument("--sim", metavar="DATEI", default=None,
						help="JSON-Simulationsdatei; ohne Angabe läuft der normale Betrieb")
	args = parser.parse_args()
	main(sim_file=args.sim)



