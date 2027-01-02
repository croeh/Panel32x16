#!/usr/bin/env python3
"""
telegramm_test.py - sendet Test-Telegramme an die Picos, ohne Bedienpult. Läuft auf dem Pi und am Mac.

Das Bedienpult darf dabei nicht senden (Schalter aus), sonst wechseln sich beide Anzeigen ab.

    python3 telegramm_test.py --team1 KSVH1 --team2 Buxtehuder Kanu Verein --tore 7 12 --penalty1 30 15 --penalty2 20
    python3 telegramm_test.py --team1 KSVH1 --penalty1 30 15 --eine       # nur die kürzere Strafzeit, dafür größer
    python3 telegramm_test.py --team1 Buxtehuder Kanu Verein --tempo 150  # Laufschrift schneller

Ablauf, bis Strg+C: 8 s Namen und Tore, dann laufen die Strafzeiten ab, 8 s später beginnt es von vorn.
Die Shot Clock zählt dazu von 60 bis 0. Am Ende werden die Panels dunkel.
"""

import argparse
import time

from scoreboard_udp import DEFAULT_HOST, ScoreboardUdpSender, Snapshot, panel_name, set_led_bright

WAIT_SEC = 8


def number(low: int, high: int):
	def check(text: str) -> int:
		if not text.isascii() or not text.isdigit() or not low <= int(text) <= high:
			raise argparse.ArgumentTypeError(f"bitte eine Zahl von {low} bis {high}")
		return int(text)
	return check


def snapshot(args, seconds: float) -> Snapshot:
	"""Spielstand nach seconds Testzeit."""
	pen1, pen2 = [(args.penalty1 + [0, 0])[:2], (args.penalty2 + [0, 0])[:2]]
	passed = seconds % (2 * WAIT_SEC + max(pen1 + pen2)) - WAIT_SEC
	rest = [max(0, p - int(passed)) if passed >= 0 else 0 for p in pen1 + pen2]
	clock = 600 - int(seconds) % 600
	return Snapshot(
		minutes=clock // 60, seconds=clock % 60, goals1=args.tore[0], goals2=args.tore[1], second_half=args.tausch,
		name1=args.team1, name2=args.team2, shot_clock=60 - int(seconds) % 61, shot_running=True,
		penalty1_1=rest[0], penalty1_2=rest[1], penalty2_1=rest[2], penalty2_2=rest[3],
		penalty_slots=1 if args.eine else 2, name_tempo=args.tempo)


def parse(argv=None):
	parser = argparse.ArgumentParser(description="Test-Telegramme an die Picos senden")
	parser.add_argument("--team1", nargs="+", default=["KSVH1"], metavar="NAME", help="Team 1, auch mehrere Wörter")
	parser.add_argument("--team2", nargs="+", default=["HIPPO1"], metavar="NAME")
	parser.add_argument("--tore", nargs=2, type=number(0, 99), default=[7, 12], metavar=("TEAM1", "TEAM2"))
	parser.add_argument("--penalty1", nargs="+", type=number(1, 120), default=[], metavar="SEK", help="eine oder zwei Strafzeiten")
	parser.add_argument("--penalty2", nargs="+", type=number(1, 120), default=[], metavar="SEK")
	parser.add_argument("--eine", action="store_true", help="nur die kürzere Strafzeit zeigen, dafür größer")
	parser.add_argument("--tempo", type=number(10, 199), default=100, help="Laufschrift in Prozent (Standard 100)")
	parser.add_argument("--tausch", action="store_true", help="Seiten getauscht")
	parser.add_argument("--helligkeit", type=number(0, 9), default=4, help="0 bis 9 (Standard 4)")
	parser.add_argument("--ziel", default=DEFAULT_HOST, help=f"Adresse (Standard {DEFAULT_HOST} = alle Picos)")
	args = parser.parse_args(argv)
	if len(args.penalty1) > 2 or len(args.penalty2) > 2:
		parser.error("höchstens zwei Strafzeiten je Team")
	args.team1, args.team2 = " ".join(args.team1), " ".join(args.team2)
	return args


def main():
	args = parse()
	set_led_bright(args.helligkeit, log=None)
	start = time.monotonic()
	sender = ScoreboardUdpSender(lambda: snapshot(args, time.monotonic() - start), host=args.ziel)
	print(f"Sende an {args.ziel}: {panel_name(args.team1)} {args.tore[0]}:{args.tore[1]} {panel_name(args.team2)}"
		  "  (Ende mit Strg+C)")
	sender.start()
	try:
		while True:
			time.sleep(1)
	except KeyboardInterrupt:
		print()
	finally:
		sender.stop_and_blank()


if __name__ == "__main__":
	main()
