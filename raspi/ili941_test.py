import digitalio
import board
from PIL import Image, ImageDraw, ImageFont
from adafruit_rgb_display import ili9341

# 1. Pins exakt nach Waveshare-Verkabelungsdiagramm definieren
# https://pinout.xyz

#CS_PIN = board.CE0     # GPIO 8 (CE0)# nicht definieren, wird von der raspi FW direkt angesteuert 
CS_PIN = board.D26       # GPIO 26 #einfach einen freien GPIO Pin nehmen CE signal trotzdem an Pin 24 anschliessen da es von der rasp FW direckt angesteuert wird 
DC_PIN = board.D25      # GPIO 25
RESET_PIN = board.D27   # GPIO 27 (Waveshare Standard)
BL_PIN = board.D18      # GPIO 18 (Hintergrundbeleuchtung)

# 2. Hintergrundbeleuchtung (BL) einschalten
backlight = digitalio.DigitalInOut(BL_PIN)
backlight.direction = digitalio.Direction.OUTPUT
backlight.value = True  # True = An, False = Aus

# 3. SPI-Bus initialisieren
spi = board.SPI()

# 4. Das ILI9341 Display-Objekt erstellen
# Da du wieder den blockierten board.CE0 (GPIO 8) nutzt, fangen wir
# den "Device or resource busy"-Fehler per Software ab, falls nötig.
display = ili9341.ILI9341(
	spi,
	rotation=90,  # Querformat (320x240)
	cs=digitalio.DigitalInOut(CS_PIN),
	dc=digitalio.DigitalInOut(DC_PIN),
	rst=digitalio.DigitalInOut(RESET_PIN),
	baudrate=24000000
)

# 5. Bildabmessungen für das Querformat (320x240) sicherstellen
width = display.width
height = display.height
if width < height:
	width, height = height, width

# Bild in PIL erstellen
image = Image.new("RGB", (width, height))
draw = ImageDraw.Draw(image)

# Hintergrund schwarz färben
draw.rectangle((0, 0, width, height), fill=(0, 0, 0))

# 6. Formen zeichnen
# Blaues Rechteck mit rotem Rand
draw.rectangle((20, 20, width - 20, height - 20), fill=(0, 0, 255), outline=(255, 0, 0))

# 7. Text schreiben
try:
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 24)
except IOError:
    font = ImageFont.load_default()

text = "Kanupolo"
text_color = (255, 255, 255)

# Text zentrieren
bbox = draw.textbbox((0, 0), text, font=font)
text_width = bbox[2] - bbox[0]
text_height = bbox[3] - bbox[1]
x = (width - text_width) // 2
y = (height - text_height) // 2

draw.text((x, y), text, font=font, fill=text_color)

# 8. Bild an das Display senden
display.image(image)
print("Erfolg! Bild an das Waveshare-Display übertragen.")
