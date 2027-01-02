#!/usr/bin/env python3
"""
panel_test.py - findet heraus, wie die vier 16x16-Felder des 32x32-Panels (WS2812B) verschaltet sind.

Anschluss am Pi Zero (Panel und Pi vorher stromlos machen):
    GPIO21 (Pin 40) -> DIN des Panels, am besten über 330 Ohm
    GND    (Pin 39) -> GND des Panels und des Netzteils
    5 V des Panels kommen vom eigenen Netzteil, NICHT vom Pi: 1024 LEDs ziehen schon dunkel rund 1 A.

Aufruf (root ist für die Ansteuerung nötig):
    sudo python3 panel_test.py                  # läuft durch, Ende mit Strg+C
    sudo python3 panel_test.py --schritt        # weiter mit Enter
    sudo python3 panel_test.py --bild           # nur das Gesamtbild, zum Fotografieren

Gezeigt wird die Reihenfolge in der Kette, ohne Annahme über die Lage. Je Feld leuchten nacheinander vier LEDs, bei
zeilen- oder spaltenweiser Verdrahtung sind das seine Ecken:
    Rot = erste LED (0), Grün = Ende der ersten Reihe (15), Blau = Anfang der letzten Reihe (240), Weiß = letzte LED (255)
Im Gesamtbild leuchten alle Felder zugleich. Die Zahl der roten LEDs ist die Nummer des Feldes in der Kette (1 bis 4).
"""

import argparse
import glob
import os
import signal
import sys
import time

PIN = 21                # PCM-Ausgang: 12/13/18/19 (PWM) und 10 (SPI) sind belegt oder stören den Ton bzw. das Display
DMA = 10
PANELS = 4
SIDE = 16
LEDS = SIDE * SIDE      # je Feld
CORNERS = (("Rot", (1, 0, 0), 0), ("Grün", (0, 1, 0), SIDE - 1),
		   ("Blau", (0, 0, 1), LEDS - SIDE), ("Weiß", (1, 1, 1), LEDS - 1))
LEVEL = 60              # Helligkeit 0..255


def open_strip():
	# Die Bibliothek ist nur für den Benutzer polo installiert, mit sudo fehlt dessen Ordner im Suchpfad
	sys.path.extend(glob.glob("/home/polo/.local/lib/python3*/site-packages"))
	try:
		from rpi_ws281x import PixelStrip, ws
	except ImportError:
		sys.exit("Die Bibliothek rpi_ws281x fehlt.")
	if os.geteuid() != 0:
		sys.exit(f"Bitte mit sudo starten: sudo python3 {os.path.basename(sys.argv[0])}")
	strip = PixelStrip(PANELS * LEDS, PIN, 800000, DMA, False, 255, 0, ws.WS2811_STRIP_GRB)
	try:
		strip.begin()
	except RuntimeError as e:
		sys.exit(f"Ansteuerung nicht möglich ({e}). Bitte mit sudo starten.")
	return strip


def show(strip, pixels: dict, level: int):
	"""pixels: {Nummer in der Kette: (r, g, b) je 0 oder 1}, alles andere dunkel."""
	for i in range(PANELS * LEDS):
		r, g, b = pixels.get(i, (0, 0, 0))
		strip.setPixelColorRGB(i, r * level, g * level, b * level)
	strip.show()


def overview() -> dict:
	pixels = {}
	for panel in range(PANELS):
		for _name, color, led in CORNERS:
			pixels[panel * LEDS + led] = color
		for i in range(panel + 1):
			pixels[panel * LEDS + i] = CORNERS[0][1]
	return pixels


def main():
	parser = argparse.ArgumentParser(description="Verschaltung des 32x32-Panels herausfinden")
	parser.add_argument("--schritt", action="store_true", help="nach jeder LED auf Enter warten")
	parser.add_argument("--bild", action="store_true", help="nur das Gesamtbild zeigen")
	parser.add_argument("--sekunden", type=float, default=2.0, help="Dauer je LED (Standard 2)")
	parser.add_argument("--helligkeit", type=int, default=LEVEL, help=f"1 bis 255 (Standard {LEVEL})")
	args = parser.parse_args()
	level = max(1, min(255, args.helligkeit))

	def pause(seconds: float):
		if args.schritt:
			input("      Enter = weiter ")
		else:
			time.sleep(max(0.1, seconds))

	def stop(*_):
		raise KeyboardInterrupt

	strip = open_strip()
	for sig in (signal.SIGTERM, signal.SIGHUP):     # auch wenn die ssh-Verbindung abbricht: LEDs aus
		signal.signal(sig, stop)
	try:
		while True:
			if not args.bild:
				for panel in range(PANELS):
					print(f"\nFeld {panel + 1} von {PANELS} in der Kette")
					for name, color, led in CORNERS:
						print(f"  {name:5} LED {led:3} im Feld, {panel * LEDS + led:4} in der Kette", flush=True)
						show(strip, {panel * LEDS + led: color}, level)
						pause(args.sekunden)
			print("\nGesamtbild: Zahl der roten LEDs = Nummer des Feldes. Jetzt fotografieren.", flush=True)
			show(strip, overview(), level)
			if args.bild:
				input("      Enter = Ende ")
				break
			pause(10)
	except (KeyboardInterrupt, EOFError):
		print("\nEnde.")
	finally:
		show(strip, {}, 0)


if __name__ == "__main__":
	main()
