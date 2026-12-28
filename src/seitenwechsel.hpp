#pragma once
#include <cstdint>

// Lässt die Tore nach einem Seitenwechsel kurz blinken, damit er auch bei Gleichstand (z. B. 0:0) zu sehen ist.
// Erkennt den Wechsel am Feld "halbzeit" (= Tore getauscht) aufeinanderfolgender Telegramme.
class SideChangeBlink {
public:
	SideChangeBlink(uint32_t half_period_ms, uint8_t count) : half_ms_(half_period_ms), count_(count) {}

	// Bei jedem Telegramm aufrufen. scores_shown = false: es sind keine Tore zu sehen (Phase 1), kein Blinken.
	// Liefert true, wenn die Tore gerade dunkel sein sollen (jedes Blinken beginnt dunkel).
	bool scoresHidden(bool swapped, bool scores_shown, uint32_t now_ms) {
		const bool changed = known_ && swapped != swapped_;
		known_   = true;            // das erste Telegramm nach dem Einschalten ist kein Wechsel
		swapped_ = swapped;
		if (!scores_shown) {
			active_ = false;
			return false;
		}
		if (changed) {
			active_   = true;
			start_ms_ = now_ms;
		}
		if (!active_) return false;
		const uint32_t step = (now_ms - start_ms_) / half_ms_;
		if (step >= 2u * count_) {
			active_ = false;
			return false;
		}
		return step % 2 == 0;
	}

private:
	uint32_t half_ms_;
	uint8_t  count_;
	uint32_t start_ms_ = 0;
	bool     known_    = false;
	bool     swapped_  = false;
	bool     active_   = false;
};
