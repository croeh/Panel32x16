/**
 * ============================================================================
 * Datei:        siebenSeg_impl.cpp
 * Zielplattform: RP2350 via PIO Programmierung (Pico C)
 * Thema:        7-Segment-Anzeige mit Helligkeitskontrolle über WS2812B
 *
 * ARCHITEKTUR-ERLÄUTERUNG FÜR RP2350 SCOREBOARD
 * ----------------------------------------------------------------------------
 * 1. Segment- und LED-Layout:
 *    Die Anzeige besteht aus 7 Segmenten in alphabetischer Reihenfolge:
 *      Index 0 -> 'a' (oben waagerecht)
 *      Index 1 -> 'b' (oben rechts senkrecht)
 *      Index 2 -> 'c' (unten rechts senkrecht)
 *      Index 3 -> 'd' (unten waagerecht)
 *      Index 4 -> 'e' (unten links senkrecht)
 *      Index 5 -> 'f' (oben links senkrecht)
 *      Index 6 -> 'g' (Mitte waagerecht)
 *
 *    Jedes Segment besitzt 8 LEDs, globaler Index für Segment s und LED i:
 *      globalIndex = s * 8 + i
 *
 * 2. Zifferndarstellung (0-9):
 *    Über eine Bitmaske (SEG_A .. SEG_G) wird festgelegt, welche Segmente bei
 *    einer Ziffer leuchten. Beispiel für '3': Segmente "abcdg".
 *
 * 3. Helligkeitsstufen (Bright 0-10) und Erweiterbarkeit:
 *    Eine übergeordnete Funktion ruft setBrightLevel(level) mit Werten 0..10 auf.
 *    Jede Stufe ist in der Tabelle BRIGHT_PROFILES hinterlegt.
 *
 * 4. Startup-Test (runStartupTest()):
 *    Schaltet nacheinander jedes Segment ('a' bis 'g') für ca. 500 ms ein und aus.
 *
 * 5. HINWIS ZUM PIO WS2812B:
 *    Die Funktion packGrb() umrechnet GRB-Werte in den PIO-Format für SM0.
 * ============================================================================
 */

#include "siebenSeg.hpp"
#include "matrix.hpp"
#include <stdio.h>

// ---------------------------------------------------------------------------
// Hardware-Konfiguration (PIOSpezifisch anpassen, falls anders)
// ---------------------------------------------------------------------------
constexpr uint8_t LEDS_PER_SEGMENT     = 8;   // WS2816 String pro Segment
constexpr unsigned long STEP_DURATION_MS    = 500; // 0,5 Sekunden pro Segment

// Grundfarbe (Weiß; für andere Farben RGB-Werte anpassen)
constexpr uint32_t WHITE_COLOR_GRB = 0xFF00FFULL; // G=255, R=255, B=255

// ---------------------------------------------------------------------------
// Segment-Definitionen (a-g) und Bitmasken
// ---------------------------------------------------------------------------
enum SegmentIndex : uint8_t {
  SEG_IDX_A = 0, // oben waagerecht
  SEG_IDX_B = 1, // oben rechts senkrecht
  SEG_IDX_C = 2, // unten rechts senkrecht
  SEG_IDX_D = 3, // unten waagerecht
  SEG_IDX_E = 4, // unten links senkrecht
  SEG_IDX_F = 5, // oben links senkrecht
  SEG_IDX_G = 6  // Mitte waagerecht
};

constexpr uint8_t SEG_MASK_NONE = 0x00;
constexpr uint8_t SEG_MASK_A    = (1U << SEG_IDX_A);
constexpr uint8_t SEG_MASK_B    = (1U << SEG_IDX_B);
constexpr uint8_t SEG_MASK_C    = (1U << SEG_IDX_C);
constexpr uint8_t SEG_MASK_D    = (1U << SEG_IDX_D);
constexpr uint8_t SEG_MASK_E    = (1U << SEG_IDX_E);
constexpr uint8_t SEG_MASK_F    = (1U << SEG_IDX_F);
constexpr uint8_t SEG_MASK_G    = (1U << SEG_IDX_G);

// Hilfsfunktion: Erzeugt eine 8-Bit-LED-Maske aus 1-basierten LED-Nummern (1..8)
constexpr uint8_t leds1Based(const uint8_t* ledNumbers, size_t count) {
  uint8_t mask = 0;
  for (size_t i = 0; i < count; ++i) {
    if (ledNumbers[i] >= 1 && ledNumbers[i] <= LEDS_PER_SEGMENT) {
      mask |= static_cast<uint8_t>(1U << (ledNumbers[i] - 1));
    }
  }
  return mask;
}

