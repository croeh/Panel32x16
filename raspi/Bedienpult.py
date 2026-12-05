#!/usr/bin/env python3

"""
Bedienpult.py - Kanu-Polo Bedienpult Software (Raspberry Pi Zero)
Kernfunktionen: I2C-Port-Expander (MCP23017), Taster/LEDs, Spiellogik & ILI9341 Display (luma.lcd)[cite: 5, 12]
"""

import time
import datetime
from smbus2 import SMBus
import RPi.GPIO as GPIO

# luma.lcd imports für das ILI9341 Display
from luma.core.interface.serial import spi
from luma.core.render import canvas
from luma.lcd.device import ili9341
from PIL import ImageFont


class MCP23017Controller:
	"""Steuert die I2C-Port-Expander (MCP23017) für Schalter, Taster und LEDs[cite: 5]."""

	IODIRA = 0x00
	IODIRB = 0x01
	GPPUA  = 0x0C
	GPPUB  = 0x0D
	GPIOA  = 0x12
	GPIOB  = 0x13
	OLATA  = 0x14
	OLATB  = 0x15

	def __init__(self, bus_id=1, addresses=[0x27]):
		self.bus_id = bus_id
		self.addresses = addresses
		self.bus = None
		self.initialize_bus()

	def initialize_bus(self):
		"""Initialisiert den I2C-Bus und konfiguriert Port A (Eingänge) und Port B (Ausgänge/LEDs)[cite: 5]."""
		try:
			self.bus = SMBus(self.bus_id)
			for addr in self.addresses:
				self.bus.write_byte_data(addr, self.IODIRA, 0xFF)
				self.bus.write_byte_data(addr, self.GPPUA, 0xFF)
				self.bus.write_byte_data(addr, self.IODIRB, 0x00)
				self.bus.write_byte_data(addr, self.OLATB, 0x00)
			print("MCP23017 Port-Expander erfolgreich initialisiert.")
		except Exception as e:
			print(f"Fehler bei der I2C/MCP23017-Initialisierung: {e}")

	def read_port_a(self, device_index=0):
		"""Liest den Zustand aller Schalter/Taster an Port A[cite: 5]."""
		if not self.bus:
			return 0
		try:
			return self.bus.read_byte_data(self.addresses[device_index], self.GPIOA)
		except Exception as e:
			print(f"Fehler beim Lesen von Port A: {e}")
			return 0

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
		self.game_state_mode = 1  # 1-5 (Spielablauf-Schalter)[cite: 3]

		# Strafzeiten in Sekunden
		self.penalty_team1_1 = 0
		self.penalty_team1_2 = 0
		self.penalty_team2_1 = 0
		self.penalty_team2_2 = 0

		# Flag für Simulationsmodus
		self.simulation_active = False
		self.last_tick = time.time()

	def reset_game(self):
		"""Setzt Spielstand, Uhrzeit und Strafzeiten komplett zurück[cite: 3]."""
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
		"""Aktiviert oder beendet das Timeout[cite: 3, 7]."""
		self.is_timeout = not self.is_timeout
		if self.is_timeout:
			self.is_running = False
			print("[LOG] Timeout aktiviert. Uhr angehalten.")
		else:
			print("[LOG] Timeout beendet.")

	def update(self):
		"""Aktualisiert Spielzeit und Strafzeiten sekündlich im Hintergrund."""
		current_time = time.time()
		delta = current_time - self.last_tick

		if delta >= 1.0:
			int_delta = int(delta)
			self.last_tick += int_delta

			if self.is_running and not self.is_timeout:
				if self.time_remaining > 0:
					self.time_remaining -= int_delta
					if self.time_remaining <= 0:
						self.time_remaining = 0
						self.is_running = False
						print("[LOG] Spielzeit abgelaufen!")

				# Strafzeiten herunterzählen
				if self.penalty_team1_1 > 0:
					self.penalty_team1_1 = max(0, self.penalty_team1_1 - int_delta)
				if self.penalty_team1_2 > 0:
					self.penalty_team1_2 = max(0, self.penalty_team1_2 - int_delta)
				if self.penalty_team2_1 > 0:
					self.penalty_team2_1 = max(0, self.penalty_team2_1 - int_delta)
				if self.penalty_team2_2 > 0:
					self.penalty_team2_2 = max(0, self.penalty_team2_2 - int_delta)


