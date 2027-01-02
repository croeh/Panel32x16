#pragma once
#include <cstdint>
#include "pico/stdlib.h"

namespace Config {
	// --- 32x32-Panels (vier 16x16-Felder), je ein eigener GPIO (pio2, sm 0..3) ---
	// Alle Picos haben dieselbe Firmware: große Anzeigetafel (7-Segment + Teams) und zwei einzelne Shot Clocks.
	constexpr uint8_t  PANEL_SIZE      = 32;
	constexpr uint16_t PANEL_LEDS      = PANEL_SIZE * PANEL_SIZE;
	constexpr uint     NUM_PANELS      = 4;
	constexpr uint     PANEL_PINS[NUM_PANELS] = {4, 5, 6, 7};    // Team links, Team rechts, Shot Clock links, rechts
	constexpr uint32_t PANEL_FRAME_MS  = 50;     // ein Bild alle 50 ms (Senden dauert 31 ms)
	constexpr uint8_t  NAME_CHARS_MAX        = 30;     // längster Teamname
	// Laufschrift in 1/100 Pixel je Sekunde: bis 6 Zeichen 4 Pixel/s (am Panel ausgesucht), jedes weitere Zeichen etwas
	// schneller, höchstens 10 Pixel/s. Das Telegramm kann das Tempo in Prozent verändern.
	constexpr uint32_t NAME_PACE_BASE  = 400;
	constexpr uint32_t NAME_PACE_CHAR  = 40;
	constexpr uint32_t NAME_PACE_MAX   = 1000;
	constexpr uint8_t  NAME_PACE_CHARS = 6;
	constexpr uint32_t PENALTY_ZERO_MS = 3000;   // so lange bleibt die 0 einer abgelaufenen Strafzeit stehen

	// --- Bisheriges 32x16-Panel: abgeschaltet, Code bleibt erhalten (true = wieder ansteuern) ---
	constexpr bool     OLD_MATRIX_ENABLED  = false;
	constexpr uint16_t MATRIX_WIDTH        = 32;
	constexpr uint16_t MATRIX_HEIGHT       = 16;
	constexpr uint16_t NUM_LEDS            = MATRIX_WIDTH * MATRIX_HEIGHT; // 512 LEDs
	constexpr bool     SERPENTINE_WIRING   = true; // true = Zickzack, false = zeilenweise identisch
	constexpr uint     LED_DATA_PIN        = 2;    // 32x16 LED-Matrix (pio0, sm 0)

	// --- 7-Segment WS2812B Geometrie & Pin ---
	constexpr uint     SIEBEN_SEG_DATA_PIN        = 3; // Eigener WS2812B-GPIO für 7-Segment (pio1, sm 1)
	constexpr uint8_t  SIEBEN_SEG_NUM_SEGMENTS    = 7;
	constexpr uint8_t  SIEBEN_SEG_LEDS_PER_SEGMENT = 8;
	constexpr uint16_t SIEBEN_SEG_NUM_LEDS        = SIEBEN_SEG_NUM_SEGMENTS * SIEBEN_SEG_LEDS_PER_SEGMENT; // 56 LEDs

	// Verdrahtung der 7-Segment-Anzeige: eine Kette, Segment für Segment a, b, c, d, e, f, g (je 8 LEDs).
	// Die Kette läuft im Uhrzeigersinn um die Ziffer, g liegt in der Mitte:
	//
	//          a  ->                 a: oben,          links  -> rechts
	//      f ^      | b              b: rechts oben,   oben   -> unten
	//        |  g   v                c: rechts unten,  oben   -> unten
	//      e ^      | c              d: unten,         rechts -> links
	//        |      v                e: links unten,   unten  -> oben
	//          <-  d                 f: links oben,    unten  -> oben
	//                                g: Mitte (waagerecht, Richtung spielt für Zeilen keine Rolle)
	//
	// Zeilen von oben: a = 0, f/b = 1..8, g = 9, e/c = 10..17, d = 18  -> 19 Zeilen.
	// Je Segment: Zeile der ersten LED in der Kette und Schritt je LED (0 = waagerecht, +1 = abwärts, -1 = aufwärts).
	constexpr uint8_t SIEBEN_SEG_ROWS = 2 * SIEBEN_SEG_LEDS_PER_SEGMENT + 3;
	constexpr uint8_t SIEBEN_SEG_FIRST_ROW[SIEBEN_SEG_NUM_SEGMENTS] = {0, 1, 10, 18, 17, 8, 9};
	constexpr int8_t  SIEBEN_SEG_ROW_STEP[SIEBEN_SEG_NUM_SEGMENTS]  = {0, 1, 1, 0, -1, -1, 0};

