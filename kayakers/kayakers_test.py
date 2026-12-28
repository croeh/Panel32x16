#!/usr/bin/env python3
"""Testprogramm für den Mac: Spiele des Tages aus Kayakers.nl holen, eines auswählen, Endstand übermitteln,
Stand in der Turniersoftware prüfen, Spiel beenden ...
Bedient wird es im Browser. Es ist nur auf diesem Mac erreichbar und spricht nur mit dem Test-Server.
Start: Doppelklick auf Kayakers_Test.command oder  python3 kayakers/kayakers_test.py   Ende: Strg + C

Key und Secret liegen im Schlüsselbund von macOS, Anmeldung, offener Endstand und Protokoll in DATA_DIR."""
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from kayakers_api import (STATUS_FINISHED, STATUS_PRELIMINARY, ApiError, KayakersApi, ResultSender, read_json,
						  write_json)

DATA_DIR = os.path.expanduser("~/Library/Application Support/KayakersTest")
KEYCHAIN_SERVICE = "Kayakers.nl Test"
PORT = 8766                                      # fest, damit die Adresse nach einem Neustart gleich bleibt
MAX_GOALS = 50
NO_ID = "00000000-0000-0000-0000-000000000000"
DEFAULT_PERIOD_MIN = 10
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kayakers_test.html")


class Keychain:
	"""Zugangsdaten im macOS-Schlüsselbund."""

	@staticmethod
	def load(name: str) -> str:
		result = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", name, "-w"],
								capture_output=True, text=True)
		return result.stdout.strip() if result.returncode == 0 else ""

	@staticmethod
	def save(name: str, value: str):
		"""Über die Standardeingabe, damit der Wert nicht in der Prozessliste steht."""
		command = f'add-generic-password -U -s "{KEYCHAIN_SERVICE}" -a "{name}" -w "{value}"\n'
		subprocess.run(["security", "-i"], input=command, capture_output=True, text=True)
		if Keychain.load(name) != value:
			raise ApiError("Der Schlüsselbund hat die Zugangsdaten nicht gespeichert.")


