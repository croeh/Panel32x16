#include "matrix.hpp"
#include "ws2812.pio.h"
#include "pico/stdlib.h"
#include <cstring>

// Externe Variablen für Seven Segment Integration
LedMatrix* global_matrix_ptr = nullptr;
uint8_t current_brightness_level = Config::DEFAULT_BRIGHT_LEVEL;

LedMatrix::LedMatrix(PIO pio, uint sm, uint data_pin)
	: pio_(pio), sm_(sm), pin_(data_pin) {
	std::memset(framebuffer_, 0, sizeof(framebuffer_));
}

void LedMatrix::init() {
	uint offset = pio_add_program(pio_, &ws2812_program);
	ws2812_program_init(pio_, sm_, offset, pin_, 800000.0f); // 800 kHz WS2812B
	clear();
	show();
}

void LedMatrix::clear() {
	std::memset(framebuffer_, 0, sizeof(framebuffer_));
}

void LedMatrix::setBrightness(uint8_t brightness) {
	brightness_ = brightness;
}

uint8_t LedMatrix::getBrightness() const {
	return brightness_;
}

void LedMatrix::setBrightLevel(uint8_t level) {
	if (level > 9) return;
	bright_level_ = level;
	brightness_ = static_cast<uint8_t>(
		static_cast<uint16_t>(Config::BRIGHTNESS) * Config::BRIGHTNESS_PERCENT_LUT[level] / 100U);
}

uint8_t LedMatrix::getBrightLevel() const {
	return bright_level_;
}

// Grundsatzwert: Helligkeitsberechnung für 8-Bit-Farbwert
uint32_t LedMatrix::packGrb(RGB color) const {
	uint8_t r = (static_cast<uint16_t>(color.r) * brightness_) >> 8;
	uint8_t g = (static_cast<uint16_t>(color.g) * brightness_) >> 8;
	uint8_t b = (static_cast<uint16_t>(color.b) * brightness_) >> 8;
	// WS2812B erwartet GRB in den oberen 24 Bit eines 32-Bit-Wortes
	return (static_cast<uint32_t>(g) << 24) |
		   (static_cast<uint32_t>(r) << 16) |
		   (static_cast<uint32_t>(b) << 8);
}

uint16_t LedMatrix::xyToIndex(uint8_t x, uint8_t y) const {
	if (x >= Config::MATRIX_WIDTH || y >= Config::MATRIX_HEIGHT) {
		return Config::NUM_LEDS;
	}

	// Start unten rechts: (x = 31, y = 15) -> Index 0
	// Läuft in der ersten Spalte von rechts nach oben (y: 15 -> 0)
	uint16_t col_from_right  = (Config::MATRIX_WIDTH - 1) - x;
	uint16_t row_from_bottom = (Config::MATRIX_HEIGHT - 1) - y;

	if (Config::SERPENTINE_WIRING) {
		if (col_from_right % 2 == 0) {
			// Gerade Spalten (von rechts): unten -> oben
			return col_from_right * Config::MATRIX_HEIGHT + row_from_bottom;
		} else {
			// Ungerade Spalten (von rechts): oben -> unten
			return col_from_right * Config::MATRIX_HEIGHT + ((Config::MATRIX_HEIGHT - 1) - row_from_bottom);
		}
	}

	// Alle Spalten gleichgerichtet von unten nach oben
	return col_from_right * Config::MATRIX_HEIGHT + row_from_bottom;
}

void LedMatrix::setPixel(uint8_t x, uint8_t y, RGB color) {
	uint16_t idx = xyToIndex(x, y);
	if (idx < Config::NUM_LEDS) {
		framebuffer_[idx] = packGrb(color);
	}
}

void LedMatrix::setPixelByIndex(uint16_t index, RGB color) {
	if (index < Config::NUM_LEDS) {
		framebuffer_[index] = packGrb(color);
	}
}

void LedMatrix::show() {
	for (uint16_t i = 0; i < Config::NUM_LEDS; ++i) {
		pio_sm_put_blocking(pio_, sm_, framebuffer_[i]);
	}
	// Reset-Latch (> 50 µs Low-Phase)
	sleep_us(80);
}

void LedMatrix::runStartupTest() {
	constexpr RGB palette[3] = {
		{255, 0,   0  }, // Rot
		{0,   255, 0  }, // Grün
		{0,   0,   255}  // Blau
	};

	// 3000 ms / 512 LEDs = ~5859 µs pro LED
	constexpr uint32_t step_us = (Config::STARTUP_TEST_DURATION_MS * 1000UL) / Config::NUM_LEDS;

	for (uint16_t i = 0; i < Config::NUM_LEDS; ++i) {
		clear();
		setPixelByIndex(i, palette[i % 3]);
		show();
		sleep_us(step_us);
	}

	clear();
	show();
}

// 7-Segment-Darstellung (5 Spalten x 7 Zeilen):
//
//   . A A A .   (y + 0)
//   F . . . B   (y + 1)
//   F . . . B   (y + 2)
//   . G G G .   (y + 3)
//   E . . . C   (y + 4)
//   E . . . C   (y + 5)
//   . D D D .   (y + 6)

