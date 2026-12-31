#!/usr/bin/env python3
"""
wlan.py - WLAN-Steuerung des Bedienpults über den NetworkManager (nmcli).

- Netze suchen, verbinden, trennen, vergessen, WLAN ein/aus, Status (SSID, IP, Signal).
- Kennwörter liegen nur verschlüsselt in WLAN_Netze.dat (wlan_store.py). Die Verbindungsprofile im
  NetworkManager heißen "Bedienpult WLAN: <SSID>" und speichern das Kennwort NICHT (psk-flags=2).
  Beim Verbinden geht das Kennwort kurz als Datei (Rechte 600) in /dev/shm an nmcli und wird sofort
  wieder gelöscht. Deshalb verbindet sich der NetworkManager nicht von selbst neu: Das übernimmt
  WlanManager (gespeicherte Netze, zuletzt benutztes zuerst).
- WLAN-Routen haben Metrik 600, das Kabel (eth0, setup.sh) 700: Internet bevorzugt über WLAN.
- Alle nmcli-Aufrufe laufen in einem eigenen Thread, die Anzeige wartet nie darauf.
- Rechte: polkit-Regel aus setup.sh (Schritt network).

Test von der Kommandozeile (per ssh):
  python3 wlan.py status | scan | list | ping
  python3 wlan.py connect "<SSID>" [--hidden]      Kennwort wird abgefragt
  python3 wlan.py forget "<SSID>"
  python3 wlan.py auto                             Manager laufen lassen (Strg+C beendet)
"""

import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time

from wlan_store import WlanStore

IFACE = "wlan0"
PROFILE_PREFIX = "Bedienpult WLAN: "
ROUTE_METRIC = 600
CONNECT_WAIT_SEC = 30          # Verbinden aus dem Menü
AUTO_CONNECT_WAIT_SEC = 20     # automatisches Neuverbinden
STATUS_EVERY_SEC = 5           # bei offenem WLAN-Setup; sonst so oft der schnelle Blick mit link_state()
STATUS_FULL_SEC = 60           # vollständige Abfrage ohne Änderung (nmcli kostet auf dem Pi Zero je 0,3 s Rechenzeit)
STATUS_FULL_OFFLINE_SEC = 20   # ebenso, solange keine Verbindung besteht
AUTO_EVERY_SEC = 20
AUTO_RETRY_SEC = 60            # ein Netz, das gerade nicht ging, so lange nicht automatisch probieren
PING_HOST = "8.8.8.8"          # Internet-Test im WLAN-Setup
PING_COUNT = 3

# Sicherheit laut Suchliste -> key-mgmt im Profil ("" = offen, None = nicht unterstützt)
OPEN, PSK, SAE, OWE = "", "wpa-psk", "sae", "owe"


def key_mgmt(security: str):
	"""Aus der SECURITY-Spalte von nmcli (z. B. "WPA2", "WPA1 WPA2", "WPA3", "OWE", "--")."""
	sec = (security or "").replace("--", "").split()
	if not sec:
		return OPEN
	if any("802.1X" in s or s == "WEP" for s in sec):
		return None                       # Firmen-WLAN mit Benutzername oder WEP: nicht unterstützt
	if "WPA1" in sec or "WPA2" in sec:
		return PSK
	if "WPA3" in sec:
		return SAE
	if any(s.startswith("OWE") for s in sec):
		return OWE                        # verschlüsselt, aber ohne Kennwort
	return None


def needs_password(security: str) -> bool:
	return key_mgmt(security) in (PSK, SAE)


def split_terse(line: str) -> list:
	"""Zerlegt eine Zeile von nmcli -t/-g: Trenner ':', '\\:' und '\\\\' sind maskiert."""
	fields, cur, esc = [], [], False
	for ch in line:
		if esc:
			cur.append(ch)
			esc = False
		elif ch == "\\":
			esc = True
		elif ch == ":":
			fields.append("".join(cur))
			cur = []
		else:
			cur.append(ch)
	fields.append("".join(cur))
	return fields


