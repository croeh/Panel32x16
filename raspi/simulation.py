#!/usr/bin/env python3
"""
simulation.py - Spielsimulation für das Kanu-Polo-Bedienpult.
Wird aus der main()-Loop von Bedienpult.py per step() aufgerufen.
Die Spielzeit läuft über controller.update() (mit time_scale), die Simulation
setzt nur die Events. Dadurch läuft alles andere (UDP, Display, LEDs) wie im Echtbetrieb.
"""

import json
import re
import time


class SimulationRunner:
	"""Führt einen simulierten Spielablauf (JSON) schrittweise aus."""

	def __init__(self, json_path: str, controller, display=None):
		self.json_path = json_path
		self.controller = controller
		self.display = display  # wird nicht mehr benötigt, nur noch für Kompatibilität

		self.speed_factor = 1.0
		self.half_duration_sec = 180
		self.halftime_break_sec = 30
		self.penalty_duration_sec = 120
		self.events = []

		self._event_idx = 0
		self._halftime_done = False
		self._wait_until = None	 # Zeitstempel, bis zu dem gewartet wird (Timeout/Halbzeit)
		self._on_wait_done = None   # Aktion nach Ende der Wartezeit
		self.finished = False

	# ------------------------------------------------------------------ Parsing
	@staticmethod
	def _parse_game_duration(duration_str: str) -> int:
		match = re.match(r"^(\d+)\s*[xX]\s*(\d+(?:\.\d+)?)\s*min$", duration_str.strip())
		if not match:
			raise ValueError(f"Ungültiges Format für game_duration: '{duration_str}'. Erwartet z.B. '2x3min'.")
		return int(float(match.group(2)) * 60)

	@staticmethod
	def _parse_time_to_seconds(time_str: str) -> int:
		parts = time_str.strip().split(":")
		if len(parts) != 2:
			raise ValueError(f"Ungültiges Zeitformat '{time_str}'. Erwartet wird 'mm:ss'.")
		return int(parts[0]) * 60 + int(parts[1])

	def load_simulation(self):
		with open(self.json_path, "r", encoding="utf-8") as f:
			data = json.load(f)

		cfg = data.get("config", {})
		self.speed_factor = float(cfg.get("simulation_speed", 1.0))
		if self.speed_factor <= 0:
			self.speed_factor = 1.0

		game_duration_str = str(cfg.get("game_duration", "2x7min"))
		if game_duration_str != "0":
			self.half_duration_sec = self._parse_game_duration(game_duration_str)
			self.controller.game_duration_sec = self.half_duration_sec

		self.halftime_break_sec = int(cfg.get("halftime_duration_sec", 30))
		self.penalty_duration_sec = int(cfg.get("penalty_duration_sec", 120))

		self.controller.reset_game()

		indexed = []
		for idx, ev in enumerate(data.get("events", [])):
			indexed.append((self._parse_time_to_seconds(ev["time"]), idx, ev))
		indexed.sort(key=lambda item: (item[0], item[1]))
		self.events = [(ts, ev) for ts, _, ev in indexed]

		print(f"[SIM] Datei '{self.json_path}' geladen.")
		print(f"[SIM] Dauer: {game_duration_str} ({self.half_duration_sec}s/Hz) | "
			  f"Speed: {self.speed_factor}x | Events: {len(self.events)}")

	# ------------------------------------------------------------------ Steuerung
	def start(self):
		"""Lädt die Datei, sperrt die Hardware-Eingaben und beschleunigt die Controller-Uhr."""
		self.load_simulation()
		self.controller.time_scale = self.speed_factor
		self.controller.simulation_active = True
		self._event_idx = 0
		self._halftime_done = False
		self._wait_until = None
		self._on_wait_done = None
		self.finished = False
		print("[SIM] Simulation gestartet (Physische Schalter sind blockiert).")

	def _finish(self):
		c = self.controller
		c.set_phase(5, "Simulation")  # Spielende: Uhr gestoppt, Endstand
		c.time_scale = 1.0
		c.simulation_active = False
		self.finished = True
		print(f"[SIM] Simulation beendet. Endstand: {c.score_team1}:{c.score_team2}")
		print("[SIM] Physische Schalter wieder freigegeben.")

	def _elapsed_game_sec(self) -> int:
		"""Gespielte Sekunden seit Spielbeginn (aus dem Controller-Zustand abgeleitet)."""
		c = self.controller
		return (c.current_half - 1) * self.half_duration_sec + (self.half_duration_sec - c.time_remaining)

	def _wait(self, sim_seconds: float, then=None):
		"""Nicht-blockierendes Warten (in simulierter Zeit)."""
		self._wait_until = time.monotonic() + sim_seconds / self.speed_factor
		self._on_wait_done = then

	# ------------------------------------------------------------------ Events
	def _apply_penalty(self, team: int, card: str):
		c = self.controller
		d = self.penalty_duration_sec
		if team == 1:
			if c.penalty_team1_1 == 0:
				c.penalty_team1_1 = d
			else:
				c.penalty_team1_2 = d
		elif team == 2:
			if c.penalty_team2_1 == 0:
				c.penalty_team2_1 = d
			else:
				c.penalty_team2_2 = d
		print(f"[SIM] Strafzeit ({card}) für Team {team} ({d}s) aktiviert.")

	def _end_timeout(self):
		c = self.controller
		if not c.is_running:
			c.toggle_start_stop()

	def _execute_event(self, ev: dict):
		c = self.controller
		action = ev.get("action", "").upper()

		if action == "START":
			if c.phase not in (2, 4):
				c.set_phase(2 if c.current_half == 1 else 4, "Simulation")
			if not c.is_running:
				c.toggle_start_stop()

		elif action == "GOAL":
			team = int(ev.get("team", 0))
			if team == 1:
				c.goal_team1()
			elif team == 2:
				c.goal_team2()
			if "score" in ev and ":" in str(ev["score"]):
				s1, s2 = map(int, str(ev["score"]).split(":"))
				c.score_team1 = min(19, s1)
				c.score_team2 = min(19, s2)
				print(f"[SIM] Spielstand laut Event auf {c.score_team1}:{c.score_team2} gesetzt.")

		elif action == "TIMEOUT":
			sim_timeout_sec = int(ev.get("duration_sim_sec", 10))
			if c.is_running:
				c.toggle_start_stop()  # Timeout = Countdown angehalten
			print(f"[SIM] Timeout aktiv für {sim_timeout_sec} simulierte Sekunden...")
			self._wait(sim_timeout_sec, then=self._end_timeout)

		elif action == "PENALTY":
			self._apply_penalty(int(ev.get("team", 0)), ev.get("card", "yellow"))

		elif action == "END_GAME":
			print("[SIM] Spielende durch Simulations-Event ausgelöst.")
			self._finish()

	def _start_halftime(self):
		c = self.controller
		print("[SIM] 1. Halbzeit beendet -> Halbzeitpause & Seitenwechsel.")
		# Pause: Uhr stoppt, Panel zeigt --:-- und tauscht die Seiten.
		# Die Tore bleiben beim richtigen Team - getauscht wird nur die Anzeige (Pico).
		c.set_phase(3, "Simulation")
		c.sides_swapped = True  # Simulation bedient den Drehregler nicht: Seiten immer tauschen
		self._halftime_done = True

		def start_second_half():
			c.set_phase(4, "Simulation")  # Uhr auf volle Halbzeitlänge, 2. Halbzeit
			c.is_running = True
			print("[SIM] 2. Halbzeit gestartet.")

		self._wait(self.halftime_break_sec, then=start_second_half)

	# ------------------------------------------------------------------ Schritt
	def step(self) -> bool:
		"""Einmal pro main()-Durchlauf aufrufen. Gibt False zurück, wenn die Simulation fertig ist."""
		if self.finished:
			return False

		c = self.controller

		# Laufende Wartezeit (Timeout / Halbzeitpause)
		if self._wait_until is not None:
			if time.monotonic() < self._wait_until:
				return True
			self._wait_until = None
			callback, self._on_wait_done = self._on_wait_done, None
			if callback:
				callback()

		# Ende der 1. Halbzeit
		if c.current_half == 1 and c.time_remaining <= 0 and not self._halftime_done:
			self._start_halftime()
			return True

		# Fällige Events abarbeiten
		elapsed = self._elapsed_game_sec()
		while self._event_idx < len(self.events) and self.events[self._event_idx][0] <= elapsed:
			ts, ev = self.events[self._event_idx]
			self._event_idx += 1
			print(f"[SIM @ {ev.get('time')}] Event: {ev}")
			self._execute_event(ev)
			if self.finished:
				return False
			if self._wait_until is not None:
				return True  # Timeout läuft; weitere Events danach

		# Reguläres Spielende (2. Halbzeit abgelaufen)
		if c.current_half == 2 and c.time_remaining <= 0 and not c.is_running:
			self._finish()
			return False

		return True


if __name__ == "__main__":
	# Komfort-Starter: entspricht "python3 Bedienpult1.py --sim <datei>"
	import argparse
	from Bedienpult1 import main

	parser = argparse.ArgumentParser(description="Kanu-Polo Spielsimulation (JSON) über die Bedienpult-main()-Loop")
	parser.add_argument("-f", "--file", default="simulation.json")
	main(sim_file=parser.parse_args().file)
