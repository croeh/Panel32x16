#!/usr/bin/env python3
"""
scoreboard_udp.py - UDP-Sender fuer den RP2350-MINI(ETH), laeuft in einem eigenen Thread.

Der Sender haengt nur lesend am Bedienpult-Code: Er holt sich den Spielstand ueber eine Funktion
("get_snapshot"), fuer den ScoreboardController aus Bedienpult1.py gibt es fertig
snapshot_from_controller(). Am bestehenden Code muss nichts geaendert werden - es kommen nur
ein Import und eine Startzeile dazu.

Telegramm (ASCII, 40 Byte, ein UDP-Datagramm):
  	"ABABABABAB" |
	aktiv(1) | mm(2) | ss(2) | timeout(1) | halbzeit(1: 0=Seiten normal, 1=Seiten getauscht) | tore1(2) | tore2(2) |
	penalty1_1(1) | penalty1_2(1) | penalty2_1(1) | penalty2_2(1) | LED_bright(0-9) | phase(1-5) |
	shot(2: 00-60 oder "--") | shot_zaehlt(1) | pruefsumme(2 Hex) |
	"FFFFFFFF"

timeout: 1 = Countdown steht in einer Halbzeit (Pause/Stopp/Timeout ist dasselbe) -> Uhr am Panel rot
phase: 1 Vorbereitung, 2 1. Halbzeit, 3 Halbzeitpause (Panel zeigt --:--), 4 2. Halbzeit, 5 Spielende
halbzeit = Toranzeige getauscht (controller.sides_swapped: per Drehregler in der Pause oder automatisch).
Pruefsumme = XOR ueber die 20 Nutzdaten-Bytes (aktiv ... shot_zaehlt)
shot: "--" = Shot Clock aus (RESET bei Restspielzeit <= eingestellter Shot Clock). Der Pico versteht auch das alte Format
(37 Byte ohne shot); aeltere Firmware (bis v0.10) verwirft das neue - zuerst den Pico flashen.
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
import sys
import threading
import time
from dataclasses import dataclass

# DEFAULT_HOST = "192.168.1.101" # IP des RP2350
DEFAULT_HOST = "192.168.1.255"   # Broadcast
DEFAULT_PORT = 5005
# Telegramme immer über das Kabel zum Pico senden. Ist zusätzlich ein WLAN im selben Netz verbunden
# (z. B. Haus-WLAN 192.168.1.x, Route mit Metrik 600 < 700), ginge der Broadcast sonst über wlan0.
DEFAULT_IFACE = "eth0"

PREAMBLE = "ABABABABAB"
POSTFIX = "FFFFFFFF"

_BRIGHT_LOCK = threading.Lock()
DEFAULT_LED_BRIGHT = 4   # Standard-Helligkeit (Stufe 0..9) beim Start
_GLOBAL_LED_BRIGHT = DEFAULT_LED_BRIGHT
_ACTIVE_SENDER = None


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
	led_bright: int = DEFAULT_LED_BRIGHT    # LED-Helligkeit 0..9
	phase: int = 2         # Spielphase 1..5
	shot_clock: int | None = None   # Shot Clock in Sekunden, None = "--"
	shot_running: bool = False      # Shot Clock zaehlt gerade


def _clamp(value, low, high):
	return max(low, min(high, int(value)))


def set_led_bright(level: int, log=print) -> int:
	"""Setzt die LED-Helligkeit (0..9) threadsicher zur Laufzeit."""
	global _GLOBAL_LED_BRIGHT
	clamped = _clamp(level, 0, 9)
	with _BRIGHT_LOCK:
		_GLOBAL_LED_BRIGHT = clamped
	if log:
		log(f"[UDP] LED_bright auf {clamped} gesetzt")
	return clamped


def get_led_bright() -> int:
	"""Liest die aktuell eingestellte LED-Helligkeit (0..9)."""
	with _BRIGHT_LOCK:
		return _GLOBAL_LED_BRIGHT


def checksum(payload: str) -> int:
	"""XOR ueber alle Nutzdaten-Bytes (ANNAHME - an die echte Definition anpassen)."""
	value = 0
	for byte in payload.encode("ascii"):
		value ^= byte
	return value


def build_frame(s: Snapshot) -> bytes:
	bright = _clamp(s.led_bright, 0, 9)
	shot = "--" if s.shot_clock is None else f"{_clamp(s.shot_clock, 0, 60):02d}"
	payload = (
		f"{int(bool(s.active))}"
		f"{_clamp(s.minutes, 0, 99):02d}{_clamp(s.seconds, 0, 59):02d}"
		f"{int(bool(s.timeout))}"
		f"{int(bool(s.second_half))}"
		f"{_clamp(s.goals1, 0, 19):02d}{_clamp(s.goals2, 0, 19):02d}"
		f"{int(bool(s.penalty1_1))}{int(bool(s.penalty1_2))}{int(bool(s.penalty2_1))}{int(bool(s.penalty2_2))}{bright}"
		f"{_clamp(s.phase, 1, 5)}"
		f"{shot}{int(bool(s.shot_running))}"
	)
	return f"{PREAMBLE}{payload}{checksum(payload):02X}{POSTFIX}".encode("ascii")


def make_socket(addr, iface=DEFAULT_IFACE, log=print):
	"""UDP-Socket, bei Broadcast-Ziel mit SO_BROADCAST, an iface gebunden (falls vorhanden).
	Ohne iface (z. B. Simulation am Mac) wird ungebunden über die normale Route gesendet."""
	sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
	if addr[0].endswith(".255"):
		sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
	if iface and hasattr(socket, "SO_BINDTODEVICE"):
		try:
			sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, iface.encode())
		except OSError as exc:
			if log:
				log(f"[UDP] Senden nicht an {iface} gebunden ({exc}) - normale Route.")
	return sock


class ScoreboardUdpSender(threading.Thread):
	"""Sendet fortlaufend Telegramme. Fehler (Netz weg, Lesefehler) beenden den Thread nicht."""

	def __init__(self, get_snapshot, host=DEFAULT_HOST, port=DEFAULT_PORT,
				 start_gap=0.050, pause_gap=0.050, log=print, led_bright=None):
		super().__init__(name="ScoreboardUdpSender", daemon=True)
		self._get_snapshot = get_snapshot
		self._addr = (host, port)
		self._start_gap = start_gap
		self._pause_gap = pause_gap
		self._log = log
		self._halt = threading.Event()
		self._last_log = {}				 # Fehlertyp -> Zeitpunkt der letzten Meldung
		if led_bright is not None:
			set_led_bright(led_bright, log=None)

	def set_led_bright(self, level: int) -> int:
		return set_led_bright(level, log=self._log)

	def get_led_bright(self) -> int:
		return get_led_bright()

	def stop(self, timeout=1.0):
		self._halt.set()
		if self.is_alive() and threading.current_thread() is not self:
			self.join(timeout)

	def stop_and_blank(self, repeats=5, gap=0.05):
		"""Stoppt den Sender und schickt mehrere Telegramme mit aktiv=0, damit das Panel dunkel wird.
		Mehrfach, weil UDP einzelne Pakete verlieren kann."""
		self.stop()
		frame = build_frame(Snapshot(active=False, led_bright=get_led_bright()))
		sock = make_socket(self._addr, log=None)
		try:
			for _ in range(repeats):
				try:
					sock.sendto(frame, self._addr)
				except OSError as exc:
					self._log(f"[UDP] Panel-Aus-Telegramm nicht gesendet: {exc}")
					break
				time.sleep(gap)
		finally:
			sock.close()
		self._log("[UDP] Panel-LEDs ausgeschaltet (aktiv=0 gesendet).")

	def _report(self, kind, message):
		"""Fehler hoechstens alle 10 s melden, damit das Terminal nicht zugemuellt wird."""
		now = time.monotonic()
		if now - self._last_log.get(kind, -1e9) >= 10.0:
			self._last_log[kind] = now
			self._log(f"[UDP] {message}")

	def run(self):
		sock = make_socket(self._addr, log=self._log)
		try:
			while not self._halt.is_set():
				if self._halt.wait(self._start_gap):		  # "Start 50 ms"
					break
				try:
					snap = self._get_snapshot()
					snap.led_bright = get_led_bright()
					frame = build_frame(snap)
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


class _TerminalBrightListener(threading.Thread):
	"""Liest Befehle wie 'LED_bright 5' oder 'LED_bright+5' aus dem Terminal. um so die Helligkeit regulieren zu können"""

	def __init__(self, stop_event: threading.Event, log=print):
		super().__init__(name="TerminalBrightListener", daemon=True)
		self._stop_event = stop_event
		self._log = log

	def run(self):
		if not sys.stdin or not sys.stdin.isatty():
			return
		self._log("[UDP] Terminal-Befehl aktiv: 'LED_bright <0..9>' oder 'LED_bright+<0..9>'")
		while not self._stop_event.is_set():
			try:
				line = sys.stdin.readline()
			except Exception:
				break
			if not line:  # EOF
				break

			cmd = line.strip()
			if not cmd:
				continue

			lower = cmd.lower()
			prefix = "led_bright"

			try:
				if lower.startswith(prefix):
					rest = cmd[len(prefix):].strip()
					if rest.startswith("+"):
						rest = rest[1:].strip()
					if rest.isdigit():
						level = int(rest)
						if 0 <= level <= 9:
							set_led_bright(level, log=self._log)
						else:
							self._log("[UDP] Bitte Wert zwischen 0 und 9 angeben.")
					else:
						self._log("[UDP] Format: LED_bright 5 oder LED_bright+5 (0..9)")
				elif lower in ("led_bright?", "status"):
					self._log(f"[UDP] Aktuelles LED_bright: {get_led_bright()}")
				else:
					self._log("[UDP] Unbekannter Befehl. Nutze: LED_bright <0..9> oder LED_bright+<0..9>")
			except ValueError:
				self._log("[UDP] Ungueltiger Zahlenwert. Nutze: LED_bright <0..9>")


def snapshot_from_controller(controller) -> Snapshot:
	"""Liest den Spielstand aus dem ScoreboardController (nur lesend, nichts wird veraendert)."""
	remaining = int(controller.time_remaining)		# nur einmal lesen, damit mm und ss zusammenpassen
	phase = int(getattr(controller, "phase", 2))
	return Snapshot(
		active=bool(getattr(controller, "leds_enabled", True)),	# False = Panel-LEDs aus
		minutes=remaining // 60,
		seconds=remaining % 60,
		timeout=bool(controller.is_timeout),
		second_half=bool(getattr(controller, "sides_swapped", phase >= 3)),	# Toranzeige getauscht
		goals1=controller.score_team1,
		goals2=controller.score_team2,
		penalty1_1=0,
		penalty1_2=0,
		penalty2_1=0,
		penalty2_2=0,
		led_bright=get_led_bright(),
		phase=phase,
		shot_clock=None if getattr(controller, "shot_off", True) else controller.shot_clock,
		shot_running=bool(getattr(controller, "shot_ticking", False)),
	)


def start_for_controller(controller, host=DEFAULT_HOST, port=DEFAULT_PORT, enable_terminal=True):
	"""Startet den Sender-Thread fuer einen ScoreboardController und gibt den Thread zurueck."""
	global _ACTIVE_SENDER
	sender = ScoreboardUdpSender(
		lambda: snapshot_from_controller(controller),
		host=host,
		port=port,
	)
	_ACTIVE_SENDER = sender
	sender.start()
	print("UDP wird gestartet")

	if enable_terminal:
		listener = _TerminalBrightListener(sender._halt)
		listener.start()

	return sender