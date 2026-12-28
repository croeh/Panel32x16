"""Verbindung zur Turniersoftware Kayakers.nl (Match control API v2), nur Python-Standardbibliothek.

KayakersApi  : einzelne Aufrufe
ResultSender : sendet einen Endstand als Folge von Meldungen: Status "1. Halbzeit", jedes Tor, Status "vorläufig".
               Erst nach der Bestätigung folgt "beendet". Dazwischen lässt sich der Stand zurückholen und
               prüfen, denn beendete Spiele liefert der Server nicht mehr.

Die API kennt keinen Aufruf "Endstand senden", der Server zählt die Tore. Damit kein Tor doppelt ankommt,
steht der Fortschritt nach jeder Meldung in einer Datei. Bleibt offen, ob eine Meldung angekommen ist
(z. B. Zeitüberschreitung), wird nicht von selbst wiederholt."""
import json
import os
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

TEST_URL = "https://cpt.test.kayakers.nl/api/matchcontrol/v2"
TIMEOUT_SEC = 10
NO_PLAYER = "00000000-0000-0000-0000-000000000000"   # Tor ohne Spieler
GOAL = 1
STATUS_FIRST_HALF, STATUS_PRELIMINARY, STATUS_FINISHED = 10, 99, 100
MACOS_CA_FILE = "/etc/ssl/cert.pem"                  # Python von python.org bringt keine Zertifikate mit


class ApiError(Exception):
	"""uncertain = True: Der Server hat die Anfrage vielleicht trotzdem ausgeführt."""

	def __init__(self, text: str, uncertain: bool = False):
		super().__init__(text)
		self.uncertain = uncertain


class _NoRedirect(urllib.request.HTTPRedirectHandler):
	"""Keiner Weiterleitung folgen, sonst gingen die Zugangsdaten an eine andere Adresse."""

	def redirect_request(self, *args):
		return None


