// =============================================================================
// SIEBENSEG_TEST - Testfunktion für die 7-Segment-Anzeige (siehe siebenSeg_test.hpp)
// Die ganze Datei ist nur mit -DSIEBENSEG_TEST=ON Teil der Firmware.
// =============================================================================
#ifdef SIEBENSEG_TEST

#include "siebenSeg_test.hpp"
#include "siebenSeg.hpp"
#include "config.hpp"
#include "pico/stdlib.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cctype>

namespace {
constexpr uint8_t NUM_SEG = Config::SIEBEN_SEG_NUM_SEGMENTS;
constexpr uint8_t LEDS    = Config::SIEBEN_SEG_LEDS_PER_SEGMENT;
constexpr float   MA_PER_CHANNEL = 20.0f;  // Annahme: 20 mA je Farbkanal bei Wert 255 (WS2812B)
constexpr uint8_t SEG_G   = 6;

constexpr uint8_t DIGIT_LUT[10] = {0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F};

const char* const PROG_NAMES[] = {
	"normal: alle LEDs der Ziffer",
	"Segmente abwechselnd a,c,e,g <-> b,d,f",
	"LEDs abwechselnd 1,3,5,7 <-> 2,4,6,8",
	"nur jede 2. LED (fest)",
	"ein Segment gleichzeitig, reihum",
	"Segmente in 3 Gruppen reihum",
	"nur die äußeren LEDs (1. und 8.) je Segment",
	"Mittelsegment g auf 50 %",
};
constexpr uint8_t NUM_PROGS = sizeof(PROG_NAMES) / sizeof(PROG_NAMES[0]);

bool     g_active  = false;
bool     g_verbose = true;
uint32_t g_freq    = 0;          // Umschaltungen pro Sekunde (0 = kein Umschalten)
uint8_t  g_prog    = 0;
uint8_t  g_r = 255, g_g = 255, g_b = 255;
constexpr int DEFAULT_DIGIT = 8; // Testmodus zeigt standardmäßig eine "8" (alle Segmente)
int      g_digit   = DEFAULT_DIGIT; // -1 = Ziffer aus dem Telegramm, sonst feste Testziffer

// zuletzt gezeichnet (nur bei Änderung neu senden)
uint8_t  g_last_mask = 0xFF, g_last_phase = 0xFF, g_last_pct = 0xFF;
bool     g_dirty = true;

char     g_line[64];
size_t   g_len = 0;

uint8_t currentMask() {
	return g_digit >= 0 ? DIGIT_LUT[g_digit] : SiebenSeg_currentMask();
}

// Liste der leuchtenden Segmente (für Programm 4)
uint8_t litSegments(uint8_t mask, uint8_t* list) {
	uint8_t n = 0;
	for (uint8_t s = 0; s < NUM_SEG; ++s) if (mask & (1U << s)) list[n++] = s;
	return n;
}

uint8_t numPhases(uint8_t mask) {
	switch (g_prog) {
		case 1: case 2: return 2;
		case 4: { uint8_t l[NUM_SEG]; uint8_t n = litSegments(mask, l); return n ? n : 1; }
		case 5: return 3;
		default: return 1;
	}
}

// Helligkeitsfaktor 0..100 % für LED (seg, led) in Phase phase
uint8_t ledFactor(uint8_t mask, uint8_t seg, uint8_t led, uint8_t phase) {
	if (!(mask & (1U << seg))) return 0;
	switch (g_prog) {
		case 1: return ((seg % 2 == 0) == (phase == 0)) ? 100 : 0;   // a,c,e,g = Index 0,2,4,6
		case 2: return (led % 2 == phase) ? 100 : 0;
		case 3: return (led % 2 == 0) ? 100 : 0;
		case 4: { uint8_t l[NUM_SEG]; litSegments(mask, l); return l[phase] == seg ? 100 : 0; }
		case 5: return (seg % 3 == phase) ? 100 : 0;
		case 6: return (led == 0 || led == LEDS - 1) ? 100 : 0;
		case 7: return seg == SEG_G ? 50 : 100;
		default: return 100;
	}
}

uint32_t packGrb(uint8_t factor, uint8_t pct) {
	const uint32_t s = static_cast<uint32_t>(factor) * pct;  // 0..10000
	const uint8_t r = static_cast<uint8_t>(g_r * s / 10000);
	const uint8_t g = static_cast<uint8_t>(g_g * s / 10000);
	const uint8_t b = static_cast<uint8_t>(g_b * s / 10000);
	return (static_cast<uint32_t>(g) << 24) | (static_cast<uint32_t>(r) << 16) | (static_cast<uint32_t>(b) << 8);
}

void render(uint8_t mask, uint8_t phase, uint8_t pct) {
	uint32_t fb[Config::SIEBEN_SEG_NUM_LEDS];
	for (uint8_t s = 0; s < NUM_SEG; ++s)
		for (uint8_t l = 0; l < LEDS; ++l)
			fb[s * LEDS + l] = packGrb(ledFactor(mask, s, l, phase), pct);
	SiebenSeg_writeFrame(fb);
}

// Geschätzter Strom (mA): Durchschnitt über alle Phasen und Spitze (stärkste Phase)
void estimateCurrent(uint8_t mask, uint8_t pct, float& avg, float& peak) {
	const uint8_t n = numPhases(mask);
	const float per_full = (g_r + g_g + g_b) / 255.0f * MA_PER_CHANNEL * pct / 100.0f;
	avg = 0; peak = 0;
	for (uint8_t p = 0; p < n; ++p) {
		float sum = 0;
		for (uint8_t s = 0; s < NUM_SEG; ++s)
			for (uint8_t l = 0; l < LEDS; ++l)
				sum += per_full * ledFactor(mask, s, l, p) / 100.0f;
		avg += sum;
		if (sum > peak) peak = sum;
	}
	avg /= n;
}

void printStatus() {
	const uint8_t mask = currentMask();
	const uint8_t pct  = Config::BRIGHTNESS_PERCENT_LUT[SiebenSeg_getBrightLevel()];
	float avg, peak;
	estimateCurrent(mask, pct, avg, peak);
	char digit[16];
	if (g_digit >= 0) std::snprintf(digit, sizeof(digit), "%d (fest)", g_digit);
	else std::snprintf(digit, sizeof(digit), "Telegramm");
	printf("[SEG-TEST] %s | Prog %u (%s) | %lu Hz | Farbe %u,%u,%u | Stufe %u (%u %%) | Ziffer %s | Meldungen %s\n",
	       g_active ? "AKTIV" : "aus", g_prog, PROG_NAMES[g_prog], static_cast<unsigned long>(g_freq),
	       g_r, g_g, g_b, SiebenSeg_getBrightLevel(), pct, digit, g_verbose ? "an" : "stumm");
	if (g_active)
		printf("[SEG-TEST] geschaetzter Strom (nur LEDs an, %u mA je Farbe): Mittel %.0f mA, Spitze %.0f mA\n",
		       static_cast<unsigned>(MA_PER_CHANNEL), avg, peak);
}

void printHelp() {
	printf("\n[SEG-TEST] Befehle:\n"
	       "  seg <frequenz> <programm> <farbe>  z. B. seg 100 1 g\n"
	       "      frequenz: Umschaltungen pro Sekunde (0 = keine)\n"
	       "      farbe: w r g b rg gb rb  oder  R,G,B (z. B. 255,120,0)\n"
	       "      zeigt eine feste 8; Paket-Meldungen werden automatisch stumm\n"
	       "  seg off            Normalbetrieb, Meldungen wieder an\n"
	       "  seg digit <0..9>   andere Testziffer   |  seg digit off = Ziffer aus dem Telegramm\n"
	       "  seg ?              diese Hilfe\n"
	       "  log off | log on   Heartbeat/Telegramm-Meldungen stumm/laut\n"
	       "  Programme:\n");
	for (uint8_t i = 0; i < NUM_PROGS; ++i) printf("    %u  %s\n", i, PROG_NAMES[i]);
	printStatus();
}

bool parseColor(const char* s) {
	if (std::strchr(s, ',')) {
		int r, g, b;
		if (std::sscanf(s, "%d,%d,%d", &r, &g, &b) != 3) return false;
		if (r < 0 || r > 255 || g < 0 || g > 255 || b < 0 || b > 255) return false;
		g_r = r; g_g = g; g_b = b;
		return true;
	}
	bool r = std::strchr(s, 'r'), g = std::strchr(s, 'g'), b = std::strchr(s, 'b');
	if (std::strcmp(s, "w") == 0) r = g = b = true;
	if (!r && !g && !b) return false;
	for (const char* c = s; *c; ++c) if (!std::strchr("rgbw", *c)) return false;
	g_r = r ? 255 : 0; g_g = g ? 255 : 0; g_b = b ? 255 : 0;
	return true;
}

void execute(char* line) {
	for (char* c = line; *c; ++c) *c = static_cast<char>(std::tolower(static_cast<unsigned char>(*c)));
	char* argv[6] = {};
	int argc = 0;
	for (char* tok = std::strtok(line, " \t"); tok && argc < 6; tok = std::strtok(nullptr, " \t")) argv[argc++] = tok;
	if (argc == 0) return;

	if (std::strcmp(argv[0], "log") == 0 && argc == 2) {
		g_verbose = std::strcmp(argv[1], "off") != 0;
		printf("[SEG-TEST] Meldungen %s\n", g_verbose ? "an" : "stumm (log on = wieder an)");
		return;
	}
	// "seq" als Tippvariante von "seg" ebenfalls annehmen
	if (std::strcmp(argv[0], "seg") != 0 && std::strcmp(argv[0], "seq") != 0) { printf("[SEG-TEST] unbekannt - 'seg ?' fuer Hilfe\n"); return; }

	if (argc == 1 || std::strcmp(argv[1], "?") == 0) { printHelp(); return; }
	if (std::strcmp(argv[1], "off") == 0) {
		g_active = false; g_digit = DEFAULT_DIGIT;
		g_verbose = true;
		SiebenSeg_redraw();
		printf("[SEG-TEST] aus - Normalbetrieb, Meldungen wieder an\n");
		return;
	}
	if (std::strcmp(argv[1], "digit") == 0 && argc == 3) {
		if (std::strcmp(argv[2], "off") == 0) g_digit = -1;
		else if (std::isdigit(static_cast<unsigned char>(argv[2][0])) && argv[2][1] == '\0') {
			g_digit = argv[2][0] - '0';
			g_active = true;               // Testziffer braucht den Testmodus
			g_verbose = false;             // Paket-Meldungen stumm, solange getestet wird
		} else { printf("[SEG-TEST] seg digit <0..9> | seg digit off\n"); return; }
		g_dirty = true;
		printStatus();
		return;
	}
	if (argc == 4) {
		char* end;
		const long f = std::strtol(argv[1], &end, 10);
		if (*end || f < 0 || f > 1000) { printf("[SEG-TEST] Frequenz 0..1000\n"); return; }
		const long p = std::strtol(argv[2], &end, 10);
		if (*end || p < 0 || p >= NUM_PROGS) { printf("[SEG-TEST] Programm 0..%u\n", NUM_PROGS - 1); return; }
		if (!parseColor(argv[3])) { printf("[SEG-TEST] Farbe: w r g b rg gb rb oder R,G,B\n"); return; }
		g_freq = static_cast<uint32_t>(f);
		g_prog = static_cast<uint8_t>(p);
		g_active = true;
		g_verbose = false;                 // Paket-Meldungen stumm, solange getestet wird
		g_dirty = true;
		if (g_freq > 0 && g_freq < 100 && numPhases(currentMask()) > 1)
			printf("[SEG-TEST] Hinweis: unter ca. 100 Hz ist Flimmern sichtbar\n");
		printStatus();
		return;
	}
	printf("[SEG-TEST] unbekannt - 'seg ?' fuer Hilfe\n");
}

void readSerial() {
	int ch;
	while ((ch = getchar_timeout_us(0)) != PICO_ERROR_TIMEOUT) {
		if (ch == '\r' || ch == '\n') {
			if (g_len > 0) {
				putchar('\n');
				g_line[g_len] = '\0';
				execute(g_line);
				g_len = 0;
			}
		} else if (ch == 0x7F || ch == 0x08) {          // Rücktaste
			if (g_len > 0) { --g_len; printf("\b \b"); }
		} else if (g_len < sizeof(g_line) - 1 && ch >= 0x20 && ch < 0x7F) {
			g_line[g_len++] = static_cast<char>(ch);
			putchar(ch);                                // Echo, damit man sieht, was man tippt
		}
	}
}
} // namespace

bool SiebenSegTest_active() { return g_active; }
bool SiebenSegTest_logVerbose() { return g_verbose; }

void SiebenSegTest_poll() {
	readSerial();
	if (!g_active) return;

	const uint8_t mask = currentMask();
	const uint8_t pct  = Config::BRIGHTNESS_PERCENT_LUT[SiebenSeg_getBrightLevel()];
	const uint8_t n    = numPhases(mask);
	uint8_t phase = 0;
	if (g_freq > 0 && n > 1)
		phase = static_cast<uint8_t>((time_us_64() * g_freq / 1000000ULL) % n);

	if (g_dirty || mask != g_last_mask || phase != g_last_phase || pct != g_last_pct) {
		render(mask, phase, pct);
		g_last_mask = mask; g_last_phase = phase; g_last_pct = pct;
		g_dirty = false;
	}
}

#endif // SIEBENSEG_TEST
