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

bool ProtocolParser::parseThreeDigits(const uint8_t* ptr, uint8_t& out_val) {
	uint8_t low = 0;
	if ((ptr[0] != '0' && ptr[0] != '1') || !parseTwoDigits(ptr + 1, low)) return false;
	out_val = static_cast<uint8_t>((ptr[0] - '0') * 100 + low);
	return true;
}

bool ProtocolParser::parseName(const uint8_t* ptr, size_t len, char* out) {
	for (size_t i = 0; i < len; ++i) {
		const char c = static_cast<char>(ptr[i]);
		if (!((c >= '0' && c <= '9') || (c >= 'A' && c <= ']') || c == ' ')) return false;
		out[i] = c;
	}
	out[len] = '\0';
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
	const bool has_names = (len >= MIN_LENGTH);       // neues Format mit Teamnamen, Länge je nach Namen
	const bool has_shot = has_names || (len == EXPECTED_LENGTH);   // 37 Byte = altes Format ohne Shot Clock
	constexpr size_t PREAMBLE_LEN = 10;
	constexpr size_t PAYLOAD_START = 10;
	const size_t PAYLOAD_END = has_names ? len - 10 : has_shot ? 30 : 27;   // exklusiv
	const size_t CHECKSUM_POS = PAYLOAD_END;         // 2 Hex-Zeichen
	const size_t POSTFIX_POS = CHECKSUM_POS + 2;     // "FFFFFFFF" (8 Bytes)

	// 1. Länge prüfen
	if (!has_shot && len != OLD_LENGTH) {
		return false;
	}

	// 2. Start- und End-Delimiter prüfen
	if (std::memcmp(data, "ABABABABAB", PREAMBLE_LEN) != 0) {
		return false;
	}
	if (std::memcmp(data + POSTFIX_POS, "FFFFFFFF", 8) != 0) {
		return false;
	}

	// Aufbaulayout (60 Byte + Namen):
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
	// [30..41]  Strafzeiten 1_1, 1_2, 2_1, 2_2 in Sekunden (je 3), 000 = keine
	// [42]      Strafzeiten zugleich (1): 2 = beide nebeneinander, 1 = nur die kürzere
	// [43..45]  Tempo der Laufschrift in Prozent (3), 100 = normal
	// [46..47]  Länge Name 1 (2): 00..30
	// [48..49]  Länge Name 2 (2)
	// [50..]    Name 1, direkt dahinter Name 2. Umlaute nach DIN 66003: [ = Ä, \ = Ö, ] = Ü
	// danach    pruefsumme (2 Hex), "FFFFFFFF" (8)
	// Format bis v0.18 (40 Byte): nach [29] folgt gleich die Prüfsumme. Ältestes (37 Byte): auch ohne [27..29]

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

	next.score_left  = t1;
	next.score_right = t2;

	// Strafzeiten in Sekunden und Teamnamen. data[21..24] (nur an/aus) wird dafür nicht gebraucht.
	if (has_names) {
		if (!parseThreeDigits(&data[30], next.penalty1_1) || !parseThreeDigits(&data[33], next.penalty1_2) ||
			!parseThreeDigits(&data[36], next.penalty2_1) || !parseThreeDigits(&data[39], next.penalty2_2)) return false;
		if (data[42] != '1' && data[42] != '2') return false;
		next.penalty_slots = static_cast<uint8_t>(data[42] - '0');
		if (!parseThreeDigits(&data[43], next.name_tempo)) return false;
		uint8_t len1 = 0, len2 = 0;
		if (!parseTwoDigits(&data[46], len1) || !parseTwoDigits(&data[48], len2)) return false;
		if (len1 > Config::NAME_CHARS_MAX || len2 > Config::NAME_CHARS_MAX || len != MIN_LENGTH + len1 + len2) return false;
		if (!parseName(&data[50], len1, next.name1) || !parseName(&data[50 + len1], len2, next.name2)) return false;
	}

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