class KayakersApi:
	def __init__(self, key: str = "", secret: str = "", url: str = TEST_URL, log=lambda text: None):
		self.key, self.secret, self.url, self.log = key, secret, url, log
		cafile = MACOS_CA_FILE if os.path.exists(MACOS_CA_FILE) else None
		self._opener = urllib.request.build_opener(
			_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=cafile)))

	def _call(self, method: str, name: str, query: dict = None, body: dict = None, hide_query: bool = False):
		"""Liefert "Data" der Antwort. Protokolliert Anfrage und Antwort, nie die Zugangsdaten."""
		url = f"{self.url}/{name}" + ("?" + urllib.parse.urlencode(query) if query else "")
		data = None if method == "GET" else json.dumps(body).encode() if body is not None else b""
		request = urllib.request.Request(url, data=data, method=method, headers={
			"cpt-matchcontrol-device-name": self.key, "x-api-key": self.secret,
			"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "Scoreboard/1.0"})
		shown = "" if not query else " (Code)" if hide_query else " " + json.dumps(query)
		self.log(f"-> {method} {name}{shown}" + (f" {json.dumps(body)}" if body is not None else ""))
		try:
			with self._opener.open(request, timeout=TIMEOUT_SEC) as response:
				text = response.read().decode("utf-8", "replace")
		except urllib.error.HTTPError as e:
			detail = e.read(500).decode("utf-8", "replace").strip()
			self.log(f"<- HTTP {e.code} {detail}")
			raise ApiError(f"Der Server antwortet mit Fehler {e.code}.", uncertain=e.code >= 500) from e
		except (OSError, ValueError) as e:           # URLError, Zeitüberschreitung, Verbindungsabbruch
			self.log(f"<- {type(e).__name__}: {e}")
			reason = getattr(e, "reason", e)
			not_sent = isinstance(reason, (socket.gaierror, ConnectionRefusedError, ssl.SSLCertVerificationError))
			raise ApiError(f"Keine Antwort vom Server ({reason}).", uncertain=not not_sent) from e
		except Exception as e:                       # http.client: Antwort abgebrochen oder unlesbar
			self.log(f"<- {type(e).__name__}: {e}")
			raise ApiError("Die Antwort des Servers ist abgebrochen.", uncertain=True) from e
		self.log(f"<- {text}")
		try:
			answer = json.loads(text)
			success = answer["Success"]
		except (ValueError, TypeError, KeyError) as e:
			raise ApiError("Unerwartete Antwort des Servers, siehe Protokoll.", uncertain=True) from e
		if success is not True:
			raise ApiError(answer.get("Message") or "Der Server hat die Anfrage abgelehnt.")
		return answer.get("Data")

	def validate(self):
		self._call("GET", "ValidateNameAndKey")

	def register(self, code: str) -> dict:
		return self._call("POST", "RegisterDevice", {"code": code}, hide_query=True)

	def matches(self, reg: dict) -> list:
		"""Alle Spiele des heutigen Tages auf dem Spielfeld, auch solche, deren Teams noch nicht feststehen."""
		return self._call("GET", "GetMatchData", {"tid": reg["TournamentId"], "id": reg["Id"],
												  "includeAbstract": "true"}) or []

	def event(self, reg: dict, match_id: str, event_type: str, seconds: int, data: list):
		return self._call("POST", "RegisterEvent", body={
			"TournamentId": reg["TournamentId"], "DeviceId": reg["Id"], "MatchId": match_id,
			"EventType": event_type, "TimeInSeconds": seconds, "Data": data})


def write_json(path: str, value):
	"""Erst vollständig daneben schreiben, dann ersetzen: Ein Absturz hinterlässt keine halbe Datei."""
	with open(path + ".tmp", "w", encoding="utf-8") as f:
		json.dump(value, f, ensure_ascii=False, indent=1)
		f.flush()
		os.fsync(f.fileno())
	os.replace(path + ".tmp", path)


def read_json(path: str):
	try:
		with open(path, encoding="utf-8") as f:
			return json.load(f)
	except FileNotFoundError:
		return None


class ResultSender:
	"""Ein Endstand in Arbeit. job = None oder {match, goals, tid, steps, done, confirmed, state}:
	state "offen" = kann gesendet werden, "unklar" = Meldung Nr. done kam vielleicht an,
	"kontrolle" = alles außer "beendet" ist gesendet und wartet auf finish(), "fertig"."""

	def __init__(self, path: str):
		self.path = path
		self.job = read_json(path)
		if self.job and self.job["state"] == "sendet":    # Programm endete mitten in einer Meldung
			self._set("unklar")

	def _set(self, state: str):
		self.job["state"] = state
		write_json(self.path, self.job)

	@property
	def busy(self) -> bool:
		return self.job is not None and self.job["state"] != "fertig"

	def start(self, reg: dict, match: dict, goals_a: int, goals_b: int, match_seconds: int):
		"""Tore bekommen die Spielsekunden 1, 2, 3 ...: Die echten Zeiten sind beim reinen Endstand unbekannt."""
		if self.busy:
			raise ApiError("Es ist noch ein Endstand in Arbeit.")
		steps = [["StatusUpdate", 0, STATUS_FIRST_HALF]]
		teams = [match["TeamA"]["RegistrationId"]] * goals_a + [match["TeamB"]["RegistrationId"]] * goals_b
		steps += [["Add", second, team] for second, team in enumerate(teams, 1)]
		steps += [["StatusUpdate", match_seconds, status] for status in (STATUS_PRELIMINARY, STATUS_FINISHED)]
		self.job = {"match": match, "goals": [goals_a, goals_b], "tid": reg["TournamentId"], "steps": steps,
					"done": 0, "confirmed": False}
		self._set("offen")

	def run(self, api: KayakersApi, reg: dict):
		"""Sendet die restlichen Meldungen nacheinander, "beendet" erst nach finish().
		Bei einem Fehler: ApiError, der Rest bleibt stehen."""
		job = self.job
		if not self.busy:
			raise ApiError("Es gibt nichts zu senden.")
		if job["state"] == "unklar":
			raise ApiError("Bitte zuerst klären, ob die letzte Meldung angekommen ist.")
		if reg["TournamentId"] != job["tid"]:
			raise ApiError("Der offene Endstand gehört zu einem anderen Turnier.")
		while job["done"] < len(job["steps"]):
			if job["done"] == len(job["steps"]) - 1 and not job["confirmed"]:
				self._set("kontrolle")
				return
			kind, seconds, value = job["steps"][job["done"]]
			if kind == "Add":
				data = [value, NO_PLAYER, GOAL]
			else:                                    # Datumsformat wie in der API-Doku
				data = [value, datetime.now(timezone.utc).strftime("%Y/%m/%dT%H:%M:%S"), 0]
			self._set("sendet")
			try:
				api.event(reg, job["match"]["Id"], kind, seconds, data)
			except ApiError as e:                    # ein Status darf doppelt ankommen, ein Tor nicht
				self._set("unklar" if e.uncertain and kind == "Add" else "offen")
				raise
			job["done"] += 1
			self._set("offen")
		self._set("fertig")

	def finish(self, api: KayakersApi, reg: dict):
		"""Stand bestätigt: das Spiel in der Turniersoftware beenden."""
		if not self.job or self.job["state"] != "kontrolle":
			raise ApiError("Es gibt nichts zu bestätigen.")
		self.job["confirmed"] = True
		self._set("offen")
		self.run(api, reg)

	def compare(self, events: list) -> dict:
		"""Zählt die Tore in den Ereignissen des Servers. Statuswechsel und Karten stehen dort ebenfalls."""
		teams = [e.get("RegistrationId") for e in events if e.get("EventType") == GOAL]
		score = [teams.count(self.job["match"][t]["RegistrationId"]) for t in ("TeamA", "TeamB")]
		return {"score": score, "ok": score == self.job["goals"]}

	def resolve(self, arrived: bool):
		"""Antwort auf "unklar": arrived = Die Meldung steht schon in der Turniersoftware."""
		if not self.job or self.job["state"] != "unklar":
			raise ApiError("Es gibt nichts zu klären.")
		if arrived:
			self.job["done"] += 1
		self._set("offen")

	def discard(self):
		self.job = None
		if os.path.exists(self.path):
			os.remove(self.path)
