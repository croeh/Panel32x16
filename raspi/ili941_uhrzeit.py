import time
import gc
import board
import displayio
import fourwire
import terminalio
from adafruit_display_text import label
import adafruit_ili9341

# 1. SPI und Display initialisieren
spi = board.SPI()

#TFT_CS = board.CE0     # GPIO 8 (CE0)# nicht definieren, wird von der raspi FW direkt angesteuert 
		       # GPIO 26 #einfach einen freien GPIO Pin nehmen CE signal trotzdem an Pin 24 anschliessen da es von der ras>


TFT_CS = board.D26
TFT_DC = board.D25
TFT_RST = board.D27

displayio.release_displays()
display_bus = fourwire.FourWire(spi, command=TFT_DC, chip_select=TFT_CS, reset=TFT_RST)
display = adafruit_ili9341.ILI9341(display_bus, width=320, height=240, rotation=0)


display.auto_refresh = False  #es wird in der hauptschleife manuell refreshed

# 2. Grafik-Gruppe erstellen
splash = displayio.Group()
display.root_group = splash

# Schwarzer Hintergrund
color_bitmap = displayio.Bitmap(320, 240, 1)
color_palette = displayio.Palette(1)
color_palette[0] = 0x000000
bg_sprite = displayio.TileGrid(color_bitmap, pixel_shader=color_palette, x=0, y=0)
splash.append(bg_sprite)

# Uhrzeit-Label (Groß in der Mitte, z. B. in leuchtendem Grün)
time_label = label.Label(terminalio.FONT, text="00:00:00", color=0x00FF00, scale=4)
time_label.x = 45
time_label.y = 90
splash.append(time_label)

# Datums-Label (Darunter in Weiß)
date_label = label.Label(terminalio.FONT, text="DD.MM.YYYY", color=0xFFFFFF, scale=2)
date_label.x = 75
date_label.y = 160
splash.append(date_label)

last_sec = -1

# 3. Hauptschleife
# 3. Hauptschleife mit stabilem Monotonic-Timer
last_update = time.monotonic()

while True:
	current_monotonic = time.monotonic()
	# Exakt nach 1.0 Sekunde aktualisieren (unabhängig von Refresh-Dauer)
	if current_monotonic - last_update >= 1.0:
		last_update += 1.0  # Erhöht den Zähler exakt um 1 Sekunde (verhindert Drift)
		t = time.localtime()
		time_label.text = f"{t.tm_hour:02d}:{t.tm_min:02d}:{t.tm_sec:02d}"
		date_label.text = f"{t.tm_mday:02d}.{t.tm_mon:02d}.{t.tm_year}"
		display.refresh()
	time.sleep(0.01)
