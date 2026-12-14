import time
from gpiozero import RotaryEncoder, Button

# GPIO-Pins definieren (Broadcom / BCM Nummerierung)
# CLK an GPIO 15, DT an GPIO 14
# a/b getauscht (14, 15), damit Rechtsdrehen hochzählt
encoder = RotaryEncoder(14, 15, bounce_time=0.005)

# Taster (SW) an GPIO 13
switch = Button(13)

#Pinbelegung ( 5 PINig,  Artikelnummer: EN2424-6T20 BOURNS)

	#Pin 	Bezeichnung 	Funktion 	Typische Verbindung
	#1 	Out A		Signal Kanal A 	Digitaler Eingangspin mit Pull-up
	#2 	GND 		Masse		GND-Platine
	#3 	Out B 		Signal Kanal B 	Digitaler Eingangspin mit Pull-up
	#S1 	Schalter 	Tastkontakt 		Digitaler Eingangspin mit Pull-up
	#S2 	GND 		Masse des Schalters 	GND-Platine

	# S1 |O	 O| Pin1
	#    |	 O| GND
	# S2 |O  O| Pin3



# Wertebereich definieren (analog zum Pico-Beispiel)
MIN_VAL = 0
MAX_VAL = 100
current_value = 0

print("Programm gestartet. Drehe den Encoder...")

try:
	while True:
		# encoder.steps zählt interne Schritte (kann positiv/negativ sein)
		# Wenn Schritte registriert wurden, rechnen wir sie um und setzen den Zähler zurück
		if encoder.steps != 0:
			current_value += encoder.steps
			encoder.steps = 0  # Internen Zähler zurücksetzen
			# Wertebereich begrenzen (0 bis 100)
			current_value = max(MIN_VAL, min(current_value, MAX_VAL))
			print(f"Aktueller Wert: {current_value}")
		# Prüfen, ob der Knopf gedrückt wurde
		if switch.is_pressed:
			print("Taster gedrückt!")
			# Kurze Pause, um mehrfaches Auslösen beim Gedrückthalten zu verhindern
			time.sleep(0.3)
		time.sleep(0.05)

except KeyboardInterrupt:
	print("\nProgramm beendet.")
