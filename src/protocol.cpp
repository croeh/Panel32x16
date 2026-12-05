#include "protocol.hpp"
#include <cstring>

int ProtocolParser::hexCharToInt(char c) {
	if (c >= '0' && c <= '9') return c - '0';
	if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
	if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
	return -1;
}

bool ProtocolParser::parseTwoDigits(const uint8_t* ptr, uint8_t& out_val) {
	if (ptr[0] < '0' || ptr[0] > '9' || ptr[1] < '0' || ptr[1] > '9') {
		return false;
	}
	out_val = static_cast<uint8_t>((ptr[0] - '0') * 10 + (ptr[1] - '0'));
	return true;
}

uint8_t ProtocolParser::calcXorChecksum(const uint8_t* data, size_t start, size_t end_exclusive) {
	uint8_t x = 0;
	for (size_t i = start; i < end_exclusive; ++i) {
		x ^= data[i];
	}
	return x;
}

bool ProtocolParser::parse(const uint8_t* data, size_t len, ScoreboardState& out_state) {
	// 1. Länge prüfen
	if (len != EXPECTED_LENGTH) {
		return false;
	}

	// 2. Start- und End-Delimiter prüfen
	if (std::memcmp(data, "ABABABABAB", 10) != 0) {
		return false;
	}
	if (std::memcmp(data + 39, "FFFFFFFF", 8) != 0) {
		return false;
	}

	// Aufbaulayout (43 Byte gesamt):
	// [0..9]	"ABABABABAB" (10)
	// [10]		aktiv (1)
	// [11..12] mm (2)
	// [13..14] ss (2)
	// [15]		timeout (1)
	// [16]		halbzeit (1)
	// [17..18] tore1 (2)
	// [19..20] tore2 (2)
	// [21]		penalty1_1 (1)    // Team 1 Hauptstrafe
	// [22]		penalty1_2 (1)    // Team 1 Zusatzstrafe
	// [23]		penalty2_1 (1)    // Team 2 Hauptstrafe
	// [24]		penalty2_2 (1)    // Team 2 Zusatzstrafe
	// [25]		LED_bright (1)    // LED-Helligkeit 0..9
	// [26..27] pruefsumme (2 Hex)
	// [28..37] "FFFFFFFF" (10)

	// 3. XOR-Prüfsumme über die Nutzdaten [10..25] berechnen und mit [26..27] vergleichen
	int hi = hexCharToInt(static_cast<char>(data[26]));
	int lo = hexCharToInt(static_cast<char>(data[27]));
	if (hi < 0 || lo < 0) {
		return false;
	}
	uint8_t received_checksum = static_cast<uint8_t>((hi << 4) | lo);
	uint8_t computed_checksum = calcXorChecksum(data, 10, 26);

	if (received_checksum != computed_checksum) {
		return false;
	}

	// 4. Felder extrahieren
	ScoreboardState next{};
	next.valid		 = true;
	next.aktiv		 = (data[10] == '1');
	next.timeout	 = (data[15] == '1');
	next.second_half = (data[16] == '1');

	if (!parseTwoDigits(&data[11], next.minutes)) return false;
	if (!parseTwoDigits(&data[13], next.seconds)) return false;

	uint8_t t1 = 0, t2 = 0;
	if (!parseTwoDigits(&data[17], t1)) return false;
	if (!parseTwoDigits(&data[19], t2)) return false;

	// Tore auf 0..9 begrenzen (einstellige Darstellung)
	next.score_left	 = (t1 > 9) ? 9 : t1;
	next.score_right = (t2 > 9) ? 9 : t2;

	// Strafzeiten parsen (jeweils Haupt- und Zusatzstrafe für beide Teams)
	if (data[21] >= '0' && data[21] <= '9') next.penalty1_1 = data[21] - '0';
	if (data[22] >= '0' && data[22] <= '9') next.penalty1_2 = data[22] - '0';
	if (data[23] >= '0' && data[23] <= '9') next.penalty2_1 = data[23] - '0';
	if (data[24] >= '0' && data[24] <= '9') next.penalty2_2 = data[24] - '0';

	// LED-Helligkeit direkt auslesen
	next.extra_fields[0] = data[25]; // LED_bright

	out_state = next;
	return true;
}