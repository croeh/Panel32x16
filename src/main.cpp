#include <cstdio>
#include "pico/stdlib.h"
#include "hardware/pio.h"
#include "ws2812.pio.h"
#include "config.hpp"
#include "matrix.hpp"
#include "w5500_udp.hpp"
#include "protocol.hpp"
#include "siebenSeg.hpp"

// Schreibt einen einzelnen GRB-Farbwert an die Onboard-WS2812 über PIO
static inline void setOnboardWs2812(PIO pio, uint sm, uint8_t r, uint8_t g, uint8_t b) {
    uint32_t grb = (static_cast<uint32_t>(g) << 24) |
                   (static_cast<uint32_t>(r) << 16) |
                   (static_cast<uint32_t>(b) << 8);
    pio_sm_put_blocking(pio, sm, grb);
    sleep_us(80);
}

int main() {
    stdio_init_all();
    sleep_ms(1000);
    printf("Starte RP2350 Scoreboard...\n");

    // 1. LED-Matrix via PIO0 / State Machine 0 initialisieren
    LedMatrix matrix(pio0, 0, Config::LED_DATA_PIN);
    matrix.init();

    // 2. Seven Segment Display - Initialisierung und Helligkeitslevel setzen
    initSevenSegment();
    
    // Helligkeitsniveau für die SiebenSegment-Anzeige definieren (9 = 100%)
    setBrightLevel(9);
    
    // Global pointer setzen für weitere Integrationen
    global_matrix_ptr = &matrix;
    
    // Run Startup Test - Test durchläuft alle Segmente nacheinander
    runStartupTest();
    printf("Starup Test abgeschlossen\n");

    // 3. Onboard WS2812B via PIO1 / State Machine 0 initialisieren
    PIO BLINK_PIO = pio1;
    constexpr uint BLINK_SM = 0;
    uint blink_offset = pio_add_program(BLINK_PIO, &ws2812_program);
    ws2812_program_init(BLINK_PIO, BLINK_SM, blink_offset, Config::ONBOARD_LED_PIN, 800000.0f);

    bool led_state = true;
    setOnboardWs2812(BLINK_PIO, BLINK_SM, 0, 30, 0);
    uint32_t last_blink_ms = to_ms_since_boot(get_absolute_time());

    // 4. W5500 Ethernet / UDP-Broadcast starten (Blink-Schleife läuft parallel weiter)
    W5500Udp udp;
    while (!udp.init()) {
        printf("W5500 Init fehlgeschlagen, neuer Versuch...\n");
        uint32_t retry_start = to_ms_since_boot(get_absolute_time());
        while (to_ms_since_boot(get_absolute_time()) - retry_start < 500) {
            uint32_t now = to_ms_since_boot(get_absolute_time());
            if (now - last_blink_ms >= Config::LED_BLINK_INTERVAL_MS) {
                last_blink_ms = now;
                led_state = !led_state;
                setOnboardWs2812(BLINK_PIO, BLINK_SM, led_state ? 30 : 0, 0, 0);
            }
            tight_loop_contents();
        }
    }
    printf("W5500 bereit auf UDP Port %u\n", Config::UDP_LISTEN_PORT);

    uint8_t rx_buffer[256];
    
    // Scoreboard State für aktuellen Zustand
    ScoreboardState current_state{};
    // Buffer für Seven Segment Daten aus Protokoll (10 Bytes)
    unsigned long board_data[10] = {0}; 

    while (true) {
        // --- Blink-Schleife im Sekundentakt ---
        uint32_t now_ms = to_ms_since_boot(get_absolute_time());
        if (now_ms - last_blink_ms >= Config::LED_BLINK_INTERVAL_MS) {
            last_blink_ms = now_ms;
            led_state = !led_state;
            setOnboardWs2812(BLINK_PIO, BLINK_SM, 0, led_state ? 30 : 0, 0);
            printf("Heartbeat - LED: %s\n", led_state ? "AN" : "AUS");
        }

        // --- UDP-Telegramme abholen & verarbeiten ---
        size_t len = udp.receivePacket(rx_buffer, sizeof(rx_buffer));
        if (len > 0) {
            ScoreboardState new_state{};
            if (ProtocolParser::parse(rx_buffer, len, new_state)) {
                current_state = new_state;
                
                // --- Render Score Board auf Matrix ---
                matrix.renderScoreboard(current_state);
                
                printf("OK: %02u:%02u | Tore %u:%u | HZ=%d | TO=%d\n",
                       current_state.minutes, current_state.seconds,
                       current_state.score_left, current_state.score_right,
                       current_state.second_half ? 2 : 1,
                       current_state.timeout ? 1 : 0);

                // --- Seven Segment Display Update aus Protokoll ---
                // Die aktuellen Sekunden werden in board_data extrahiert und angezeigt
                uint8_t sec_ones = current_state.seconds % 10;
                uint8_t sec_tens = (current_state.seconds / 10) % 10;
                
                // Render der aktuellen Sekunden-Zahl am Seven Segment Display
                displayDigit(sec_tens * 10 + sec_ones);
            } else {
                printf("Ungueltiges Telegramm verworfen (Len=%zu)\n", len);
            }
        }

        tight_loop_contents();
    }
}
