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

	// Reserviert für künftige Protokoll-Erweiterungen
	uint8_t	 penalty1	 = 0;
	uint8_t	 penalty2	 = 0;
	char	 extra_fields[16] = {0}; // Platz für weitere Bytes bei Protokollerweiterung
};

class ProtocolParser {
public:
	static constexpr size_t EXPECTED_LENGTH = 35;

	// Parst ein 35-Byte ASCII-Telegramm und prüft Header, Footer und XOR-Prüfsumme
	static bool parse(const uint8_t* data, size_t len, ScoreboardState& out_state);

private:
	static uint8_t calcXorChecksum(const uint8_t* data, size_t start, size_t end_exclusive);
	static int hexCharToInt(char c);
	static bool parseTwoDigits(const uint8_t* ptr, uint8_t& out_val);
};