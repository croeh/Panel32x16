#pragma once
#include <cstdint>
#include "hardware/pio.h"
#include "config.hpp"
#include "protocol.hpp"

struct RGB {
    uint8_t r;
    uint8_t g;
    uint8_t b;
};

class LedMatrix {
public:
    LedMatrix(PIO pio, uint sm, uint data_pin);

    void init();
    void clear();
    void show();

    // Einmaliger Testlauf: LED 0 bis NUM_LEDS-1 mit wechselnden Farben R -> G -> B
    void runStartupTest();

    // Rendert Uhrzeit (oben mittig) und Spielstand (unten links/rechts)
    void renderScoreboard(const ScoreboardState& state);

private:
    PIO  pio_;
    uint sm_;
    uint pin_;
    uint32_t framebuffer_[Config::NUM_LEDS]; // GRB-Format für WS2812B

    // Spaltenweise Verdrahtung ab unten rechts (x=31, y=15 -> Index 0)
    // Gerade Spalten von rechts (0, 2, 4...) laufen nach oben, ungerade nach unten
    uint16_t xyToIndex(uint8_t x, uint8_t y) const;
    void setPixel(uint8_t x, uint8_t y, RGB color);
    void setPixelByIndex(uint16_t index, RGB color);
    uint32_t packGrb(RGB color) const;

    // 7-Segment-Ziffer: 5 Spalten (x..x+4) x 7 Zeilen (y..y+6)
    // . A A A .
    // F . . . B
    // F . . . B
    // . G G G .
    // E . . . C
    // E . . . C
    // . D D D .
    void draw7SegDigit(uint8_t x, uint8_t y, uint8_t digit, RGB color);
    void drawColon(uint8_t x, uint8_t y, RGB color);

    public:
	    void setBrightness(uint8_t brightness);
	    uint8_t getBrightness() const;

    private:
	    uint8_t brightness_ = Config::BRIGHTNESS;
};