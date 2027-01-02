#!/usr/bin/env python3
"""
display_test.py - sendet dauernd Farbbilder an das ILI9341-Display, zum Suchen von Kabelfehlern. Läuft auf dem Pi.

Vorher das Bedienpult am Schalter ausschalten (und aus lassen), sonst greifen beide auf das Display zu.

    python3 display_test.py             # Ende mit Strg+C
    python3 display_test.py --mhz 1     # langsamer Takt: hilft bei langen oder schlechten Leitungen
    python3 display_test.py --pegel     # CS, DC, RESET und Licht 3 s an, 3 s aus: zum Messen mit dem Multimeter

Das Display wird bei jeder Farbe neu gestartet (RESET) und eingerichtet. Sitzt ein Kabel wieder richtig,
erscheint das Bild deshalb nach wenigen Sekunden von selbst.
"""

import argparse
import subprocess
import sys
import time

from luma.core.interface.serial import spi
from luma.lcd.device import ili9341
from PIL import Image

COLORS = (("Rot", "red"), ("Grün", "lime"), ("Blau", "blue"), ("Weiß", "white"))
SECONDS = 4


class NoGpio:
	"""luma soll die Beleuchtung nicht anfassen: GPIO18 ist im Schlafzustand vom Watchdog belegt."""
	OUT = 0

	def __getattr__(self, name):
		return lambda *args, **kwargs: None


def light(on: bool):
	"""Beleuchtung direkt schalten, ohne den Pin zu belegen (wie im Watchdog)."""
	subprocess.run(["/usr/bin/pinctrl", "set", "18", "op", "dh" if on else "dl"], check=False)


def show(mhz: float, color: str, seconds: float, device: int = 0, **gpio):
	"""Display neu starten und die Farbe seconds lang immer wieder senden."""
	serial = spi(port=0, device=device, gpio_DC=25, gpio_RST=27, bus_speed_hz=int(mhz * 1e6), **gpio)
	display = ili9341(serial, width=320, height=240, rotate=0, gpio=NoGpio())
	display.persist = True
	image, black = Image.new("RGB", (320, 240), color), Image.new("RGB", (320, 240), "black")
	end, count = time.monotonic() + seconds, 0
	while time.monotonic() < end:
		# Wechsel mit Schwarz, denn luma sendet nur, was sich geändert hat
		display.display(image if count % 2 == 0 else black)
		count += 1
	if count % 2 == 0:
		display.display(image)
	return serial


def levels():
	"""Steuerleitungen langsam gemeinsam schalten, ohne Bilddaten."""
	def put(pin, *state):
		subprocess.run(["/usr/bin/pinctrl", "set", str(pin), *state], check=False)
	print("CS = Pin 24, DC = Pin 22, RESET = Pin 13, Licht = Pin 12. Ende mit Strg+C")
	try:
		while True:
			for text, level in (("3,3 V", "dh"), ("0 V", "dl")):
				for pin in (8, 25, 27, 18):
					put(pin, "op", level)
				print(f"  alle vier auf {text}", flush=True)
				time.sleep(3)
	except KeyboardInterrupt:
		print("\nEnde. Bedienpult am Schalter wieder einschalten.")
	finally:
		put(8, "op", "dh")             # CS in Ruhe
		put(25, "ip")
		put(27, "ip")
		light(False)


def main():
	parser = argparse.ArgumentParser(description="Dauernd Farbbilder an das Display senden")
	parser.add_argument("--mhz", type=float, choices=(1, 2, 4, 8), default=8, help="Takt (Standard 8, wie das Bedienpult)")
	parser.add_argument("--pegel", action="store_true", help="CS, DC, RESET, Licht langsam schalten, zum Messen")
	args = parser.parse_args()
	if subprocess.run(["pgrep", "-f", "^/usr/bin/python3 .*/Bedienpult1.py"], stdout=subprocess.DEVNULL).returncode == 0:
		sys.exit("Das Bedienpult läuft noch. Bitte zuerst am Schalter ausschalten.")
	if args.pegel:
		return levels()
	print(f"Sende Rot, Grün, Blau, Weiß mit {args.mhz:g} MHz, Ende mit Strg+C")
	light(True)
	try:
		while True:
			for name, color in COLORS:
				print(f"  {name}")
				show(args.mhz, color, SECONDS).cleanup()
	except KeyboardInterrupt:
		print("\nEnde. Bedienpult am Schalter wieder einschalten.")
	finally:
		light(False)


if __name__ == "__main__":
	main()
