#pragma once
#include <cstdint>
#include "pico/stdlib.h"

namespace Config {
	// --- Matrix Geometrie & WS2812B ---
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

	// --- Allgemeine Anzeige- & Startparameter ---
	constexpr uint8_t  BRIGHTNESS                = 80;   // Matrix-Helligkeit bei Stufe 9 (0..255), schonend für Netzteil & Augen
	// Helligkeitsstufe 0..9 (UDP LED_bright) -> Prozent; gilt für Matrix und 7-Segment
	constexpr uint8_t  BRIGHTNESS_PERCENT_LUT[10] = {10, 20, 33, 44, 55, 66, 77, 88, 90, 100};
	constexpr uint8_t  DEFAULT_BRIGHT_LEVEL      = 4;    // Stufe nach dem Einschalten (bis das erste Telegramm kommt)
	constexpr uint32_t STARTUP_TEST_DURATION_MS  = 3000; // exakt 3 Sekunden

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
	constexpr uint8_t  MAC_ADDR[6]     = {0x02, 0x23, 0x50, 0x00, 0x01, 0x01};
	constexpr uint8_t  LOCAL_IP[4]     = {192, 168, 1, 51};
	constexpr uint8_t  SUBNET_MASK[4]  = {255, 255, 255, 0};
	constexpr uint8_t  GATEWAY_IP[4]   = {192, 168, 1, 1};
}