class DisplayManager:
	"""Verwaltet das Rendering auf dem ILI9341 TFT-Grafikdisplay via luma.lcd[cite: 5]."""

	def __init__(self):
		self.device = None
		try:
			self.serial = spi(port=0, device=0, gpio_DC=25, gpio_RST=27)
			self.device = ili9341(self.serial, width=320, height=240, rotate=0)

			try:
				self.font_small = ImageFont.load_default()
				self.font_large = ImageFont.truetype("DejaVuSans-Bold.ttf", 22)
			except Exception:
				self.font_small = ImageFont.load_default()
				self.font_large = ImageFont.load_default()

			print("ILI9341 Display erfolgreich initialisiert.")

		except Exception as e:
			print(f"Hinweis: Display konnte nicht initialisiert werden (evtl. Simulation): {e}")

	def render(self, controller: ScoreboardController):
		"""Zeichnet die 4 Zeilen auf das Display[cite: 5]."""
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

			# Zeile 1: Halbzeit, Spielablauf-Modus, Uhrzeit[cite: 3, 5]
			line1 = f"Hz {controller.current_half} | Modus: {controller.game_state_mode} | {now_str}"
			draw.text((10, 10), line1, fill="white", font=self.font_small)

			draw.line((10, 32, 310, 32), fill="gray")

			# Zeile 3: Tore Team 1 & 2 sowie Countdown[cite: 5, 7, 8]
			score_line = f"T1:{controller.score_team1:02d}  [{time_str}]  T2:{controller.score_team2:02d}"
			draw.text((15, 55), score_line, fill="yellow", font=self.font_large)
			draw.text((15, 90), f"Status: {status_str}", fill="cyan", font=self.font_small)

			# Zeile 4: Aktive Strafzeiten[cite: 3, 5]
			pen_t1 = f"Strafen T1: ({controller.penalty_team1_1}s, {controller.penalty_team1_2}s)"
			pen_t2 = f"Strafen T2: ({controller.penalty_team2_1}s, {controller.penalty_team2_2}s)"
			draw.text((15, 140), pen_t1, fill="red", font=self.font_small)
			draw.text((15, 170), pen_t2, fill="red", font=self.font_small)


def main():
	print("Starte Kanu-Polo Bedienpult...")

	mcp = MCP23017Controller(bus_id=1, addresses=[0x27])
	controller = ScoreboardController(game_duration_minutes=7)
	display = DisplayManager()

	# GPIO Setup für MCP23017 Interrupt-Pin (Pin 17 am Pi Zero)[cite: 5]
	GPIO.setmode(GPIO.BCM)
	GPIO.setup(17, GPIO.IN, pull_up_down=GPIO.PUD_UP)

	try:
		while True:
			controller.update()

			# Physische Schalter nur einlesen, wenn keine Simulation aktiv ist[cite: 2, 12]
			if not controller.simulation_active:
				raw_inputs = mcp.read_port_a(0)
				# Hier erfolgt die Auswertung der Hardware-Taster/Schalter

			# LED-Ansteuerung (z.B. Start/Stop-LED leuchtet, wenn Spiel gestoppt)[cite: 2, 5]
			led_mask = 0x01 if not controller.is_running else 0x00
			mcp.write_port_b(led_mask, 0)

			display.render(controller)
			time.sleep(0.1)

	except KeyboardInterrupt:
		print("\nProgramm durch Benutzer beendet.")
	finally:
		GPIO.cleanup()
		print("GPIOs freigegeben.")


if __name__ == "__main__":
	main()