void LedMatrix::draw7SegDigit(uint8_t x, uint8_t y, uint8_t digit, RGB color) {
	if (digit > DIGIT_DASH) return;

	// Bitmaske: Bit 0=A, 1=B, 2=C, 3=D, 4=E, 5=F, 6=G
	static constexpr uint8_t SEG_LUT[11] = {
		0b0111111, // 0
		0b0000110, // 1
		0b1011011, // 2
		0b1001111, // 3
		0b1100110, // 4
		0b1101101, // 5
		0b1111101, // 6
		0b0000111, // 7
		0b1111111, // 8
		0b1101111, // 9
		0b1000000  // 10 = "-" (DIGIT_DASH)
	};

	uint8_t mask = SEG_LUT[digit];

	// A: oben waagerecht (3x1)
	if (mask & (1 << 0)) {
		for (uint8_t i = 0; i < 3; ++i) setPixel(x + 1 + i, y + 0, color);
	}
	// B: oben rechts senkrecht (1x2)
	if (mask & (1 << 1)) {
		setPixel(x + 4, y + 1, color);
		setPixel(x + 4, y + 2, color);
	}
	// C: unten rechts senkrecht (1x2)
	if (mask & (1 << 2)) {
		setPixel(x + 4, y + 4, color);
		setPixel(x + 4, y + 5, color);
	}
	// D: unten waagerecht (3x1)
	if (mask & (1 << 3)) {
		for (uint8_t i = 0; i < 3; ++i) setPixel(x + 1 + i, y + 6, color);
	}
	// E: unten links senkrecht (1x2)
	if (mask & (1 << 4)) {
		setPixel(x + 0, y + 4, color);
		setPixel(x + 0, y + 5, color);
	}
	// F: oben links senkrecht (1x2)
	if (mask & (1 << 5)) {
		setPixel(x + 0, y + 1, color);
		setPixel(x + 0, y + 2, color);
	}
	// G: mitte waagerecht (3x1)
	if (mask & (1 << 6)) {
		for (uint8_t i = 0; i < 3; ++i) setPixel(x + 1 + i, y + 3, color);
	}
}

void LedMatrix::drawColon(uint8_t x, uint8_t y, RGB color) {
	setPixel(x, y + 2, color);
	setPixel(x, y + 4, color);
}

void LedMatrix::renderScoreboard(const ScoreboardState& state) {
	clear();

	if (!state.valid) {
		show();
		return;
	}

	constexpr RGB COLOR_GREEN = {0, 255, 0};
	constexpr RGB COLOR_RED   = {255, 0, 0};
	constexpr RGB COLOR_WHITE = {255, 255, 255};

	// Phase 1 (Vorbereitung) und 3 (Halbzeitpause): Uhr als "--:--"
	const bool no_time   = (state.phase == 1 || state.phase == 3);
	// Phase 1: auch keine Tore, überall "-"
	const bool no_scores = (state.phase == 1);

	// --- 1. Uhrzeit mm:ss oben mittig (y = 0..6) ---
	RGB time_color = state.timeout ? COLOR_RED : COLOR_GREEN;

	uint8_t m_tens = no_time ? DIGIT_DASH : (state.minutes / 10) % 10;
	uint8_t m_ones = no_time ? DIGIT_DASH : state.minutes % 10;
	uint8_t s_tens = no_time ? DIGIT_DASH : (state.seconds / 10) % 10;
	uint8_t s_ones = no_time ? DIGIT_DASH : state.seconds % 10;

	draw7SegDigit(3,  0, m_tens, time_color);
	draw7SegDigit(9,  0, m_ones, time_color);
	drawColon    (15, 0,         COLOR_WHITE);
	draw7SegDigit(17, 0, s_tens, time_color);
	draw7SegDigit(23, 0, s_ones, time_color);

	// --- 2. Spielstand unten links & unten rechts in Grün (y = 9..15) ---
	uint8_t left_score  = state.second_half ? state.score_right : state.score_left;
	uint8_t right_score = state.second_half ? state.score_left  : state.score_right;
	if (left_score > 9)  left_score  = 9;     // nur eine Stelle Platz
	if (right_score > 9) right_score = 9;
	if (no_scores) {
		left_score  = DIGIT_DASH;
		right_score = DIGIT_DASH;
	}

	// Nach einem Seitenwechsel blinken die Tore kurz
	const uint32_t now_ms = to_ms_since_boot(get_absolute_time());
	if (!side_blink_.scoresHidden(state.second_half, !no_scores, now_ms)) {
		draw7SegDigit(0,  9, left_score,  COLOR_GREEN);
		draw7SegDigit(27, 9, right_score, COLOR_GREEN);
	}

	// --- 3. Shot Clock unten mittig (nur in den Halbzeiten): grün = zählt, rot = steht / abgelaufen / "--" ---
	if (state.has_shot && (state.phase == 2 || state.phase == 4)) {
		const RGB shot_color = state.shot_running ? COLOR_GREEN : COLOR_RED;
		draw7SegDigit(10, 9, state.shot_off ? DIGIT_DASH : (state.shot_clock / 10) % 10, shot_color);
		draw7SegDigit(16, 9, state.shot_off ? DIGIT_DASH : state.shot_clock % 10,        shot_color);
	}

	show();
}
