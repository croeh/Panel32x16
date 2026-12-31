#!/usr/bin/env python3
"""
qr.py - kleine QR-Codes ohne Zusatzpakete, für die Einladung ins Zuschauer-WLAN (webanzeige.py).

Umfang: Byte-Modus, Fehlerkorrektur L, Version 1 bis 5 (höchstens 106 Bytes). Das reicht für einen WLAN-Namen
mit 32 Zeichen. Aufbau nach ISO/IEC 18004.
"""

from functools import lru_cache

DATA_WORDS = (19, 34, 55, 80, 108)      # Datenwörter je Version (Fehlerkorrektur L, ein Block)
ECC_WORDS = (7, 10, 15, 20, 26)
MASKS = (
	lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0,
	lambda x, y: x % 3 == 0, lambda x, y: (x + y) % 3 == 0,
	lambda x, y: (x // 3 + y // 2) % 2 == 0, lambda x, y: x * y % 2 + x * y % 3 == 0,
	lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0, lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


def wifi_text(ssid: str) -> str:
	"""Inhalt für ein offenes WLAN, den Handykameras verstehen."""
	return "WIFI:T:nopass;S:" + "".join("\\" + c if c in '\\;,:"' else c for c in ssid) + ";;"


def _gf_mul(a: int, b: int) -> int:
	r = 0
	while b:
		if b & 1:
			r ^= a
		a = a << 1 ^ (0x11D if a & 0x80 else 0)
		b >>= 1
	return r


def _ecc(data: list, count: int) -> list:
	"""Reed-Solomon-Fehlerkorrektur."""
	gen, root = [0] * (count - 1) + [1], 1
	for _ in range(count):
		for i in range(count):
			gen[i] = _gf_mul(gen[i], root) ^ (gen[i + 1] if i + 1 < count else 0)
		root = _gf_mul(root, 2)
	rest = [0] * count
	for word in data:
		factor = word ^ rest[0]
		rest = [r ^ _gf_mul(g, factor) for r, g in zip(rest[1:] + [0], gen)]
	return rest


def _codewords(text: str) -> tuple:
	"""(Version, Daten- und Korrekturwörter)"""
	raw = text.encode()
	for version, size in enumerate(DATA_WORDS, 1):
		if len(raw) + 2 <= size:
			break
	else:
		raise ValueError("Text zu lang für den QR-Code")
	bits = f"0100{len(raw):08b}" + "".join(f"{b:08b}" for b in raw) + "0000"
	data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
	data += [(0xEC, 0x11)[i % 2] for i in range(size - len(data))]
	return version, data + _ecc(data, ECC_WORDS[version - 1])


def _penalty(m: list) -> int:
	"""Bewertung einer Maske: lange Linien, Blöcke und Muster, die wie Ecken aussehen, sind schlecht lesbar."""
	n, score = len(m), 0
	for rows in (m, list(zip(*m))):
		for row in rows:
			line = "".join("1" if c else "0" for c in row)
			for run in line.replace("01", "0 1").replace("10", "1 0").split():
				score += len(run) - 2 if len(run) >= 5 else 0
			score += 40 * (line.count("00001011101") + line.count("10111010000"))
	for y in range(n - 1):
		for x in range(n - 1):
			score += 3 * (m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1])
	return score + 10 * int(abs(sum(map(sum, m)) * 20 - n * n * 10) / (n * n))


@lru_cache(maxsize=4)
def matrix(text: str) -> tuple:
	"""Zeilen aus True (dunkel) und False, ohne Rand."""
	version, words = _codewords(text)
	n = 17 + 4 * version
	base = [[None] * n for _ in range(n)]
	for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):             # drei Ecken mit hellem Rand
		for y in range(max(0, cy - 4), min(n, cy + 5)):
			for x in range(max(0, cx - 4), min(n, cx + 5)):
				base[y][x] = max(abs(x - cx), abs(y - cy)) not in (2, 4)
	for i in range(8, n - 8):
		base[6][i] = base[i][6] = i % 2 == 0
	if version > 1:
		for y in range(n - 9, n - 4):
			for x in range(n - 9, n - 4):
				base[y][x] = max(abs(x - n + 7), abs(y - n + 7)) != 1

	def with_format(m, mask):
		value = rest = 0b01 << 3 | mask
		for _ in range(10):
			rest = rest << 1 ^ (rest >> 9) * 0x537
		value = (value << 10 | rest) ^ 0x5412
		for i in range(15):
			bit = bool(value >> i & 1)
			x, y = (8, i if i < 6 else i + 1) if i < 8 else (7 if i == 8 else 14 - i, 8)
			m[y][x] = bit
			x, y = (n - 1 - i, 8) if i < 8 else (8, n - 15 + i)
			m[y][x] = bit
		m[n - 8][8] = True

	with_format(base, 0)                                        # Felder belegen
	bits = "".join(f"{w:08b}" for w in words)
	cells, up = [], True
	for right in (r if r > 6 else r - 1 for r in range(n - 1, 0, -2)):   # Spalte 6 ist die Taktlinie
		for y in (range(n - 1, -1, -1) if up else range(n)):
			cells += [(x, y) for x in (right, right - 1) if base[y][x] is None]
		up = not up
	best = None
	for mask, flips in enumerate(MASKS):
		m = [row[:] for row in base]
		for i, (x, y) in enumerate(cells):
			m[y][x] = (i < len(bits) and bits[i] == "1") != flips(x, y)
		with_format(m, mask)
		score = _penalty(m)
		if best is None or score < best[0]:
			best = (score, m)
	return tuple(map(tuple, best[1]))


def svg(text: str) -> str:
	"""QR-Code als SVG mit weißem Rand (4 Felder, vorgeschrieben)."""
	m = matrix(text)
	n = len(m) + 8
	path = "".join(f"M{x + 4} {y + 4}h1v1h-1z" for y, row in enumerate(m) for x, dark in enumerate(row) if dark)
	return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges">'
			f'<path fill="#fff" d="M0 0h{n}v{n}H0z"/><path d="{path}"/></svg>')
