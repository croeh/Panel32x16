#pragma once

#include <stdint.h>
#include "config.hpp"
#include "siebenSeg.hpp"

// RGB Farbwert Struktur für Matrix-Farben
struct RGB {
  uint8_t r; // Rot
  uint8_t g; // Grün
  uint8_t b; // Blau
};

extern LedMatrix* global_matrix_ptr;
extern uint8_t current_brightness_level;
