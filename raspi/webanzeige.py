#!/usr/bin/env python3
"""
webanzeige.py - zeigt den Spielstand live im Browser (Handy, Tablet, Beamer), nur zum Anschauen.

  http://<IP des Pi>:8080/        die Seite
  http://<IP des Pi>:8080/invite  Name des Hotspots und QR-Code für den Punkt "Einladen" (JSON)
  http://<IP des Pi>:8080/state   aktueller Stand als JSON (zum Prüfen oder für andere Programme)

Funktionsweise: Die Seite wird einmal geladen und hält dann eine Verbindung offen (Server-Sent Events,
/events). Der Pi schickt darüber nur bei einer Änderung rund 250 Byte - einmal erzeugt, an alle verteilt.
Alles läuft in einem einzigen Thread und ohne Zusatzpakete; der Controller wird nur gelesen.

Begrenzung der Zuschauer: Jedes Gerät (IP-Adresse) mit offener /events-Verbindung belegt einen Platz (max_viewers).
- Alle Plätze belegt: Die Seite lädt trotzdem, zeigt den Rang in der Warteliste und fragt etwa alle 10 s nach.
  Ein freier Platz geht der Reihe nach an die Wartenden. Wer nicht mehr nachfragt, verliert seinen Rang (WAIT_SEC).
- Nach dem Spiel verlieren die Zuschauer im Hotspot ihren Platz und stellen sich hinter den Wartenden an.
- Seite im Hintergrund oder Handy gesperrt: Die Seite gibt ihren Platz selbst frei und holt ihn sich zurück.
- Gerät außer Reichweite: Der Platz wird nach spätestens etwa 25 s frei.
Ein/Aus und die Anzahl stehen im Menü General Setup -> Mobile Device, gespeichert in WebAnzeige.ini.

Gekoppelte Anzeigen (z. B. iPads als Anzeigetafel): Wer den QR-Code am Pult scannt oder das Passwort eingibt, öffnet die
Seite als /d?k=<Schlüssel> und kann wählen, was sie groß zeigt (nur Minuten, nur Team links ...). Der Schlüssel steht in
der Adresse, damit er auch beim "Zum Home-Bildschirm" mitkommt. Anzeigen belegen keinen Zuschauerplatz und bleiben nach
dem Spiel verbunden. Das WLAN ist offen: Der Schutz reicht für die Wahl der Ansicht, nicht für Geheimes.

Hotspot (hotspot.py, kanupolo-hotspot.sh): Zuschauer im eigenen WLAN des Pults landen mit jeder Adresse hier und werden
auf http://10.42.0.1:8080/ geleitet; daran erkennen viele Handys eine Anmeldeseite und öffnen sie von selbst.
Nach dem Spielende bekommen nur sie den Hinweis, dass das WLAN gleich getrennt wird.

Einbinden (siehe Bedienpult1.py):
	web = start_web(controller)     ...     web.stop()

Ausprobieren ohne Hardware, z. B. am Mac:   python3 webanzeige.py --demo
"""

import asyncio
import configparser
import json
import os
import random
import re
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs

import qr
from hotspot import Hotspot

PORT = 8080                         # unter 1024 (z. B. 80) dürfte nur root öffnen
MAX_VIEWERS = 10                    # höchster im Menü einstellbarer Wert (1..MAX_VIEWERS)
DEFAULT_MAX_VIEWERS = 8
HOTSPOT_IP = "10.42.0.1"             # Adresse des Pults im Hotspot, wie in kanupolo-hotspot.sh
DEFAULT_HOTSPOT_NAME = "Kanupolo"
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "WebAnzeige.ini")
SECTION = "WebAnzeige"

POLL_SEC = 0.1                      # so oft wird der Spielstand auf Änderungen geprüft
HEARTBEAT_SEC = 5                   # ohne Änderung trotzdem senden: erkennt abgerissene Verbindungen
RETRY_MS = 2000                     # Browser verbindet nach einem Abriss nach dieser Zeit neu
FULL_RETRY_MS = (8000, 12000)       # Wartende fragen zufällig verteilt nach, nicht alle gleichzeitig
WAIT_SEC = 30                       # so lange nach der letzten Nachfrage gilt der Rang in der Warteliste
KICK_HOLD_SEC = 30                  # so lange bekommt ein Zuschauer nach dem Spiel keinen neuen Platz
PAIR_TRIES, PAIR_BLOCK_SEC = 5, 60  # so viele falsche Passwörter je Gerät, dann Pause
MAX_KNOWN_DISPLAYS = 20
REQUEST_TIMEOUT_SEC = 5
MAX_BACKLOG = 16 * 1024             # so viel darf sich bei einem langsamen Gerät stauen, dann wird getrennt
EXTRA_CONNECTIONS = 30              # Verbindungen über die Plätze hinaus (Seite laden, Wartende)
RESTART_SEC = 5                     # Port belegt o. Ä.: neuer Versuch nach dieser Zeit

PHASE_NAMES = {1: "Vorbereitung", 2: "1. Halbzeit", 3: "Halbzeitpause", 4: "2. Halbzeit", 5: "Spielende"}


