#!/usr/bin/env python3
"""
wlan_store.py - Gespeicherte WLAN-Netze des Bedienpults, verschlüsselt auf der SD-Karte.

Datei: WLAN_Netze.dat neben den Skripten (steht in .gitignore, Rechte 600).
Inhalt: JSON mit Salt und einem Fernet-Token (AES-128-CBC + HMAC-SHA256). Der Schlüssel wird per
PBKDF2 aus der Seriennummer der CPU und dem Salt abgeleitet.

Was das schützt: Wer nur die SD-Karte (oder eine Kopie davon) hat, liest die Kennwörter nicht im
Klartext. Wer den Pi selbst und diesen Code hat, kann sie entschlüsseln - einen Sicherheitschip,
der den Schlüssel verwahrt, hat der Pi nicht. Auf einem anderen Pi lässt sich die Datei nicht lesen.

Der NetworkManager speichert die Kennwörter nicht (psk-flags=2, siehe wlan.py).
"""

import base64
import json
import os
import time

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

STORE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "WLAN_Netze.dat")
KDF_ITERATIONS = 100_000     # auf dem Pi Zero W etwa 1 s, einmal pro Programmstart
APP_CONTEXT = b"kanupolo-bedienpult-wlan-v1"


def cpu_serial() -> str:
	"""Seriennummer der CPU (fest im Chip). Ohne Seriennummer (z. B. am Mac) die machine-id."""
	for path in ("/proc/device-tree/serial-number", "/sys/firmware/devicetree/base/serial-number"):
		try:
			with open(path, "rb") as f:
				value = f.read().strip(b"\0\n ").decode()
				if value:
					return value
		except OSError:
			pass
	try:
		with open("/proc/cpuinfo") as f:
			for line in f:
				if line.startswith("Serial"):
					return line.split(":", 1)[1].strip()
	except OSError:
		pass
	with open("/etc/machine-id") as f:
		return f.read().strip()


class WlanStore:
	"""Liste der Netze: [{"ssid", "password", "hidden", "security", "last_used"}], neueste zuerst."""

	def __init__(self, path: str = STORE_FILE):
		self.path = path
		self._keys = {}          # Salt -> Fernet (Ableitung ist langsam, nur einmal)
		self._salt = None        # Salt der gelesenen Datei; beim Speichern wiederverwendet

	def _fernet(self, salt: bytes) -> Fernet:
		if salt not in self._keys:
			kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=KDF_ITERATIONS)
			key = kdf.derive(APP_CONTEXT + cpu_serial().encode())
			self._keys[salt] = Fernet(base64.urlsafe_b64encode(key))
		return self._keys[salt]

	def load(self) -> list:
		try:
			with open(self.path, encoding="utf-8") as f:
				outer = json.load(f)
			salt = base64.b64decode(outer["salt"])
			plain = self._fernet(salt).decrypt(outer["data"].encode())
			networks = json.loads(plain)["networks"]
			self._salt = salt
		except FileNotFoundError:
			return []
		except (OSError, ValueError, KeyError, TypeError, InvalidToken) as e:
			reason = "anderer Pi oder beschädigt" if isinstance(e, InvalidToken) else e
			print(f"[WLAN] {self.path} nicht lesbar ({reason}) - keine gespeicherten Netze.")
			return []
		valid = [n for n in networks if isinstance(n, dict) and isinstance(n.get("ssid"), str) and n["ssid"]]
		return sorted(valid, key=lambda n: n.get("last_used", 0), reverse=True)

	def save(self, networks: list) -> bool:
		"""Schreibt atomar (Stromausfall beschädigt die Datei nicht), Rechte 600.
		Jedes Fernet-Token hat einen eigenen Zufalls-IV; der Salt bleibt, damit die langsame
		Schlüsselableitung nicht bei jedem Speichern neu läuft."""
		salt = self._salt or os.urandom(16)
		self._salt = salt
		token = self._fernet(salt).encrypt(json.dumps({"networks": networks}).encode())
		outer = {"version": 1, "salt": base64.b64encode(salt).decode(), "data": token.decode()}
		tmp = f"{self.path}.tmp"
		try:
			if os.path.exists(self.path) and not self.load():
				os.replace(self.path, f"{self.path}.alt")   # unlesbare Datei nicht verlieren
			fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
			with os.fdopen(fd, "w", encoding="utf-8") as f:
				json.dump(outer, f)
				f.flush()
				os.fsync(f.fileno())
			os.replace(tmp, self.path)
			os.chmod(self.path, 0o600)
			return True
		except OSError as e:
			print(f"[WLAN] {self.path} nicht gespeichert: {e}")
			return False

	def get(self, ssid: str):
		return next((n for n in self.load() if n["ssid"] == ssid), None)

	def put(self, ssid: str, password: str, security: str = "", hidden: bool = False) -> bool:
		"""Netz speichern oder aktualisieren; es gilt dann als zuletzt benutzt."""
		others = [n for n in self.load() if n["ssid"] != ssid]
		entry = {"ssid": ssid, "password": password, "security": security, "hidden": bool(hidden),
				 "last_used": time.time()}
		return self.save([entry, *others])

	def touch(self, ssid: str) -> bool:
		networks = self.load()
		for n in networks:
			if n["ssid"] == ssid:
				n["last_used"] = time.time()
				return self.save(networks)
		return False

	def remove(self, ssid: str) -> bool:
		networks = self.load()
		rest = [n for n in networks if n["ssid"] != ssid]
		return len(rest) != len(networks) and self.save(rest)


if __name__ == "__main__":
	# Nur Übersicht, ohne Kennwörter
	for n in WlanStore().load():
		used = time.strftime("%d.%m.%Y %H:%M", time.localtime(n.get("last_used", 0)))
		print(f"{n['ssid']:32} {n.get('security') or 'offen':10} {'versteckt' if n.get('hidden') else '':10} {used}")