class NmcliError(Exception):
	pass


def nmcli(*args, timeout: float = 15, check: bool = True) -> str:
	try:
		r = subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout)
	except subprocess.TimeoutExpired:
		raise NmcliError("Zeitüberschreitung")
	except FileNotFoundError:
		raise NmcliError("nmcli fehlt")
	if check and r.returncode != 0:
		raise NmcliError((r.stderr or r.stdout).strip() or f"nmcli Fehler {r.returncode}")
	return r.stdout


def friendly_error(err: str) -> str:
	"""Kurze deutsche Meldung für das Display."""
	e = err.lower()
	if "secrets were required" in e or "802-1x supplicant" in e or "no secrets" in e:
		return "Kennwort falsch"
	if "no network with ssid" in e or "not found" in e:
		return "Netz nicht gefunden"
	if "zeitüberschreitung" in e or "timeout" in e or "timed out" in e:
		return "Zeitüberschreitung"
	if "not authorized" in e or "insufficient privileges" in e:
		return "Keine Berechtigung (setup.sh network)"
	if "wi-fi is disabled" in e or "radio is disabled" in e:
		return "WLAN ist ausgeschaltet"
	return err.splitlines()[0][:60] if err else "Unbekannter Fehler"


def profile_name(ssid: str) -> str:
	return PROFILE_PREFIX + ssid


# --- einzelne Aktionen (blockierend, laufen im Thread des WlanManager) ---------------------------

def radio_enabled() -> bool:
	return nmcli("radio", "wifi").strip() == "enabled"


def set_radio(on: bool):
	nmcli("radio", "wifi", "on" if on else "off")


def scan(rescan: str = "yes") -> list:
	"""Netze in Reichweite: [{"ssid", "signal", "security", "in_use"}], je SSID das stärkste, sortiert."""
	out = nmcli("-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
				"ifname", IFACE, "--rescan", rescan, timeout=30)
	best = {}
	for line in out.splitlines():
		f = split_terse(line)
		if len(f) < 4 or not f[1]:
			continue                      # versteckte Netze ohne Namen auslassen
		in_use, ssid, signal, security = f[0] == "*", f[1], int(f[2] or 0), f[3]
		old = best.get(ssid)
		# das verbundene Netz gewinnt, sonst das stärkste Signal
		if old is None or (in_use and not old["in_use"]) or (not old["in_use"] and signal > old["signal"]):
			best[ssid] = {"ssid": ssid, "signal": signal, "security": security, "in_use": in_use}
	return sorted(best.values(), key=lambda n: (-n["signal"], n["ssid"].lower()))


def link_state() -> str:
	"""Zustand der WLAN-Schnittstelle laut Kernel ("up", "down", ...), ohne einen Prozess zu starten."""
	try:
		with open(f"/sys/class/net/{IFACE}/operstate", encoding="ascii") as f:
			return f.read().strip()
	except OSError:
		return ""


def status() -> dict:
	"""{"enabled", "connected", "ssid", "ip", "signal", "state"}"""
	st = {"enabled": False, "connected": False, "ssid": "", "ip": "", "signal": 0, "state": ""}
	st["enabled"] = radio_enabled()
	out = nmcli("-g", "GENERAL.STATE,GENERAL.CONNECTION,IP4.ADDRESS", "device", "show", IFACE, check=False)
	lines = out.splitlines() + ["", "", ""]
	state, con, addr = lines[0], lines[1].replace("\\:", ":"), lines[2]
	st["state"] = state.split("(", 1)[-1].rstrip(")") if "(" in state else state
	if state.startswith("100"):
		st["connected"] = True
		st["ssid"] = con[len(PROFILE_PREFIX):] if con.startswith(PROFILE_PREFIX) else con
		st["ip"] = addr.split("|")[0].strip().split("/")[0]
		try:
			for n in scan(rescan="no"):
				if n["in_use"]:
					st["signal"] = n["signal"]
					st["ssid"] = n["ssid"]
		except NmcliError:
			pass
	return st