def view_state(c) -> dict:
	"""Das, was Display und Panel zeigen, fertig nach links/rechts sortiert (Seitentausch wie dort)."""
	remaining, phase = int(c.time_remaining), int(c.phase)
	score = {1: c.score_team1, 2: c.score_team2}
	pen = {1: (c.penalty_team1_1, c.penalty_team1_2), 2: (c.penalty_team2_1, c.penalty_team2_2)}

	def side(team):
		return {"name": c.team_name(team), "goals": "-" if phase == 1 else str(score[team]), "pen": pen[team]}

	left, right = (2, 1) if c.sides_swapped else (1, 2)
	shot = None                     # nur in den Halbzeiten, wie auf dem Panel
	if phase in (2, 4):
		shot = "--" if c.shot_off else f"{c.shot_clock:02d}"
	return {
		"phase": PHASE_NAMES.get(phase, ""),
		"time": "--:--" if phase in (1, 3) else f"{remaining // 60:02d}:{remaining % 60:02d}",
		"running": bool(c.is_running),
		"timeout": bool(c.is_timeout),
		"left": side(left),
		"right": side(right),
		"shot": shot,
		"shot_running": bool(c.shot_ticking),
	}


def own_ip() -> str:
	"""IP der Schnittstelle, über die der Pi ins Netz geht ("" = kein Netz). Sendet nichts."""
	with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
		try:
			s.connect(("8.8.8.8", 53))
			return s.getsockname()[0]
		except OSError:
			return ""


def _event(name: str, data: str, retry_ms: int) -> bytes:
	return f"retry: {retry_ms}\nevent: {name}\ndata: {data}\n\n".encode()


