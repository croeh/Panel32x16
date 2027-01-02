#include <cstdio>
#include "pico/stdlib.h"
#include "hardware/pio.h"
#include "ws2812.pio.h"
#include "config.hpp"
#include "matrix.hpp"
#include "panels.hpp"
#include "w5500_udp.hpp"
#include "protocol.hpp"
#include "siebenSeg.hpp"
#include "console.hpp"
#include "siebenSeg_test.hpp"   // SIEBENSEG_TEST (LOG_VERBOSE ist ohne Test immer true)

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

    // 1. Bisherige 32x16-Matrix via PIO0 / State Machine 0 (abgeschaltet, siehe config.hpp)
    static LedMatrix matrix(pio0, 0, Config::LED_DATA_PIN);
    if (Config::OLD_MATRIX_ENABLED) matrix.init();
    global_matrix_ptr = &matrix;

    // 1b. 32x32-Panels via PIO2: während des Starttests zeigt jedes seine Aufgabe (TL, TR, SL, SR)
    static Panels panels;
    panels.init(pio2);
    panels.showTest();
    panels.update(to_ms_since_boot(get_absolute_time()));

    // 2. PIO1 Programm einmal laden und für Onboard-LED (SM 0) + 7-Segment (SM 1) nutzen
    PIO pio1_block = pio1;
    constexpr uint BLINK_SM = 0;
    constexpr uint SEG_SM   = 1;
    uint pio1_offset = pio_add_program(pio1_block, &ws2812_program);

    ws2812_program_init(pio1_block, BLINK_SM, pio1_offset, Config::ONBOARD_LED_PIN, 800000.0f);

    SiebenSeg_init(pio1_block, SEG_SM, Config::SIEBEN_SEG_DATA_PIN, pio1_offset);
    SiebenSeg_setBrightLevel(Config::DEFAULT_BRIGHT_LEVEL);
    SiebenSeg_runStartupTest();
    SiebenSeg_printAnimation();
    panels.clear();
    panels.update(to_ms_since_boot(get_absolute_time()));
    printf("Startup Test abgeschlossen\n");

    bool led_state = true;
    setOnboardWs2812(pio1_block, BLINK_SM, 0, Config::ONBOARD_LED_VALUE, 0);
    uint32_t last_blink_ms = to_ms_since_boot(get_absolute_time());

    // 3. W5500 Ethernet / UDP-Broadcast starten (Blink-Schleife läuft parallel weiter)
    W5500Udp udp;
    while (!udp.init()) {
        printf("W5500 Init fehlgeschlagen, neuer Versuch...\n");
        uint32_t retry_start = to_ms_since_boot(get_absolute_time());
        while (to_ms_since_boot(get_absolute_time()) - retry_start < 500) {
            uint32_t now = to_ms_since_boot(get_absolute_time());
            if (now - last_blink_ms >= Config::LED_BLINK_INTERVAL_MS) {
                last_blink_ms = now;
                led_state = !led_state;
                setOnboardWs2812(pio1_block, BLINK_SM, led_state ? Config::ONBOARD_LED_VALUE : 0, 0, 0);
            }
            tight_loop_contents();
        }
    }
    printf("W5500 bereit auf UDP Port %u\n", Config::UDP_LISTEN_PORT);

    uint8_t rx_buffer[256];
    ScoreboardState current_state{};
    uint32_t last_frame_ms = to_ms_since_boot(get_absolute_time()); // letztes gültiges Telegramm
    bool outputs_on = false;                                         // Matrix/7-Segment zeigen gerade etwas

    while (true) {
        // --- Blink-Schleife im Sekundentakt ---
        uint32_t now_ms = to_ms_since_boot(get_absolute_time());
        if (now_ms - last_blink_ms >= Config::LED_BLINK_INTERVAL_MS) {
            last_blink_ms = now_ms;
            led_state = !led_state;
            setOnboardWs2812(pio1_block, BLINK_SM, 0, led_state ? Config::ONBOARD_LED_VALUE : 0, 0);
            if (LOG_VERBOSE()) printf("Heartbeat - LED: %s\n", led_state ? "AN" : "AUS");
        }

        Console_poll();         // Befehle über USB (7Sanimation, im Testbuild auch seg/log)
#ifdef SIEBENSEG_TEST
        SiebenSegTest_poll();   // SIEBENSEG_TEST: Testmuster zeichnen
#endif
        SiebenSeg_update();     // Farbwechsel-Animation (Timeout) weiterschalten
        panels.update(now_ms);  // 32x32-Panels: nächstes Bild (Laufschrift läuft auch zwischen den Telegrammen)

        // --- Keine gültigen Daten mehr (Pi aus/heruntergefahren, Netz weg): Anzeige aus ---
        if (outputs_on && now_ms - last_frame_ms >= Config::UDP_TIMEOUT_MS) {
            if (Config::OLD_MATRIX_ENABLED) { matrix.clear(); matrix.show(); }
            panels.clear();
            SiebenSeg_clearDisplay();
            outputs_on = false;
            printf("Seit %lu ms keine UDP-Daten - alle Anzeigen aus\n",
                   static_cast<unsigned long>(Config::UDP_TIMEOUT_MS));
        }

        // --- UDP-Telegramme abholen & verarbeiten ---
        size_t len = udp.receivePacket(rx_buffer, sizeof(rx_buffer));
        if (len > 0) {
            ScoreboardState new_state{};
            if (ProtocolParser::parse(rx_buffer, len, new_state)) {
                current_state = new_state;
                last_frame_ms = to_ms_since_boot(get_absolute_time());
                outputs_on = current_state.aktiv;  // bei aktiv=0 ist die Anzeige ohnehin aus

                // --- aktiv = 0: alle WS2812 LEDs (Matrix + 7-Segment) ausschalten ---
                static bool last_aktiv = true;
                if (current_state.aktiv != last_aktiv) {
                    last_aktiv = current_state.aktiv;
                    printf("Panel-LEDs %s (aktiv=%d vom Pi)\n", last_aktiv ? "EIN" : "AUS", last_aktiv ? 1 : 0);
                }
                if (!current_state.aktiv) {
                    if (Config::OLD_MATRIX_ENABLED) { matrix.clear(); matrix.show(); }
                    panels.clear();
                    SiebenSeg_clearDisplay();
                    continue;
                }

                // --- Helligkeit (LED_bright 0..9) für Matrix und 7-Segment übernehmen ---
                if (current_state.led_bright != matrix.getBrightLevel() ||
                    current_state.led_bright != SiebenSeg_getBrightLevel()) {
                    matrix.setBrightLevel(current_state.led_bright);
                    panels.setBrightLevel(current_state.led_bright);
                    SiebenSeg_setBrightLevel(current_state.led_bright);
                    printf("Helligkeit: Stufe %u (Matrix %u/255)\n",
                           current_state.led_bright, matrix.getBrightness());
                }

                // --- Render Score Board auf Matrix ---
                if (Config::OLD_MATRIX_ENABLED) matrix.renderScoreboard(current_state);
                panels.setState(current_state, last_frame_ms);

                // --- Seven Segment Display: nur die Einerstelle der Sekunden ---
                // Phase 1 (Vorbereitung) und 3 (Pause): "-" statt Sekunden
                uint8_t sec_ones = current_state.seconds % 10;
                // Farbe wie die Uhr auf der Matrix: grün, beim Timeout rot
                SiebenSeg_setTimeout(current_state.timeout);
                if (current_state.phase == 1 || current_state.phase == 3) {
                    SiebenSeg_displaySegmentsByName("g");
                } else {
                    SiebenSeg_displayDigit(sec_ones);
                }

                if (LOG_VERBOSE()) printf("OK: Phase %u | %02u:%02u (7Seg Einer=%u, Hell=%u) | Tore %u:%u | HZ=%d | TO=%d | Shot %d%s | %s %u/%u : %s %u/%u\n",
                       current_state.phase,
                       current_state.minutes, current_state.seconds, sec_ones, current_state.led_bright,
                       current_state.score_left, current_state.score_right,
                       current_state.second_half ? 2 : 1,
                       current_state.timeout ? 1 : 0,
                       (current_state.has_shot && !current_state.shot_off) ? current_state.shot_clock : -1, // -1 = "--"
                       current_state.shot_running ? " zaehlt" : "",
                       current_state.name1, current_state.penalty1_1, current_state.penalty1_2,
                       current_state.name2, current_state.penalty2_1, current_state.penalty2_2);
            } else {
                printf("Ungueltiges Telegramm verworfen (Len=%zu)\n", len);
            }
        }

        tight_loop_contents();
    }
}