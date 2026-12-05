# Run Startuptest Anleitung für 7-Segment Display

## Übergeordnete Architektur

Die Sieben Segment Anzeige wird **getrennt von der normalen Main Loop** gestartet und läuft einmalig durch alle Segmente:

```c++
// In main() - nach Matrix Initialisierung
initSevenSegment();      // Display initiale
setBrightLevel(9);       // Helligkeit auf 100% (Stufe 9)
global_matrix_ptr = &matrix;
runStartupTest();        // STARTUP TEST - durchläuft alle Segente nacheinander
```

## Startuptest Ablauf

Der `runStartupTest()` im siebenSeg.cpp führt folgende Schritte durch:

1. **Vorherigen Zustand sichern**  
   Alle Segmente werden vor dem Test auf "ausgeschaltet" zurückgesetzt

2. **Jedes Segment einzeln testen** (7 Iterationen)
   ```c++
   for (uint8_t seg = 0; seg < NUM_SEGMENTS; ++seg) {
       displayDigit(1);  // Zeigt die Ziffer "1" an mit Test-Helligkeit (66%)
       sleep_ms(STEP_DURATION_MS);  // 500ms - 0,5 Sekunden Pause
       g_matrix_ptr->clear();       // Reset Display für nächsten Segment
   }
   ```

3. **Pause für Hintergrund**  
   Alle Segmente werden kurz ausgeschaltet (100ms)

4. **Normaler Zustand wiederherstellen**  
   Der vor dem Test angezeigte Wert wird wieder eingeblendet

## Integration in den Hauptcode

### Position im Flow

```
┌─────────┐       ┌──────────────┐       ┌─────────────────────┐
│  Main() │  -->  │  LED Matrix  │  -->  │ Seven Seg Start     │
│         │       │    Init      │       │ Test (einmalig)      │
└────┬────┘       └──────────────┘       └─────────┬───────────┘
      │                                           │
      │                                       ┌────┴─────┐
      │                                   Hauptloop   │
      │               ┌───────────────────┐  (wiederholt)│
      │        UDP-Empfang → Render Scoreboard       │
      └────────────────────────────────────────────────┘
```

### Wichtige Punkte

| Punkt | Beschreibung |
|-------|--------------|
| **Position** | Nach Matrix-Init, vor der Hauptloop |
| **Dauer** | Ca. 3,5 Sekunden (7 Segmente × 500ms) + 100ms Pause = 3600ms |
| **Helligkeit** | Default: Stufe 9 (100%), im Test: 66% |
| **Ziel** | Alle LEDs einzeln testen, um Verstaube oder Fehler zu erkennen |

## Code-Schnittstellen

### Seven Segment Interface
```c++
// In siebenSeg.hpp und siebenSeg.cpp
void initSevenSegment();         // Display initialisieren
setBrightLevel(uint8_t level);  // Helligkeitsstufe setzen (0-10)
runStartupTest();                // Startuptest starten
```

### Daten aus Protokoll
In der Main Loop werden die aktuellen Sekunden über Seven Segment angezeigt:
```c++
uint8_t sec_ones = current_state.seconds % 10;      // Sekunden-Einheitenziffer
uint8_t sec_tens = (current_state.seconds / 10) % 10; // Tausenderziffer

displayDigit(sec_tens * 10 + sec_ones);  // Render der aktuellen Sekunden
```

### Helligkeitssteuerung
Die `setBrightLevel(level)` Funktion kann zu einem bestimmten Zeitpunkt aufgerufen werden, um die Helligkeit anzupassen:
```c++
setBrightLevel(7);  // 88% Helligkeit (Optionell)
// ... nach paar Sekunden weiter ...
setBrightLevel(9);  // Zurück auf 100%
```

## Test-Szenario

1. **Normalbetrieb** - Display zeigt Scoreboard mit Uhrzeit und Spielstand an (als Standardformat).
2. **Seven Segment Test** - Durchläuft alle Segmente einzeln für ca. 3,5 Sekunden.
3. **Helligkeitsänderung** - Optional: Helligkeit ändern während des Betriebs durch setBrightLevel().