def our_profiles() -> list:
	out = nmcli("-t", "-f", "NAME,TYPE", "connection", "show")
	names = []
	for line in out.splitlines():
		f = split_terse(line)
		if len(f) >= 2 and f[1] == "802-11-wireless" and f[0].startswith(PROFILE_PREFIX):
			names.append(f[0])
	return names


def delete_profile(ssid: str):
	if profile_name(ssid) in our_profiles():
		nmcli("connection", "delete", profile_name(ssid))


def create_profile(ssid: str, security: str, hidden: bool):
	km = key_mgmt(security)
	if km is None:
		raise NmcliError(f"Sicherheit '{security}' wird nicht unterstützt")
	delete_profile(ssid)
	args = ["connection", "add", "type", "wifi", "ifname", IFACE, "con-name", profile_name(ssid),
			"ssid", ssid, "connection.autoconnect", "no",
			"802-11-wireless.hidden", "yes" if hidden else "no",
			"ipv4.route-metric", str(ROUTE_METRIC), "ipv6.route-metric", str(ROUTE_METRIC)]
	if km:
		args += ["802-11-wireless-security.key-mgmt", km]
	if km in (PSK, SAE):
		args += ["802-11-wireless-security.psk-flags", "2"]   # 2 = nicht speichern
	nmcli(*args)


def activate(ssid: str, password: str, security: str, wait: int):
	"""Profil aktivieren; das Kennwort nur über eine kurzlebige Datei in /dev/shm übergeben."""
	args = ["--wait", str(wait), "connection", "up", profile_name(ssid)]
	path = None
	try:
		if needs_password(security):
			fd, path = tempfile.mkstemp(prefix="wlan-", dir="/dev/shm" if os.path.isdir("/dev/shm") else None)
			with os.fdopen(fd, "w") as f:          # mkstemp legt die Datei mit Rechten 600 an
				f.write(f"802-11-wireless-security.psk:{password}\n")
			args += ["passwd-file", path]
		nmcli(*args, timeout=wait + 10)
	finally:
		if path:
			try:
				os.remove(path)
			except OSError:
				pass


def disconnect():
	nmcli("device", "disconnect", IFACE, check=False)


def ping_test(host: str = PING_HOST, count: int = PING_COUNT) -> dict:
	"""Internet-Test: {"ok", "received", "count", "avg_ms", "dev"}; dev = Schnittstelle der Route (wlan0/eth0)."""
	result = {"ok": False, "received": 0, "count": count, "avg_ms": None, "dev": ""}
	try:
		route = subprocess.run(["ip", "route", "get", host], capture_output=True, text=True, timeout=5).stdout.split()
		if "dev" in route:
			result["dev"] = route[route.index("dev") + 1]
		r = subprocess.run(["ping", "-c", str(count), "-W", "2", "-q", host],
						   capture_output=True, text=True, timeout=count * 3 + 5)
	except (OSError, subprocess.TimeoutExpired):
		return result
	for line in r.stdout.splitlines():
		if "received" in line:                 # "3 packets transmitted, 3 received, 0% packet loss ..."
			for part in line.split(","):
				if part.strip().endswith("received"):
					result["received"] = int(part.split()[0])
		if line.startswith("rtt") or line.startswith("round-trip"):   # "rtt min/avg/max/mdev = 9.1/10.2/..."
			try:
				result["avg_ms"] = round(float(line.split("=")[1].split("/")[1]))
			except (IndexError, ValueError):
				pass
	result["ok"] = result["received"] > 0
	return result


# --- Manager -------------------------------------------------------------------------------------

