#!/usr/bin/env python3
"""
texteingabe.py - Freie Texteingabe am Bedienpult (WLAN-Name, WLAN-Kennwort).

Drehregler: Drehen wählt, Drücken übernimmt. Die Auswahl beginnt mit
  OK, Zeichengruppen (abc / ABC / 123 / #+=), dann die Zeichen der Gruppe, LÖSCHEN, ABBRECHEN.
Nach einem Zeichen bleibt die Auswahl darauf stehen (doppelte Buchstaben gehen schnell).
USB-Tastatur (Keyboard.text_mode): tippen, Enter = fertig, Rücktaste = löschen, Esc = Abbruch,
Pfeil hoch/runter = drehen.
Der Text bleibt sichtbar (Entscheidung: Tippfehler sollen sofort auffallen).
"""

import string

PUNCTUATION = " !\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"
GROUPS = (
	("abc", string.ascii_lowercase),
	("ABC", string.ascii_uppercase),
	("123", string.digits),
	("#+=", PUNCTUATION),
)
SPACE_LABEL = "Leerzeichen"
SPACE_SHOWN = "\u00b7"        # Leerzeichen im angezeigten Text als Mittelpunkt sichtbar machen


class TextEditor:
	OK, DELETE, CANCEL = "OK", "LÖSCHEN", "ABBRECHEN"

	def __init__(self, title: str, text: str = "", min_len: int = 0, max_len: int = 63, ascii_only: bool = True):
		self.title = title
		self.min_len, self.max_len, self.ascii_only = min_len, max_len, ascii_only
		self.text = ""
		self.group = 0
		self.result = None        # None = Eingabe läuft, False = Abbruch, sonst der Text
		self.error = ""           # Hinweis, warum OK nicht ging
		for ch in text:
			self._append(ch)
		self.index = self._first_char_index()

	# --- Auswahl ---
	def _group_switches(self):
		return [(f"\u2192 {name}", ("group", i)) for i, (name, _chars) in enumerate(GROUPS) if i != self.group]

	def options(self) -> list:
		"""[(Anzeige, Aktion)]: Aktion ist OK/DELETE/CANCEL, ("group", n) oder ("char", c)."""
		chars = [(SPACE_LABEL if c == " " else c, ("char", c)) for c in GROUPS[self.group][1]]
		return [(self.OK, self.OK), *self._group_switches(), *chars, (self.DELETE, self.DELETE), (self.CANCEL, self.CANCEL)]

	def _first_char_index(self) -> int:
		return 1 + len(self._group_switches())

	@property
	def label(self) -> str:
		return self.options()[self.index][0]

	# --- Bearbeiten ---
	def _allowed(self, ch: str) -> bool:
		return len(ch) == 1 and ch.isprintable() and (not self.ascii_only or 32 <= ord(ch) <= 126)

	def _append(self, ch: str) -> bool:
		if len(self.text) >= self.max_len:
			self.error = f"höchstens {self.max_len} Zeichen"
			return False
		if not self._allowed(ch):
			self.error = f"Zeichen '{ch}' nicht erlaubt"
			return False
		self.text += ch
		return True

	def _finish(self):
		if len(self.text) < self.min_len:
			self.error = f"mindestens {self.min_len} Zeichen"
		else:
			self.result = self.text

	def turn(self, steps: int):
		self.error = ""
		self.index = (self.index + steps) % len(self.options())

	def press(self):
		self.error = ""
		_label, action = self.options()[self.index]
		if action == self.OK:
			self._finish()
		elif action == self.CANCEL:
			self.result = False
		elif action == self.DELETE:
			self.text = self.text[:-1]
		elif action[0] == "group":
			self.group = action[1]
			self.index = self._first_char_index()
		else:
			self._append(action[1])

	def key(self, key: str):
		self.error = ""
		if key == "ENTER":
			self._finish()
		elif key == "ESC":
			self.result = False
		elif key == "BACK":
			self.text = self.text[:-1]
		elif key == "UP":
			self.turn(-1)
		elif key == "DOWN":
			self.turn(1)
		elif len(key) == 1:
			self._append(key)

	def view(self, hint2: str = ""):
		"""Inhalt für DisplayManager.render_menu ("textedit")."""
		shown = self.text.replace(" ", SPACE_SHOWN)
		return ("textedit", self.title, shown, self.label, GROUPS[self.group][0],
				f"{len(self.text)}/{self.max_len}", "Drehen = Zeichen, Drücken = übernehmen",
				self.error or hint2, bool(self.error))
