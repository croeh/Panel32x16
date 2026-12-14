#pragma once
#include <cstdint>
#include <cstddef>
#include <string_view>

struct ScoreboardState {
	bool	 valid		 = false;
	bool	 aktiv		 = false;
	uint8_t	 minutes	 = 0;
	uint8_t	 seconds	 = 0;
	bool	 timeout	 = false;
	bool	 second_half = false; // false = 1. HZ, true = 2. HZ
	uint8_t	 score_left	 = 0;	  // Tore1 (0..9)
	uint8_t	 score_right = 0;	  // Tore2 (0..9)

	// Erweiterter Protokoll-Felderplan: penalty als 4 Byte (2 pro Team, jede mit Haupt- und Zusatzstrafe)
	uint8_t	 penalty1_1 = 0;      // Team1 Hauptstrafe
	uint8_t	 penalty1_2 = 0;      // Team1 Zusatzstrafe
	uint8_t	 penalty2_1 = 0;      // Team2 Hauptstrafe
	uint8_t	 penalty2_2 = 0;      // Team2 Zusatzstrafe
	uint8_t	 led_bright = 4;      // LED-Helligkeit 0..9 (9 = 100 %), Standard Stufe 4
	uint8_t	 phase = 2;           // Spielphase: 1 Vorbereitung, 2 1.HZ, 3 Pause, 4 2.HZ, 5 Spielende
	char	 extra_fields[16] = {0}; // Platz für weitere Bytes bei Protokollerweiterung
};

class ProtocolParser {
public:
	static constexpr size_t EXPECTED_LENGTH = 37;

	// Parst ein 37-Byte ASCII-Telegramm und prüft Header, Footer und XOR-Prüfsumme
	static bool parse(const uint8_t* data, size_t len, ScoreboardState& out_state);

private:
	static uint8_t calcXorChecksum(const uint8_t* data, size_t start, size_t end_exclusive);
	static int hexCharToInt(char c);
	static bool parseTwoDigits(const uint8_t* ptr, uint8_t& out_val);
};