class WlanManager:
	"""Führt WLAN-Aktionen nacheinander in einem Hintergrund-Thread aus.
	Die Anzeige liest nur die Felder status, networks, busy, message, message_ok."""

	def __init__(self, store: WlanStore = None, auto: bool = True):
		self.store = store or WlanStore()
		self.auto = auto               # gespeicherte Netze automatisch verbinden
		self.hold_auto = False         # True, solange das WLAN-Setup offen ist (kein Neuverbinden dazwischen)
		self.status = {"enabled": False, "connected": False, "ssid": "", "ip": "", "signal": 0, "state": ""}
		self.networks = []             # letzte Suche (Liste aus scan(), plus "saved")
		self.scanned_at = 0.0
		self.busy = ""                 # Text der laufenden Aktion, "" = frei
		self.message = ""              # Ergebnis der letzten Aktion
		self.message_ok = True
		self.message_at = 0.0          # wann message gesetzt wurde (Anzeige nur kurz danach)
		self.last_connect = None       # (erfolgreich?, SSID, Grund) des letzten Verbindens
		self._saved = []               # SSIDs aus WLAN_Netze.dat (der Thread hält die Liste aktuell)
		self.last_ping = None          # Ergebnis von ping_test() des letzten Internet-Tests
		self._jobs = queue.Queue()
		self._failed = {}              # SSID -> Zeitpunkt des letzten erfolglosen Auto-Versuchs
		self._next_status = 0.0
		self._full_at = float("-inf")  # letzte vollständige Statusabfrage
		self._link = None              # link_state() dabei
		self._next_auto = time.monotonic() + 3
		self._stop = threading.Event()
		self.available = shutil.which("nmcli") is not None   # am Mac (Simulation) ohne NetworkManager: aus
		self._thread = threading.Thread(target=self._run, name="wlan", daemon=True)
		if self.available:
			self._thread.start()
		else:
			self.message, self.message_ok = "kein NetworkManager", False

	@property
	def idle(self) -> bool:
		"""Alle angeforderten Aktionen erledigt (das Menü wartet darauf nach "Verbinden")."""
		return self._jobs.unfinished_tasks == 0

	# --- Aufrufe aus der Anzeige (kehren sofort zurück) ---
	def request_scan(self):
		if self.available:
			self._jobs.put(("scan",))

	def request_connect(self, ssid: str, password: str = "", security: str = "", hidden: bool = False):
		if self.available:
			self._jobs.put(("connect", ssid, password, security, hidden))

	def request_connect_saved(self, ssid: str):
		if self.available:
			self._jobs.put(("connect_saved", ssid))

	def request_forget(self, ssid: str):
		if self.available:
			self._jobs.put(("forget", ssid))

	def request_disconnect(self):
		if self.available:
			self._jobs.put(("disconnect",))

	def request_ping(self):
		if self.available:
			self._jobs.put(("ping",))

	def request_enable(self, on: bool):
		if self.available:
			self._jobs.put(("enable", on))

	def wait_idle(self):
		"""Wartet, bis alle angeforderten Aktionen erledigt sind (nur für Tests/Kommandozeile)."""
		if self.available:
			self._jobs.join()

	def saved_ssids(self) -> list:
		"""Gespeicherte Netze, zuletzt benutztes zuerst. Aus dem Zwischenspeicher: die Anzeige fragt
		das sehr oft ab, Entschlüsseln bei jedem Bild wäre auf dem Pi Zero zu langsam."""
		return list(self._saved)

	def _reload_saved(self):
		self._saved = [n["ssid"] for n in self.store.load()]

	def stop(self):
		self._stop.set()

	# --- Thread ---
	def _run(self):
		self._reload_saved()
		try:
			self._cleanup_profiles()
		except NmcliError as e:
			print(f"[WLAN] Aufräumen der Profile: {e}")
		while not self._stop.is_set():
			try:
				job = self._jobs.get(timeout=1)
			except queue.Empty:
				job = None
			try:
				if job:
					try:
						self._do(job)
					finally:
						self._jobs.task_done()
				now = time.monotonic()
				if now >= self._next_status:
					self._next_status = now + STATUS_EVERY_SEC
					every = STATUS_FULL_SEC if self.status.get("connected") else STATUS_FULL_OFFLINE_SEC
					if self.hold_auto or link_state() != self._link or now - self._full_at >= every:
						self._refresh()
				if self.auto and not self.hold_auto and self._jobs.empty() and now >= self._next_auto:
					self._next_auto = now + AUTO_EVERY_SEC
					self._auto_connect()
			except NmcliError as e:
				print(f"[WLAN] {e}")
			except Exception as e:      # der Thread darf nie sterben
				print(f"[WLAN] unerwarteter Fehler: {e!r}")
			finally:
				self.busy = ""

	def _result(self, ok: bool, text: str):
		self.message_ok, self.message, self.message_at = ok, text, time.monotonic()
		print(f"[WLAN] {text}")

	def _refresh(self):
		self._link, self._full_at = link_state(), time.monotonic()    # vorher lesen: spätere Änderung fällt auf
		self.status = status()
		self._next_status = time.monotonic() + STATUS_EVERY_SEC

	def _do(self, job):
		kind = job[0]
		if kind == "scan":
			self.busy = "Suche Netze ..."
			saved = set(self.saved_ssids())
			try:
				nets = scan()
			except NmcliError as e:
				self._result(False, f"Suche: {friendly_error(str(e))}")
				return
			for n in nets:
				n["saved"] = n["ssid"] in saved
			self.networks, self.scanned_at = nets, time.monotonic()
			self.message = ""
		elif kind == "connect":
			_, ssid, password, security, hidden = job
			self._connect(ssid, password, security, hidden, CONNECT_WAIT_SEC, save=True)
		elif kind == "connect_saved":
			entry = self.store.get(job[1])
			if not entry:
				self._result(False, f"{job[1]}: nicht gespeichert")
				return
			self._connect(entry["ssid"], entry.get("password", ""), entry.get("security", ""),
						  entry.get("hidden", False), CONNECT_WAIT_SEC, save=False)
		elif kind == "forget":
			ssid = job[1]
			self.busy = f"Lösche {ssid} ..."
			if self.status.get("connected") and self.status.get("ssid") == ssid:
				disconnect()
			delete_profile(ssid)
			self.store.remove(ssid)
			self._reload_saved()
			for n in self.networks:
				if n["ssid"] == ssid:
					n["saved"] = False
			self._result(True, f"{ssid} gelöscht")
			self._refresh()
		elif kind == "disconnect":
			self.busy = "Trenne ..."
			disconnect()
			self._next_auto = time.monotonic() + 10 * AUTO_EVERY_SEC   # nicht sofort wieder verbinden
			self._result(True, "WLAN getrennt")
			self._refresh()
		elif kind == "ping":
			self.busy = f"Teste Internet ({PING_HOST}) ..."
			self.last_ping = ping_test()
			p = self.last_ping
			self._result(p["ok"], f"Internet {'OK' if p['ok'] else 'nicht erreichbar'}: "
								  f"{p['received']}/{p['count']} Antworten")
		elif kind == "enable":
			self.busy = "WLAN ein ..." if job[1] else "WLAN aus ..."
			set_radio(job[1])
			self._result(True, "WLAN eingeschaltet" if job[1] else "WLAN ausgeschaltet")
			self._next_auto = time.monotonic() + 3
			self._refresh()

	def _connect(self, ssid, password, security, hidden, wait, save) -> bool:
		self.busy = f"Verbinde mit {ssid} ..."
		if not radio_enabled():
			set_radio(True)
		try:
			create_profile(ssid, security, hidden)
			activate(ssid, password, security, wait)
		except NmcliError as e:
			if save:                        # neues Netz: kein halbes Profil liegen lassen
				try:
					delete_profile(ssid)
				except NmcliError:
					pass
			reason = friendly_error(str(e))
			self.last_connect = (False, ssid, reason)
			self._result(False, f"{ssid}: {reason}")
			self._refresh()
			return False
		if save:
			self.store.put(ssid, password, security, hidden)
		else:
			self.store.touch(ssid)
		self._reload_saved()
		self._failed.pop(ssid, None)
		self.last_connect = (True, ssid, "")
		self._result(True, f"Verbunden mit {ssid}")
		self._refresh()
		return True

	def _auto_connect(self):
		st = self.status
		if not st.get("enabled") or st.get("connected"):
			return
		saved = self.store.load()
		if not saved:
			return
		try:
			visible = {n["ssid"] for n in scan(rescan="auto")}
		except NmcliError:
			visible = set()
		now = time.monotonic()
		for entry in saved:                 # zuletzt benutztes zuerst
			ssid = entry["ssid"]
			if ssid not in visible and not entry.get("hidden"):
				continue
			if now - self._failed.get(ssid, -AUTO_RETRY_SEC) < AUTO_RETRY_SEC:
				continue
			if self._connect(ssid, entry.get("password", ""), entry.get("security", ""),
							 entry.get("hidden", False), AUTO_CONNECT_WAIT_SEC, save=False):
				return
			self._failed[ssid] = time.monotonic()

	def _cleanup_profiles(self):
		"""Profile mit unserem Präfix, die nicht (mehr) in WLAN_Netze.dat stehen, löschen.
		Nur wenn die Datei existiert (sonst z. B. ein Testlauf in einem anderen Ordner) und nie das
		gerade aktive Profil - das würde eine laufende Verbindung trennen."""
		if not os.path.exists(self.store.path):
			return
		saved = {profile_name(s) for s in self.saved_ssids()}
		active = nmcli("-g", "GENERAL.CONNECTION", "device", "show", IFACE, check=False).strip().replace("\\:", ":")
		for name in our_profiles():
			if name not in saved and name != active:
				nmcli("connection", "delete", name, check=False)
				print(f"[WLAN] Verwaistes Profil gelöscht: {name}")


