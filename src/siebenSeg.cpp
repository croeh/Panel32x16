#include "siebenSeg.hpp"
#include "config.hpp"
#include "ws2812.pio.h"
#include "siebenSeg_test.hpp"   // SIEBENSEG_TEST
#include "pico/stdlib.h"
#include <cctype>
#include <cstdio>
#include <cstdlib>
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

// --- Animation beim Farbwechsel ---
constexpr uint8_t ROWS = Config::SIEBEN_SEG_ROWS;
bool     g_anim_active  = Config::SIEBEN_SEG_ANIM_ACTIVE;
uint8_t  g_anim_program = Config::SIEBEN_SEG_ANIM_PROGRAM;
uint16_t g_anim_ms      = Config::SIEBEN_SEG_ANIM_MS;
// Rote Zeilen von unten gezählt, in 1/1000 Zeile (0 = alles grün, ROWS*1000 = alles rot).
// Ein einziger Wert für beide Richtungen: rot wächst von unten nach oben, grün kommt von oben zurück.
// Wird mitten in der Animation umgeschaltet, läuft sie ab der erreichten Zeile zurück.
uint32_t g_red_milli   = 0;
uint8_t  g_red_rows    = 0;   // zuletzt gezeichnet
uint64_t g_last_us     = 0;
uint32_t g_rest        = 0;   // Rest der letzten Teilung: kurze Schleifendurchläufe gehen nicht verloren

uint8_t ledRow(uint8_t seg, uint8_t led) {
	return static_cast<uint8_t>(Config::SIEBEN_SEG_FIRST_ROW[seg] + Config::SIEBEN_SEG_ROW_STEP[seg] * led);
}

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
	const uint32_t green = active ? packScaledGrb(0, 255, 0, percent) : 0U;
	const uint32_t red   = active ? packScaledGrb(255, 0, 0, percent) : 0U;
	const uint16_t start = static_cast<uint16_t>(seg_idx) * LEDS_PER_SEGMENT;
	for (uint8_t i = 0; i < LEDS_PER_SEGMENT; ++i) {
		g_fb[start + i] = ledRow(seg_idx, i) >= ROWS - g_red_rows ? red : green;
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
	if (!g_anim_active) {                       // ohne Animation: sofort umschalten
		g_red_milli = timeout ? ROWS * 1000U : 0U;
		g_red_rows  = timeout ? ROWS : 0;
	}
}

void SiebenSeg_update() {
	const uint64_t now = time_us_64();
	const uint64_t dt  = now - g_last_us;
	g_last_us = now;
	const uint32_t target = g_timeout ? ROWS * 1000U : 0U;
	if (g_red_milli == target) { g_rest = 0; return; }
	if (!g_anim_active) {
		g_red_milli = target;
	} else {
		// ganze Strecke (ROWS Zeilen) in g_anim_ms: µs * Zeilen / ms = 1/1000 Zeile
		const uint64_t sum  = (dt > 10000000ULL ? 10000000ULL : dt) * ROWS + g_rest;
		const uint64_t q    = sum / g_anim_ms;
		g_rest = static_cast<uint32_t>(sum % g_anim_ms);
		const uint32_t step = q > ROWS * 1000U ? ROWS * 1000U : static_cast<uint32_t>(q);
		if (g_red_milli < target) g_red_milli = (target - g_red_milli > step) ? g_red_milli + step : target;
		else                      g_red_milli = (g_red_milli - target > step) ? g_red_milli - step : target;
	}
	const uint8_t rows = static_cast<uint8_t>(g_red_milli / 1000U);
	if (rows != g_red_rows) {
		g_red_rows = rows;
		renderMask(g_mask);                      // nur bei einer neuen Zeile senden
	}
}

bool SiebenSeg_setAnimation(uint8_t program, uint16_t ms, bool active) {
	if (program != 1 || ms < Config::SIEBEN_SEG_ANIM_MS_MIN || ms > Config::SIEBEN_SEG_ANIM_MS_MAX) return false;
	g_anim_program = program;
	g_anim_ms      = ms;
	g_anim_active  = active;
	return true;
}

void SiebenSeg_printAnimation() {
	printf("[7S] Animation %u | %u ms | %s | %u Zeilen, %u ms je Zeile (gilt bis zum Neustart)\n",
	       g_anim_program, g_anim_ms, g_anim_active ? "aktiv" : "aus (Farbe springt sofort)",
	       ROWS, static_cast<unsigned>(g_anim_ms / ROWS));
}

bool SiebenSeg_command(char* line) {
	char* argv[5] = {};
	int argc = 0;
	for (char* tok = std::strtok(line, " \t"); tok && argc < 5; tok = std::strtok(nullptr, " \t")) argv[argc++] = tok;
	if (argc == 0) return false;
	for (char* c = argv[0]; *c; ++c) *c = static_cast<char>(std::tolower(static_cast<unsigned char>(*c)));
	if (std::strcmp(argv[0], "7sanimation") != 0) return false;
	if (argc == 1 || std::strcmp(argv[1], "?") == 0) {
		printf("[7S] 7Sanimation <nr> <ms> <aktiv>   z. B. 7Sanimation 1 500 1\n"
		       "     nr: 1 = Zeilen (rot von unten, gruen von oben)\n"
		       "     ms: %u..%u   aktiv: 1 = an, 0 = Farbe springt sofort\n",
		       Config::SIEBEN_SEG_ANIM_MS_MIN, Config::SIEBEN_SEG_ANIM_MS_MAX);
		SiebenSeg_printAnimation();
		return true;
	}
	long v[3] = {};
	bool ok = argc == 4;
	for (int i = 0; ok && i < 3; ++i) {
		char* end;
		v[i] = std::strtol(argv[i + 1], &end, 10);
		ok = *end == '\0' && v[i] >= 0 && v[i] <= 65535;
	}
	if (!ok || v[2] > 1 || !SiebenSeg_setAnimation(static_cast<uint8_t>(v[0] > 255 ? 0 : v[0]),
	                                                static_cast<uint16_t>(v[1]), v[2] == 1)) {
		printf("[7S] Eingabe pruefen: 7Sanimation 1 <%u..%u> <0|1>   ('7Sanimation ?' fuer Hilfe)\n",
		       Config::SIEBEN_SEG_ANIM_MS_MIN, Config::SIEBEN_SEG_ANIM_MS_MAX);
		return true;
	}
	SiebenSeg_printAnimation();
	return true;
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