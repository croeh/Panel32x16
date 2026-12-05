#pragma once

#include <stdint.h>

// Function prototypes for public interface
void initSevenSegment();
void setBrightLevel(uint8_t level);
uint8_t getBrightLevel();
void displayDigit(uint8_t digit);
void displaySegmentsByName(const char* segments);
void clearDisplay();
void runStartupTest();
void sevenSegmentFromScoreboard(unsigned char* data_ptr, size_t len);
