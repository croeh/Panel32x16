#!/usr/bin/env python3
"""
general_setup.py - Menü "General Setup" des Bedienpults (unterste Zeile der Übersicht "Spiel Einstellung").

Aufbau:
  General Setup
    WLAN-Setup        Status, WLAN ein/aus, Verbindung trennen, Internet testen (Ping 8.8.8.8),
                      Netz suchen, gespeicherte Netze (verbinden/löschen), anderes (verstecktes) Netz
    Mobile Device     Web-Anzeige ein/aus, Hotspot für Zuschauer ein/aus, Name des Hotspots, höchste Zahl der
                      Zuschauer; der Hinweis zeigt Adresse und Zuschauer
      Anzeige koppeln QR-Codes fürs WLAN und für die Anzeige, Passwort, neu koppeln
    Strafzeiten       auf den LED-Panels: zwei nebeneinander oder nur die kürzere, dafür größer
    Zurück
Drehregler: drehen = wählen, drücken = OK. USB-Tastatur: Pfeile = drehen, Enter = OK, Esc = zurück.
Kennwörter und Netznamen werden mit texteingabe.TextEditor eingegeben (sichtbar).
Die WLAN-Aktionen laufen im WlanManager (wlan.py) im Hintergrund; das Menü zeigt nur an.
Ansichten im Format von DisplayManager.render_menu ("list", "notice", "textedit").
"""

import time

import qr
import scoreboard_udp as udp
from texteingabe import TextEditor
from webanzeige import HOTSPOT_IP, MAX_VIEWERS, own_ip
from wlan import key_mgmt, needs_password

MENU_TIMEOUT_SEC = 30          # ohne Eingabe schließen (nicht beim Warten auf eine Verbindung)
EDIT_TIMEOUT_SEC = 120         # ebenso während einer Texteingabe
MESSAGE_SHOW_SEC = 15          # so lange steht das Ergebnis einer WLAN-Aktion im Hinweis
QR_TIMEOUT_SEC = 300           # ebenso, während ein QR-Code zu sehen ist
LIST_ROWS = 5                  # so viele Zeilen passen auf das Display
LABEL_CHARS = 15               # längere Netznamen werden in Listen gekürzt
GOOD = "#22dd44"
HINT = "Drehen = wählen, Drücken = OK"

# Sicherheit bei "Anderes Netz" (verstecktes Netz): Anzeige -> Wert wie in der Suchliste von nmcli
OTHER_SECURITY = (("WPA2/WPA3 Kennwort", "WPA2"), ("nur WPA3 Kennwort", "WPA3"), ("offen", ""))


def short(text: str, n: int = LABEL_CHARS) -> str:
	return text if len(text) <= n else text[:n - 1] + "\u2026"


