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
	const bool has_shot = (len == EXPECTED_LENGTH);   // 40 Byte; 37 Byte = altes Format ohne Shot Clock
	constexpr size_t PREAMBLE_LEN = 10;
	constexpr size_t PAYLOAD_START = 10;
	const size_t PAYLOAD_END = has_shot ? 30 : 27;   // exklusiv -> 20 (alt 17) Bytes
	const size_t CHECKSUM_POS = PAYLOAD_END;         // 2 Hex-Zeichen
	const size_t POSTFIX_POS = CHECKSUM_POS + 2;     // "FFFFFFFF" (8 Bytes)

	// 1. Länge prüfen
	if (len != EXPECTED_LENGTH && len != OLD_LENGTH) {
		return false;
	}

	// 2. Start- und End-Delimiter prüfen
	if (std::memcmp(data, "ABABABABAB", PREAMBLE_LEN) != 0) {
		return false;
	}
	if (std::memcmp(data + POSTFIX_POS, "FFFFFFFF", 8) != 0) {
		return false;
	}

	// Aufbaulayout (40 Byte gesamt):
	// [0..9]    "ABABABABAB" (10)
	// [10]      aktiv (1)
	// [11..12]  mm (2)
	// [13..14]  ss (2)
	// [15]      timeout (1)
	// [16]      halbzeit (1)
	// [17..18]  tore1 (2)
	// [19..20]  tore2 (2)
	// [21]      penalty1_1 (1)
	// [22]      penalty1_2 (1)
	// [23]      penalty2_1 (1)
	// [24]      penalty2_2 (1)
	// [25]      LED_bright (1)
	// [26]      phase (1): 1 Vorbereitung, 2 1.HZ, 3 Pause, 4 2.HZ, 5 Spielende
	// [27..28]  shot clock (2): "00".."60" oder "--"
	// [29]      shot zählt (1)
	// [30..31]  pruefsumme (2 Hex)
	// [32..39]  "FFFFFFFF" (8)
	// Altes Format (37 Byte): ohne [27..29], Prüfsumme ab [27]

	// 3. XOR-Prüfsumme über die Nutzdaten berechnen und vergleichen
	int hi = hexCharToInt(static_cast<char>(data[CHECKSUM_POS]));
	int lo = hexCharToInt(static_cast<char>(data[CHECKSUM_POS + 1]));
	if (hi < 0 || lo < 0) {
		return false;
	}
	const uint8_t received_checksum = static_cast<uint8_t>((hi << 4) | lo);
	const uint8_t computed_checksum = calcXorChecksum(data, PAYLOAD_START, PAYLOAD_END);

	if (received_checksum != computed_checksum) {
		return false;
	}

	// 4. Felder extrahieren
	ScoreboardState next{};
	next.valid       = true;
	next.aktiv       = (data[10] == '1');
	next.timeout     = (data[15] == '1');
	next.second_half = (data[16] == '1');

	if (!parseTwoDigits(&data[11], next.minutes)) return false;
	if (!parseTwoDigits(&data[13], next.seconds)) return false;

	uint8_t t1 = 0, t2 = 0;
	if (!parseTwoDigits(&data[17], t1)) return false;
	if (!parseTwoDigits(&data[19], t2)) return false;

	// Tore auf 0..9 begrenzen (einstellige Darstellung)
	next.score_left  = (t1 > 9) ? 9 : t1;
	next.score_right = (t2 > 9) ? 9 : t2;

	// Strafzeiten parsen
	if (data[21] >= '0' && data[21] <= '9') next.penalty1_1 = static_cast<uint8_t>(data[21] - '0');
	if (data[22] >= '0' && data[22] <= '9') next.penalty1_2 = static_cast<uint8_t>(data[22] - '0');
	if (data[23] >= '0' && data[23] <= '9') next.penalty2_1 = static_cast<uint8_t>(data[23] - '0');
	if (data[24] >= '0' && data[24] <= '9') next.penalty2_2 = static_cast<uint8_t>(data[24] - '0');

	// LED-Helligkeit (ASCII '0'..'9' -> falls Zahlenwert 0..9 benötigt wird: data[25] - '0')
	next.extra_fields[0] = data[25];
	if (data[25] >= '0' && data[25] <= '9') next.led_bright = static_cast<uint8_t>(data[25] - '0');

	// Spielphase 1..5 (Pflichtfeld)
	if (data[26] < '1' || data[26] > '5') return false;
	next.phase = static_cast<uint8_t>(data[26] - '0');

	// Shot Clock (nur im 40-Byte-Format)
	if (has_shot) {
		next.has_shot = true;
		next.shot_off = (data[27] == '-' && data[28] == '-');
		if (!next.shot_off && !parseTwoDigits(&data[27], next.shot_clock)) return false;
		next.shot_running = (data[29] == '1');
	}

	out_state = next;
	return true;
}