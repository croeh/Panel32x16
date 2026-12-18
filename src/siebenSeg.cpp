#include "siebenSeg.hpp"
#include "config.hpp"
#include "ws2812.pio.h"
#include "siebenSeg_test.hpp"   // SIEBENSEG_TEST
#include "pico/stdlib.h"
#include <cstring>

namespace {
constexpr uint8_t  NUM_SEGMENTS       = Config::SIEBEN_SEG_NUM_SEGMENTS;
constexpr uint8_t  LEDS_PER_SEGMENT   = Config::SIEBEN_SEG_LEDS_PER_SEGMENT;
constexpr uint16_t NUM_TOTAL_LEDS     = Config::SIEBEN_SEG_NUM_LEDS;
constexpr uint32_t STEP_DURATION_MS   = 500;

enum SegmentIndex : uint8_t {
	SEG_IDX_A = 0,
	SEG_IDX_B = 1,
	SEG_IDX_C = 2,
	SEG_IDX_D = 3,
	SEG_IDX_E = 4,
	SEG_IDX_F = 5,
	SEG_IDX_G = 6
};

constexpr uint8_t SEG_MASK_NONE = 0x00;
constexpr uint8_t SEG_MASK_A    = (1U << SEG_IDX_A);
constexpr uint8_t SEG_MASK_B    = (1U << SEG_IDX_B);
constexpr uint8_t SEG_MASK_C    = (1U << SEG_IDX_C);
constexpr uint8_t SEG_MASK_D    = (1U << SEG_IDX_D);
constexpr uint8_t SEG_MASK_E    = (1U << SEG_IDX_E);
constexpr uint8_t SEG_MASK_F    = (1U << SEG_IDX_F);
constexpr uint8_t SEG_MASK_G    = (1U << SEG_IDX_G);

constexpr const uint8_t (&BRIGHTNESS_PERCENT_LUT)[10] = Config::BRIGHTNESS_PERCENT_LUT;

constexpr uint8_t DIGIT_LUT[10] = {
	0b0111111, // 0: a,b,c,d,e,f
	0b0000110, // 1: b,c
	0b1011011, // 2: a,b,d,e,g
	0b1001111, // 3: a,b,c,d,g
	0b1100110, // 4: b,c,f,g
	0b1101101, // 5: a,c,d,f,g
	0b1111101, // 6: a,c,d,e,f,g
	0b0000111, // 7: a,b,c
	0b1111111, // 8: alle Segmente
	0b1101111  // 9: a,b,c,d,f,g
};

PIO      g_pio         = nullptr;
uint     g_sm          = 0;
bool     g_initialized = false;
uint8_t  g_level       = Config::DEFAULT_BRIGHT_LEVEL; // 0..9 (9 = 100 %)
uint32_t g_fb[NUM_TOTAL_LEDS] = {0};
uint8_t  g_mask = 0;   // zuletzt angeforderte Segmente
bool     g_timeout = false;   // false = grün, true = rot (nur je eine Farbe: spart Strom gegenüber Weiß)

uint32_t packScaledGrb(uint8_t r, uint8_t g, uint8_t b, uint8_t percent) {
	const uint16_t scale = static_cast<uint16_t>(percent) * 255U / 100U;
	const uint8_t rs = static_cast<uint8_t>((static_cast<uint16_t>(r) * scale) >> 8);
	const uint8_t gs = static_cast<uint8_t>((static_cast<uint16_t>(g) * scale) >> 8);
	const uint8_t bs = static_cast<uint8_t>((static_cast<uint16_t>(b) * scale) >> 8);
	return (static_cast<uint32_t>(gs) << 24) |
	       (static_cast<uint32_t>(rs) << 16) |
	       (static_cast<uint32_t>(bs) << 8);
}

void setSegmentState(uint8_t seg_idx, bool active, uint8_t percent) {
	if (seg_idx >= NUM_SEGMENTS) return;
	const uint32_t grb = active ? packScaledGrb(g_timeout ? 255 : 0, g_timeout ? 0 : 255, 0, percent) : 0U;
	const uint16_t start = static_cast<uint16_t>(seg_idx) * LEDS_PER_SEGMENT;
	for (uint8_t i = 0; i < LEDS_PER_SEGMENT; ++i) {
		g_fb[start + i] = grb;
	}
}

void flushFrame() {
	if (!g_initialized || g_pio == nullptr) return;
	for (uint16_t i = 0; i < NUM_TOTAL_LEDS; ++i) {
		pio_sm_put_blocking(g_pio, g_sm, g_fb[i]);
	}
	sleep_us(80);
}
void renderMask(uint8_t mask) {
	g_mask = mask;
#ifdef SIEBENSEG_TEST
	if (SiebenSegTest_active()) return;   // SIEBENSEG_TEST: Test zeichnet selbst
#endif
	const uint8_t pct = BRIGHTNESS_PERCENT_LUT[g_level];
	for (uint8_t seg = 0; seg < NUM_SEGMENTS; ++seg) {
		setSegmentState(seg, (mask & (1U << seg)) != 0, pct);
	}
	flushFrame();
}
} // namespace

