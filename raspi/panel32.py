#!/usr/bin/env python3
"""
panel32.py - Kontrollbild und Probe-Anzeige für das 32x32-Panel (vier 16x16-Felder, WS2812B) am Pi Zero.

Anschluss wie in panel_test.py (GPIO21). Aufruf:
    sudo python3 panel32.py                     # Kontrollbild, Linien, dann Beispiele; Ende mit Strg+C
    sudo python3 panel32.py --drehen 90         # falls "OBEN" nicht oben steht: 90, 180 oder 270 (im Uhrzeigersinn)
    sudo python3 panel32.py --shotclock         # nur Countdown von 60 s, formatfüllend
    python3 panel32.py --text                   # Bilder nur als Text ausgeben, ohne Panel

Verschaltung, mit panel_test.py am Panel abgelesen (von vorn gesehen):

      Feld 2 | Feld 1      Jedes Feld: Start in einer Ecke, spaltenweise im Zickzack.
      -------+-------      Felder 1, 2: Start unten rechts, erste Spalte aufwärts, dann nach links.
      Feld 3 | Feld 4      Felder 3, 4: um 180 Grad gedreht, Start oben links.

Die obere Hälfte entspricht damit genau dem bisherigen 32x16-Panel (LedMatrix::xyToIndex), die untere ist dieselbe,
um 180 Grad gedreht.

Aufteilung für ein Team: Name rot (y 0-6), Tore grün in doppelter Größe (y 9-22), Strafzeiten blau (y 25-31).
"""

import argparse
import signal
import time

from panel_test import LEVEL, open_strip

SIZE = 32
HALF = SIZE * SIZE // 2
SHOT_SEC = 60
RED, GREEN, BLUE = (1, 0, 0), (0, 1, 0), (0, 0, 1)

# 5x7-Schrift: je Zeichen sieben Zeilen, Bit 4 = links
FONT = {c: [int(row, 2) for row in rows.split()] for c, rows in {
	"A": "01110 10001 10001 11111 10001 10001 10001", "B": "11110 10001 10001 11110 10001 10001 11110",
	"C": "01110 10001 10000 10000 10000 10001 01110", "D": "11110 10001 10001 10001 10001 10001 11110",
	"E": "11111 10000 10000 11110 10000 10000 11111", "F": "11111 10000 10000 11110 10000 10000 10000",
	"G": "01110 10001 10000 10111 10001 10001 01110", "H": "10001 10001 10001 11111 10001 10001 10001",
	"I": "01110 00100 00100 00100 00100 00100 01110", "J": "00111 00010 00010 00010 00010 10010 01100",
	"K": "10001 10010 10100 11000 10100 10010 10001", "L": "10000 10000 10000 10000 10000 10000 11111",
	"M": "10001 11011 10101 10101 10001 10001 10001", "N": "10001 11001 11001 10101 10011 10011 10001",
	"O": "01110 10001 10001 10001 10001 10001 01110", "P": "11110 10001 10001 11110 10000 10000 10000",
	"Q": "01110 10001 10001 10001 10101 10010 01101", "R": "11110 10001 10001 11110 10100 10010 10001",
	"S": "01111 10000 10000 01110 00001 00001 11110", "T": "11111 00100 00100 00100 00100 00100 00100",
	"U": "10001 10001 10001 10001 10001 10001 01110", "V": "10001 10001 10001 10001 10001 01010 00100",
	"W": "10001 10001 10001 10101 10101 10101 01010", "X": "10001 10001 01010 00100 01010 10001 10001",
	"Y": "10001 10001 01010 00100 00100 00100 00100", "Z": "11111 00001 00010 00100 01000 10000 11111",
	"Ä": "10001 00000 01110 10001 11111 10001 10001", "Ö": "10001 00000 01110 10001 10001 10001 01110",
	"Ü": "10001 00000 10001 10001 10001 10001 01110",
	"0": "01110 10001 10001 10001 10001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
	"2": "01110 10001 00001 00110 01000 10000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
	"4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
	"6": "01110 10000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
	"8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00001 01110",
}.items()}