class App:
	def __init__(self, data_dir: str = DATA_DIR, keychain=Keychain, **api_options):
		os.makedirs(data_dir, mode=0o700, exist_ok=True)
		self.reg_path = os.path.join(data_dir, "anmeldung.json")
		self.log_path = os.path.join(data_dir, "protokoll.txt")
		self.lock = threading.Lock()                 # immer nur eine Aktion, Meldungen strikt nacheinander
		self.lines = []
		self.keychain = keychain
		self.api = KayakersApi(keychain.load("key"), keychain.load("secret"), log=self.log, **api_options)
		self.reg = read_json(self.reg_path)
		self.sender = ResultSender(os.path.join(data_dir, "endstand.json"))
		self.match = self.sender.job["match"] if self.sender.busy else None
		self.matches = []                            # Spiele des Tages, wie zuletzt geholt
		self.check = None                            # Ergebnis von verify()

	def log(self, text: str):
		line = f"{datetime.now():%H:%M:%S} {text}"
		self.lines = (self.lines + [line if len(line) <= 3000 else line[:3000] + " ..."])[-60:]
		with open(self.log_path, "a", encoding="utf-8") as f:
			f.write(f"{datetime.now():%Y-%m-%d} {line}\n")

	def _settings(self, match: dict = None) -> dict:
		"""Einstellungen des Turniers, bei einem Spiel gehen die Werte seiner Klasse vor."""
		result = dict(self.reg.get("Settings") or {})
		for division in self.reg.get("Divisions") or []:
			if match and division.get("Id") == match.get("DivisionId"):
				result.update({k: v for k, v in (division.get("Settings") or {}).items() if v is not None})
		return result

	def _need_registration(self):
		if not self.reg:
			raise ApiError("Bitte zuerst mit dem Cockpit-Code anmelden.")

	# --- Aktionen der Seite ---
	def credentials(self, key: str, secret: str):
		key, secret = key.strip(), secret.strip()
		if not all(re.fullmatch(r"[!#-\[\]-~]+", v) for v in (key, secret)):   # ASCII ohne Leerzeichen, " und \
			raise ApiError("Key oder Secret ist leer oder enthält ungültige Zeichen.")
		old = self.api.key, self.api.secret
		self.api.key, self.api.secret = key, secret
		try:
			self.api.validate()
			self.keychain.save("key", key)
			self.keychain.save("secret", secret)
		except ApiError:
			self.api.key, self.api.secret = old
			raise
		return "Zugangsdaten sind gültig und im Schlüsselbund gespeichert."

	def register(self, code: str):
		code = code.strip()
		if not re.fullmatch(r"[A-Za-z0-9]{5}", code):
			raise ApiError("Der Cockpit-Code hat 5 Zeichen.")
		reg = self.api.register(code)
		if not isinstance(reg, dict) or not reg.get("TournamentId") or not reg.get("Id"):
			raise ApiError("Die Anmeldung enthält keine Turnierdaten, siehe Protokoll.")
		self.reg = reg
		write_json(self.reg_path, reg)
		self.matches = []
		if not self.sender.busy:
			self.match = None
		return "Angemeldet."

	@staticmethod
	def _blocked(match: dict) -> str:
		"""Grund, warum das Spiel nicht wählbar ist, sonst leer."""
		if match.get("IsAbstract") is True or not all(
				(match.get(t) or {}).get("RegistrationId", NO_ID) not in ("", None, NO_ID) for t in ("TeamA", "TeamB")):
			return "Teams stehen noch nicht fest"
		return "schon gespielt" if (match.get("MatchStatus") or 0) >= STATUS_PRELIMINARY else ""

	def load(self):
		self._need_registration()
		if self.sender.busy:
			raise ApiError("Zuerst den offenen Endstand fertig senden oder verwerfen.")
		self.match = self.check = None
		self.matches = []
		self.matches = self.api.matches(self.reg)
		free = sum(not self._blocked(m) for m in self.matches)
		return f"{len(self.matches)} Spiele geholt, davon {free} wählbar."

	def choose(self, match_id: str):
		if self.sender.busy:
			raise ApiError("Zuerst den offenen Endstand fertig senden oder verwerfen.")
		match = next((m for m in self.matches if m["Id"] == match_id), None)
		if match is None:
			raise ApiError("Das Spiel steht nicht in der Liste. Bitte die Spiele neu abrufen.")
		if self._blocked(match):
			raise ApiError(f"Dieses Spiel ist nicht wählbar: {self._blocked(match)}.")
		self.match, self.check = match, None
		return f"Spiel {match.get('MatchNumber')} gewählt."

	def send(self, match_id: str, goals_a: int, goals_b: int):
		self._need_registration()
		if not self.match or self.match["Id"] != match_id:
			raise ApiError("Das angezeigte Spiel ist nicht mehr aktuell. Bitte die Seite neu laden.")
		if self.sender.job and self.sender.job["match"]["Id"] == match_id:
			raise ApiError("Für dieses Spiel wurde schon ein Endstand gesendet oder begonnen.")
		if not all(type(g) is int and 0 <= g <= MAX_GOALS for g in (goals_a, goals_b)):
			raise ApiError(f"Tore bitte als Zahl von 0 bis {MAX_GOALS} eingeben.")
		settings = self._settings(self.match)
		if goals_a + goals_b and settings.get("AllowAnonymousGoal") is False:
			raise ApiError("Das Turnier erlaubt keine Tore ohne Spieler. Bitte in den Turniereinstellungen erlauben.")
		period = settings.get("DurationPeriod") or DEFAULT_PERIOD_MIN
		self.sender.start(self.reg, self.match, goals_a, goals_b, int(period * 2 * 60))
		return self.resume()

	def resume(self):
		self._need_registration()
		self.check = None
		self.sender.run(self.api, self.reg)
		return self._after_run()

	def finish(self):
		self._need_registration()
		self.sender.finish(self.api, self.reg)
		return self._after_run()

	def _after_run(self):
		"""Nach dem Senden: entweder den Stand gleich kontrollieren oder das Spiel ist beendet."""
		if self.sender.busy:
			try:
				return self.verify()
			except ApiError as e:
				raise ApiError(f"Tore gesendet, die Kontrolle ist aber fehlgeschlagen: {e}") from e
		for match in self.matches:
			if match["Id"] == self.sender.job["match"]["Id"]:
				match["MatchStatus"] = STATUS_FINISHED
		return "Spiel beendet, der Endstand steht in der Turniersoftware."

	def resolve(self, arrived: bool):
		self.sender.resolve(arrived is True)
		return self.resume()

	def discard(self):
		self.sender.discard()
		self.match = self.check = None
		return "Offener Endstand verworfen. Bereits gesendete Meldungen stehen weiter in der Turniersoftware."

	def verify(self):
		"""Holt das Spiel zurück und vergleicht die Tore. Geht nur, solange es nicht beendet ist."""
		self._need_registration()
		job = self.sender.job
		if not self.sender.busy:
			raise ApiError("Es gibt keinen offenen Endstand. Beendete Spiele liefert die Turniersoftware nicht mehr.")
		self.check = None
		for match in self.api.matches(self.reg):
			if match.get("Id") == job["match"]["Id"]:
				events = match.get("Events") or []
				self.check = {"status": match.get("MatchStatus"), "events": events, **self.sender.compare(events)}
				return "Stand aus der Turniersoftware geholt."
		raise ApiError("Das Spiel steht nicht in der Liste der Turniersoftware.")

	ACTIONS = ("credentials", "register", "load", "choose", "send", "resume", "finish", "resolve", "discard", "verify")

	def action(self, name: str, args: dict) -> dict:
		if name not in self.ACTIONS:
			return {"ok": False, "text": "Unbekannte Aktion."}
		if not self.lock.acquire(blocking=False):
			return {"ok": False, "text": "Es läuft noch eine Aktion."}
		try:
			return {"ok": True, "text": getattr(self, name)(**args)}
		except ApiError as e:
			return {"ok": False, "text": str(e)}
		except Exception as e:                       # z. B. andere Datenstruktur als dokumentiert
			self.log(f"FEHLER {type(e).__name__}: {e}")
			return {"ok": False, "text": f"Unerwarteter Fehler ({type(e).__name__}), siehe Protokoll."}
		finally:
			self.lock.release()

	def state(self) -> dict:
		def team(t):
			t = t or {}
			return {"name": t.get("TeamName") or "?", "short": t.get("TeamShortName") or ""}
		match, job, reg = self.match, self.sender.job, self.reg
		result = {"credentials": bool(self.api.key and self.api.secret), "log": self.lines, "check": self.check,
				  "logPath": self.log_path, "reg": None, "match": None, "job": None,
				  "matches": [{"id": m["Id"], "number": m.get("MatchNumber"), "group": m.get("GroupName"),
							   "start": m.get("StartDateTime"), "status": m.get("MatchStatus"), "blocked": self._blocked(m),
							   "abstract": m.get("IsAbstract") is True,
							   "a": team(m.get("TeamA")), "b": team(m.get("TeamB"))} for m in self.matches]}
		if reg:
			s = self._settings()
			result["reg"] = {"name": reg.get("TournamentName"), "pitch": reg.get("Pitch"),
							 "period": s.get("DurationPeriod"), "shot": s.get("ShotClockA"),
							 "anonymous": s.get("AllowAnonymousGoal")}
		if match:
			result["match"] = {"id": match["Id"], "number": match.get("MatchNumber"), "group": match.get("GroupName"),
							   "start": match.get("StartDateTime"), "needsWinner": match.get("NeedsWinner") is True,
							   "events": len(match.get("Events") or []),
							   "a": team(match["TeamA"]), "b": team(match["TeamB"])}
		if job:
			kind = job["steps"][job["done"]][0] if job["done"] < len(job["steps"]) else ""
			result["job"] = {"id": job["match"]["Id"], "number": job["match"].get("MatchNumber"), "goals": job["goals"],
							 "a": team(job["match"]["TeamA"]), "b": team(job["match"]["TeamB"]), "kind": kind,
							 "done": job["done"], "total": len(job["steps"]), "state": job["state"]}
		return result


