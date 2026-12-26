#!/usr/bin/env python3
"""
teamnamen.py - Teamnamen für das Bedienpult: Regeln, Liste auf der SD-Karte, USB-Tastatur, Eingabe.

Ein Name besteht aus 1 bis 4 Buchstaben (A-Z, Ä, Ö, Ü) und höchstens einer Ziffer am Ende, z. B. KSVH1.
Alle eingegebenen Namen stehen in TeamNamen.ini (neben den Skripten) und lassen sich im Menü auswählen.
Wird von Bedienpult1.py (SettingsMenu) verwendet.
"""

import configparser
import fcntl
import os
import re
import struct
import time

NAMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "TeamNamen.ini")
MAX_LETTERS = 4
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÜ"
DIGITS = "0123456789"
_VALID = re.compile(rf"[{LETTERS}]{{1,{MAX_LETTERS}}}[0-9]?")


def is_valid(name) -> bool:
	return isinstance(name, str) and _VALID.fullmatch(name) is not None


def sort_key(name: str):
	"""Alphabetisch wie im Wörterbuch: Ä steht bei A, Ö bei O, Ü bei U."""
	return name.translate(str.maketrans("ÄÖÜ", "AOU")), name


def can_append(text: str, char: str) -> bool:
	"""Darf char an text angehängt werden? (höchstens 4 Buchstaben, danach höchstens eine Ziffer)"""
	return len(char) == 1 and is_valid(text + char)


class NameStore:
	"""Liste der bisher eingegebenen Namen in TeamNamen.ini (darf auch von Hand bearbeitet werden)."""

	def __init__(self, path: str = NAMES_FILE):
		self.path = path

	def load(self) -> list:
		cfg = configparser.ConfigParser(interpolation=None, strict=False)
		try:
			with open(self.path, encoding="utf-8-sig") as f:
				cfg.read_file(f)
		except FileNotFoundError:
			return []
		except (OSError, configparser.Error, UnicodeDecodeError) as e:
			print(f"{self.path} nicht lesbar: {e}")
			return []
		if not cfg.has_section("Teams"):
			return []
		return sorted({v.strip().upper() for v in cfg["Teams"].values() if is_valid(v.strip().upper())}, key=sort_key)

	def add(self, name: str):
		names = self.load()
		if name not in names and self._save({*names, name}):
			print(f"[LOG] Teamname {name} in {self.path} gespeichert.")

	def rename(self, old: str, new: str):
		if self._save({*self.load(), new} - {old}):
			print(f"[LOG] Teamname {old} umbenannt in {new}.")

	def remove(self, name: str):
		if self._save({*self.load()} - {name}):
			print(f"[LOG] Teamname {name} gelöscht.")

	def _save(self, names: set) -> bool:
		"""Schreibt atomar, damit ein Stromausfall die Datei nicht beschädigt."""
		tmp = f"{self.path}.tmp"
		try:
			if not self.load() and os.path.exists(self.path) and os.path.getsize(self.path) > 0:
				os.replace(self.path, f"{self.path}.alt")  # unlesbare Datei nicht verlieren
			with open(tmp, "w", encoding="utf-8") as f:
				f.write("; Teamnamen des Bedienpults: 1 bis 4 Buchstaben, am Ende höchstens eine Ziffer\n[Teams]\n")
				for i, n in enumerate(sorted(names, key=sort_key), 1):
					f.write(f"{i} = {n}\n")
				f.flush()
				os.fsync(f.fileno())
			os.replace(tmp, self.path)
			return True
		except OSError as e:
			print(f"Teamnamen konnten nicht gespeichert werden: {e}")
			return False


# --- USB-Tastatur (direkt über /dev/input, ohne Zusatzpaket) ---
# Tastencodes aus linux/input-event-codes.h, Belegung deutsch (Y/Z, Umlaute)
_KEYS = {}
for _start, _chars in ((16, "QWERTZUIOPÜ"), (30, "ASDFGHJKLÖÄ"), (44, "YXCVBNM"),
					   (2, "1234567890"), (71, "789"), (75, "456"), (79, "1230")):
	for _i, _c in enumerate(_chars):
		_KEYS[_start + _i] = _c