void SiebenSeg_init(PIO pio, uint sm, uint data_pin, uint pio_program_offset) {
	g_pio = pio;
	g_sm  = sm;
	ws2812_program_init(g_pio, g_sm, pio_program_offset, data_pin, 800000.0f);
	g_initialized = true;
	SiebenSeg_clearDisplay();
}

void SiebenSeg_setBrightLevel(uint8_t level) {
	if (level > 9) return;
	g_level = level;
}

void SiebenSeg_setTimeout(bool timeout) {
	g_timeout = timeout;
}

uint8_t SiebenSeg_getBrightLevel() {
	return g_level;
}

void SiebenSeg_displayDigit(uint8_t digit) {
	if (!g_initialized) return;
	const uint8_t ones_digit = digit % 10; // Sicherheitsnetz: immer nur die Einerstelle (0..9)
	renderMask(DIGIT_LUT[ones_digit]);
}

void SiebenSeg_displaySegmentsByName(const char* segments) {
	if (!g_initialized || segments == nullptr) return;

	uint8_t mask = SEG_MASK_NONE;
	for (size_t i = 0; segments[i] != '\0'; ++i) {
		char c = segments[i];
		if (c >= 'A' && c <= 'Z') {
			c = static_cast<char>(c - 'A' + 'a');
		}
		switch (c) {
			case 'a': mask |= SEG_MASK_A; break;
			case 'b': mask |= SEG_MASK_B; break;
			case 'c': mask |= SEG_MASK_C; break;
			case 'd': mask |= SEG_MASK_D; break;
			case 'e': mask |= SEG_MASK_E; break;
			case 'f': mask |= SEG_MASK_F; break;
			case 'g': mask |= SEG_MASK_G; break;
			default: break;
		}
	}

	renderMask(mask);
}

void SiebenSeg_clearDisplay() {
	g_mask = 0;
#ifdef SIEBENSEG_TEST
	if (SiebenSegTest_active()) return;   // SIEBENSEG_TEST: Test zeichnet selbst
#endif
	std::memset(g_fb, 0, sizeof(g_fb));
	flushFrame();
}

#ifdef SIEBENSEG_TEST
uint8_t SiebenSeg_currentMask() { return g_mask; }

void SiebenSeg_writeFrame(const uint32_t* grb) {
	std::memcpy(g_fb, grb, sizeof(g_fb));
	flushFrame();
}

void SiebenSeg_redraw() { renderMask(g_mask); }
#endif

void SiebenSeg_runStartupTest() {
	if (!g_initialized) return;

	for (uint8_t seg = 0; seg < NUM_SEGMENTS; ++seg) {
		std::memset(g_fb, 0, sizeof(g_fb));
		setSegmentState(seg, true, 66);
		flushFrame();
		sleep_ms(STEP_DURATION_MS);
	}
	SiebenSeg_clearDisplay();
}

void SiebenSeg_fromScoreboard(const uint8_t* data_ptr, size_t len) {
	if (!g_initialized || data_ptr == nullptr || len < 6) return;
	const uint8_t sec_ones = static_cast<uint8_t>(data_ptr[5] % 10);
	SiebenSeg_displayDigit(sec_ones);
}