#pragma once
#include <cstdint>
#include <cstring>
#include "config.hpp"

// Bilder für die 32x32-Panels: Team (Name, Tore, Strafzeiten) und Shot Clock. Ohne Hardware-Zugriff, damit sie sich auch
// am Mac prüfen lassen. Gleiche Aufteilung wie das Testprogramm raspi/panel32.py, mit dem sie am Panel ausgesucht wurde.
namespace PanelBild {

constexpr int SIZE = Config::PANEL_SIZE;

// Farbe: Bit 0 = Rot, Bit 1 = Grün, Bit 2 = Blau
enum Color : uint8_t { BLACK = 0, RED = 1, GREEN = 2, YELLOW = 3 };

struct Image {
	uint8_t px[SIZE][SIZE];     // [y][x]
	Image() { clear(); }
	void clear() { std::memset(px, 0, sizeof(px)); }
	void set(int x, int y, Color c) {
		if (x >= 0 && x < SIZE && y >= 0 && y < SIZE) px[y][x] = c;
	}
};

// Nummer der LED in der Kette (vier 16x16-Felder, von vorn gesehen, mit raspi/panel_test.py abgelesen):
//   Feld 2 | Feld 1     Start je Feld in einer Ecke, spaltenweise im Zickzack.
//   -------+-------     Felder 1, 2: Start unten rechts, aufwärts, dann nach links (wie LedMatrix::xyToIndex).
//   Feld 3 | Feld 4     Felder 3, 4: um 180 Grad gedreht.
constexpr int chainIndex(int x, int y) {
	constexpr int HALF = SIZE / 2;
	if (y >= HALF) return SIZE * HALF + chainIndex(SIZE - 1 - x, SIZE - 1 - y);
	const int column = SIZE - 1 - x;
	return column * HALF + (column % 2 == 0 ? HALF - 1 - y : y);
}

// Fette Schrift, 2 LEDs Strichstärke: sieben Zeilen, Bit 6 = links, beim Zeichnen doppelt hoch.
// Umlaute wie im Telegramm nach DIN 66003: [ = Ä, \ = Ö, ] = Ü
struct Glyph { char c; uint8_t width; uint8_t rows[7]; };
constexpr Glyph FONT[] = {
	{' ', 7, {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00}},
	{'0', 7, {0x3E, 0x63, 0x63, 0x63, 0x63, 0x63, 0x3E}},
	{'1', 4, {0x30, 0x70, 0x30, 0x30, 0x30, 0x30, 0x78}},
	{'2', 7, {0x3E, 0x63, 0x03, 0x1E, 0x30, 0x60, 0x7F}},
	{'3', 7, {0x3E, 0x63, 0x03, 0x1E, 0x03, 0x63, 0x3E}},
	{'4', 7, {0x06, 0x0E, 0x1E, 0x36, 0x7F, 0x06, 0x06}},
	{'5', 7, {0x7F, 0x60, 0x7E, 0x03, 0x03, 0x63, 0x3E}},
	{'6', 7, {0x3E, 0x60, 0x60, 0x7E, 0x63, 0x63, 0x3E}},
	{'7', 7, {0x7F, 0x03, 0x06, 0x0C, 0x18, 0x18, 0x18}},
	{'8', 7, {0x3E, 0x63, 0x63, 0x3E, 0x63, 0x63, 0x3E}},
	{'9', 7, {0x3E, 0x63, 0x63, 0x3F, 0x03, 0x03, 0x3E}},
	{'A', 7, {0x1C, 0x36, 0x63, 0x63, 0x7F, 0x63, 0x63}},
	{'B', 7, {0x7E, 0x63, 0x63, 0x7E, 0x63, 0x63, 0x7E}},
	{'C', 7, {0x3E, 0x63, 0x60, 0x60, 0x60, 0x63, 0x3E}},
	{'D', 7, {0x7C, 0x66, 0x63, 0x63, 0x63, 0x66, 0x7C}},
	{'E', 7, {0x7F, 0x60, 0x60, 0x7E, 0x60, 0x60, 0x7F}},
	{'F', 7, {0x7F, 0x60, 0x60, 0x7E, 0x60, 0x60, 0x60}},
	{'G', 7, {0x3E, 0x63, 0x60, 0x6F, 0x63, 0x63, 0x3E}},
	{'H', 7, {0x63, 0x63, 0x63, 0x7F, 0x63, 0x63, 0x63}},
	{'I', 4, {0x78, 0x30, 0x30, 0x30, 0x30, 0x30, 0x78}},
	{'J', 6, {0x06, 0x06, 0x06, 0x06, 0x06, 0x66, 0x3C}},
	{'K', 7, {0x63, 0x66, 0x6C, 0x78, 0x6C, 0x66, 0x63}},
	{'L', 6, {0x60, 0x60, 0x60, 0x60, 0x60, 0x60, 0x7E}},
	{'M', 7, {0x63, 0x77, 0x7F, 0x6B, 0x63, 0x63, 0x63}},
	{'N', 7, {0x63, 0x73, 0x7B, 0x6F, 0x67, 0x63, 0x63}},
	{'O', 7, {0x3E, 0x63, 0x63, 0x63, 0x63, 0x63, 0x3E}},
	{'P', 7, {0x7E, 0x63, 0x63, 0x7E, 0x60, 0x60, 0x60}},
	{'Q', 7, {0x3E, 0x63, 0x63, 0x63, 0x6B, 0x66, 0x3D}},
	{'R', 7, {0x7E, 0x63, 0x63, 0x7E, 0x6C, 0x66, 0x63}},
	{'S', 7, {0x3E, 0x63, 0x60, 0x3E, 0x03, 0x63, 0x3E}},
	{'T', 6, {0x7E, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18}},
	{'U', 7, {0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x3E}},
	{'V', 7, {0x63, 0x63, 0x63, 0x63, 0x36, 0x1C, 0x08}},
	{'W', 7, {0x63, 0x63, 0x63, 0x6B, 0x7F, 0x77, 0x63}},
	{'X', 7, {0x63, 0x63, 0x36, 0x1C, 0x36, 0x63, 0x63}},
	{'Y', 6, {0x66, 0x66, 0x66, 0x3C, 0x18, 0x18, 0x18}},
	{'Z', 7, {0x7F, 0x03, 0x06, 0x1C, 0x30, 0x60, 0x7F}},
	{'[', 7, {0x63, 0x00, 0x1C, 0x36, 0x63, 0x7F, 0x63}},   // Ä
	{'\\', 7, {0x63, 0x00, 0x3E, 0x63, 0x63, 0x63, 0x3E}},   // Ö
	{']', 7, {0x63, 0x00, 0x63, 0x63, 0x63, 0x63, 0x3E}},   // Ü
};
constexpr int TEXT_HEIGHT = 14;
constexpr int TOP_Y = 1, BOTTOM_Y = 17;     // obere und untere Zeile
constexpr int STATIC_CHARS = 4;             // längere Namen laufen durch
constexpr int SPACES = 2;                   // Abstand der Wiederholungen, in Leerzeichen

inline const Glyph& glyph(char c) {
	for (const Glyph& g : FONT) if (g.c == c) return g;
	return FONT[0];                         // Leerzeichen
}

inline int textWidth(const char* text) {    // mit Abstand hinter jedem Zeichen
	int w = 0;
	for (; *text; ++text) w += glyph(*text).width + 1;
	return w;
}

inline int drawText(Image& img, int x, int y, const char* text, Color color) {
	for (; *text; ++text) {
		const Glyph& g = glyph(*text);
		for (int col = 0; col < g.width; ++col)
			for (int row = 0; row < TEXT_HEIGHT; ++row)
				if (g.rows[row / 2] >> (6 - col) & 1) img.set(x + col, y + row, color);
		x += g.width + 1;
	}
	return x;
}

// Tempo der Laufschrift in 1/100 Pixel je Sekunde: je länger der Name, desto schneller
inline uint32_t namePace(size_t chars, uint32_t tempo_percent) {
	uint32_t pace = Config::NAME_PACE_BASE;
	if (chars > Config::NAME_PACE_CHARS) pace += static_cast<uint32_t>(chars - Config::NAME_PACE_CHARS) * Config::NAME_PACE_CHAR;
	if (pace > Config::NAME_PACE_MAX) pace = Config::NAME_PACE_MAX;
	return pace * tempo_percent / 100U;
}

// Name oben: bis vier Zeichen fest in der Mitte, sonst Laufschrift. ms = Zeit, seit der Name zu sehen ist
inline void drawName(Image& img, const char* name, uint32_t ms, uint32_t tempo_percent = 100) {
	if (std::strlen(name) <= STATIC_CHARS) {
		drawText(img, (SIZE - (textWidth(name) - 1)) / 2, TOP_Y, name, GREEN);
		return;
	}
	const int gap    = SPACES * (glyph(' ').width + 1);
	const int length = textWidth(name) + gap;
	int x = -static_cast<int>(static_cast<uint64_t>(ms) * namePace(std::strlen(name), tempo_percent) / 100000U % static_cast<uint32_t>(length));
	while (x < SIZE) x = drawText(img, x, TOP_Y, name, GREEN) + gap;
}

// Ziffer aus sieben Balken, x/y = links oben. digit 10 = "-"
constexpr uint8_t DASH = 10;
inline void drawDigit(Image& img, int x, int y, int width, int height, int thick, uint8_t digit, Color color) {
	static constexpr uint8_t SEGMENTS[11] = {0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F, 0x40};
	if (digit > DASH) return;
	const int right = width - thick, bottom = height - thick, middle = (height - thick) / 2, half = height / 2;
	const int bars[7][4] = {{0, 0, width, thick},                   // a
							{right, 0, thick, half},                // b
							{right, half, thick, height - half},    // c
							{0, bottom, width, thick},              // d
							{0, half, thick, height - half},        // e
							{0, 0, thick, half},                    // f
							{0, middle, width, thick}};             // g
	for (int s = 0; s < 7; ++s) {
		if (!(SEGMENTS[digit] >> s & 1)) continue;
		for (int dx = 0; dx < bars[s][2]; ++dx)
			for (int dy = 0; dy < bars[s][3]; ++dy) img.set(x + bars[s][0] + dx, y + bars[s][1] + dy, color);
	}
}

// Tore zweistellig in der Mitte, dash = "--". Eine Eins vorn rückt etwas nach links.
inline void drawGoals(Image& img, int y, uint8_t goals, bool dash) {
	constexpr int WIDTH = 10, GAP = 2, X = (SIZE - 2 * WIDTH - GAP) / 2;
	const uint8_t tens = dash ? DASH : goals / 10 % 10, ones = dash ? DASH : goals % 10;
	drawDigit(img, X - (tens == 1 ? 3 : 0), y, WIDTH, TEXT_HEIGHT, 2, tens, GREEN);
	drawDigit(img, X + WIDTH + GAP, y, WIDTH, TEXT_HEIGHT, 2, ones, GREEN);
}

enum class Side { MIDDLE, LEFT, RIGHT };

// Strafzeit 0..199 s, mitten in der unteren Hälfte oder in der Mitte einer Seite.
// SMALL (50 % der Tore): zwei passen nebeneinander. LARGER (70 %): nur eine.
struct PenaltySize { int width, height, thick; };
constexpr PenaltySize SMALL{5, 7, 1}, LARGER{7, 10, 2};
inline void drawPenalty(Image& img, int seconds, Color color, Side side, PenaltySize size) {
	const int WIDTH = size.width, HEIGHT = size.height, THICK = size.thick, GAP = 2, Y = SIZE / 2 + (SIZE / 2 - HEIGHT) / 2;
	const bool hundred = seconds >= 100;
	const int  digits  = seconds >= 10 ? 2 : 1;
	int total = digits * (WIDTH + GAP) - GAP + (hundred ? THICK + GAP : 0);
	if (seconds == 1) total = THICK;
	int x = ((side == Side::MIDDLE ? SIZE : SIZE / 2) - total) / 2;
	if (side == Side::RIGHT) x = SIZE - x - total;
	if (seconds == 1) { drawDigit(img, x, Y, THICK, HEIGHT, THICK, 1, color); return; }
	if (hundred)      { drawDigit(img, x, Y, THICK, HEIGHT, THICK, 1, color); x += THICK + GAP; }
	if (digits == 2) {
		const uint8_t tens = static_cast<uint8_t>(seconds / 10 % 10);
		drawDigit(img, x - (tens == 1 ? 2 : 0), Y, WIDTH, HEIGHT, THICK, tens, color);
		x += WIDTH + GAP;
	}
	drawDigit(img, x, Y, WIDTH, HEIGHT, THICK, static_cast<uint8_t>(seconds % 10), color);
}

struct Team {
	const char* name;
	uint8_t  goals;
	bool     no_goals;          // "--" (Vorbereitung)
	bool     goals_hidden;      // dunkel (Blinken nach dem Seitenwechsel)
	int      penalty1, penalty2; // Sekunden, NO_PENALTY = keine (0 bleibt nach dem Ablauf kurz stehen)
	bool     pair;              // es gab zwei zugleich: jede behält Seite und Farbe, bis beide vorbei sind
	bool     only_one;          // nur die kürzere zeigen, dafür größer
	uint32_t name_ms;
	uint32_t name_tempo;        // Prozent
};
constexpr int NO_PENALTY = -1;

inline void drawTeam(Image& img, const Team& t) {
	img.clear();
	const bool first = t.penalty1 >= 0, second = t.penalty2 >= 0, penalty = first || second;
	if (!penalty) drawName(img, t.name, t.name_ms, t.name_tempo);
	if (!t.goals_hidden) drawGoals(img, penalty ? TOP_Y : BOTTOM_Y, t.goals, t.no_goals);
	const Color color2 = t.pair ? YELLOW : RED;
	if (t.only_one) {
		if (first && (!second || t.penalty1 <= t.penalty2)) drawPenalty(img, t.penalty1, RED, Side::MIDDLE, LARGER);
		else if (second)                                    drawPenalty(img, t.penalty2, color2, Side::MIDDLE, LARGER);
		return;
	}
	if (first)  drawPenalty(img, t.penalty1, RED,    t.pair ? Side::LEFT  : Side::MIDDLE, SMALL);
	if (second) drawPenalty(img, t.penalty2, color2, t.pair ? Side::RIGHT : Side::MIDDLE, SMALL);
}

// Shot Clock formatfüllend: ab 10 s grün, darunter eine größere rote Ziffer. off = "--" in Rot
inline void drawShotClock(Image& img, uint8_t seconds, bool off) {
	img.clear();
	if (off || seconds >= 10) {
		const uint8_t tens = off ? DASH : seconds / 10 % 10, ones = off ? DASH : seconds % 10;
		const Color color = off ? RED : GREEN;
		drawDigit(img, tens == 1 ? -3 : 0, 0, 15, SIZE, 4, tens, color);
		drawDigit(img, 17, 0, 15, SIZE, 4, ones, color);
	} else if (seconds == 1) {
		drawDigit(img, (SIZE - 6) / 2, 0, 6, SIZE, 6, 1, RED);
	} else {
		drawDigit(img, 4, 0, 24, SIZE, 6, seconds, RED);
	}
}

} // namespace PanelBild