_KEYS.update({1: "ESC", 14: "BACK", 28: "ENTER", 96: "ENTER", 103: "UP", 105: "UP", 106: "DOWN", 108: "DOWN",
			  60: "RENAME", 111: "DELETE"})   # F2, Entf

# Textmodus (Keyboard.text_mode, z. B. WLAN-Kennwort): Kleinbuchstaben, Umschalt- und AltGr-Taste,
# deutsches Layout. Tastencode -> (normal, mit Umschalt, mit AltGr); None = keine Belegung.
_TEXT_KEYS = {}
for _start, _chars in ((16, "qwertzuiop"), (30, "asdfghjkl"), (44, "yxcvbnm")):
	for _i, _c in enumerate(_chars):
		_TEXT_KEYS[_start + _i] = (_c, _c.upper(), None)
_TEXT_KEYS[16] = ("q", "Q", "@")
for _i, (_n, _s) in enumerate(zip("1234567890", '!"§$%&/()=')):
	_TEXT_KEYS[2 + _i] = (_n, _s, None)
_TEXT_KEYS.update({
	8: ("7", "/", "{"), 9: ("8", "(", "["), 10: ("9", ")", "]"), 11: ("0", "=", "}"),
	12: ("ß", "?", "\\"), 13: ("´", "`", None), 26: ("ü", "Ü", None), 27: ("+", "*", "~"),
	39: ("ö", "Ö", None), 40: ("ä", "Ä", None), 41: ("^", "°", None), 43: ("#", "'", None),
	51: (",", ";", None), 52: (".", ":", None), 53: ("-", "_", None), 86: ("<", ">", "|"),
	57: (" ", " ", None),
	55: ("*", "*", None), 74: ("-", "-", None), 78: ("+", "+", None), 98: ("/", "/", None), 83: (",", ",", None),
})
for _start, _chars in ((71, "789"), (75, "456"), (79, "123")):
	for _i, _c in enumerate(_chars):
		_TEXT_KEYS[_start + _i] = (_c, _c, None)
_TEXT_KEYS[82] = ("0", "0", None)
_SHIFT_CODES, _ALTGR_CODES = (42, 54), (100,)

_EVENT = struct.Struct("@llHHi")
_EV_KEY = 1
_EVIOCGRAB = 0x40044590
_EVIOCGBIT_KEY = (2 << 30) | (96 << 16) | (ord("E") << 8) | (0x20 + _EV_KEY)


