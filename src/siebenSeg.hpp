#pragma once

#include <cstddef>
#include <cstdint>
#include "hardware/pio.h"

// Initialisiert die 7-Segment-Anzeige auf eigener PIO / State Machine / GPIO
void SiebenSeg_init(PIO pio, uint sm, uint data_pin, uint pio_program_offset);
void SiebenSeg_setBrightLevel(uint8_t level);
uint8_t SiebenSeg_getBrightLevel();
void SiebenSeg_displayDigit(uint8_t digit);
void SiebenSeg_displaySegmentsByName(const char* segments);
void SiebenSeg_clearDisplay();
void SiebenSeg_runStartupTest();
void SiebenSeg_fromScoreboard(const uint8_t* data_ptr, size_t len);


