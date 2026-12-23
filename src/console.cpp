#include "console.hpp"
#include "siebenSeg.hpp"
#include "siebenSeg_test.hpp"   // SIEBENSEG_TEST
#include "pico/stdlib.h"
#include <cstdio>
#include <cstring>

namespace {
char   g_line[64];
size_t g_len = 0;

void execute(char* line) {
	char copy[sizeof(g_line)];
	std::strcpy(copy, line);              // SiebenSeg_command zerlegt die Zeile
	if (SiebenSeg_command(copy)) return;
#ifdef SIEBENSEG_TEST
	SiebenSegTest_execute(line);
#else
	printf("[7S] unbekannt - '7Sanimation ?' fuer Hilfe\n");
#endif
}
} // namespace

void Console_poll() {
	int ch;
	while ((ch = getchar_timeout_us(0)) != PICO_ERROR_TIMEOUT) {
		if (ch == '\r' || ch == '\n') {
			if (g_len > 0) {
				putchar('\n');
				g_line[g_len] = '\0';
				execute(g_line);
				g_len = 0;
			}
		} else if (ch == 0x7F || ch == 0x08) {          // Rücktaste
			if (g_len > 0) { --g_len; printf("\b \b"); }
		} else if (g_len < sizeof(g_line) - 1 && ch >= 0x20 && ch < 0x7F) {
			g_line[g_len++] = static_cast<char>(ch);
			putchar(ch);                                // Echo, damit man sieht, was man tippt
		}
	}
}
