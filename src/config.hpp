#pragma once
#include <cstdint>
#include "pico/stdlib.h"


namespace Config {
	// --- Matrix Geometrie ---
	constexpr uint16_t MATRIX_WIDTH	 = 32;
	constexpr uint16_t MATRIX_HEIGHT = 16;
	constexpr uint16_t NUM_LEDS		 = MATRIX_WIDTH * MATRIX_HEIGHT; // 512 LEDs

	// Verdrahtung: true = Zickzack (Serpentine), false = Zeilenweise identisch
	constexpr bool SERPENTINE_WIRING = true;

	// --- WS2812B PIO Pin ---
	constexpr uint LED_DATA_PIN = 2;

	// --- Helligkeit (0..255) ---
	constexpr uint8_t BRIGHTNESS = 80; // Schonend für Netzteil & Augen

	// --- Testlauf beim Start ---
	constexpr uint32_t STARTUP_TEST_DURATION_MS = 3000; // exakt 3 Sekunden

	// --- W5500 SPI Pins (RP2350-MINI(ETH) fest verdrahtet) ---
	constexpr uint W5500_PIN_MISO = 16;
	constexpr uint W5500_PIN_CS	  = 17;
	constexpr uint W5500_PIN_SCK  = 18;
	constexpr uint W5500_PIN_MOSI = 19;
	constexpr uint W5500_PIN_RST  = 20;
	constexpr uint W5500_PIN_INT  = 21;

	// --- Netzwerk / UDP Broadcast ---
	constexpr uint16_t UDP_LISTEN_PORT = 5005;
	constexpr uint8_t  MAC_ADDR[6]	   = {0x02, 0x23, 0x50, 0x00, 0x01, 0x01};
	// Eigene IP im gleichen Subnetz wie der Broadcast-Sender (für UDP-Broadcast-Empfang nötig)
	constexpr uint8_t  LOCAL_IP[4]	   = {192, 168, 1, 51};
	constexpr uint8_t  SUBNET_MASK[4]  = {255, 255, 255, 0};
	constexpr uint8_t  GATEWAY_IP[4]   = {192, 168, 1, 1};

	// --- Onboard LED (Lebenszeichen / Heartbeat) ---
    constexpr uint ONBOARD_LED_PIN = 25; // Bei Bedarf gemäß RP2350-MINI(ETH)-Pinout anpassen
    constexpr uint32_t LED_BLINK_INTERVAL_MS = 1000; // alle 1000 ms (1 Sekunde) umschalten
}