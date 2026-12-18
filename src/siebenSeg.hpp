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
void SiebenSeg_setTimeout(bool timeout); // false = grün, true = rot (Timeout); wirkt beim nächsten Zeichnen
void SiebenSeg_runStartupTest();
void SiebenSeg_fromScoreboard(const uint8_t* data_ptr, size_t len);

#ifdef SIEBENSEG_TEST  // Schnittstelle für die Testfunktion (siebenSeg_test.cpp)
uint8_t SiebenSeg_currentMask();                 // zuletzt angeforderte Segmente (Bit 0..6 = a..g)
void    SiebenSeg_writeFrame(const uint32_t* grb); // alle LEDs direkt senden (GRB-Werte)
void    SiebenSeg_redraw();                      // normale Darstellung wiederherstellen
#endif