def make_server(app: App, port: int = 0) -> ThreadingHTTPServer:
	token = secrets.token_urlsafe(24)                # andere Webseiten im Browser können nichts auslösen
	with open(PAGE, encoding="utf-8") as f:          # jetzt lesen: passt dann sicher zum laufenden Programm
		page = f.read().replace("%TOKEN%", token).encode()

	class Handler(BaseHTTPRequestHandler):
		def _reply(self, code: int, body: bytes, kind: str = "application/json"):
			self.send_response(code)
			self.send_header("Content-Type", kind + "; charset=utf-8")
			self.send_header("Content-Length", str(len(body)))
			self.send_header("Cache-Control", "no-store")
			self.send_header("X-Frame-Options", "DENY")
			self.end_headers()
			self.wfile.write(body)

		def _allowed(self, need_token: bool = True) -> bool:
			ok = self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}" and (
				not need_token or secrets.compare_digest(self.headers.get("X-Token", "").encode(), token.encode()))
			if not ok:
				self._reply(403, b"{}")
			return ok

		def do_GET(self):
			if self.path == "/" and self._allowed(need_token=False):
				self._reply(200, page, "text/html")
			elif self.path == "/state" and self._allowed():
				self._reply(200, json.dumps(app.state()).encode())
			elif self.path not in ("/", "/state"):
				self._reply(404, b"{}")

		def do_POST(self):
			if not self._allowed():
				return
			try:
				args = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 10000)) or b"{}")
				assert isinstance(args, dict)
			except (ValueError, AssertionError):
				self._reply(400, b"{}")
				return
			self._reply(200, json.dumps(app.action(self.path.lstrip("/"), args)).encode())

		def log_message(self, *args):
			pass

	return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def already_running(url: str) -> bool:
	try:
		with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=3) as response:
			return b"<title>Kayakers-Test</title>" in response.read()
	except OSError:
		return False


def main():
	if sys.platform != "darwin":
		sys.exit("Dieses Testprogramm läuft nur auf dem Mac.")
	url = f"http://127.0.0.1:{PORT}/"
	try:
		server = make_server(App(), PORT)
	except OSError:
		if not already_running(url):
			sys.exit(f"Port {PORT} ist von einem anderen Programm belegt.")
		print(f"Der Kayakers-Test läuft schon: {url}")
		webbrowser.open(url)
		return
	print(f"Kayakers-Test läuft: {url}\nBeenden mit Strg + C.")
	webbrowser.open(url)
	try:
		server.serve_forever()
	except KeyboardInterrupt:
		print("\nBeendet.")


if __name__ == "__main__":
	main()
