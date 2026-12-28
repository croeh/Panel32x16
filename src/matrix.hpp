#pragma once

#include <stdint.h>
#include <cstring>
#include "hardware/pio.h"
#include "config.hpp"
#include "siebenSeg.hpp"
#include "protocol.hpp"
#include "seitenwechsel.hpp"

// RGB Farbwert Struktur für Matrix-Farben
struct RGB {
  uint8_t r; // Rot
  uint8_t g; // Grün
  uint8_t b; // Blau
};

class LedMatrix {
public:
    LedMatrix(PIO pio, uint sm, uint data_pin);
    void init();
    void clear();
    void setBrightness(uint8_t brightness);
    void setBrightLevel(uint8_t level);   // Stufe 0..9 -> Anteil von Config::BRIGHTNESS
    uint8_t getBrightLevel() const;
    uint8_t getBrightness() const;
    uint32_t packGrb(RGB color) const;
    uint16_t xyToIndex(uint8_t x, uint8_t y) const;
    void setPixel(uint8_t x, uint8_t y, RGB color);
    void setPixelByIndex(uint16_t index, RGB color);
    void show();
    void runStartupTest();
    static constexpr uint8_t DIGIT_DASH = 10;   // Zeichen "-" (nur Segment G) für draw7SegDigit
    void draw7SegDigit(uint8_t x, uint8_t y, uint8_t digit, RGB color);
    void drawColon(uint8_t x, uint8_t y, RGB color);
    void renderScoreboard(const ScoreboardState& state);

private:
    PIO pio_;
    uint sm_;
    uint pin_;
    uint8_t bright_level_ = Config::DEFAULT_BRIGHT_LEVEL; // zuletzt gesetzte Stufe 0..9
    uint8_t brightness_ = static_cast<uint8_t>(           // 0..255, wirkt in packGrb()
        Config::BRIGHTNESS * Config::BRIGHTNESS_PERCENT_LUT[Config::DEFAULT_BRIGHT_LEVEL] / 100U);
    SideChangeBlink side_blink_{Config::SIDE_BLINK_HALF_MS, Config::SIDE_BLINK_COUNT};
    uint32_t framebuffer_[Config::NUM_LEDS]; // GRB in den oberen 24 Bit (packGrb) - muss 32 Bit breit sein
};

extern LedMatrix* global_matrix_ptr;
extern uint8_t current_brightness_level;