class WebDisplay(threading.Thread):
	"""Webserver im eigenen Thread. Fehler bleiben hier und stören das Bedienpult nicht."""

	def __init__(self, controller, port=PORT, config_file=CONFIG_FILE, log=print):
		super().__init__(name="web", daemon=True)
		self.controller = controller
		self.port = port
		self.enabled = True
		self.max_viewers = DEFAULT_MAX_VIEWERS
		self.hotspot_enabled = True
		self.hotspot_name = DEFAULT_HOTSPOT_NAME
		self.pair_password = ""         # sechs Ziffern, zum Eintippen
		self.pair_key = ""              # steht im QR-Code und in der Adresse gekoppelter Anzeigen
		self._display_ips = []          # gekoppelte Geräte: bekommen keine "Anmeldeseite" mehr
		self.hotspot = None             # hotspot.Hotspot, von start_web gesetzt
		self.error = ""                 # Grund, falls der Server nicht läuft
		self._config_file = config_file
		self._log = log
		self._stop_evt = threading.Event()
		self._viewers = {}              # writer -> (IP, im Hotspot?); Reihenfolge = Reihenfolge der Ankunft
		self._waiting = {}              # IP -> (gültig bis, im Hotspot?); Reihenfolge = Rang
		self._displays = {}             # gekoppelte Anzeigen: writer -> (IP, im Hotspot?)
		self._kicked = {}               # IP -> bis dahin kein neuer Platz
		self._displays_key = ""
		self._pair_fails = {}           # IP -> (falsche Passwörter, gesperrt bis)
		self._connections = 0
		self._last_json = ""
		self._load()
		if not (self.pair_password and self.pair_key):
			self.new_pairing()

	# --- vom Menü aus benutzt ---
	@property
	def viewers(self) -> int:
		return len(self._devices())

	@property
	def displays(self) -> int:
		return len({ip for ip, _in_hotspot in list(self._displays.values())})

	def new_pairing(self):
		"""Neues Passwort und neuer Schlüssel: Alle Anzeigen müssen neu gekoppelt werden."""
		self.pair_password = f"{secrets.randbelow(10 ** 6):06d}"
		self.pair_key = secrets.token_hex(8)
		self._display_ips = []
		self._save()

	def pair_url(self) -> str:
		return f"http://{HOTSPOT_IP}:{self.port}/d?k={self.pair_key}"

	def _devices(self) -> list:
		"""IPs der Zuschauer in der Reihenfolge der Ankunft; zwei Fenster auf einem Gerät zählen einmal."""
		return list(dict.fromkeys(ip for ip, _in_hotspot in list(self._viewers.values())))

	def set_enabled(self, on: bool):
		self.enabled = bool(on)
		self._save()
		self._log(f"[WEB] Web-Anzeige {'ein' if on else 'aus'}geschaltet.")

	def set_max_viewers(self, count: int):
		"""Gilt sofort; sind es jetzt zu viele, müssen die zuletzt Gekommenen warten."""
		self.max_viewers = max(1, min(MAX_VIEWERS, count))
		self._save()
		self._log(f"[WEB] Höchstens {self.max_viewers} Zuschauer.")

	def set_hotspot(self, on: bool):
		self.hotspot_enabled = bool(on)
		self._save()

	def set_hotspot_name(self, name: str):
		self.hotspot_name = name.strip() or DEFAULT_HOTSPOT_NAME
		self._save()

	def stop(self):
		if self.hotspot:
			self.hotspot.stop()
		self._stop_evt.set()
		if self.is_alive():
			self.join(timeout=2)

	# --- Einstellungen ---
	def _load(self):
		cfg = configparser.ConfigParser(interpolation=None)     # "%" im Namen erlaubt
		try:
			cfg.read(self._config_file, encoding="utf-8-sig")
			self.enabled = cfg.getboolean(SECTION, "aktiv", fallback=True)
			self.max_viewers = max(1, min(MAX_VIEWERS, cfg.getint(SECTION, "max_zuschauer", fallback=DEFAULT_MAX_VIEWERS)))
			self.hotspot_enabled = cfg.getboolean(SECTION, "hotspot", fallback=True)
			self.pair_password = cfg.get(SECTION, "kopplung_passwort", fallback="").strip()
			self.pair_key = cfg.get(SECTION, "kopplung_schluessel", fallback="").strip()
			self._display_ips = cfg.get(SECTION, "kopplung_geraete", fallback="").split()
			self.hotspot_name = cfg.get(SECTION, "hotspot_name", fallback="").strip() or DEFAULT_HOTSPOT_NAME
		except (configparser.Error, ValueError, OSError) as e:
			self._log(f"[WEB] {self._config_file} nicht lesbar ({e}) - Standardwerte.")

	def _save(self):
		if self._config_file == os.devnull:         # Demo
			return
		tmp = f"{self._config_file}.tmp"
		try:
			with open(tmp, "w", encoding="utf-8") as f:
				f.write("; Web-Anzeige: 1 = ein, 0 = aus; Zahl der Zuschauer, die gleichzeitig zusehen dürfen;\n"
						"; hotspot: eigenes WLAN für Zuschauer, hotspot_name: sein Name (höchstens 32 Zeichen)\n"
						f"[{SECTION}]\naktiv = {int(self.enabled)}\nmax_zuschauer = {self.max_viewers}\n"
						f"hotspot = {int(self.hotspot_enabled)}\nhotspot_name = {self.hotspot_name}\n"
						f"kopplung_passwort = {self.pair_password}\nkopplung_schluessel = {self.pair_key}\n"
						f"kopplung_geraete = {' '.join(self._display_ips)}\n")
				f.flush()
				os.fsync(f.fileno())
			os.replace(tmp, self._config_file)
		except OSError as e:
			self._log(f"[WEB] Einstellungen nicht gespeichert: {e}")

	# --- Server ---
	def run(self):
		while not self._stop_evt.is_set():
			if self.enabled:
				try:
					asyncio.run(self._serve())
					self.error = ""
				except Exception as e:
					if str(e) != self.error:        # denselben Fehler nur einmal melden
						self._log(f"[WEB] Web-Anzeige läuft nicht: {e}")
					self.error = str(e)
					self._stop_evt.wait(RESTART_SEC)
			else:
				self._stop_evt.wait(0.2)

	async def _serve(self):
		self._viewers.clear()
		self._waiting.clear()
		self._displays.clear()
		self._connections = 0
		kicks = self.hotspot.kicks if self.hotspot else 0
		server = await asyncio.start_server(self._serve_client, "0.0.0.0", self.port, limit=8192)
		self.error = ""
		self._log(f"[WEB] Web-Anzeige: http://{own_ip() or '<IP>'}:{self.port}/ (höchstens {self.max_viewers} Zuschauer)")
		last_sent, last_bye = 0.0, False
		try:
			while self.enabled and not self._stop_evt.is_set():
				data = json.dumps(view_state(self.controller), ensure_ascii=False, separators=(",", ":"))
				now = time.monotonic()
				if data != self._last_json or now - last_sent >= HEARTBEAT_SEC:
					self._last_json, last_sent = data, now
					self._broadcast(_event("state", data, RETRY_MS))
				bye = self._bye_seconds()
				if (bye >= 0) != last_bye:
					last_bye = bye >= 0
					self._broadcast(self._bye_event(bye), hotspot_only=True)
				if self.hotspot and self.hotspot.kicks != kicks:
					kicks = self.hotspot.kicks
					self._drop_hotspot_viewers()
				self._enforce_limit()
				self._check_displays()
				await asyncio.sleep(POLL_SEC)
		finally:
			server.close()
			for writer in [*self._viewers, *self._displays]:
				writer.transport.abort()
			self._viewers.clear()
			self._displays.clear()

	def _bye_seconds(self) -> int:
		return self.hotspot.bye_seconds() if self.hotspot else -1

	@staticmethod
	def _bye_event(seconds: int) -> bytes:
		"""Sekunden bis zur Trennung vom Hotspot, -1 = kein Abschied (mehr)."""
		return _event("bye", str(seconds), RETRY_MS)

	def _broadcast(self, message: bytes, hotspot_only: bool = False):
		targets = [w for w, (_ip, in_hotspot) in self._viewers.items() if in_hotspot or not hotspot_only]
		for writer in targets if hotspot_only else [*targets, *self._displays]:
			if writer.transport.get_write_buffer_size() > MAX_BACKLOG:
				self._drop(writer)          # Gerät nimmt nichts mehr an; der Browser verbindet selbst neu
			else:
				writer.write(message)

	def _enforce_limit(self):
		"""Limit im Menü verkleinert: Die zuletzt Gekommenen müssen warten."""
		for ip in self._devices()[self.max_viewers:]:
			for writer, (viewer_ip, in_hotspot) in list(self._viewers.items()):
				if viewer_ip == ip:
					writer.write(self._full_event(self._queue(ip, in_hotspot)))
					del self._viewers[writer]
					writer.close()

	def hotspot_waiting(self) -> int:
		"""Zahl der Geräte im Hotspot, die gerade auf einen Platz warten."""
		now = time.monotonic()
		return sum(in_hotspot and until > now for until, in_hotspot in list(self._waiting.values()))

	def hotspot_displays(self) -> int:
		"""Zahl der gekoppelten Anzeigen im Hotspot."""
		return len({ip for ip, in_hotspot in list(self._displays.values()) if in_hotspot})

	def _check_displays(self):
		"""Neu gekoppelt: Verbindungen mit dem alten Schlüssel beenden."""
		if self._displays and self._displays_key != self.pair_key:
			for writer in list(self._displays):
				self._drop(writer)
		self._displays_key = self.pair_key

	def _pair(self, ip: str, password: str) -> bytes:
		"""Passwort prüfen: {"url"} oder {"error"}."""
		now = time.monotonic()
		fails, blocked_until = self._pair_fails.get(ip, (0, 0.0))
		if now < blocked_until:
			return json.dumps({"error": "Zu viele Versuche. Bitte eine Minute warten."}).encode()
		if secrets.compare_digest(password.encode(), self.pair_password.encode()):
			self._pair_fails.pop(ip, None)
			return json.dumps({"url": f"/d?k={self.pair_key}"}).encode()
		fails += 1
		if len(self._pair_fails) > 200:
			self._pair_fails.clear()
		self._pair_fails[ip] = (0, now + PAIR_BLOCK_SEC) if fails >= PAIR_TRIES else (fails, 0.0)
		return json.dumps({"error": "Das Passwort stimmt nicht."}).encode()

	def _remember_display(self, ip: str):
		if ip not in self._display_ips:
			self._display_ips = [*self._display_ips, ip][-MAX_KNOWN_DISPLAYS:]
			self._save()

	def _drop_hotspot_viewers(self):
		"""Nach dem Spiel: Plätze im Hotspot frei machen, die Wartenden behalten ihren Rang."""
		now = time.monotonic()
		self._kicked = {ip: now + KICK_HOLD_SEC for ip, in_hotspot in self._viewers.values() if in_hotspot}
		for writer, (_ip, in_hotspot) in list(self._viewers.items()):
			if in_hotspot:
				self._drop(writer)

	def _rank(self, ip: str) -> int:
		"""Zahl der Wartenden vor diesem Gerät."""
		now = time.monotonic()
		self._waiting = {i: w for i, w in self._waiting.items() if w[0] > now}
		ips = list(self._waiting)
		return ips.index(ip) if ip in self._waiting else len(ips)

	def _queue(self, ip: str, in_hotspot: bool) -> int:
		"""In die Warteliste eintragen oder den Eintrag verlängern. Rückgabe: Rang ab 1."""
		rank = self._rank(ip)
		self._waiting[ip] = (time.monotonic() + WAIT_SEC, in_hotspot)
		return rank + 1

	def _admit(self, ip: str) -> bool:
		devices = self._devices()
		return ip in devices or len(devices) + self._rank(ip) < self.max_viewers

	def _drop(self, writer):
		self._viewers.pop(writer, None)
		self._displays.pop(writer, None)
		writer.transport.abort()

	@staticmethod
	def _full_event(rank: int) -> bytes:
		"""Rang in der Warteliste, 0 = Hotspot wird gerade getrennt."""
		return _event("full", str(rank), random.randint(*FULL_RETRY_MS))

	async def _serve_client(self, reader, writer):
		if self._connections >= self.max_viewers + EXTRA_CONNECTIONS:
			writer.transport.abort()
			return
		self._connections += 1
		try:
			request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), REQUEST_TIMEOUT_SEC)
			method, target = request.split(b"\r\n", 1)[0].decode("latin-1").split(" ")[:2]
			path, _, query = target.partition("?")
			query = {k: v[0] for k, v in parse_qs(query).items()}
			ip = writer.get_extra_info("peername")[0]
			host = re.search(rb"\r\nhost:[ \t]*([^\r\n]*)", request, re.IGNORECASE)
			in_hotspot = writer.get_extra_info("sockname")[0] == HOTSPOT_IP
			if in_hotspot and ip in self._display_ips and path == "/hotspot-detect.html":     # iPad/iPhone: "Internet ist da"
				self._reply(writer, "200 OK", "text/html", b"<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>")
			elif in_hotspot and ip in self._display_ips and path in ("/generate_204", "/gen_204"):    # Android
				self._reply(writer, "204 No Content", "text/plain", b"")
			elif in_hotspot and (host is None or host[1].decode("latin-1").strip() != f"{HOTSPOT_IP}:{self.port}"):
				self._reply(writer, "302 Found", "text/plain", b"", f"Location: http://{HOTSPOT_IP}:{self.port}/\r\n")
			elif method != "GET":
				self._reply(writer, "405 Method Not Allowed", "text/plain", b"nur GET\n")
			elif path in ("/", "/d"):
				self._reply(writer, "200 OK", "text/html; charset=utf-8", PAGE)
			elif path == "/state":
				self._reply(writer, "200 OK", "application/json", self._last_json.encode())
			elif path == "/pair":
				self._reply(writer, "200 OK", "application/json", self._pair(ip, query.get("p", "")))
			elif path == "/invite":
				self._reply(writer, "200 OK", "application/json", self._invite())
			elif path == "/events":
				if "k" in query:
					await self._display_events(reader, writer, ip, in_hotspot, query["k"])
				else:
					await self._events(reader, writer, in_hotspot)
				return
			else:
				self._reply(writer, "404 Not Found", "text/plain", b"nicht gefunden\n")
			await asyncio.wait_for(writer.drain(), REQUEST_TIMEOUT_SEC)
		except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
			pass                                # abgebrochene oder unsinnige Anfrage
		finally:
			self._connections -= 1
			self._viewers.pop(writer, None)
			self._displays.pop(writer, None)
			writer.close()

	def _invite(self) -> bytes:
		"""Einladung ins Zuschauer-WLAN; ohne laufenden Hotspot leerer Name."""
		name = self.hotspot_name if self.hotspot and self.hotspot.status == "an" else ""
		return json.dumps({"name": name, "svg": qr.svg(qr.wifi_text(name)) if name else "",
						   "url": f"http://{HOTSPOT_IP}:{self.port}"}).encode()

	@staticmethod
	def _reply(writer, status: str, content_type: str, body: bytes, extra: str = ""):
		writer.write(f"HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\n"
					 f"{extra}Cache-Control: no-store\r\nConnection: close\r\n\r\n".encode() + body)

	@staticmethod
	def _start_events(writer):
		writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream; charset=utf-8\r\n"
					 b"Cache-Control: no-store\r\nConnection: close\r\n\r\n")
		sock = writer.get_extra_info("socket")
		if sock and hasattr(socket, "TCP_USER_TIMEOUT"):    # Linux: Gerät weg -> Platz nach 20 s frei
			sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 20000)

	async def _display_events(self, reader, writer, ip: str, in_hotspot: bool, key: str):
		self._start_events(writer)
		if not secrets.compare_digest(key.encode(), self.pair_key.encode()):
			writer.write(_event("unpaired", "1", random.randint(*FULL_RETRY_MS)))
			return
		if in_hotspot:
			self._remember_display(ip)
		self._displays[writer] = (ip, in_hotspot)
		writer.write(_event("state", self._last_json, RETRY_MS))
		while await reader.read(1024):
			pass

	async def _events(self, reader, writer, in_hotspot: bool):
		self._start_events(writer)
		ip = writer.get_extra_info("peername")[0]
		if in_hotspot and (self.hotspot and self.hotspot.paused or self._kicked.get(ip, 0) > time.monotonic()):
			writer.write(self._full_event(0))   # niemand soll in den letzten Sekunden noch einen Platz bekommen
			return
		if not self._admit(ip):                 # Verbindung endet, der Browser fragt später wieder nach
			writer.write(self._full_event(self._queue(ip, in_hotspot)))
			return
		self._waiting.pop(ip, None)
		self._viewers[writer] = (ip, in_hotspot)
		writer.write(_event("state", self._last_json, RETRY_MS))
		writer.write(self._bye_event(self._bye_seconds() if in_hotspot else -1))
		while await reader.read(1024):              # kehrt zurück, wenn der Browser die Verbindung schließt
			pass