	// Animation beim Farbwechsel (Timeout): Startwerte, über USB änderbar bis zum Neustart ("7Sanimation 1 500 1").
	// Programm 1: zu Rot springen die Zeilen von unten nach oben um, zurück zu Grün von oben nach unten.
	constexpr bool     SIEBEN_SEG_ANIM_ACTIVE  = true;   // false = Farbe springt sofort um
	constexpr uint8_t  SIEBEN_SEG_ANIM_PROGRAM = 1;
	constexpr uint16_t SIEBEN_SEG_ANIM_MS      = 500;    // Dauer eines vollständigen Wechsels
	constexpr uint16_t SIEBEN_SEG_ANIM_MS_MIN  = 100;
	constexpr uint16_t SIEBEN_SEG_ANIM_MS_MAX  = 5000;   // langsam: gut zum Prüfen der Verdrahtung

	// --- Allgemeine Anzeige- & Startparameter ---
	constexpr uint8_t  BRIGHTNESS                = 80;   // Matrix-Helligkeit bei Stufe 9 (0..255), schonend für Netzteil & Augen
	// Helligkeitsstufe 0..9 (UDP LED_bright) -> Prozent; gilt für Matrix und 7-Segment
	constexpr uint8_t  BRIGHTNESS_PERCENT_LUT[10] = {10, 20, 33, 44, 55, 66, 77, 88, 90, 100};
	constexpr uint8_t  DEFAULT_BRIGHT_LEVEL      = 4;    // Stufe nach dem Einschalten (bis das erste Telegramm kommt)
	constexpr uint32_t STARTUP_TEST_DURATION_MS  = 3000; // exakt 3 Sekunden

	// --- Seitenwechsel: Tore blinken, damit er auch bei Gleichstand zu sehen ist ---
	constexpr uint32_t SIDE_BLINK_HALF_MS = 300;  // so lange dunkel bzw. hell (Telegramme kommen alle 100 ms)
	constexpr uint8_t  SIDE_BLINK_COUNT   = 3;    // so oft

	// --- Onboard LED (Heartbeat) ---
	constexpr uint     ONBOARD_LED_PIN         = 25;
	constexpr uint32_t LED_BLINK_INTERVAL_MS = 1000; // alle 1000 ms (1 Sekunde)
	constexpr uint8_t  ONBOARD_LED_VALUE     = 6;    // Helligkeit 0..255 (6 = 20 % des früheren Werts 30)

	// --- W5500 SPI Pins (RP2350-MINI(ETH) fest verdrahtet) ---
	constexpr uint W5500_PIN_MISO = 16;
	constexpr uint W5500_PIN_CS   = 17;
	constexpr uint W5500_PIN_SCK  = 18;
	constexpr uint W5500_PIN_MOSI = 19;
	constexpr uint W5500_PIN_RST  = 20;
	constexpr uint W5500_PIN_INT  = 21;

	// --- Netzwerk / UDP Broadcast ---
	constexpr uint16_t UDP_LISTEN_PORT = 5005;
	constexpr uint32_t UDP_TIMEOUT_MS  = 5000; // ohne gültiges Telegramm: Matrix + 7-Segment aus (Herzschlag-LED bleibt)
	// Drei Picos mit gleicher Firmware im selben Netz: Die MAC-Adresse bekommt ihre letzten drei Byte aus der Seriennummer
	// des Chips. Die IP-Adresse wird nur zum Anpingen gebraucht (die Telegramme kommen per Broadcast); Brücken nach GND:
	// keine = .51, ID_PIN_1 = .52, ID_PIN_2 = .53, beide = .54
	constexpr uint8_t  MAC_ADDR[6]     = {0x02, 0x23, 0x50, 0x00, 0x01, 0x01};
	constexpr uint8_t  LOCAL_IP[4]     = {192, 168, 1, 51};
	constexpr uint     ID_PIN_1        = 8;
	constexpr uint     ID_PIN_2        = 9;
	constexpr uint8_t  SUBNET_MASK[4]  = {255, 255, 255, 0};
	constexpr uint8_t  GATEWAY_IP[4]   = {192, 168, 1, 1};
}