# --- Kommandozeile zum Testen ------------------------------------------------------------------------

def _main(argv):
	import getpass
	cmd = argv[1] if len(argv) > 1 else "status"
	if cmd == "status":
		print(status())
	elif cmd == "scan":
		for n in scan():
			print(f"{'*' if n['in_use'] else ' '} {n['ssid']:32} {n['signal']:3}%  {n['security'] or 'offen'}")
	elif cmd == "ping":
		print(ping_test())
	elif cmd == "list":
		os.execvp("python3", ["python3", os.path.join(os.path.dirname(os.path.abspath(__file__)), "wlan_store.py")])
	elif cmd == "connect" and len(argv) > 2:
		ssid, hidden = argv[2], "--hidden" in argv
		security = "WPA2"
		if not hidden:
			match = next((n for n in scan() if n["ssid"] == ssid), None)
			if not match:
				print(f"{ssid} nicht in Reichweite (versteckt? dann --hidden)")
				return 1
			security = match["security"]
		password = getpass.getpass(f"Kennwort für {ssid}: ") if needs_password(security) else ""
		m = WlanManager(auto=False)
		m.request_connect(ssid, password, security, hidden)
		m.wait_idle()
		print(m.message, m.status)
		return 0 if m.message_ok else 1
	elif cmd == "forget" and len(argv) > 2:
		m = WlanManager(auto=False)
		m.request_forget(argv[2])
		m.wait_idle()
		print(m.message)
	elif cmd == "auto":
		m = WlanManager(auto=True)
		try:
			while True:
				time.sleep(5)
				print(m.busy or m.status)
		except KeyboardInterrupt:
			m.stop()
	else:
		print(__doc__)
		return 2
	return 0


if __name__ == "__main__":
	import sys
	sys.exit(_main(sys.argv))
