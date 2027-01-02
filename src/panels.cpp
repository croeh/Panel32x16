#include "panels.hpp"
#include "panel_bild.hpp"
#include "config.hpp"
#include "ws2812.pio.h"
#include "hardware/dma.h"
#include <cstring>

void Panels::init(PIO pio) {
	pio_ = pio;
	const uint offset = pio_add_program(pio, &ws2812_program);
	for (uint i = 0; i < Config::NUM_PANELS; ++i) {
		ws2812_program_init(pio, i, offset, Config::PANEL_PINS[i], 800000.0f);
		dma_[i] = dma_claim_unused_channel(true);
		dma_channel_config c = dma_channel_get_default_config(static_cast<uint>(dma_[i]));
		channel_config_set_transfer_data_size(&c, DMA_SIZE_32);
		channel_config_set_read_increment(&c, true);
		channel_config_set_write_increment(&c, false);
		channel_config_set_dreq(&c, pio_get_dreq(pio, i, true));
		dma_channel_configure(static_cast<uint>(dma_[i]), &c, &pio->txf[i], framebuffer_[i], Config::PANEL_LEDS, false);
	}
	setBrightLevel(Config::DEFAULT_BRIGHT_LEVEL);
}

void Panels::setBrightLevel(uint8_t level) {
	if (level > 9) return;
	brightness_ = static_cast<uint8_t>(Config::BRIGHTNESS * Config::BRIGHTNESS_PERCENT_LUT[level] / 100U);
}

void Panels::showTest() {
	on_ = true;
	test_ = true;
}

void Panels::Penalty::update(uint8_t seconds, bool allowed, uint32_t now_ms) {
	// Abgelaufen ist sie nur, wenn sie vorher bei 1 stand (oder 2, falls ein Telegramm fehlt). Am Bedienpult gelöschte
	// Strafzeiten und ein neues Spiel lassen keine 0 stehen.
	if (seconds > 0 || !allowed) zero = false;
	else if (last == 1 || last == 2) { zero = true; zero_ms = now_ms; }
	if (zero && now_ms - zero_ms >= Config::PENALTY_ZERO_MS) zero = false;
	last  = seconds;
	shown = seconds > 0 ? seconds : zero ? 0 : -1;
}

void Panels::updateTeamView(TeamView& view, const char* name, uint8_t seconds1, uint8_t seconds2, uint32_t now_ms) {
	const bool allowed = state_.phase != 1;
	view.penalty1.update(seconds1, allowed, now_ms);
	view.penalty2.update(seconds2, allowed, now_ms);
	const bool first = view.penalty1.shown >= 0, second = view.penalty2.shown >= 0, shown = !first && !second;
	if (std::strcmp(view.name, name) != 0 || (shown && !view.name_shown)) view.name_start_ms = now_ms;  // von vorn
	std::strcpy(view.name, name);
	view.name_shown = shown;
	if (first && second) view.pair = true;
	else if (shown)      view.pair = false;
}

void Panels::setState(const ScoreboardState& state, uint32_t now_ms) {
	if (!on_ || test_) views_[0].name_shown = views_[1].name_shown = false;     // war dunkel: Name von vorn
	state_ = state;
	on_    = state.aktiv;
	test_  = false;
	updateTeamView(views_[0], state.name1, state.penalty1_1, state.penalty1_2, now_ms);
	updateTeamView(views_[1], state.name2, state.penalty2_1, state.penalty2_2, now_ms);
	goals_hidden_ = side_blink_.scoresHidden(state.second_half, state.phase != 1, now_ms);
}

void Panels::update(uint32_t now_ms) {
	if (pio_ == nullptr || now_ms - last_ms_ < Config::PANEL_FRAME_MS) return;
	for (int channel : dma_) if (dma_channel_is_busy(static_cast<uint>(channel))) return;
	last_ms_ = now_ms;      // Bilddauer 31 ms, danach bleibt bis zum nächsten Bild Zeit für den Reset der LEDs

	using namespace PanelBild;
	static Image img;       // 1 KB, nicht auf den Stack
	static constexpr const char* TEST[Config::NUM_PANELS] = {"TL", "TR", "SL", "SR"};
	for (uint i = 0; i < Config::NUM_PANELS; ++i) {
		img.clear();
		if (on_ && test_) {
			drawName(img, TEST[i], 0);
		} else if (on_ && i < 2) {
			const bool team2 = (i == 1) != state_.second_half;      // Seiten getauscht: Team 2 links
			const TeamView& view = views_[team2 ? 1 : 0];
			Team t{};
			t.name         = view.name;
			t.goals        = team2 ? state_.score_right : state_.score_left;
			t.no_goals     = state_.phase == 1;
			t.goals_hidden = goals_hidden_;
			t.penalty1     = view.penalty1.shown;
			t.penalty2     = view.penalty2.shown;
			t.pair         = view.pair;
			t.only_one     = state_.penalty_slots == 1;
			t.name_ms      = now_ms - view.name_start_ms;
			t.name_tempo   = state_.name_tempo;
			drawTeam(img, t);
		} else if (on_ && state_.has_shot && (state_.phase == 2 || state_.phase == 4)) {
			drawShotClock(img, state_.shot_clock, state_.shot_off);
		}
		const uint32_t level = brightness_;
		for (int y = 0; y < SIZE; ++y) {
			for (int x = 0; x < SIZE; ++x) {
				const uint8_t c = img.px[y][x];
				framebuffer_[i][chainIndex(x, y)] = (c & GREEN ? level << 24 : 0U) | (c & RED ? level << 16 : 0U);
			}
		}
	}
	for (uint i = 0; i < Config::NUM_PANELS; ++i) {
		dma_channel_set_read_addr(static_cast<uint>(dma_[i]), framebuffer_[i], true);
	}
}
