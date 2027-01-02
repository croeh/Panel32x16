#pragma once
#include "config.hpp"
#include "protocol.hpp"
#include "seitenwechsel.hpp"
#include "hardware/pio.h"

// Die vier 32x32-Panels: Team links, Team rechts, Shot Clock links, Shot Clock rechts, je an einem eigenen GPIO.
// Jeder Pico steuert immer alle vier an, angeschlossen wird, was dort gebraucht wird: überall dieselbe Firmware.
// Gesendet wird per DMA im Hintergrund, alle vier gleichzeitig (ein Bild dauert rund 31 ms).
class Panels {
public:
	void init(PIO pio);
	void showTest();                            // jedes Panel zeigt seine Aufgabe: TL, TR, SL, SR
	void setState(const ScoreboardState& state, uint32_t now_ms);   // bei jedem gültigen Telegramm
	void clear() { on_ = false; test_ = false; }        // dunkel, spätestens mit dem nächsten Bild
	void setBrightLevel(uint8_t level);         // Stufe 0..9
	void update(uint32_t now_ms);               // in jedem Schleifendurchlauf: zeichnet und sendet das nächste Bild

private:
	struct Penalty {
		uint8_t  last = 0;                      // letzter Wert aus dem Telegramm
		bool     zero = false;                  // abgelaufen, die 0 steht noch
		uint32_t zero_ms = 0;
		int      shown = -1;                    // angezeigte Sekunden, -1 = keine
		void update(uint8_t seconds, bool allowed, uint32_t now_ms);
	};
	struct TeamView {                           // je Mannschaft, unabhängig von der Seite
		char     name[Config::NAME_CHARS_MAX + 1] = "";
		bool     name_shown = false;
		uint32_t name_start_ms = 0;
		bool     pair = false;                  // es liefen zwei Strafzeiten zugleich
		Penalty  penalty1, penalty2;
	};
	void updateTeamView(TeamView& view, const char* name, uint8_t seconds1, uint8_t seconds2, uint32_t now_ms);

	PIO      pio_ = nullptr;
	int      dma_[Config::NUM_PANELS] = {};
	uint8_t  brightness_ = 0;
	bool     on_ = false, test_ = false;
	bool     goals_hidden_ = false;
	uint32_t last_ms_ = 0;
	TeamView views_[2];                         // Team 1, Team 2
	ScoreboardState state_{};
	SideChangeBlink side_blink_{Config::SIDE_BLINK_HALF_MS, Config::SIDE_BLINK_COUNT};
	uint32_t framebuffer_[Config::NUM_PANELS][Config::PANEL_LEDS] = {};
};
