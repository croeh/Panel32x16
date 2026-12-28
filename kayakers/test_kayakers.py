"""Tests gegen einen nachgebauten Server:  python3 kayakers/test_kayakers.py"""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import kayakers_api
from kayakers_test import App, make_server

A, B = "team-a", "team-b"


class FakeServer(BaseHTTPRequestHandler):
	def _answer(self, data=None, message="", success=True):
		body = json.dumps({"Success": success, "Message": message, "Data": data}).encode()
		self.send_response(200)
		self.send_header("Content-Length", str(len(body)))
		self.end_headers()
		self.wfile.write(body)

	def _handle(self):
		s, url = self.server, urlparse(self.path)
		name, query = url.path.rsplit("/", 1)[1], parse_qs(url.query)
		body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
		if (self.headers["cpt-matchcontrol-device-name"], self.headers["x-api-key"]) != ("name", "geheim"):
			return self._answer(message="Invalid credentials", success=False)
		if name == "ValidateNameAndKey":
			return self._answer()
		if name == "RegisterDevice":
			if query["code"] != ["abcde"]:
				return self._answer(message="Incorrect code", success=False)
			return self._answer({"TournamentName": "Test", "TournamentId": "T", "Id": "D", "Pitch": 1,
								 "Settings": {"DurationPeriod": 10, "ShotClockA": 60, "AllowAnonymousGoal": s.anonymous},
								 "Divisions": [{"Id": "div", "Settings": {"DurationPeriod": 7}}]})
		if name == "GetMatchData":
			assert query["includeAbstract"] == ["true"]
			playable = [m for m in s.matches if m["MatchStatus"] != 100]     # beendete liefert der Server nicht
			return self._answer(playable) if playable else self._answer(message="No matches today.", success=False)
		if name == "RegisterEvent":
			s.count += 1
			fault = s.faults.pop(s.count, None)
			if fault == "reject":
				return self._answer(message="Nein", success=False)
			if fault == "redirect":
				self.send_response(302)
				self.send_header("Location", s.other)
				self.send_header("Content-Length", "0")
				return self.end_headers()
			match = next(m for m in s.matches if m["Id"] == body["MatchId"])
			if fault != "lost":
				s.events.append(body)
				if body["EventType"] == "Add":
					match["Events"].append({"Id": f"ev-{s.count}", "EventType": 1, "RegistrationId": body["Data"][0]})
				else:                                # wie beim echten Server: Statuswechsel sind auch Ereignisse
					match["MatchStatus"] = body["Data"][0]
					match["Events"].append({"Id": f"ev-{s.count}", "EventType": 50 if body["Data"][0] == 10 else 0,
											"RegistrationId": "0"})
			if fault in ("lost", "timeout"):         # keine Antwort: einmal kam die Meldung an, einmal nicht
				time.sleep(0.6)
				return None
			return self._answer(f"ev-{s.count}")
		return self._answer(message="?", success=False)

	do_GET = do_POST = _handle

	def log_message(self, *args):
		pass


class Safe:
	"""Schlüsselbund-Ersatz: Die Tests fassen den echten nicht an."""
	def __init__(self):
		self.values = {}

	def load(self, name):
		return self.values.get(name, "")

	def save(self, name, value):
		self.values[name] = value


def serve(server):
	threading.Thread(target=server.serve_forever, daemon=True).start()
	return f"http://127.0.0.1:{server.server_port}"


