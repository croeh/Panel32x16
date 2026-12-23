#pragma once
// Befehle über die USB-Debugschnittstelle (z. B. screen /dev/tty.usbmodem* 115200, VS-Code-Monitor mit CRLF).
// Immer verfügbar:      7Sanimation <nr> <ms> <aktiv>   (siehe siebenSeg.hpp)
// Nur mit SIEBENSEG_TEST: seg ..., log ...               (siehe siebenSeg_test.hpp)

// Liest wartende Zeichen (nicht blockierend) und führt fertige Zeilen aus. In jedem Schleifendurchlauf aufrufen.
void Console_poll();