// Vordefinierte 8-Bit-LED-Masken innerhalb eines Segments (1-basierte Nummern)
static const uint8_t LEDS_ALL_1_TO_8[]  = {1, 2, 3, 4, 5, 6, 7, 8};
static const uint8_t LEDS_4_5[]         = {4, 5};
static const uint8_t LEDS_1_2_7_8[]     = {1, 2, 7, 8};
static const uint8_t LEDS_1_4_5_8[]     = {1, 4, 5, 8};

static const uint8_t MASK_ALL_LEDS      = leds1Based(LEDS_ALL_1_TO_8, 8);
static const uint8_t MASK_LED_4_5       = leds1Based(LEDS_4_5, 2);
static const uint8_t MASK_LED_1_2_7_8   = leds1Based(LEDS_1_2_7_8, 4);
static const uint8_t MASK_LED_1_4_5_8   = leds1Based(LEDS_1_4_5_8, 4);

// ---------------------------------------------------------------------------
// Helligkeitsprofile (Bright 0 - 10) - erweiterbar
// ---------------------------------------------------------------------------
struct BrightProfile {
  uint8_t brightnessPercent; // 0..100 %
  uint8_t activeLedMask8;    // Bit i (0..7) = LED (i+1) im Segment aktiv
};

static const BrightProfile BRIGHT_PROFILES[] = {
  /* 0 */ {  10, MASK_ALL_LEDS    }, // Alle LEDs an -> 10 %
  /* 1 */ {  20, MASK_ALL_LEDS    }, // Alle LEDs an -> 20 %
  /* 2 */ {  33, MASK_ALL_LEDS    }, // Alle LEDs an -> 33 %
  /* 3 */ {  44, MASK_ALL_LEDS    }, // Alle LEDs an -> 44 %
  /* 4 */ {  55, MASK_ALL_LEDS    }, // Alle LEDs an -> 55 %
  /* 5 */ {  66, MASK_ALL_LEDS    }, // Alle LEDs an -> 66 %
  /* 6 */ {  77, MASK_ALL_LEDS    }, // Alle LEDs an -> 77 %
  /* 7 */ {  88, MASK_ALL_LEDS    }, // Alle LEDs an -> 88 %
  /* 8 */ {  90, MASK_ALL_LEDS    }, // Alle LEDs an -> 90 %
  /* 9 */ { 100, MASK_ALL_LEDS    }  // Alle LEDs an -> 100 %
};

constexpr uint8_t NUM_BRIGHT_PROFILES = sizeof(BRIGHT_PROFILES) / sizeof(BRIGHT_PROFILES[0]);

// Interne Hilfsfunktionen und Variable
static LedMatrix* g_matrix_ptr = nullptr;
static uint8_t current_brightness_level = 9; // Standard: Stufe 10 (100 %)

// ---------------------------------------------------------------------------
// Internes Protokoll-Format für Scoreboard-Zustand
// ----------------------------------------------------------------------------
// Die Struktur des UDP-Datenpakets in Main.cpp ist:
// 43 Byte ASCII-Telegramm mit Header, Daten und Footer
// Wir extrahieren die relevanten Werte (Minuten, Sekunden) aus dem Protokoll.

// ---------------------------------------------------------------------------
// Hilfsfunktionen für Matrix-API Integration
// ----------------------------------------------------------------------------

void initSevenSegment() {
  if (g_matrix_ptr == nullptr) return;
  
  g_matrix_ptr->clear();
}

void setBrightLevel(uint8_t level) {
  if (level >= NUM_BRIGHT_PROFILES) {
    return; // Ungültige Stufe ignorieren
  }
  
  current_brightness_level = level;
}

uint8_t getBrightLevel() {
  if (g_matrix_ptr == nullptr) return 9; // Default value
  
  return current_brightness_level;
}

