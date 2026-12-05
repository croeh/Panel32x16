import time
import datetime
from luma.core.interface.serial import spi
from luma.core.render import canvas
from luma.lcd.device import ili9341
from PIL import ImageFont

# 1. SPI und Display initialisieren (Pins an deine Verkabelung anpassen)
# port=0, device=0 entspricht SPI0 CE0 (GPIO 8 für CS)
# DC = GPIO 6, RST = GPIO 26
serial = spi(port=0, device=0, gpio_DC=25, gpio_RST=27)
device = ili9341(serial, width=320, height=240, rotate=0)

# 2. TrueType-Schriftarten laden (Größe anpassbar)
try:
	# Große Schrift für die Uhrzeit (Fett)
	font_large = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 48)
	font_date = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
	#print(f"Schrift erfolgreich geladen! Objekt-Typ: {type(font_large)}")
except Exception as e:
	# Fallback, falls der Pfad abweichen sollte
	font_large = ImageFont.load_default()
	font_date = ImageFont.load_default()
	print("TrueType-Schrift nicht gefunden – nutze Standard-Font.")
	print(f"FEHLER beim Laden der Schrift: {e}")

#print("Native Linux-Uhr gestartet...")

# 3. Hauptschleife mit perfektem Sekunden-Sync
while True:
	# Aktuelle Systemzeit holen
	now = datetime.datetime.now()
	time_str = now.strftime("%H:%M:%S")
	date_str = now.strftime("%d.%m.%Y")
	# Auf dem Display zeichnen
	with canvas(device) as draw:
		# Hintergrund schwarz füllen
		draw.rectangle(device.bounding_box, fill="grey")
		# Uhrzeit zeichnen (Da Standard-Font klein ist, zeichnen wir ihn zentriert oder mehrfach skaliert, 
		# alternativ kann man eine ttf-Schrift wie DejaVuSans.ttf mit z.B. ImageFont.truetype() laden)
		draw.text((20, 80), time_str, fill="black", font=font_large)
		draw.text((20, 140), date_str, fill="red", font=font_date)
		draw.text((20, 200), "Hello World!", fill="blue")
	# Exakt bis zur nächsten vollen Sekunde schlafen (verhindert jeglichen Zeitdrift)
	time.sleep(1.0 - (time.time() % 1.0))