class Tests(unittest.TestCase):
	def setUp(self):
		kayakers_api.TIMEOUT_SEC = 0.3
		self.srv = s = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
		s.anonymous, s.faults, s.count, s.events, s.other = True, {}, 0, [], ""
		s.matches = [{"Id": f"m{n}", "MatchNumber": n, "MatchStatus": 0, "DivisionId": "div", "Events": [],
					  "TeamA": {"RegistrationId": A, "TeamName": "KKP Jugend", "TeamShortName": "KKPJ"},
					  "TeamB": {"RegistrationId": B, "TeamName": "Team B", "TeamShortName": ""}} for n in (1, 2)]
		s.matches.append({"Id": "m3", "MatchNumber": 3, "MatchStatus": 0, "IsAbstract": True, "Events": [],
						  "TeamA": {"TeamName": "?"}, "TeamB": None})
		self.url = serve(s)
		self.tmp = tempfile.TemporaryDirectory()
		self.safe = Safe()
		self.app = self.new_app()

	def tearDown(self):
		self.srv.shutdown()
		self.srv.server_close()
		self.tmp.cleanup()

	def new_app(self):
		return App(self.tmp.name, self.safe, url=self.url)

	def do(self, name, ok=True, **args):
		r = self.app.action(name, args)
		self.assertEqual(r["ok"], ok, r)
		return r["text"]

	def login(self):
		self.do("credentials", key="name", secret="geheim")
		self.do("register", code="abcde")
		self.assertEqual(self.do("load"), "3 Spiele geholt, davon 2 wählbar.")
		self.do("choose", match_id="m1")

	def goals(self):
		return [e["Data"][0] for e in self.srv.events if e["EventType"] == "Add"]

	def test_two_matches(self):
		self.login()
		self.do("send", match_id="m1", goals_a=2, goals_b=1)
		e = self.srv.events
		self.assertEqual([(x["EventType"], x["TimeInSeconds"], x["Data"][0]) for x in e], [
			("StatusUpdate", 0, 10), ("Add", 1, A), ("Add", 2, A), ("Add", 3, B), ("StatusUpdate", 840, 99)])
		check = self.app.check
		self.assertEqual((check["status"], check["score"], check["ok"]), (99, [2, 1], True))
		self.do("load", ok=False)                                            # erst dieses Spiel abschließen
		self.app = self.new_app()                                            # Neustart vor der Bestätigung
		self.do("verify")
		self.do("finish")
		self.assertEqual((e[-1]["TimeInSeconds"], e[-1]["Data"][0], len(e)), (840, 100, 6))
		self.do("finish", ok=False)
		self.do("verify", ok=False)
		self.assertEqual(e[1]["Data"], [A, "00000000-0000-0000-0000-000000000000", 1])
		self.assertRegex(e[0]["Data"][1], r"^\d{4}/\d\d/\d\dT\d\d:\d\d:\d\d$")
		self.do("send", ok=False, match_id="m1", goals_a=2, goals_b=1)       # nicht zweimal
		self.assertEqual(self.do("load"), "2 Spiele geholt, davon 1 wählbar.")
		self.do("choose", ok=False, match_id="m3")                           # Teams stehen nicht fest
		self.do("choose", match_id="m2")
		self.assertEqual(self.app.state()["match"]["number"], 2)
		self.do("send", match_id="m2", goals_a=0, goals_b=0)
		self.assertTrue(self.app.check["ok"])
		self.do("finish")
		self.do("choose", ok=False, match_id="m2")                           # schon gespielt
		self.assertEqual(self.do("load"), "1 Spiele geholt, davon 0 wählbar.")
		self.assertTrue(self.app.state()["matches"][0]["abstract"])
		self.srv.matches = []
		self.assertEqual(self.do("load", ok=False), "No matches today.")
		self.assertEqual(self.app.state()["matches"], [])

	def test_bad_input(self):
		self.assertEqual(self.do("credentials", ok=False, key="name", secret="falsch"), "Invalid credentials")
		self.assertEqual(self.safe.values, {})
		self.do("credentials", ok=False, key="name", secret='a" -x')
		self.do("load", ok=False)
		self.login()
		self.assertEqual(self.do("register", ok=False, code="zzzzz"), "Incorrect code")
		for goals in (-1, 51, "3", 1.5, None, True):
			self.do("send", ok=False, match_id="m1", goals_a=goals, goals_b=0)
		self.do("send", ok=False, match_id="m2", goals_a=1, goals_b=0)       # nicht das angezeigte Spiel
		self.do("lock", ok=False)
		self.assertEqual(self.srv.events, [])

	def test_anonymous_goals_forbidden(self):
		self.srv.anonymous = False
		self.login()
		self.do("send", ok=False, match_id="m1", goals_a=1, goals_b=0)
		self.assertEqual(self.srv.events, [])

	def test_rejected_then_resumed_after_restart(self):
		self.login()
		self.srv.faults = {3: "reject"}
		self.assertEqual(self.do("send", ok=False, match_id="m1", goals_a=2, goals_b=1), "Nein")
		self.do("load", ok=False)
		self.do("choose", ok=False, match_id="m2")
		self.app = self.new_app()
		self.assertEqual(self.app.state()["job"]["done"], 2)
		self.do("resume")
		self.assertEqual(self.goals(), [A, A, B])

	def test_unclear_goal(self):
		for fault, arrived in (("timeout", True), ("lost", False)):
			with self.subTest(fault):
				self.tearDown()
				self.setUp()
				self.login()
				self.srv.faults = {2: fault}
				self.do("send", ok=False, match_id="m1", goals_a=2, goals_b=1)
				self.assertEqual(self.app.state()["job"]["state"], "unklar")
				self.do("resume", ok=False)
				self.do("resolve", arrived=arrived)
				self.assertEqual(self.goals(), [A, A, B])
				self.assertEqual(self.srv.matches[0]["MatchStatus"], 99)
				self.assertEqual((self.app.check["score"], self.app.check["ok"]), ([2, 1], True))
				self.do("finish")
				self.assertEqual(self.srv.matches[0]["MatchStatus"], 100)

	def test_check_reports_differences(self):
		self.login()
		self.do("send", match_id="m1", goals_a=2, goals_b=0)
		events = self.srv.matches[0]["Events"]
		events.append({"EventType": 11, "RegistrationId": A})                # Karte zählt nicht als Tor
		self.do("verify")
		self.assertEqual((self.app.check["ok"], self.app.check["score"]), (True, [2, 0]))
		events.append({"EventType": 1, "RegistrationId": B})
		self.do("verify")
		self.assertEqual((self.app.check["ok"], self.app.check["score"]), (False, [2, 1]))

	def test_finish_can_be_repeated(self):
		self.login()
		self.do("send", match_id="m1", goals_a=1, goals_b=0)
		self.srv.faults = {4: "lost"}
		self.do("finish", ok=False)
		self.assertEqual(self.app.state()["job"]["state"], "offen")
		self.do("resume")
		self.assertEqual((self.srv.matches[0]["MatchStatus"], self.goals()), (100, [A]))

	def test_crash_during_goal_is_unclear(self):
		self.login()
		self.srv.faults = {3: "reject"}
		self.do("send", ok=False, match_id="m1", goals_a=2, goals_b=0)
		self.app.sender._set("sendet")
		self.assertEqual(self.new_app().state()["job"]["state"], "unklar")

	def test_server_unreachable_keeps_job(self):
		self.login()
		good, self.app.api.url = self.app.api.url, "http://127.0.0.1:1"
		self.do("send", ok=False, match_id="m1", goals_a=1, goals_b=0)
		self.assertEqual(self.app.state()["job"]["state"], "offen")
		self.app.api.url = good
		self.do("resume")
		self.assertEqual(self.goals(), [A])

	def test_redirect_does_not_leak_credentials(self):
		self.login()
		hits = []

		class Other(BaseHTTPRequestHandler):
			def do_GET(self):
				hits.append(self.path)

		other = ThreadingHTTPServer(("127.0.0.1", 0), Other)
		self.srv.other, self.srv.faults = serve(other) + "/x", {1: "redirect"}
		self.do("send", ok=False, match_id="m1", goals_a=0, goals_b=0)
		other.shutdown()
		other.server_close()
		self.assertEqual(hits, [])

	def test_log_has_no_secrets(self):
		self.login()
		with open(self.app.log_path, encoding="utf-8") as f:
			log = f.read()
		self.assertIn("RegisterDevice", log)
		self.assertNotIn("geheim", log)
		self.assertNotIn("abcde", log)
		self.assertNotIn("geheim", json.dumps(self.app.state()))

	def test_page_is_protected(self):
		page = make_server(self.app)
		url = serve(page)
		html = urllib.request.urlopen(url + "/").read().decode()
		token = html.split("T='")[1].split("'")[0]

		def status(path, data=None, **headers):
			try:
				return urllib.request.urlopen(urllib.request.Request(url + path, data, headers)).status
			except urllib.error.HTTPError as e:
				return e.code
		self.assertEqual(status("/state"), 403)
		self.assertEqual(status("/load", b"{}"), 403)
		self.assertEqual(status("/state", **{"X-Token": token, "Host": "evil.example"}), 403)
		self.assertEqual(status("/state", **{"X-Token": token}), 200)
		self.assertEqual(status("/load", b"{}", **{"X-Token": token}), 200)
		page.shutdown()
		page.server_close()


if __name__ == "__main__":
	os.environ.pop("http_proxy", None)
	unittest.main()
