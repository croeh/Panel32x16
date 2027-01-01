#!/usr/bin/env python3
"""
hotspot.py - schaltet das Zuschauer-WLAN der Web-Anzeige (General Setup -> WLAN Live View).

Den Hotspot selbst betreibt der Dienst kanupolo-hotspot.service (als root, siehe kanupolo-hotspot.sh, eingerichtet
mit "setup.sh hotspot", das geht auch bei laufendem Bedienpult). Hier wird nur entschieden, wann er laufen soll. Name und Ein/Aus stehen in WebAnzeige.ini.

Spielende: Die Zuschauer im Hotspot sehen BYE_SEC lang einen Hinweis, dann verlieren sie ihren Platz.
- Ist kein Gerät da, das verbunden bleiben soll, geht der Hotspot für OFF_SEC aus und trennt alle. Danach kann sich jeder wieder anmelden.
- Wartet jemand oder ist eine Anzeige gekoppelt, bleibt der Hotspot an. Würden auch sie getrennt, kämen manche Handys
  nicht von selbst zurück, und der bisherige Zuschauer hätte den Platz gleich wieder.
Geht es vor Ablauf wieder in eine Halbzeit (Korrektur am
Pult), bleibt er an.
"""

import os
import shutil
import subprocess
import threading
import time

SERVICE = "kanupolo-hotspot.service"
HELPER = "/usr/local/sbin/kanupolo-hotspot"
STATUS_FILE = "/run/kanupolo-hotspot/status"
BYE_SEC = 10                        # so lange steht der Abschiedshinweis
OFF_SEC = 10                        # so lange ist der Hotspot danach aus (dazu kommt das Einschalten)
RETRY_SEC = 30                      # systemctl fehlgeschlagen: neuer Versuch
POLL_SEC = 0.5
HALVES, PHASE_END = (2, 4), 5       # wie in Bedienpult1.py


class Hotspot:
	def __init__(self, controller, web, log=print, clock=time.monotonic, run=None):
		self.controller = controller
		self.web = web                  # webanzeige.WebDisplay: enabled, hotspot_enabled, hotspot_name, hotspot_waiting(), hotspot_displays()
		self._log, self._clock = log, clock
		self._run = run or self._systemctl
		self._phase = None
		self._bye_at = None             # Ende des Abschiedshinweises
		self._off_until = None          # Pause nach einem Spiel
		self.kicks = 0                  # zählt die Trennungen nach einem Spiel (für die Warteliste der Web-Anzeige)
		self._applied = None            # Name, mit dem der Hotspot läuft; "" = aus, None = unbekannt
		self._retry_at = 0.0
		self._stop_evt = threading.Event()
		self._thread = threading.Thread(target=self._loop, name="hotspot", daemon=True)

	def start(self):
		self._thread.start()

	def stop(self):
		"""Bedienpult wird beendet: ohne Web-Anzeige braucht es auch keinen Hotspot."""
		self._stop_evt.set()
		if self._thread.is_alive():
			self._thread.join(timeout=2)
		if self.installed():
			self._run("stop")

	def installed(self) -> bool:
		return shutil.which("systemctl") is not None and os.path.exists(HELPER)

	def bye_seconds(self) -> int:
		"""Sekunden bis zum Abschalten, -1 = kein Abschied."""
		bye_at = self._bye_at
		if bye_at is None or not self._applied:
			return -1
		return max(0, round(bye_at - self._clock()))

	@property
	def paused(self) -> bool:
		return self._off_until is not None

	@property
	def status(self) -> str:
		"""Kurzer Text für das Menü; "an" = läuft."""
		if not self.installed():
			return "nicht eingerichtet"
		if not (self.web.enabled and self.web.hotspot_enabled):
			return "aus"
		if self._off_until is not None:
			return "kurze Pause nach dem Spiel"
		try:
			with open(STATUS_FILE, encoding="utf-8") as f:
				return f.read().strip() or "startet"
		except OSError:
			return "startet"

	# --- Ablauf ---
	def _loop(self):
		while not self._stop_evt.is_set():
			try:
				self.tick()
			except Exception as e:          # darf das Bedienpult nie stören
				self._log(f"[HOTSPOT] Fehler: {e!r}")
				self._stop_evt.wait(5)
			self._stop_evt.wait(POLL_SEC)

	def tick(self):
		now, phase = self._clock(), int(self.controller.phase)
		if phase == PHASE_END and self._phase != PHASE_END and self._bye_at is None and self._off_until is None:
			self._bye_at = now + BYE_SEC
			if self._applied:
				self._log(f"[HOTSPOT] Spielende: Zuschauer werden in {BYE_SEC} s getrennt.")
		elif phase in HALVES:
			self._bye_at = self._off_until = None
		self._phase = phase

		if self._bye_at is not None and now >= self._bye_at:
			waiting, displays = self.web.hotspot_waiting(), self.web.hotspot_displays()
			keep = waiting or displays
			self._bye_at, self._off_until = None, None if keep else now + OFF_SEC
			self.kicks += 1
			if keep and self._applied:
				self._log(f"[HOTSPOT] Zuschauer getrennt, WLAN bleibt an ({waiting} Wartende, {displays} Anzeigen).")
		if self._off_until is not None and now >= self._off_until:
			self._off_until = None

		wanted = ""
		if self.web.enabled and self.web.hotspot_enabled and self._off_until is None:
			wanted = self.web.hotspot_name
		if self.installed() and wanted != self._applied and now >= self._retry_at:
			if self._run("restart" if wanted else "stop"):
				self._applied = wanted
				self._log(f"[HOTSPOT] {f'WLAN {wanted!r} wird eingeschaltet' if wanted else 'ausgeschaltet'}.")
			else:
				self._retry_at = now + RETRY_SEC

	def _systemctl(self, action: str) -> bool:
		"""Genau diese beiden Aufrufe erlaubt die sudo-Regel aus setup.sh (Schritt hotspot)."""
		try:
			r = subprocess.run(["sudo", "-n", "/usr/bin/systemctl", "--no-block", action, SERVICE],
							   capture_output=True, text=True, timeout=15)
		except (OSError, subprocess.TimeoutExpired) as e:
			self._log(f"[HOTSPOT] {action} fehlgeschlagen: {e}")
			return False
		if r.returncode:
			self._log(f"[HOTSPOT] {action} fehlgeschlagen: {(r.stderr or r.stdout).strip()}")
		return r.returncode == 0
