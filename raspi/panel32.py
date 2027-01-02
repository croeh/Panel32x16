#!/usr/bin/env python3
"""
panel32.py - Kontrollbild und Probe-Anzeige für das 32x32-Panel (vier 16x16-Felder, WS2812B) am Pi Zero.

Anschluss wie in panel_test.py (GPIO21). Aufruf:
    sudo python3 panel32.py                     # Kontrollbild, Linien, dann Beispiele; Ende mit Strg+C
    sudo python3 panel32.py --drehen 90         # falls "OBEN" nicht oben steht: 90, 180 oder 270 (im Uhrzeigersinn)
    sudo python3 panel32.py --shotclock         # nur Countdown von 60 s, formatfüllend
    sudo python3 panel32.py --team HIPPO1 --tor 7               # Name oben, Tore unten
    sudo python3 panel32.py --team HIPPO1 --tor 7 --penalty     # nach 5 s Strafzeit von 120 s (oder --penalty 30)
    sudo python3 panel32.py --tor 7 --penalty --penalty_size M  # Strafzeit größer: S (Standard), M oder L
    sudo python3 panel32.py --tor 7 --penalty 120 85            # zwei Strafzeiten, rot und gelb
    sudo python3 panel32.py --team HIPPO1 --speed 40            # Laufschrift schneller (Standard 20, 100 = 20 Pixel/s)
    sudo python3 panel32.py --team Buxtehuder Kanu Verein       # mehrere Wörter, auch in "..."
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
YELLOW, WHITE = (1, 1, 0), (1, 1, 1)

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


def draw_big_digit(pixels: dict, x: int, width: int, thick: int, digit: int, color: tuple, y: int = 0, height: int = SIZE):
	"""Ziffer aus sieben Balken, width breit, height hoch, Balken thick dick."""
	right, bottom, middle = width - thick, height - thick, (height - thick) // 2
	half = height // 2
	bars = {"a": (0, 0, width, thick), "g": (0, middle, width, thick), "d": (0, bottom, width, thick),
			"f": (0, 0, thick, half), "b": (right, 0, thick, half),
			"e": (0, half, thick, height - half), "c": (right, half, thick, height - half)}
	for segment in SEGMENTS[digit]:
		left, top, w, h = bars[segment]
		for dx in range(w):
			for dy in range(h):
				pixels[x + left + dx, y + top + dy] = color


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


# Fette Schrift, 2 LEDs Strichstärke: je Zeichen sieben Zeilen, beim Zeichnen doppelt hoch (bis 7 breit, 14 hoch)
BOLD = {c: rows.split() for c, rows in {
	"A": "0011100 0110110 1100011 1100011 1111111 1100011 1100011",
	"B": "1111110 1100011 1100011 1111110 1100011 1100011 1111110",
	"C": "0111110 1100011 1100000 1100000 1100000 1100011 0111110",
	"D": "1111100 1100110 1100011 1100011 1100011 1100110 1111100",
	"E": "1111111 1100000 1100000 1111110 1100000 1100000 1111111",
	"F": "1111111 1100000 1100000 1111110 1100000 1100000 1100000",
	"G": "0111110 1100011 1100000 1101111 1100011 1100011 0111110",
	"H": "1100011 1100011 1100011 1111111 1100011 1100011 1100011",
	"I": "1111 0110 0110 0110 0110 0110 1111",
	"J": "000011 000011 000011 000011 000011 110011 011110",
	"K": "1100011 1100110 1101100 1111000 1101100 1100110 1100011",
	"L": "110000 110000 110000 110000 110000 110000 111111",
	"M": "1100011 1110111 1111111 1101011 1100011 1100011 1100011",
	"N": "1100011 1110011 1111011 1101111 1100111 1100011 1100011",
	"O": "0111110 1100011 1100011 1100011 1100011 1100011 0111110",
	"P": "1111110 1100011 1100011 1111110 1100000 1100000 1100000",
	"Q": "0111110 1100011 1100011 1100011 1101011 1100110 0111101",
	"R": "1111110 1100011 1100011 1111110 1101100 1100110 1100011",
	"S": "0111110 1100011 1100000 0111110 0000011 1100011 0111110",
	"T": "111111 001100 001100 001100 001100 001100 001100",
	"U": "1100011 1100011 1100011 1100011 1100011 1100011 0111110",
	"V": "1100011 1100011 1100011 1100011 0110110 0011100 0001000",
	"W": "1100011 1100011 1100011 1101011 1111111 1110111 1100011",
	"X": "1100011 1100011 0110110 0011100 0110110 1100011 1100011",
	"Y": "110011 110011 110011 011110 001100 001100 001100",
	"Z": "1111111 0000011 0000110 0011100 0110000 1100000 1111111",
	"0": "0111110 1100011 1100011 1100011 1100011 1100011 0111110",
	"1": "0110 1110 0110 0110 0110 0110 1111",
	"2": "0111110 1100011 0000011 0011110 0110000 1100000 1111111",
	"3": "0111110 1100011 0000011 0011110 0000011 1100011 0111110",
	"4": "0000110 0001110 0011110 0110110 1111111 0000110 0000110",
	"5": "1111111 1100000 1111110 0000011 0000011 1100011 0111110",
	"6": "0111110 1100000 1100000 1111110 1100011 1100011 0111110",
	"7": "1111111 0000011 0000110 0001100 0011000 0011000 0011000",
	"8": "0111110 1100011 1100011 0111110 1100011 1100011 0111110",
	"9": "0111110 1100011 1100011 0111111 0000011 0000011 0111110",
	" ": "0000000 0000000 0000000 0000000 0000000 0000000 0000000",
}.items()}
BOLD_HEIGHT = 14
TOP_Y, BOTTOM_Y = 1, 17         # obere und untere Zeile, je 14 hoch
# Größe der Strafzeit: Breite, Höhe und Strichstärke je Ziffer (Tore: 10, 14, 2)
PENALTY_SIZES = {"S": (5, 7, 1), "M": (7, 10, 2), "L": (10, 14, 2)}      # 50 %, 70 %, 100 %
DEFAULT_PENALTY_SIZE = "S"      # am Panel ausgesucht: nur so passen zwei Strafzeiten nebeneinander
PENALTY2_COLORS = {"gelb": YELLOW, "blau": BLUE, "weiss": WHITE}         # zweite Strafzeit, die erste ist rot
STATIC_CHARS = 4                # längere Namen laufen durch
SCROLL_SPEED = 20               # Pixel je Sekunde bei --speed 100
DEFAULT_SPEED = 20              # Prozent, am Panel ausprobiert: 4 Pixel je Sekunde
TEAM_FPS = 20
PENALTY_WAIT_SEC = 5            # so lange Name und Tore, bevor die Strafzeit beginnt


def draw_bold(pixels: dict, x: int, y: int, text: str, color: tuple) -> int:
	"""Text in fetter Schrift, nur der sichtbare Teil. Ergebnis: x hinter dem Text samt Abstand."""
	for char in text:
		rows = BOLD[char]
		for col in range(len(rows[0])):
			if 0 <= x + col < SIZE:
				for row in range(BOLD_HEIGHT):
					if rows[row // 2][col] == "1":
						pixels[x + col, y + row] = color
		x += len(rows[0]) + 1
	return x


def draw_name(pixels: dict, name: str, seconds: float, speed: int = DEFAULT_SPEED):
	"""Teamname in der oberen Zeile: bis vier Zeichen fest in der Mitte, sonst als Laufschrift, mit zwei Leerzeichen Abstand"""
	width = draw_bold({}, 0, 0, name, GREEN) - 1
	if len(name) <= STATIC_CHARS:
		draw_bold(pixels, (SIZE - width) // 2, TOP_Y, name, GREEN)
		return
	part = name + "  "
	length = draw_bold({}, 0, 0, part, GREEN)
	x = -(int(seconds * SCROLL_SPEED * speed / 100) % length)
	while x < SIZE:
		x = draw_bold(pixels, x, TOP_Y, part, GREEN)


def draw_number(pixels: dict, y: int, text: str, color: tuple, width: int = 10, height: int = BOLD_HEIGHT,
				thick: int = 2, side: str = ""):
	"""Zahl aus Balken, in der Mitte oder mit side "left"/"right" in der Mitte einer Seite. Die Eins an der Hunderterstelle ist schmal."""
	gap = 2
	low = text[-2:]
	total = len(low) * (width + gap) - gap + (thick + gap if len(text) > 2 else 0)
	if text == "1":
		total = thick
	x = ((SIZE // 2 if side else SIZE) - total) // 2
	if side == "right":
		x = SIZE - x - total                                # spiegelbildlich zur linken Seite
	if len(text) > 2:
		draw_big_digit(pixels, x, thick, thick, 1, color, y, height)
		x += thick + gap
	if text == "1":
		draw_big_digit(pixels, x, thick, thick, 1, color, y, height)
		return
	for i, char in enumerate(low):
		shift = round(width * 0.3) if char == "1" and i == 0 and len(low) == 2 else 0    # wie bei der Shot Clock
		draw_big_digit(pixels, x + i * (width + gap) - shift, width, thick, int(char), color, y, height)


def match_picture(name: str, goals: int | None, penalty: int | None, seconds: float = 0, speed: int = DEFAULT_SPEED,
				  size: str = DEFAULT_PENALTY_SIZE, penalty2: int | None = None, pair: bool = False,
				  color2: tuple = YELLOW) -> dict:
	"""Ohne Strafzeit: Name oben, Tore unten. Mit Strafzeit: Tore oben, Strafzeit darunter.
	pair: Es gab zwei Strafzeiten. Größe S zeigt sie nebeneinander, jede behält Platz und Farbe, auch wenn die andere
	abgelaufen ist. In M und L passt nur eine, dann die kürzere."""
	pixels = {}
	running = [(p, color, side) for p, color, side in ((penalty, RED, "left"), (penalty2, color2, "right")) if p is not None]
	if not running:
		draw_name(pixels, name, seconds, speed)
	if goals is not None:
		draw_number(pixels, TOP_Y if running else BOTTOM_Y, f"{goals:02d}", GREEN)
	width, height, thick = PENALTY_SIZES[size]
	y = SIZE // 2 + (SIZE // 2 - height) // 2               # in der Mitte der unteren Hälfte
	if size != "S":
		running = sorted(running, key=lambda r: r[0])[:1]
	for value, color, side in running:
		draw_number(pixels, y, str(value), color, width, height, thick, side if pair and size == "S" else "")
	return pixels


def team_name(text: str) -> str:
	name = " ".join(text.upper().split())
	if not name or any(c not in BOLD for c in name):
		raise argparse.ArgumentTypeError("nur A-Z, 0-9 und Leerzeichen, keine Umlaute")
	return name


def number(low: int, high: int):
	def check(text: str) -> int:
		if not text.isascii() or not text.isdigit() or not low <= int(text) <= high:
			raise argparse.ArgumentTypeError(f"bitte eine Zahl von {low} bis {high}")
		return int(text)
	return check


def run_match(show, name: str, goals: int | None, penalties: list, speed: int, size: str, color2: tuple):
	"""Läuft bis Strg+C. Mit Strafzeiten im Wechsel: 5 s Name und Tore, dann zählen die Strafzeiten bis 0."""
	start, last = time.monotonic(), None
	frame = 0
	while True:
		seconds = time.monotonic() - start
		rest = [None, None]
		if penalties:
			passed = int(seconds % (PENALTY_WAIT_SEC + max(penalties) + 1)) - PENALTY_WAIT_SEC      # die 0 bleibt 1 s stehen
			for i, penalty in enumerate(penalties):
				if 0 <= passed <= penalty:
					rest[i] = penalty - passed
		visible = [r is not None for r in rest]
		if visible != last:
			print("Tore und Strafzeit: " + ", ".join(f"{r} s" for r in rest if r is not None) if any(visible)
				  else "Name und Tore", flush=True)
		last = visible
		show(match_picture(name, goals, rest[0], seconds, speed, size, rest[1], len(penalties) == 2, color2))
		frame = max(frame + 1, int((time.monotonic() - start) * TEAM_FPS))      # zu langsam: Bilder auslassen
		time.sleep(max(0.0, start + frame / TEAM_FPS - time.monotonic()))


def as_text(pixels: dict) -> str:
	names = {RED: "R", GREEN: "G", BLUE: "B", YELLOW: "Y", WHITE: "W"}
	# je LED zwei Zeichen: im Terminal ist ein Zeichen etwa halb so breit wie hoch
	return "\n".join("".join(names.get(pixels.get((x, y)), ".") * 2 for x in range(SIZE)) for y in range(SIZE))


EXAMPLES = (("KSVH1", 3, 0, 0), ("KSVH1", 4, 75, 0), ("BKV2", 12, 90, 31), ("ACC", 99, 120, 118), ("WSV", 0, 0, 9))


def main():
	parser = argparse.ArgumentParser(description="Kontrollbild und Probe-Anzeige für das 32x32-Panel")
	parser.add_argument("--text", "--Text", action="store_true", help="Bilder als Text hier im Terminal ausgeben, ohne Panel")
	parser.add_argument("--shotclock", action="store_true", help=f"nur Countdown von {SHOT_SEC} s zeigen")
	parser.add_argument("--team", "--Team", "--TEAM", type=team_name, nargs="+", metavar="NAME",
						help="Teamname oben, auch mehrere Wörter, ab 5 Zeichen als Laufschrift")
	parser.add_argument("--tor", "--Tor", "--TOR", type=number(0, 99), metavar="ZAHL", help="Tore, 0 bis 99")
	parser.add_argument("--penalty", "--Penalty", "--PENALTY", type=number(1, 120), nargs="*", metavar="SEK",
						help="eine oder zwei Strafzeiten, 1 bis 120 s (Standard 120); Größe S zeigt beide, M und L die kürzere")
	parser.add_argument("--penalty2_farbe", "--Penalty2_farbe", type=str.lower, choices=tuple(PENALTY2_COLORS), default="gelb",
						help="Farbe der zweiten Strafzeit (Standard gelb)")
	parser.add_argument("--penalty_size", "--Penalty_size", "--penalty_sice", "--Penalty_sice", type=str.upper,
						choices=tuple(PENALTY_SIZES), help="Größe der Strafzeit: S = 50 %% (Standard), M = 70 %%, L = 100 %% der Tore")
	parser.add_argument("--speed", "--Speed", type=number(1, 200), default=DEFAULT_SPEED, metavar="PROZENT",
						help=f"Tempo der Laufschrift, 1 bis 200 %% (Standard {DEFAULT_SPEED})")
	parser.add_argument("--oft", action="store_true",
						help="Shot Clock: jedes Bild zehnmal je Sekunde senden statt einmal (Störungen dauern dann höchstens 0,1 s)")
	parser.add_argument("--drehen", type=int, default=0, choices=(0, 90, 180, 270), help="Bild im Uhrzeigersinn drehen")
	parser.add_argument("--helligkeit", type=int, default=LEVEL, help=f"1 bis 255 (Standard {LEVEL})")
	args = parser.parse_args()
	if args.team:                                           # mit und ohne Anführungszeichen
		args.team = " ".join(args.team)
	if args.penalty == [] or args.penalty_size and args.penalty is None:    # ohne Zahl: 120 s
		args.penalty = [120]
	penalties = args.penalty or []
	if len(penalties) > 2:
		parser.error("--penalty: höchstens zwei Strafzeiten")
	size, color2 = args.penalty_size or DEFAULT_PENALTY_SIZE, PENALTY2_COLORS[args.penalty2_farbe]
	match = args.team is not None or args.tor is not None or bool(penalties)
	if match and args.shotclock:
		parser.error("--shotclock bitte ohne --team, --tor und --penalty aufrufen")
	if args.text:
		if match:
			pictures = [match_picture(args.team or "", args.tor, None, s, args.speed) for s in (0, 1, 2)]
			if penalties:
				pictures.append(match_picture(args.team or "", args.tor, penalties[0], size=size,
											  penalty2=penalties[1] if len(penalties) == 2 else None,
											  pair=len(penalties) == 2, color2=color2))
		elif args.shotclock:
			pictures = [shot_clock_picture(s) for s in range(SHOT_SEC, -1, -1)]
		else:
			pictures = [check_picture(), *(team_picture(*e) for e in EXAMPLES)]
		for pixels in pictures:
			print(as_text(pixels), "\n")
		return
	level = max(1, min(255, args.helligkeit))
	strip = open_strip()

	index = {(x, y): chain_index(*turned(x, y, args.drehen)) for x in range(SIZE) for y in range(SIZE)}
	shown = {}

	def show(pixels: dict):
		for p in shown.keys() - pixels.keys():
			strip.setPixelColorRGB(index[p], 0, 0, 0)
		for p, (r, g, b) in pixels.items():
			if shown.get(p) != (r, g, b):               # nur Änderungen: der Pi Zero ist langsam
				strip.setPixelColorRGB(index[p], r * level, g * level, b * level)
		shown.clear()
		shown.update(pixels)
		strip.show()

	def stop(*_):
		raise KeyboardInterrupt

	for sig in (signal.SIGTERM, signal.SIGHUP):     # auch wenn die ssh-Verbindung abbricht: LEDs aus
		signal.signal(sig, stop)
	try:
		if match:
			run_match(show, args.team or "", args.tor, penalties, args.speed, size, color2)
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