class GeneralSetupMenu:
	def __init__(self, wlan, keyboard, web):
		self.wlan = wlan                # wlan.WlanManager
		self.web = web                  # webanzeige.WebDisplay
		self.keyboard = keyboard        # teamnamen.Keyboard (gemeinsam mit dem Einstellungsmenü)
		self.active = False
		self.closed_by = ""
		self.screen = "main"
		self.index = 0
		self.editor = None              # TextEditor, solange Text eingegeben wird
		self.viewers_edit = None        # Zahl, solange "Max. Zuschauer" mit dem Drehregler geändert wird
		self.edit_purpose = ""          # "ssid", "password" oder "hotspot"
		self.target = {}                # Netz, um das es gerade geht: ssid, security, hidden, saved
		self.options = []               # [(Text, Aktion)] für die Auswahl-Bildschirme
		self.options_title = ""
		self.back_screen = "wlan"       # wohin "Zurück" aus einer Auswahl führt
		self._last_input = 0.0
		self._scan_requested_at = 0.0
		self.wait_for = ""              # worauf "wait" wartet: "connect" oder "ping"

	# --- öffnen / schließen ---
	def open(self):
		self.active, self.closed_by = True, ""
		self._go("main")
		self._last_input = time.monotonic()
		self.keyboard.open()
		print(f"[LOG] General Setup geöffnet (Tastatur {'angeschlossen' if self.keyboard.connected else 'nicht gefunden'}).")

	def close(self, reason: str):
		self.active, self.editor, self.viewers_edit, self.closed_by = False, None, None, reason
		self.keyboard.text_mode = False
		self.keyboard.close()
		self.wlan.hold_auto = False
		print(f"[LOG] General Setup geschlossen ({reason}).")

	def _go(self, screen: str, index: int = 0):
		self.screen, self.index = screen, index
		# solange das WLAN-Setup offen ist, nicht automatisch dazwischen verbinden
		self.wlan.hold_auto = screen not in ("main", "live", "pair", "qr_wlan", "qr_display")

	# --- Eingaben ---
	def update(self, steps: int, pressed: bool):
		keys = self.keyboard.read()
		now = time.monotonic()
		if steps or pressed or keys:
			self._last_input = now
		elif self.screen == "wait":
			self._last_input = now                      # beim Verbinden nicht schließen
		elif now - self._last_input > self._timeout():
			self.close("keine Eingabe")
			return
		if self.screen == "wait" and self.wlan.idle:
			self._go("result")             # zeigt je nach wait_for Verbindung oder Ping
		if steps:
			self._turn(steps)
		if pressed:
			self._press()
		for key in keys:
			if not self.active:
				break
			self._key(key)

	def _timeout(self) -> int:
		if self.screen in ("qr_wlan", "qr_display"):
			return QR_TIMEOUT_SEC
		return EDIT_TIMEOUT_SEC if self.editor else MENU_TIMEOUT_SEC

	def _key(self, key: str):
		if self.editor is not None:
			self.editor.key(key)
			self._check_editor()
		elif self.viewers_edit is not None and key in ("UP", "DOWN"):
			self._turn(1 if key == "UP" else -1)        # Pfeil hoch = mehr
		elif self.viewers_edit is not None and key == "ESC":
			self.viewers_edit = None                    # Abbruch, alter Wert bleibt
		elif key == "UP":
			self._turn(-1)
		elif key == "DOWN":
			self._turn(1)
		elif key == "ENTER":
			self._press()
		elif key == "ESC":
			self._back()

	def _turn(self, steps: int):
		if self.editor is not None:
			self.editor.turn(steps)
			return
		if self.viewers_edit is not None:
			self.viewers_edit = max(1, min(MAX_VIEWERS, self.viewers_edit + steps))
			return
		count = len(self._rows())
		if count:
			self.index = max(0, min(count - 1, self.index + steps))

	def _back(self):
		if self.screen == "main":
			self.close("Zurück")
		elif self.screen in ("wlan", "live"):
			self._go("main")
		elif self.screen == "pair":
			self._go("live", 4)
		elif self.screen in ("qr_wlan", "qr_display"):
			self._go("pair")
		elif self.screen in ("result", "wait"):
			self._go("wlan")
		elif self.screen == "options":
			self._go(self.back_screen)
		else:
			self._go("wlan")

	# --- Zeilen und Aktionen je Bildschirm ---
	def _rows(self) -> list:
		"""[(Text, Wert, Aktion)] des aktuellen Bildschirms."""
		w = self.wlan
		st = w.status
		if self.screen == "main":
			return [("WLAN-Setup", self._wlan_short(), "wlan"),
					("Mobile Device", "Ein" if self.web.enabled else "Aus", "live"),
					("Strafzeiten", "2 zugleich" if udp.get_penalty_slots() == 2 else "nur 1", "penalty_slots"),
					("Zurück", "", "close")]
		if self.screen == "live":
			return [("Web-Anzeige", "Ein" if self.web.enabled else "Aus", "web_toggle"),
					("Hotspot", "Ein" if self.web.hotspot_enabled else "Aus", "hotspot_toggle"),
					("Name", short(self.web.hotspot_name), "hotspot_name"),
					("Max. Zuschauer", str(self.web.max_viewers) if self.viewers_edit is None else f"< {self.viewers_edit} >", "web_max"),
					("Anzeige koppeln", str(self.web.displays), "pair"), ("Zurück", "", "main")]
		if self.screen == "pair":
			return [("1. WLAN", "QR-Code", "qr_wlan"), ("2. Anzeige", "QR-Code", "qr_display"),
					("Passwort", self.web.pair_password, "none"), ("Neu koppeln", "", "pair_ask"), ("Zurück", "", "live_back")]
		if self.screen == "qr_wlan":
			return [("", "", "qr_display")]
		if self.screen == "qr_display":
			return [("", "", "pair")]
		if self.screen == "wlan":
			return [
				("WLAN", "Ein" if st.get("enabled") else "Aus", "toggle"),
				("Verbindung", short(st["ssid"], 12) if st.get("connected") else "keine", "connection"),
				("Internet testen", "", "ping"),
				("Netz suchen", "", "scan"),
				("Gespeicherte Netze", str(len(w.saved_ssids())), "saved"),
				("Anderes Netz", "", "other"),
				("Zurück", "", "main"),
			]
		if self.screen == "scan":
			rows = [("Neu suchen", "", "rescan")]
			for n in w.networks:
				value = f"{n['signal']}%"
				if n.get("saved"):
					value = "\u2713 " + value
				if key_mgmt(n["security"]) in ("", "owe"):
					value = "offen " + value
				rows.append((n["ssid"], value, ("net", n)))   # kürzt die Anzeige passend
			rows.append(("Zurück", "", "wlan"))
			return rows
		if self.screen == "saved":
			return [(short(s, 20), "", ("saved", s)) for s in w.saved_ssids()] + [("Zurück", "", "wlan")]
		if self.screen == "options":
			return [(text, "", action) for text, action in self.options]
		if self.screen == "result":
			return [("OK", "", "wlan")]
		return []

	def _wlan_short(self) -> str:
		st = self.wlan.status
		if not self.wlan.available:
			return "kein WLAN"
		if not st.get("enabled"):
			return "WLAN aus"
		return short(st["ssid"], 10) if st.get("connected") else "getrennt"

	def status_text(self) -> str:
		"""Kurzer WLAN-Status für die Zeile "General Setup" in der Übersicht "Spiel Einstellung"."""
		return self._wlan_short()

	def _press(self):
		if self.editor is not None:
			self.editor.press()
			self._check_editor()
			return
		rows = self._rows()
		if not rows:
			return
		action = rows[min(self.index, len(rows) - 1)][2]
		w = self.wlan
		if action == "close":
			self.close("Zurück")
		elif action in ("main", "wlan", "live", "pair", "qr_wlan", "qr_display"):
			self._go(action)
		elif action == "penalty_slots":
			udp.set_penalty_slots(3 - udp.get_penalty_slots())
			print(f"[LOG] LED-Panels: {udp.get_penalty_slots()} Strafzeit(en) zugleich.")
		elif action == "live_back":
			self._go("live", 4)
		elif action == "pair_ask":
			self._choose("Alle Anzeigen trennen?", [("Zurück", "back"), ("Ja, neu koppeln", "pair_new")], "pair")
		elif action == "pair_new":
			self.web.new_pairing()
			print("[LOG] Anzeigen: neues Passwort, alle müssen neu gekoppelt werden.")
			self._go("pair")
		elif action == "web_toggle":
			self.web.set_enabled(not self.web.enabled)
		elif action == "web_max":
			if self.viewers_edit is None:
				self.viewers_edit = self.web.max_viewers
			else:
				self.web.set_max_viewers(self.viewers_edit)
				self.viewers_edit = None
		elif action == "hotspot_toggle":
			self.web.set_hotspot(not self.web.hotspot_enabled)
		elif action == "hotspot_name":
			self._edit("hotspot", "Name des Hotspots", text=self.web.hotspot_name, min_len=1, max_len=32)
		elif action == "ping":
			w.request_ping()
			self.wait_for = "ping"
			self._go("wait", 0)
		elif action == "toggle":
			w.request_enable(not w.status.get("enabled"))
		elif action == "connection":
			if w.status.get("connected"):
				self._choose(w.status["ssid"], [("Trennen", "disconnect"), ("Zurück", "back")], "wlan")
		elif action in ("scan", "rescan"):
			w.request_scan()
			self._scan_requested_at = time.monotonic()
			self._go("scan")
		elif action == "saved":
			self._go("saved")
		elif action == "other":
			self.target = {"ssid": "", "security": "WPA2", "hidden": True, "saved": False}
			self._edit("ssid", "Name des Netzes (SSID)", min_len=1, max_len=32, ascii_only=False)
		elif isinstance(action, tuple) and action[0] == "net":
			self._pick_network(action[1])
		elif isinstance(action, tuple) and action[0] == "saved":
			self.target = {"ssid": action[1], "saved": True}
			self._choose(action[1], [("Verbinden", "connect_saved"), ("Löschen", "forget"), ("Zurück", "back")], "saved")
		elif isinstance(action, tuple) and action[0] == "security":
			self.target["security"] = action[1]
			self._connect_or_ask_password()
		elif action == "connect_saved":
			w.request_connect_saved(self.target["ssid"])
			self.wait_for = "connect"
			self._go("wait")
		elif action == "new_password":
			self._ask_password()
		elif action == "forget":
			w.request_forget(self.target["ssid"])
			self._go(self.back_screen)
		elif action == "disconnect":
			w.request_disconnect()
			self._go("wlan")
		elif action == "back":
			self._go(self.back_screen)

	def _choose(self, title: str, options: list, back: str):
		self.options_title, self.options, self.back_screen = title, options, back
		self._go("options")

	def _pick_network(self, net: dict):
		km = key_mgmt(net["security"])
		self.target = {"ssid": net["ssid"], "security": net["security"], "hidden": False, "saved": net.get("saved")}
		if km is None:
			self._choose(short(net["ssid"]), [("Nicht unterstützt", "back"), ("Zurück", "back")], "scan")
		elif net.get("saved"):
			options = [("Verbinden", "connect_saved")]
			if needs_password(net["security"]):
				options.append(("Neues Kennwort", "new_password"))
			options += [("Löschen", "forget"), ("Zurück", "back")]
			self._choose(short(net["ssid"]), options, "scan")
		else:
			self._connect_or_ask_password()

	def _connect_or_ask_password(self):
		if needs_password(self.target["security"]):
			self._ask_password()
		else:
			self._connect("")

	def _ask_password(self):
		self._edit("password", f"Kennwort {short(self.target['ssid'], 12)}", min_len=8, max_len=63, ascii_only=True)

	def _connect(self, password: str):
		t = self.target
		self.wlan.request_connect(t["ssid"], password, t["security"], t.get("hidden", False))
		self.wait_for = "connect"
		self._go("wait")

	def _edit(self, purpose: str, title: str, **kw):
		self.edit_purpose = purpose
		self.editor = TextEditor(title, **kw)
		self.keyboard.text_mode = True

	def _check_editor(self):
		result = self.editor.result
		if result is None:
			return
		self.editor = None
		self.keyboard.text_mode = False
		if self.edit_purpose == "hotspot":
			if result is not False:
				self.web.set_hotspot_name(result)
			self._go("live", 2)                 # zurück auf die Zeile "Name"
			return
		if result is False:                     # Abbruch
			self._go("wlan")
			return
		if self.edit_purpose == "ssid":
			self.target["ssid"] = result
			self._choose(short(result), [(text, ("security", sec)) for text, sec in OTHER_SECURITY]
						 + [("Zurück", "back")], "wlan")
		else:
			self._connect(result)

	# --- Anzeige ---
	def _web_hint(self) -> str:                 # eine Zeile: Fünf Menüzeilen lassen nicht mehr Platz
		if self.viewers_edit is not None:
			return f"Drehen = 1 bis {MAX_VIEWERS}, Drücken = fertig"
		if not self.web.enabled:
			return "Web-Anzeige ist ausgeschaltet"
		if self.web.error:
			return "Fehler: Web-Anzeige läuft nicht"
		count = f"{self.web.viewers}/{self.web.max_viewers} Zuschauer"
		if self.web.hotspot_enabled:
			status = self.web.hotspot.status if self.web.hotspot else "nicht eingerichtet"
			return f"{HOTSPOT_IP}:{self.web.port}   {count}" if status == "an" else f"Hotspot: {status}"
		ip = self.wlan.status.get("ip") or own_ip()
		return f"{f'{ip}:{self.web.port}' if ip else 'kein Netz'}   {count}"

	def _hint(self) -> str:
		if self.screen == "pair" or self.options_title.startswith("Alle Anzeigen") and self.screen == "options":
			return f"{self.web.displays} Anzeigen verbunden"
		if self.screen == "live":
			return self._web_hint()
		w = self.wlan
		if w.busy:
			return w.busy
		if w.message and time.monotonic() - w.message_at < MESSAGE_SHOW_SEC:
			return w.message
		st = w.status
		if self.screen == "scan" and not w.networks:
			return "Suche Netze ..." if time.monotonic() - self._scan_requested_at < 20 else "keine Netze gefunden"
		if st.get("connected"):
			signal = f"  {st['signal']} %" if st.get("signal") else ""
			return f"{short(st['ssid'], 14)}  {st.get('ip') or 'IP folgt'}{signal}"
		return HINT

	def view(self):
		if not self.active:
			return None
		if self.editor is not None:
			kb = "Tastatur: tippen, Enter = fertig" if self.keyboard.connected else "keine Tastatur angeschlossen"
			return self.editor.view(kb)
		if self.screen == "qr_wlan":
			return ("qr", qr.matrix(qr.wifi_text(self.web.hotspot_name)),
					("1. WLAN", "", "Mit der", "Kamera", "scannen", "", "Drücken =", "weiter"))
		if self.screen == "qr_display":
			return ("qr", qr.matrix(self.web.pair_url()),
					("2. Anzeige", "", "Im WLAN", "scannen", "", "Drücken =", "fertig"))
		if self.screen == "wait":
			if self.wait_for == "ping":
				return ("notice", "Internet testen", ("Ping an 8.8.8.8", "3 Versuche", "bitte warten ..."), "...")
			ssid = short(self.target.get("ssid", ""), 18)
			return ("notice", "WLAN", ("Verbinde mit", ssid, "bitte warten ..."), "...")
		if self.screen == "result" and self.wait_for == "ping":
			p = self.wlan.last_ping or {"ok": False, "received": 0, "count": 3, "avg_ms": None, "dev": ""}
			via = {"wlan0": "über WLAN", "eth0": "über Kabel"}.get(p["dev"], f"über {p['dev']}" if p["dev"] else "")
			if p["ok"]:
				ms = f", {p['avg_ms']} ms" if p["avg_ms"] is not None else ""
				lines = ("Internet OK", f"{p['received']}/{p['count']} Antworten{ms}", via)
			else:
				lines = ("Kein Internet", f"{p['received']}/{p['count']} Antworten", via or "keine Route")
			return ("notice", "Internet testen", lines, "OK")
		if self.screen == "result":
			ok, ssid, reason = self.wlan.last_connect or (False, self.target.get("ssid", ""), "unbekannt")
			if ok:
				lines = ("Verbunden mit", short(ssid, 18), self.wlan.status.get("ip") or "")
			else:
				lines = ("Nicht verbunden", short(ssid, 18), reason)
			return ("notice", "WLAN", lines, "OK")
		rows = self._rows()
		title = {"main": "General Setup", "wlan": "WLAN-Setup", "live": "Mobile Device", "pair": "Anzeige koppeln", "scan": "Netz wählen",
				 "saved": "Gespeicherte Netze", "options": self.options_title}.get(self.screen, "")
		shown = [(text, value, False, GOOD) for text, value, _a in rows]
		first = max(0, min(self.index - LIST_ROWS // 2, len(shown) - LIST_ROWS))
		window = tuple(shown[first:first + LIST_ROWS])
		return ("list", title, window, self.index - first, self.viewers_edit is not None, self._hint())
