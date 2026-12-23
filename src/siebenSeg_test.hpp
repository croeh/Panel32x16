#pragma once
// =============================================================================
// SIEBENSEG_TEST - Testfunktion für die 7-Segment-Anzeige (Stromsparen ausprobieren)
//
// Nur aktiv, wenn mit  cmake -B build -DSIEBENSEG_TEST=ON  gebaut wurde.
// Mit -DSIEBENSEG_TEST=OFF ist der komplette Testcode aus der Firmware entfernt;
// übrig bleibt nur LOG_VERBOSE(), das dann immer true ist.
//
// Befehle über die USB-Debugschnittstelle (z. B. screen /dev/tty.usbmodem* 115200):
//   seg <frequenz> <programm> <farbe>   z. B. "seg 100 1 g"
//   seg off                             zurück zum Normalbetrieb
//   seg digit <0..9> | seg digit off    Testziffer festhalten / freigeben
//   seg ?                               Hilfe und aktuelle Einstellung
//   log off | log on                    häufige Meldungen (Heartbeat, Telegramme) stumm/laut
// =============================================================================

#ifdef SIEBENSEG_TEST

// Führt eine Befehlszeile aus ("seg ...", "log ..."); die Zeile liest console.cpp.
void SiebenSegTest_execute(char* line);

// Zeichnet die 7-Segment-Anzeige im Testmodus neu. In jedem Schleifendurchlauf aufrufen.
void SiebenSegTest_poll();

// true = Testmodus aktiv; dann zeichnet nur noch der Test die 7-Segment-Anzeige
bool SiebenSegTest_active();

// false nach "log off"
bool SiebenSegTest_logVerbose();

#define LOG_VERBOSE() SiebenSegTest_logVerbose()

#else

#define LOG_VERBOSE() true

#endif