def start_web(controller) -> WebDisplay:
	web = WebDisplay(controller)
	web.hotspot = Hotspot(controller, web)
	web.start()
	web.hotspot.start()
	return web


PAGE = """<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black">
<title>Kanupolo live</title>
<link rel="icon" href="data:,">
<style>
:root { --go: #2be04b; --stop: #ff4b3e; --dim: #9aa3ad; }
* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; }
body { background: #0b0d10; color: #fff; font-family: system-ui, sans-serif; font-variant-numeric: tabular-nums; }
main { min-height: 100%; padding: 2vmin 4vmin 60px; display: grid; gap: 1vmin 3vmin; align-content: center;
	grid-template-columns: 1fr 1fr; grid-template-areas: "phase phase" "time time" "left right" "shot shot"; text-align: center; }
#phase { grid-area: phase; font-size: max(18px, 4vmin); color: var(--dim); }
#phase b { color: var(--stop); }
#time { grid-area: time; font-size: min(30vw, 34vh); line-height: 1; font-weight: 700; color: var(--dim); }
#left { grid-area: left; } #right { grid-area: right; }
#shot { grid-area: shot; font-size: max(18px, 4vmin); color: var(--dim); min-height: 3.2em; }
#shot b { display: block; font-size: 2.2em; line-height: 1.1; color: var(--stop); }
.name { font-size: max(20px, 6vmin); font-weight: 600; overflow-wrap: anywhere; }
.goals { font-size: min(28vw, 28vh); line-height: 1; font-weight: 700; color: var(--go); }
.pen { min-height: 1.6em; font-size: max(17px, 3.6vmin); }
.pen span { display: inline-block; margin: 0 .2em; padding: .1em .5em; border-radius: .3em; background: #ffd23e; color: #111; font-weight: 600; }
#time.go, #shot b.go { color: var(--go); }
#time.stop { color: var(--stop); }
@media (orientation: landscape) {     /* Shot Clock zwischen die Tore, damit alles ohne Scrollen passt */
	main { grid-template-columns: 1fr auto 1fr; grid-template-areas: "phase phase phase" "time time time" "left shot right"; }
	#shot { align-self: center; min-width: 6em; }
}
#bar { position: fixed; bottom: 10px; left: 0; right: 0; display: flex; justify-content: center; gap: 10px; }
@media (orientation: landscape) and (max-height: 500px) {     /* Handy quer: unten ist kein Platz */
	#bar { top: 8px; bottom: auto; justify-content: space-between; padding: 0 10px; }
	main { padding-bottom: 2vmin; }
}
#bar[hidden], #pair[hidden], #views[hidden], #big[hidden] { display: none; }
button { font: inherit; font-size: 17px; min-height: 44px; padding: 0 20px; border: 1px solid #56606b; border-radius: 22px; background: #1a1f26; color: #fff; }
#invite, #pair, #views { position: fixed; inset: 0; z-index: 2; overflow: auto; padding: 16px; background: #0b0d10; text-align: center; font-size: 18px; line-height: 1.4; }
#invite[hidden] { display: none; }
#invite h2, #pair h2, #views h2 { margin: 0 0 8px; font-size: 22px; }
#invite p, #pair p, #views p { margin: 10px auto; max-width: 32em; overflow-wrap: anywhere; }
#qr svg { display: block; margin: 0 auto; width: min(82vw, 58vh); height: min(82vw, 58vh); border-radius: 8px; }
#pair input { width: 8em; padding: 8px; font: inherit; font-size: 28px; text-align: center; letter-spacing: .1em; }
#views { padding-top: max(16px, 6vh); }
#viewList { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; max-width: 700px; margin: 16px auto; }
#viewList button[aria-pressed=true] { background: #2be04b; border-color: #2be04b; color: #111; }
/* gekoppelte Anzeige mit nur einem Inhalt, bildschirmfüllend */
#big { position: fixed; inset: 0; display: flex; align-items: center; justify-content: center; font-weight: 700; line-height: 1; white-space: nowrap; color: var(--dim); }
#big.go { color: var(--go); } #big.stop { color: var(--stop); }
body.single main { display: none; }
body.team main { height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: space-evenly; padding: 1vh 2vw; }
body.team main > * { display: none; }
body.team[data-view=links] #left, body.team[data-view=rechts] #right { display: contents; }
body.team .name { font-size: min(16vh, 13vw); line-height: 1.05; }
body.team .goals { font-size: min(62vh, 70vw); line-height: .95; }
body.team .pen { font-size: min(9vh, 7vw); }
main.stale, #big.stale { opacity: .3; }
#note { position: fixed; left: 0; right: 0; bottom: 0; padding: 14px; background: #ffd23e; color: #111; text-align: center; font-size: 18px; }
#note[hidden], #bye[hidden] { display: none; }
#bye { position: fixed; left: 0; right: 0; top: 0; padding: 16px; background: #1f6feb; color: #fff; text-align: center; font-size: 20px; line-height: 1.35; }
</style>
</head>
<body>
<main id="board" class="stale">
	<div id="phase">&nbsp;</div>
	<div id="time">--:--</div>
	<section id="left"><div class="name">&nbsp;</div><div class="goals">-</div><div class="pen"></div></section>
	<section id="right"><div class="name">&nbsp;</div><div class="goals">-</div><div class="pen"></div></section>
	<div id="shot"></div>
</main>
<div id="big" hidden></div>
<div id="bar"><button id="share" type="button">Einladen</button><button id="pairOpen" type="button">Als Anzeige koppeln</button></div>
<form id="pair" role="dialog" aria-modal="true" aria-labelledby="pairTitle" hidden>
	<h2 id="pairTitle">Als Anzeige koppeln</h2>
	<p>Das Passwort steht am Bedienpult unter General Setup, Mobile Device, Anzeige koppeln.</p>
	<p><input id="pairInput" inputmode="numeric" autocomplete="off" maxlength="6" aria-label="Passwort"></p>
	<p id="pairError" role="alert"></p>
	<button type="submit">Koppeln</button> <button id="pairClose" type="button">Abbrechen</button>
</form>
<div id="views" role="dialog" aria-modal="true" aria-labelledby="viewsTitle" hidden>
	<h2 id="viewsTitle">Was soll dieses Gerät zeigen?</h2>
	<div id="viewList"></div>
	<button id="full" type="button">Vollbild</button> <button id="viewsClose" type="button">Schließen</button>
	<p>Zum Ändern später einfach auf den Bildschirm tippen.</p>
</div>
<div id="invite" role="dialog" aria-modal="true" aria-labelledby="inviteTitle" hidden>
	<h2 id="inviteTitle">Zuschauen einladen</h2>
	<div id="qr"></div>
	<p id="inviteText"></p>
	<button id="inviteClose" type="button">Zurück zum Spielstand</button>
</div>
<div id="bye" role="status" hidden></div>
<div id="note" role="status">Verbinde …</div>
<script>
const $ = id => document.getElementById(id);
const key = location.pathname === "/d" ? new URLSearchParams(location.search).get("k") : null;     // gekoppelte Anzeige
const VIEWS = { alles: "Alles", zeit: "Spielzeit", min: "Nur Minuten", sek: "Nur Sekunden",
	links: "Team links", rechts: "Team rechts", shot: "Shot Clock" };
let view = "alles", state = null;
let source = null, lastMessage = 0, byeAt = 0;     // byeAt: dann wird das WLAN getrennt, 0 = kein Abschied

function note(text) {               // Text = Anzeige ist nicht aktuell, leer = alles gut
	if ($("note").textContent !== text) $("note").textContent = text;
	$("note").hidden = !text;
	$("board").classList.toggle("stale", !!text);
	$("big").classList.toggle("stale", !!text);
}
function el(tag, text, cls) {
	const e = document.createElement(tag);
	e.textContent = text;
	if (cls) e.className = cls;
	return e;
}
function side(id, s) {
	$(id).querySelector(".name").textContent = s.name;
	$(id).querySelector(".goals").textContent = s.goals;
	$(id).querySelector(".pen").replaceChildren(...s.pen.filter(p => p > 0).map(p => el("span", "Strafe " + p + " s")));
}
function show(s) {
	$("phase").textContent = s.phase;
	if (s.timeout) $("phase").append(" · ", el("b", "Timeout"));
	$("time").textContent = s.time;
	$("time").className = s.running ? "go" : s.timeout ? "stop" : "";
	side("left", s.left);
	side("right", s.right);
	$("shot").replaceChildren();
	if (s.shot !== null) $("shot").append("Shot Clock", el("b", s.shot, s.shot_running ? "go" : ""));
}
// --- gekoppelte Anzeige: ein Inhalt, bildschirmfüllend ---
function showBig() {
	const single = !["alles", "links", "rechts"].includes(view);
	$("big").hidden = !single;
	if (!single || !state) return;
	const [min, sec] = state.time.split(":");
	const text = { zeit: state.time, min: min, sek: sec, shot: state.shot === null ? "--" : state.shot }[view];
	const running = view === "shot" ? state.shot_running : state.running;
	$("big").textContent = text;
	$("big").classList.toggle("go", running);
	$("big").classList.toggle("stop", !running && state.timeout && view !== "shot");
	// Breite in Schriftgrößen: Ziffer rund 0,7, Doppelpunkt 0,4. So springt die Größe nicht mit jeder Ziffer.
	const width = text.includes(":") ? 3.2 : 1.4;
	$("big").style.fontSize = Math.floor(Math.min(innerWidth * .96 / width, innerHeight * 1.15)) + "px";
}
function setView(v) {
	view = v in VIEWS ? v : "alles";
	document.body.dataset.view = view;
	document.body.classList.toggle("team", view === "links" || view === "rechts");
	document.body.classList.toggle("single", !["alles", "links", "rechts"].includes(view));
	for (const b of $("viewList").children) b.setAttribute("aria-pressed", b.dataset.v === view);
	history.replaceState(null, "", location.pathname + location.search + "#" + view);    // bleibt beim Neuladen und auf dem Home-Bildschirm
	try { localStorage.setItem("view", view); } catch (e) { }
	showBig();
}
function setupDisplay() {
	$("bar").hidden = true;
	for (const v in VIEWS) {
		const b = el("button", VIEWS[v]);
		b.type = "button";
		b.dataset.v = v;
		b.addEventListener("click", () => { setView(v); $("views").hidden = true; });
		$("viewList").append(b);
	}
	let saved = location.hash.slice(1);
	try { saved = saved || localStorage.getItem("view"); } catch (e) { }
	setView(saved || "alles");
	$("views").hidden = !!saved;                // beim ersten Mal gleich fragen
	for (const id of ["board", "big"]) $(id).addEventListener("click", () => { $("views").hidden = false; });
	$("viewsClose").addEventListener("click", () => { $("views").hidden = true; });
	const root = document.documentElement, full = root.requestFullscreen || root.webkitRequestFullscreen;
	$("full").hidden = !full;
	$("full").addEventListener("click", () => { full.call(root); $("views").hidden = true; });
	window.addEventListener("resize", showBig);
}
$("pairOpen").addEventListener("click", () => { $("pairError").textContent = ""; $("pair").hidden = false; $("pairInput").focus(); });
$("pairClose").addEventListener("click", () => { $("pair").hidden = true; });
$("pair").addEventListener("submit", async e => {
	e.preventDefault();
	try {
		const r = await (await fetch("/pair?p=" + encodeURIComponent($("pairInput").value.trim()))).json();
		if (r.url) location.href = r.url;
		else $("pairError").textContent = r.error;
	} catch (err) {
		$("pairError").textContent = "Keine Verbindung zum Bedienpult. Bitte noch einmal versuchen.";
	}
});
function showBye() {
	$("bye").hidden = !byeAt;
	if (!byeAt) return;
	const left = Math.ceil((byeAt - Date.now()) / 1000);
	const text = "Das Spiel ist zu Ende. Vielen Dank fürs Zuschauen! " + (left > 0
		? "In " + left + (left === 1 ? " Sekunde" : " Sekunden") + " trennen wir die Verbindung, damit Platz für die nächsten Zuschauer ist."
		: "Die Verbindung wurde getrennt. Für das nächste Spiel kannst du dich gleich wieder verbinden.");
	if ($("bye").textContent !== text) $("bye").textContent = text;
}
async function invite() {
	$("qr").innerHTML = "";
	$("inviteText").textContent = "QR-Code wird geladen …";
	$("invite").hidden = false;
	try {
		const i = await (await fetch("/invite")).json();
		$("qr").innerHTML = i.svg;      // kommt fertig vom Pult, enthält nur Zahlen
		$("inviteText").textContent = i.name
			? "Mit der Kamera scannen und dem WLAN „" + i.name + "“ beitreten. Öffnet sich der Spielstand nicht von selbst: " + i.url
			: "Das Zuschauer-WLAN ist gerade ausgeschaltet.";
	} catch (e) {
		$("inviteText").textContent = "Keine Verbindung zum Bedienpult. Bitte gleich noch einmal versuchen.";
	}
}
$("share").addEventListener("click", invite);
$("inviteClose").addEventListener("click", () => { $("invite").hidden = true; });
function connect() {
	if (source) return;
	lastMessage = Date.now();
	source = new EventSource(key ? "/events?k=" + encodeURIComponent(key) : "/events");
	source.addEventListener("state", e => { lastMessage = Date.now(); note(""); state = JSON.parse(e.data); show(state); showBig(); });
	source.addEventListener("unpaired", () => {
		lastMessage = Date.now();
		note("Dieses Gerät ist nicht mehr gekoppelt. Bitte am Bedienpult den neuen QR-Code scannen.");
	});
	source.addEventListener("bye", e => { byeAt = +e.data < 0 ? 0 : Date.now() + e.data * 1000; showBye(); });
	source.addEventListener("full", e => {
		lastMessage = Date.now();
		if (+e.data === 0) return;      // WLAN wird gerade getrennt, der Hinweis dazu steht schon da
		byeAt = 0;
		showBye();
		note("Gerade ist kein Platz frei. Du bist Nummer " + e.data + " in der Warteliste. Lass die Seite offen, dann geht es von selbst weiter.");
	});
}
function disconnect() {
	if (source) source.close();
	source = null;
}
// Seite nicht sichtbar (anderer Tab, Handy gesperrt): Platz für andere freigeben
document.addEventListener("visibilitychange", () => {
	disconnect();
	if (!document.hidden) { note("Verbinde …"); connect(); }
});
window.addEventListener("pagehide", disconnect);
window.addEventListener("pageshow", e => { if (e.persisted && !document.hidden) connect(); });   // "Zurück" im Browser
if (key) setupDisplay();
if (!document.hidden) connect();
setInterval(showBye, 500);
setInterval(() => {                 // seit 15 s nichts gehört: neu verbinden (nach einem Abriss hilft sich der Browser sonst nicht immer)
	if (source && Date.now() - lastMessage > 15000) {
		note("Keine Verbindung zum Bedienpult. Neuer Versuch läuft …");
		disconnect();
		connect();
	}
}, 1000);
</script>
</body>
</html>
""".encode()


