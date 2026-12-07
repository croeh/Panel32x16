#pragma once

#include <stdint.h>
#include <cstring>
#include "hardware/pio.h"
#include "config.hpp"
#include "siebenSeg.hpp"
#include "protocol.hpp"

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
    uint8_t getBrightness() const;
    uint32_t packGrb(RGB color) const;
    uint16_t xyToIndex(uint8_t x, uint8_t y) const;
    void setPixel(uint8_t x, uint8_t y, RGB color);
    void setPixelByIndex(uint16_t index, RGB color);
    void show();
    void runStartupTest();
    void draw7SegDigit(uint8_t x, uint8_t y, uint8_t digit, RGB color);
    void drawColon(uint8_t x, uint8_t y, RGB color);
    void renderScoreboard(const ScoreboardState& state);

private:
    PIO pio_;
    uint sm_;
    uint pin_;
    uint8_t brightness_ = 9;
    uint8_t framebuffer_[Config::NUM_LEDS];
};

extern LedMatrix* global_matrix_ptr;
extern uint8_t current_brightness_level;