def chain_index(x: int, y: int) -> int:
	"""Nummer der LED in der Kette, x von links, y von oben."""
	if y >= SIZE // 2:
		return HALF + chain_index(SIZE - 1 - x, SIZE - 1 - y)
	column = SIZE - 1 - x                                   # Spalten von rechts gezählt
	up = SIZE // 2 - 1 - y
	return column * (SIZE // 2) + (up if column % 2 == 0 else y)


def turned(x: int, y: int, degrees: int) -> tuple:
	"""Bild im Uhrzeigersinn drehen."""
	for _ in range(degrees // 90):
		x, y = SIZE - 1 - y, x
	return x, y


def draw_char(pixels: dict, x: int, y: int, char: str, color: tuple, scale: int = 1):
	for row, bits in enumerate(FONT.get(char, [0] * 7)):
		for col in range(5):
			if bits >> (4 - col) & 1:
				for i in range(scale * scale):
					pixels[x + col * scale + i % scale, y + row * scale + i // scale] = color


def draw_text(pixels: dict, x: int, y: int, text: str, color: tuple, scale: int = 1):
	for i, char in enumerate(text):
		draw_char(pixels, x + i * 6 * scale, y, char, color, scale)


def text_width(text: str) -> int:
	return len(text) * 6 - 1


def draw_penalty(pixels: dict, slot: int, seconds: int):
	"""Strafzeit links (1) oder rechts (2), bis 120 s. Die Eins der Hunderter ist schmal, sonst passen nicht beide."""
	if seconds <= 0:
		return
	low = f"{seconds % 100:02d}" if seconds >= 100 else str(seconds)
	width = text_width(low) + (4 if seconds >= 100 else 0)
	x = 0 if slot == 1 else SIZE - width
	if seconds >= 100:
		draw_char(pixels, x - 1, 25, "1", BLUE)             # Eins: nur die mittleren drei Spalten sind belegt
		x += 4
	draw_text(pixels, x, 25, low, BLUE)


def team_picture(name: str, goals: int, penalty1: int = 0, penalty2: int = 0) -> dict:
	pixels = {}
	name = name[:5]
	draw_text(pixels, (SIZE - text_width(name)) // 2, 0, name, RED)
	draw_text(pixels, 5, 9, f"{max(0, min(99, goals)):02d}", GREEN, 2)
	draw_penalty(pixels, 1, penalty1)
	draw_penalty(pixels, 2, penalty2)
	return pixels


def check_picture() -> dict:
	"""Rahmen, "OBEN" und L/R: Lage, Drehung und Spiegelung auf einen Blick."""
	pixels = {}
	for i in range(SIZE):
		for p in ((i, 0), (i, SIZE - 1), (0, i), (SIZE - 1, i)):
			pixels[p] = GREEN
	draw_text(pixels, 4, 3, "OBEN", RED)
	draw_text(pixels, 3, 20, "L", BLUE)
	draw_text(pixels, 24, 20, "R", BLUE)
	return pixels


# Segmente a bis g je Ziffer, für die formatfüllenden Ziffern der Shot Clock
SEGMENTS = ("abcdef", "bc", "abged", "abgcd", "fgbc", "afgcd", "afgedc", "abc", "abcdefg", "abcdfg")


def draw_big_digit(pixels: dict, x: int, width: int, thick: int, digit: int, color: tuple):
	"""Ziffer aus sieben Balken über die ganze Höhe, width breit, Balken thick dick."""
	right, bottom, middle = width - thick, SIZE - thick, (SIZE - thick) // 2
	half = SIZE // 2
	bars = {"a": (0, 0, width, thick), "g": (0, middle, width, thick), "d": (0, bottom, width, thick),
			"f": (0, 0, thick, half), "b": (right, 0, thick, half),
			"e": (0, half, thick, half), "c": (right, half, thick, half)}
	for segment in SEGMENTS[digit]:
		left, top, w, h = bars[segment]
		for dx in range(w):
			for dy in range(h):
				pixels[x + left + dx, top + dy] = color


def shot_clock_picture(seconds: int) -> dict:
	"""Ab 10 s zweistellig in Grün, darunter eine einzelne, größere Ziffer in Rot."""
	pixels = {}
	if seconds >= 10:
		tens = seconds // 10
		draw_big_digit(pixels, -3 if tens == 1 else 0, 15, 4, tens, GREEN)     # schmale Eins näher zur Mitte des freien Platzes
		draw_big_digit(pixels, 17, 15, 4, seconds % 10, GREEN)
	elif seconds == 1:
		draw_big_digit(pixels, (SIZE - 6) // 2, 6, 6, 1, RED)       # nur ein Balken: in die Mitte
	else:
		draw_big_digit(pixels, 4, 24, 6, seconds, RED)
	return pixels


def as_text(pixels: dict) -> str:
	names = {RED: "R", GREEN: "G", BLUE: "B"}
	return "\n".join("".join(names.get(pixels.get((x, y)), ".") for x in range(SIZE)) for y in range(SIZE))


EXAMPLES = (("KSVH1", 3, 0, 0), ("KSVH1", 4, 75, 0), ("BKÄ2", 12, 90, 31), ("ÖMÜW9", 99, 120, 118), ("WSV", 0, 0, 9))


def main():
	parser = argparse.ArgumentParser(description="Kontrollbild und Probe-Anzeige für das 32x32-Panel")
	parser.add_argument("--text", action="store_true", help="Bilder als Text ausgeben, ohne Panel")
	parser.add_argument("--shotclock", action="store_true", help=f"nur Countdown von {SHOT_SEC} s zeigen")
	parser.add_argument("--oft", action="store_true",
						help="Shot Clock: jedes Bild zehnmal je Sekunde senden statt einmal (Störungen dauern dann höchstens 0,1 s)")
	parser.add_argument("--drehen", type=int, default=0, choices=(0, 90, 180, 270), help="Bild im Uhrzeigersinn drehen")
	parser.add_argument("--helligkeit", type=int, default=LEVEL, help=f"1 bis 255 (Standard {LEVEL})")
	args = parser.parse_args()
	if args.text:
		if args.shotclock:
			pictures = [shot_clock_picture(s) for s in range(SHOT_SEC, -1, -1)]
		else:
			pictures = [check_picture(), *(team_picture(*e) for e in EXAMPLES)]
		for pixels in pictures:
			print(as_text(pixels), "\n")
		return
	level = max(1, min(255, args.helligkeit))
	strip = open_strip()

	def show(pixels: dict):
		for i in range(SIZE * SIZE):
			strip.setPixelColorRGB(i, 0, 0, 0)
		for (x, y), (r, g, b) in pixels.items():
			strip.setPixelColorRGB(chain_index(*turned(x, y, args.drehen)), r * level, g * level, b * level)
		strip.show()

	def stop(*_):
		raise KeyboardInterrupt

	for sig in (signal.SIGTERM, signal.SIGHUP):     # auch wenn die ssh-Verbindung abbricht: LEDs aus
		signal.signal(sig, stop)
	try:
		while args.shotclock:
			print(f"\nCountdown von {SHOT_SEC} s", flush=True)
			start = time.monotonic()
			for seconds in range(SHOT_SEC, -1, -1):
				# an der Startzeit ausgerichtet, damit sich die Dauer des Zeichnens nicht aufsummiert
				time.sleep(max(0.0, start + SHOT_SEC - seconds - time.monotonic()))
				show(shot_clock_picture(seconds))
				for tenth in range(1, 10 if args.oft else 1):
					time.sleep(max(0.0, start + SHOT_SEC - seconds + tenth / 10 - time.monotonic()))
					strip.show()
			time.sleep(3)
		while True:
			print("\nKontrollbild: grüner Rahmen, oben OBEN in Rot, unten L und R in Blau", flush=True)
			show(check_picture())
			time.sleep(10)
			print("Linie von oben nach unten, dann von links nach rechts: muss immer gerade sein", flush=True)
			for vertical in (False, True):
				for i in range(SIZE):
					show({((i, k) if vertical else (k, i)): GREEN for k in range(SIZE)})
					time.sleep(0.12)
			for name, goals, p1, p2 in EXAMPLES:
				print(f"Beispiel: {name}, Tore {goals:02d}, Strafzeiten {p1 or '-'} / {p2 or '-'}", flush=True)
				for tick in range(6):                       # Strafzeiten zählen wie im Spiel
					show(team_picture(name, goals, max(0, p1 - tick), max(0, p2 - tick)))
					time.sleep(1)
	except KeyboardInterrupt:
		print("\nEnde.")
	finally:
		show({})


if __name__ == "__main__":
	main()