class _DemoController:
	"""Erfundener Spielverlauf für --demo."""
	phase, sides_swapped, shot_off, is_running = 2, False, False, True
	score_team1, score_team2 = 3, 2
	penalty_team1_1 = penalty_team1_2 = penalty_team2_2 = 0

	def __init__(self):
		self._t0 = time.monotonic()

	def _elapsed(self) -> int:
		return int(time.monotonic() - self._t0)

	def team_name(self, team):
		return ("KSVH1", "Team 2")[team - 1]

	time_remaining = property(lambda self: 600 - self._elapsed() % 600)
	penalty_team2_1 = property(lambda self: max(0, 90 - self._elapsed() % 120))
	shot_clock = property(lambda self: 60 - self._elapsed() % 60)
	is_timeout = property(lambda self: not self.is_running)
	shot_ticking = property(lambda self: self.is_running)


if __name__ == "__main__":
	import argparse
	parser = argparse.ArgumentParser(description="Web-Anzeige ohne Bedienpult ausprobieren")
	parser.add_argument("--demo", action="store_true", required=True, help="erfundener Spielstand")
	parser.add_argument("--port", type=int, default=PORT)
	parser.add_argument("--max", type=int, default=DEFAULT_MAX_VIEWERS, help="höchste Zahl der Zuschauer")
	args = parser.parse_args()
	demo = WebDisplay(_DemoController(), port=args.port, config_file=os.devnull)
	demo.max_viewers = args.max
	demo.start()
	try:
		while True:
			time.sleep(1)
	except KeyboardInterrupt:
		demo.stop()
