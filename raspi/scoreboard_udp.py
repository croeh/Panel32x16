#!/usr/bin/env python3
"""
scoreboard_udp.py - UDP-Sender fuer den RP2350-MINI(ETH), laeuft in einem eigenen Thread.

Der Sender haengt nur lesend am Bedienpult-Code: Er holt sich den Spielstand ueber eine Funktion
("get_snapshot"), fuer den ScoreboardController aus Bedienpult1.py gibt es fertig
snapshot_from_controller(). Am bestehenden Code muss nichts geaendert werden - es kommen nur
ein Import und eine Startzeile dazu.

Telegramm (ASCII, 43 Byte, ein UDP-Datagramm):
  	"ABABABABAB" |
	aktiv(1) | mm(2) | ss(2) | timeout(1) | halbzeit(1: 0=1.HZ, 1=2.HZ)|tore1(2) |tore2(2) |penalty1_1(1) |penalty1_2(1) |penalty2_1(1) |penalty2_2(1) | LED_bright(0-9) | pruefsumme(2 Hex) |
	"FFFFFFFF"

Pruefsumme = XOR ueber die 15 Nutzdaten-Bytes (aktiv ... LEdbright)   <- ANNAHME
Takt: 50 ms Start-Pause, senden, 50 ms Pause.

Einbinden in Bedienpult software über::

	from scoreboard_udp import start_for_controller		# oben bei den Imports
	...
	start_for_controller(controller) 			# in main(), nach dem Anlegen des Controllers

Der Thread liest den Spielstand ueber snapshot_from_controller() direkt aus dem
ScoreboardController (time_remaining, is_timeout, current_half, score_team1/2, penalty_team*_*).

Ziel-IP (oder broadcast) und Port stehen unten in DEFAULT_HOST / DEFAULT_PORT.
"""



import socket
import threading
import time
from dataclasses import dataclass

#DEFAULT_HOST = "192.168.1.101"	 # IP des RP2350
DEFAULT_HOST = "192.168.1.255"   # Broadcast
DEFAULT_PORT = 5005

PREAMBLE = "ABABABABAB"
POSTFIX = "FFFFFFFF"


@dataclass
class Snapshot:
	"""Momentaufnahme des Spielstands - alles, was ins Telegramm kommt."""
	active: bool = True
	minutes: int = 0
	seconds: int = 0
	timeout: bool = False
	second_half: bool = False
	goals1: int = 0
	goals2: int = 0
	penalty1_1: int = 0    # Team 1 Hauptstrafe
	penalty1_2: int = 0    # Team 1 Zusatzstrafe
	penalty2_1: int = 0    # Team 2 Hauptstrafe
	penalty2_2: int = 0    # Team 2 Zusatzstrafe
	led_bright: int = 9    # LED-Helligkeit 0..9


def _clamp(value, low, high):
	return max(low, min(high, int(value)))


def checksum(payload: str) -> int:
	"""XOR ueber alle Nutzdaten-Bytes (ANNAHME - an die echte Definition anpassen)."""
	value = 0
	for byte in payload.encode("ascii"):
		value ^= byte
	return value


def build_frame(s: Snapshot) -> bytes:
	payload = (
		f"{int(bool(s.active))}"
		f"{_clamp(s.minutes, 0, 99):02d}{_clamp(s.seconds, 0, 59):02d}"
		f"{int(bool(s.timeout))}"
		f"{int(bool(s.second_half))}"
		f"{_clamp(s.goals1, 0, 19):02d}{_clamp(s.goals2, 0, 19):02d}"
		f"{int(bool(s.penalty1_1))}{int(bool(s.penalty1_2))}{int(bool(s.penalty2_1))}{int(bool(s.penalty2_2))}{int(s.led_bright)}"
	)
	return f"{PREAMBLE}{payload}{checksum(payload):02X}{POSTFIX}".encode("ascii")





class ScoreboardUdpSender(threading.Thread):
	"""Sendet fortlaufend Telegramme. Fehler (Netz weg, Lesefehler) beenden den Thread nicht."""

	def __init__(self, get_snapshot, host=DEFAULT_HOST, port=DEFAULT_PORT,
				 start_gap=0.050, pause_gap=0.050, log=print):
		super().__init__(name="ScoreboardUdpSender", daemon=True)
		self._get_snapshot = get_snapshot
		self._addr = (host, port)
		self._start_gap = start_gap
		self._pause_gap = pause_gap
		self._log = log
		self._halt = threading.Event()
		self._last_log = {}				 # Fehlertyp -> Zeitpunkt der letzten Meldung

	def stop(self, timeout=1.0):
		self._halt.set()
		if self.is_alive() and threading.current_thread() is not self:
			self.join(timeout)

	def _report(self, kind, message):
		"""Fehler hoechstens alle 10 s melden, damit das Terminal nicht zugemuellt wird."""
		now = time.monotonic()
		if now - self._last_log.get(kind, -1e9) >= 10.0:
			self._last_log[kind] = now
			self._log(f"[UDP] {message}")

	def run(self):
		sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
		if self._addr[0].endswith(".255"):
			sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
		try:
			while not self._halt.is_set():
				if self._halt.wait(self._start_gap):		  # "Start 50 ms"
					break
				try:
					frame = build_frame(self._get_snapshot())
				except Exception as exc:					  # Lesefehler im Bedienpult-Code
					self._report("snapshot", f"Spielstand nicht lesbar: {exc!r}")
				else:
					try:
						sock.sendto(frame, self._addr)
					except OSError as exc:					# z.B. Netz nicht erreichbar
						self._report("send", f"Senden fehlgeschlagen: {exc}")
				if self._halt.wait(self._pause_gap):		  # "pause 50 ms"
					break
		finally:
			sock.close()


def snapshot_from_controller(controller) -> Snapshot:
	"""Liest den Spielstand aus dem ScoreboardController (nur lesend, nichts wird veraendert)."""
	remaining = int(controller.time_remaining)		# nur einmal lesen, damit mm und ss zusammenpassen
	return Snapshot(
		active=True,					# Anzeige immer aktiv
		minutes=remaining // 60,
		seconds=remaining % 60,
		timeout=bool(controller.is_timeout),
		second_half=(controller.current_half == 2),
		goals1=controller.score_team1,
		goals2=controller.score_team2,
		penalty1_1=0,
		penalty1_2=0,
		penalty2_1=0,
		penalty2_2=0,
		led_bright=9,
	)


def start_for_controller(controller, host=DEFAULT_HOST, port=DEFAULT_PORT):
	"""Startet den Sender-Thread fuer einen ScoreboardController und gibt den Thread zurueck."""
	sender = ScoreboardUdpSender(lambda: snapshot_from_controller(controller), host=host, port=port)
	sender.start()
	print ("UDP wird gestartet")
	return sender
