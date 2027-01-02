#pragma once
#include <cstdint>
#include <cstddef>
#include <string_view>
#include "config.hpp"

struct ScoreboardState {
	bool	 valid		 = false;
	bool	 aktiv		 = false;
	uint8_t	 minutes	 = 0;
	uint8_t	 seconds	 = 0;
	bool	 timeout	 = false;
	bool	 second_half = false; // false = 1. HZ, true = 2. HZ
	uint8_t	 score_left	 = 0;	  // Tore1 (0..99)
	uint8_t	 score_right = 0;	  // Tore2 (0..99)

	char	 name1[Config::NAME_CHARS_MAX + 1] = "";      // Teamnamen, nur im neuen Format (Umlaute nach DIN 66003: [ = Ä, \\ = Ö, ] = Ü)
	char	 name2[Config::NAME_CHARS_MAX + 1] = "";
	uint8_t	 name_tempo = 100;    // Tempo der Laufschrift in Prozent des eigenen Werts
	uint8_t	 penalty_slots = 2;   // 2 = zwei Strafzeiten nebeneinander, 1 = nur die kürzere, dafür größer

	// Strafzeiten: Restsekunden, 0 = keine (2 pro Team). Nur im neuen Format, sonst 0
	uint8_t	 penalty1_1 = 0;      // Team1 Hauptstrafe
	uint8_t	 penalty1_2 = 0;      // Team1 Zusatzstrafe
	uint8_t	 penalty2_1 = 0;      // Team2 Hauptstrafe
	uint8_t	 penalty2_2 = 0;      // Team2 Zusatzstrafe
	uint8_t	 led_bright = 4;      // LED-Helligkeit 0..9 (9 = 100 %), Standard Stufe 4
	uint8_t	 phase = 2;           // Spielphase: 1 Vorbereitung, 2 1.HZ, 3 Pause, 4 2.HZ, 5 Spielende
	bool	 has_shot = false;      // Telegramm enthält die Shot Clock (40-Byte-Format)
	bool	 shot_off = false;      // Shot Clock zeigt "--" (RESET bei Restspielzeit <= 60 s)
	uint8_t	 shot_clock = 0;        // Shot Clock in Sekunden (0..60)
	bool	 shot_running = false;  // Shot Clock zählt gerade
	char	 extra_fields[16] = {0}; // Platz für weitere Bytes bei Protokollerweiterung
};

class ProtocolParser {
public:
	static constexpr size_t MIN_LENGTH      = 60; // neues Format: 60 Byte + beide Teamnamen
	static constexpr size_t EXPECTED_LENGTH = 40; // bis v0.18 - wird weiterhin verstanden
	static constexpr size_t OLD_LENGTH      = 37; // bis v0.10, ohne Shot Clock - wird weiterhin verstanden

	// Parst ein ASCII-Telegramm (ab 60 Byte, älter 40 und 37 Byte) und prüft Header, Footer und XOR-Prüfsumme
	static bool parse(const uint8_t* data, size_t len, ScoreboardState& out_state);

private:
	static uint8_t calcXorChecksum(const uint8_t* data, size_t start, size_t end_exclusive);
	static int hexCharToInt(char c);
	static bool parseTwoDigits(const uint8_t* ptr, uint8_t& out_val);
	static bool parseThreeDigits(const uint8_t* ptr, uint8_t& out_val);    // 000..199
	static bool parseName(const uint8_t* ptr, size_t len, char* out);      // A-Z, 0-9, Umlaute, Leerzeichen
};