void displayDigit(uint8_t digit) {
  if (digit > 9) {
    return; // Nur Ziffern 0-9 sind definiert
  }
  
  if (g_matrix_ptr == nullptr) return;
  
  static const uint8_t DIGIT_LUT[10] = {
    0b0111111, // 0: a,b,c,d,e,f
    0b0000110, // 1: b,c
    0b1011011, // 2: a,b,d,e,g
    0b1001111, // 3: a,b,c,d,g
    0b1100110, // 4: b,c,f,g
    0b1101101, // 5: a,c,d,f,g
    0b1111101, // 6: a,c,d,e,f,g
    0b0000111, // 7: a,b,c
    0b1111111, // 8: alle Segmente
    0b1101111  // 9: a,b,c,d,f,g
  };
  
  for (uint8_t y = 0; y < NUM_SEGMENTS; ++y) {
    if ((DIGIT_LUT[digit] & (1U << y)) != 0) {
      g_matrix_ptr->setPixelByIndex(y * LEDS_PER_SEGMENT, current_brightness_level);
    } else {
      g_matrix_ptr->setPixelByIndex(y * LEDS_PER_SEGMENT, 0);
    }
  }
  
  g_matrix_ptr->show();
}

void displaySegmentsByName(const char* segments) {
  if (segments == nullptr) {
    return;
  }
  
  if (g_matrix_ptr == nullptr) return;
  
  uint8_t mask = SEG_MASK_NONE;
  
  for (size_t i = 0; segments[i] != '\0'; ++i) {
    char c = segments[i];
    if (c >= 'A' && c <= 'Z') {
      c = static_cast<char>(c - 'A' + 'a');
    }
    
    switch (c) {
      case 'a': mask |= SEG_MASK_A; break;
      case 'b': mask |= SEG_MASK_B; break;
      case 'c': mask |= SEG_MASK_C; break;
      case 'd': mask |= SEG_MASK_D; break;
      case 'e': mask |= SEG_MASK_E; break;
      case 'f': mask |= SEG_MASK_F; break;
      case 'g': mask |= SEG_MASK_G; break;
      default: break;
    }
  }
  
  for (uint8_t y = 0; y < NUM_SEGMENTS; ++y) {
    if ((mask & (1U << y)) != 0) {
      g_matrix_ptr->setPixelByIndex(y * LEDS_PER_SEGMENT, current_brightness_level);
    } else {
      g_matrix_ptr->setPixelByIndex(y * LEDS_PER_SEGMENT, 0);
    }
  }
  
  g_matrix_ptr->show();
}

void clearDisplay() {
  if (g_matrix_ptr == nullptr) return;
  
  for (uint8_t y = 0; y < NUM_SEGMENTS; ++y) {
    g_matrix_ptr->setPixelByIndex(y * LEDS_PER_SEGMENT, 0);
  }
  g_matrix_ptr->show();
}

void runStartupTest() {
  // Vorherigen Zustand sichern
  uint8_t savedMask = SEG_MASK_NONE;
  
  // Testprofil mit 66 % Helligkeit auf allen LEDs des jeweiligen Segments
  const BrightProfile testProfile = { 66, MASK_ALL_LEDS };

  for (uint8_t seg = 0; seg < NUM_SEGMENTS; ++seg) {
    // Render eines einzelnen Segments als Ziffer "1"
    displayDigit(1);  // Ziehe die Ziffer "1" um mit Helligkeitsprofil testProfile
    
    // Delay zwischen den Segmenten - 500ms
    sleep_ms(STEP_DURATION_MS);
    
    // Reset zur Leuchtnachrichtung
    g_matrix_ptr->clear();
    g_matrix_ptr->show();
  }

  // Start-Zustand wiederherstellen (alles ausgeschaltet)
  g_matrix_ptr->clear();
  g_matrix_ptr->show();
}

void sevenSegmentFromScoreboard(unsigned char* data_ptr, size_t len) {
  if (g_matrix_ptr == nullptr || data_ptr == nullptr) return;
  
  // Extraktion der relevanten Werte aus dem Protokoll
  // Format: Bytes 1-5 enthalten Minuten/Sekunden-Zahlen
  
  if (len < 6) return;
  
  uint8_t sec_ones = (data_ptr[5] % 10);  // Sekunden Einheitenstelle
  uint8_t sec_tens = (data_ptr[4] % 10);   // Sekunden Tausenderstelle
  
  // Die Ziffer für die SiebenSegment-Anzeige ist die aktuelle Sekunde
  uint8_t current_digit = sec_ones * 10 + sec_tens;
  
  // Render der aktuellen Sekunden-Zahl am Display
  displayDigit(current_digit);
}