class Keyboard:
	"""Liest alle angeschlossenen Tastaturen, solange sie geöffnet ist. In dieser Zeit gehören sie nur dem
	Bedienpult (sonst landet jede Eingabe auch in der Anmeldekonsole). Anstecken im Betrieb ist möglich."""

	SCAN_SEC = 2.0

	def __init__(self):
		self._fds = {}            # Pfad -> Dateideskriptor
		self._open = False
		self._next_scan = 0.0
		self.text_mode = False    # True = Zeichen wie getippt (klein/groß, Sonderzeichen), für freie Texte
		self._shift = False
		self._altgr = False

	@property
	def connected(self) -> bool:
		return bool(self._fds)

	def open(self):
		self._open = True
		self._next_scan = 0.0
		self._scan()

	def close(self):
		self._open = False
		for path in list(self._fds):
			self._drop(path)

	def _drop(self, path: str):
		fd = self._fds.pop(path)
		try:
			os.close(fd)          # gibt die Tastatur auch für die Konsole wieder frei
		except OSError:
			pass

	def _scan(self):
		now = time.monotonic()
		if now < self._next_scan:
			return
		self._next_scan = now + self.SCAN_SEC
		try:
			names = [n for n in os.listdir("/dev/input") if n.startswith("event")]
		except OSError:
			return
		for name in names:
			path = f"/dev/input/{name}"
			if path in self._fds:
				continue
			fd = None
			try:
				fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
				bits = fcntl.ioctl(fd, _EVIOCGBIT_KEY, bytes(96))
				if not any(bits[k // 8] >> (k % 8) & 1 for k in (30, 79)):  # weder A noch Ziffernblock-1
					os.close(fd)
					continue
				fcntl.ioctl(fd, _EVIOCGRAB, 1)
				self._fds[path] = fd
			except OSError:
				if fd is not None:
					os.close(fd)

	def _text_char(self, code: int):
		"""Zeichen im Textmodus oder None (dann gilt die normale Belegung, z. B. ENTER)."""
		chars = _TEXT_KEYS.get(code)
		if not chars:
			return None
		normal, shifted, altgr = chars
		if self._altgr:
			return altgr
		return shifted if self._shift else normal

	def read(self) -> list:
		"""Neue Tasten: Buchstaben/Ziffern als Zeichen, sonst ENTER, BACK, ESC, UP, DOWN, RENAME, DELETE.
		Im Textmodus kommen Zeichen wie getippt (z. B. "a", "A", "@"); Steuertasten wie gehabt."""
		if not self._open:
			return []
		self._scan()
		keys = []
		for path, fd in list(self._fds.items()):
			try:
				while True:
					data = os.read(fd, _EVENT.size * 64)
					if not data:
						break
					for _s, _us, etype, code, value in _EVENT.iter_unpack(data[:len(data) // _EVENT.size * _EVENT.size]):
						if etype != _EV_KEY:
							continue
						if code in _SHIFT_CODES:
							self._shift = value != 0
							continue
						if code in _ALTGR_CODES:
							self._altgr = value != 0
							continue
						if self.text_mode and code in _TEXT_KEYS:
							char = self._text_char(code) if value in (1, 2) else None
							if char is not None:
								keys.append(char)
							continue                  # Zeichentaste: nie als Großbuchstabe der Namenseingabe
						key = _KEYS.get(code)
						if key and (value == 1 or (value == 2 and key in ("BACK", "UP", "DOWN"))):
							keys.append(key)
			except BlockingIOError:
				pass
			except OSError:               # abgezogen
				self._drop(path)
		return keys


class NameEditor:
	"""Eingabe eines Namens. Tastatur: tippen, Enter = fertig, Rücktaste, Esc = Abbruch.
	Drehregler: drehen wählt das Zeichen, drücken übernimmt es; OK = fertig, LÖSCHEN = letztes Zeichen weg."""

	OK, DELETE = "OK", "LÖSCHEN"

	def __init__(self, text: str = "", taken: str = ""):
		self.text = ""
		self.taken = taken        # Name des anderen Teams - nicht erlaubt
		self.refused = False      # True = Eingabe wurde gerade abgelehnt, weil der Name vergeben ist
		self.result = None        # None = Eingabe läuft, False = Abbruch, sonst Name ("" = Standardname)
		for char in text:
			self._append(char)
		self._start_choice()

	def options(self) -> list:
		chars = [c for c in LETTERS + DIGITS if can_append(self.text, c)]
		return [self.OK] + chars + [self.DELETE]

	def _finish(self):
		if self.text and self.text == self.taken:
			self.refused = True
		else:
			self.result = self.text

	def _start_choice(self):
		self.index = 0 if self.text else 1    # leer: gleich bei A beginnen

	def _append(self, char: str):
		if can_append(self.text, char):
			self.text += char

	def _delete(self):
		if self.text:
			self.text = self.text[:-1]
		else:
			self.result = False

	def turn(self, steps: int):
		self.refused = False
		self.index = (self.index + steps) % len(self.options())

	def press(self):
		choice = self.options()[self.index]
		self.refused = False
		if choice == self.OK:
			self._finish()
			return
		if choice == self.DELETE:
			self._delete()
		else:
			self._append(choice)
		self._start_choice()

	def key(self, key: str):
		self.refused = False
		if key == "ENTER":
			self._finish()
		elif key == "ESC":
			self.result = False
		elif key == "UP":
			self.turn(-1)
		elif key == "DOWN":
			self.turn(1)
		else:
			if key == "BACK":
				self.text = self.text[:-1]
			else:
				self._append(key)
			self._start_choice()
