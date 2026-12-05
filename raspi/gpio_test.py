import argparse
from signal import pause
from gpiozero import Button


def parse_args():
	parser = argparse.ArgumentParser(
		description="Liest einen GPIO-Pin als Eingang mit internem Pull-up aus."
	)
	parser.add_argument(
		"-p",
		"--pin",
		type=int,
		required=True,
		help="BCM-GPIO-Nummer (z. B. 17 für GPIO17)",
	)
	parser.add_argument(
		"--bounce-time",
		type=float,
		default=0.05,
		help="Entprellzeit in Sekunden (Standard: 0.05)",
	)
	return parser.parse_args()


def main():
	args = parse_args()
	taster = Button(args.pin, pull_up=True, bounce_time=args.bounce_time)

	print(f"Überwache GPIO{args.pin} (Pull-up aktiv, mit GND schalten). Beenden mit Strg+C.")

	taster.when_pressed = lambda: print(f"GPIO{args.pin}: LOW / gedrückt")
	taster.when_released = lambda: print(f"GPIO{args.pin}: HIGH / losgelassen")

	try:
		pause()
	except KeyboardInterrupt:
		print("\nBeendet.")
	finally:
		taster.close()


if __name__ == "__main__":
	main()
