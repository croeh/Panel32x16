#!/usr/bin/env python3
"""
gpio_check.py - Diagnose- und Ueberwachungsskript fuer Raspberry Pi GPIOs.

Aufgaben (erweiterbar):
1. Aktuellen Zustand aller GPIO-Pins (BCM 0-27) nicht-destruktiv auslesen
   und tabellarisch darstellen (Modus/Funktion, Pull, Pegel, Header-Pin).
2. Erkennen und Auflisten aller Pins, die aktuell als GPIO Input initialisiert sind.
3. Ueberwachen dieser Input-Pins und Ausgabe im Terminal, sobald ein Signal toggelt.
"""

import argparse
import datetime
import mmap
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


# Zuordnung BCM-GPIO (0..27) -> physischer Pin auf dem 40-Pin-Header
BCM_TO_PHYSICAL_PIN: Dict[int, int] = {
    0: 27,
    1: 28,
    2: 3,
    3: 5,
    4: 7,
    5: 29,
    6: 31,
    7: 26,
    8: 24,
    9: 21,
    10: 19,
    11: 23,
    12: 32,
    13: 33,
    14: 8,
    15: 10,
    16: 36,
    17: 11,
    18: 12,
    19: 35,
    20: 38,
    21: 40,
    22: 15,
    23: 16,
    24: 18,
    25: 22,
    26: 37,
    27: 13,
}

# Standard-Hinweise fuer haeufige Sonderfunktionen auf dem 40-Pin-Header
BCM_DEFAULT_HINTS: Dict[int, str] = {
    0: "ID_SD",
    1: "ID_SC",
    2: "I2C1 SDA",
    3: "I2C1 SCL",
    4: "GPCLK0",
    7: "SPI0 CE1",
    8: "SPI0 CE0",
    9: "SPI0 MISO",
    10: "SPI0 MOSI",
    11: "SPI0 SCLK",
    12: "PWM0",
    13: "PWM1",
    14: "UART TXD",
    15: "UART RXD",
    18: "PCM CLK / PWM0",
    19: "PCM FS / SPI1 MISO",
    20: "PCM DIN / SPI1 MOSI",
    21: "PCM DOUT / SPI1 SCLK",
}

DEFAULT_GPIOS: List[int] = list(range(28))


@dataclass
class GpioPinState:
    """Repraesentiert den Zustand eines einzelnen Raspberry-Pi-GPIO-Pins."""

    gpio: int
    physical_pin: Optional[int]
    mode: str
    function: str
    pull: str
    level: Optional[int]
    is_input: bool


class AnsiColors:
    """Optionale ANSI-Farbcodes fuer die Terminal-Ausgabe."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)


class GpioMemAccess:
    """Schneller, rein lesender Zugriff auf /dev/gpiomem (BCM283x/2711, Pi Zero bis Pi 4)."""

    GPFSEL0_OFFSET = 0x00
    GPLEV0_OFFSET = 0x34
    MAP_SIZE = 4096

    # 3-Bit FSEL-Werte im BCM-Register -> (Modusname, ist_input)
    FSEL_MAP: Dict[int, Tuple[str, bool]] = {
        0b000: ("INPUT", True),
        0b001: ("OUTPUT", False),
        0b100: ("ALT0", False),
        0b101: ("ALT1", False),
        0b110: ("ALT2", False),
        0b111: ("ALT3", False),
        0b011: ("ALT4", False),
        0b010: ("ALT5", False),
    }

    def __init__(self, device: str = "/dev/gpiomem") -> None:
        self.device = device
        self._fd: Optional[int] = None
        self._mm: Optional[mmap.mmap] = None

    def open(self) -> None:
        if self._mm is not None:
            return
        fd = os.open(self.device, os.O_RDONLY)
        try:
            mm = mmap.mmap(fd, self.MAP_SIZE, mmap.MAP_SHARED, mmap.PROT_READ)
        except Exception:
            os.close(fd)
            raise
        self._fd = fd
        self._mm = mm

    def close(self) -> None:
        if self._mm is not None:
            self._mm.close()
            self._mm = None
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    @classmethod
    def is_available(cls) -> bool:
        if not os.path.exists("/dev/gpiomem"):
            return False
        access = cls()
        try:
            access.open()
            return True
        except OSError:
            return False
        finally:
            access.close()

    def _read_u32(self, offset: int) -> int:
        if self._mm is None:
            self.open()
        assert self._mm is not None
        return struct.unpack_from("<I", self._mm, offset)[0]

    def read_levels(self, gpios: List[int]) -> Dict[int, Optional[int]]:
        gplev0 = self._read_u32(self.GPLEV0_OFFSET)
        return {gpio: ((gplev0 >> gpio) & 1) for gpio in gpios}

    def read_states(self, gpios: List[int]) -> List[GpioPinState]:
        gpfsel = [
            self._read_u32(self.GPFSEL0_OFFSET + 0),
            self._read_u32(self.GPFSEL0_OFFSET + 4),
            self._read_u32(self.GPFSEL0_OFFSET + 8),
        ]
        gplev0 = self._read_u32(self.GPLEV0_OFFSET)
        states: List[GpioPinState] = []

        for gpio in gpios:
            reg_idx = gpio // 10
            shift = (gpio % 10) * 3
            fsel_val = (gpfsel[reg_idx] >> shift) & 0x7
            mode, is_input = self.FSEL_MAP.get(fsel_val, (f"FSEL{fsel_val}", False))
            level = (gplev0 >> gpio) & 1
            func = mode if is_input or mode == "OUTPUT" else BCM_DEFAULT_HINTS.get(gpio, mode)
            states.append(
                GpioPinState(
                    gpio=gpio,
                    physical_pin=BCM_TO_PHYSICAL_PIN.get(gpio),
                    mode=mode,
                    function=func,
                    pull="?",
                    level=level,
                    is_input=is_input,
                )
            )
        return states


class BaseGpioBackend:
    """Basisklasse fuer nicht-destruktive GPIO-Lese-Backends."""

    name: str = "base"

    def read_states(self, gpios: List[int]) -> List[GpioPinState]:
        raise NotImplementedError

    def read_levels(self, gpios: List[int]) -> Dict[int, Optional[int]]:
        return {state.gpio: state.level for state in self.read_states(gpios)}

    def close(self) -> None:
        pass


class PinctrlBackend(BaseGpioBackend):
    """Liest den GPIO-Zustand ueber das Raspberry-Pi-Tool `pinctrl` (Bookworm+)."""

    name = "pinctrl"
    PULL_MAP = {
        "pu": "UP",
        "pd": "DOWN",
        "pn": "NONE",
        "--": "-",
    }

    def __init__(self, use_gpiomem_for_polling: bool = True) -> None:
        self._gpiomem: Optional[GpioMemAccess] = None
        if use_gpiomem_for_polling and GpioMemAccess.is_available():
            self._gpiomem = GpioMemAccess()
            self._gpiomem.open()

    def close(self) -> None:
        if self._gpiomem is not None:
            self._gpiomem.close()
            self._gpiomem = None

    @staticmethod
    def is_available() -> bool:
        return shutil.which("pinctrl") is not None

    @classmethod
    def parse_line(cls, line: str) -> Optional[GpioPinState]:
        if "|" not in line or ":" not in line:
            return None

        left, right = line.split("|", 1)
        gpio_part, attr_part = left.split(":", 1)
        gpio_str = gpio_part.strip()
        if not gpio_str.isdigit():
            return None
        gpio = int(gpio_str)

        tokens = attr_part.split()
        if not tokens:
            return None

        fsel = tokens[0].lower()
        pull_raw = "--"
        for token in tokens[1:]:
            if token in cls.PULL_MAP:
                pull_raw = token
        pull = cls.PULL_MAP.get(pull_raw, pull_raw)

        if "//" in right:
            level_part, comment_part = right.split("//", 1)
        else:
            level_part, comment_part = right, ""

        level_str = level_part.strip().lower()
        if level_str == "hi":
            level: Optional[int] = 1
        elif level_str == "lo":
            level = 0
        else:
            level = None

        func = ""
        if "=" in comment_part:
            func = comment_part.split("=", 1)[1].strip()
        elif comment_part.strip():
            func = comment_part.strip()

        is_input = fsel == "ip"
        if fsel == "ip":
            mode = "INPUT"
        elif fsel == "op":
            mode = "OUTPUT"
        elif fsel == "no":
            mode = "NONE"
        elif fsel.startswith("a") and fsel[1:].isdigit():
            mode = f"ALT{fsel[1:]}"
        else:
            mode = fsel.upper()

        if not func:
            func = mode

        return GpioPinState(
            gpio=gpio,
            physical_pin=BCM_TO_PHYSICAL_PIN.get(gpio),
            mode=mode,
            function=func,
            pull=pull,
            level=level,
            is_input=is_input,
        )

    def read_states(self, gpios: List[int]) -> List[GpioPinState]:
        if not gpios:
            return []
        pin_arg = ",".join(str(g) for g in gpios)
        res = subprocess.run(
            ["pinctrl", "get", pin_arg],
            capture_output=True,
            text=True,
            check=True,
        )
        parsed: Dict[int, GpioPinState] = {}
        for line in res.stdout.splitlines():
            state = self.parse_line(line)
            if state is not None:
                parsed[state.gpio] = state
        return [parsed[g] for g in gpios if g in parsed]

    def read_levels(self, gpios: List[int]) -> Dict[int, Optional[int]]:
        if self._gpiomem is not None:
            return self._gpiomem.read_levels(gpios)
        return super().read_levels(gpios)


class RaspiGpioBackend(BaseGpioBackend):
    """Liest den GPIO-Zustand ueber `raspi-gpio` (Bullseye und aelter)."""

    name = "raspi-gpio"
    LINE_RE = re.compile(r"^\s*GPIO\s+(\d+):\s+(.*)$")

    def __init__(self, use_gpiomem_for_polling: bool = True) -> None:
        self._gpiomem: Optional[GpioMemAccess] = None
        if use_gpiomem_for_polling and GpioMemAccess.is_available():
            self._gpiomem = GpioMemAccess()
            self._gpiomem.open()

    def close(self) -> None:
        if self._gpiomem is not None:
            self._gpiomem.close()
            self._gpiomem = None

    @staticmethod
    def is_available() -> bool:
        return shutil.which("raspi-gpio") is not None

    @classmethod
    def parse_line(cls, line: str) -> Optional[GpioPinState]:
        match = cls.LINE_RE.match(line)
        if not match:
            return None

        gpio = int(match.group(1))
        kv: Dict[str, str] = {}
        for part in match.group(2).split():
            if "=" in part:
                key, val = part.split("=", 1)
                kv[key.strip()] = val.strip()

        fsel = kv.get("fsel", "")
        alt = kv.get("alt")
        func = kv.get("func", "?")
        pull = kv.get("pull", "?")
        level_raw = kv.get("level")
        level: Optional[int] = int(level_raw) if level_raw in ("0", "1") else None

        is_input = fsel == "0" or func.upper() == "INPUT"
        if fsel == "0":
            mode = "INPUT"
        elif fsel == "1":
            mode = "OUTPUT"
        elif alt is not None:
            mode = f"ALT{alt}"
        elif fsel:
            mode = f"FSEL{fsel}"
        else:
            mode = "?"

        return GpioPinState(
            gpio=gpio,
            physical_pin=BCM_TO_PHYSICAL_PIN.get(gpio),
            mode=mode,
            function=func,
            pull=pull,
            level=level,
            is_input=is_input,
        )

    def read_states(self, gpios: List[int]) -> List[GpioPinState]:
        if not gpios:
            return []
        pin_arg = ",".join(str(g) for g in gpios)
        res = subprocess.run(
            ["raspi-gpio", "get", pin_arg],
            capture_output=True,
            text=True,
            check=True,
        )
        parsed: Dict[int, GpioPinState] = {}
        for line in res.stdout.splitlines():
            state = self.parse_line(line)
            if state is not None:
                parsed[state.gpio] = state
        return [parsed[g] for g in gpios if g in parsed]

    def read_levels(self, gpios: List[int]) -> Dict[int, Optional[int]]:
        if self._gpiomem is not None:
            return self._gpiomem.read_levels(gpios)
        return super().read_levels(gpios)


class GpioMemBackend(BaseGpioBackend):
    """Fallback-Backend direkt ueber /dev/gpiomem."""

    name = "gpiomem"

    def __init__(self) -> None:
        self._gpiomem = GpioMemAccess()
        self._gpiomem.open()

    def close(self) -> None:
        self._gpiomem.close()

    @staticmethod
    def is_available() -> bool:
        return GpioMemAccess.is_available()

    def read_states(self, gpios: List[int]) -> List[GpioPinState]:
        return self._gpiomem.read_states(gpios)

    def read_levels(self, gpios: List[int]) -> Dict[int, Optional[int]]:
        return self._gpiomem.read_levels(gpios)


def create_backend(preferred: str = "auto") -> BaseGpioBackend:
    """Waehlt das passende nicht-destruktive GPIO-Backend aus."""
    if preferred == "pinctrl":
        if PinctrlBackend.is_available():
            return PinctrlBackend()
        raise RuntimeError("Tool 'pinctrl' ist nicht verfuegbar.")

    if preferred == "raspi-gpio":
        if RaspiGpioBackend.is_available():
            return RaspiGpioBackend()
        raise RuntimeError("Tool 'raspi-gpio' ist nicht verfuegbar.")

    if preferred == "gpiomem":
        if GpioMemBackend.is_available():
            return GpioMemBackend()
        raise RuntimeError("'/dev/gpiomem' konnte nicht geoeffnet werden.")

    if PinctrlBackend.is_available():
        return PinctrlBackend()
    if RaspiGpioBackend.is_available():
        return RaspiGpioBackend()
    if GpioMemBackend.is_available():
        return GpioMemBackend()

    raise RuntimeError(
        "Kein unterstuetztes Raspberry-Pi-GPIO-Backend gefunden "
        "(weder 'pinctrl', 'raspi-gpio' noch '/dev/gpiomem' verfuegbar)."
    )


def format_level(level: Optional[int], colors: AnsiColors) -> str:
    if level == 1:
        return colors.green("HIGH (1)")
    if level == 0:
        return colors.yellow("LOW  (0)")
    return colors.dim("-       ")


def print_gpio_table(
    states: List[GpioPinState],
    backend_name: str,
    colors: AnsiColors,
    only_inputs: bool = False,
) -> List[int]:
    """Gibt den Zustand der GPIO-Pins aus und liefert die Liste der Input-GPIOs zurueck."""
    input_gpios = [s.gpio for s in states if s.is_input]
    displayed = [s for s in states if s.is_input] if only_inputs else states

    print(colors.bold(f"Raspberry Pi GPIO-Status (Backend: {backend_name})"))
    print("-" * 74)
    print(f"{'GPIO':<8} {'Pin':<5} {'Modus':<8} {'Funktion':<16} {'Pull':<6} {'Pegel':<10} {'Hinweis'}")
    print("-" * 74)

    for state in displayed:
        gpio_col = f"GPIO {state.gpio:<2}"
        pin_col = f"{state.physical_pin:<5}" if state.physical_pin is not None else f"{'-':<5}"
        mode_raw = f"{state.mode:<8}"
        func_col = f"{state.function[:15]:<16}"
        pull_col = f"{state.pull:<6}"
        level_col = format_level(state.level, colors)
        hint = "[INPUT]" if state.is_input else ""

        if state.is_input:
            mode_col = colors.cyan(mode_raw)
            hint_col = colors.cyan(hint)
        else:
            mode_col = colors.dim(mode_raw)
            hint_col = ""

        # Hinweis: level_col enthaelt ggf. ANSI-Codes, daher fixer Abstand dahinter
        print(f"{gpio_col:<8} {pin_col} {mode_col} {func_col} {pull_col} {level_col}   {hint_col}")

    print("-" * 74)
    if input_gpios:
        pin_list = ", ".join(f"GPIO {g}" for g in input_gpios)
        print(colors.cyan(f"Als GPIO Input initialisiert ({len(input_gpios)}): {pin_list}"))
    else:
        print(colors.yellow("Keine Pins als GPIO Input initialisiert gefunden."))
    print()
    return input_gpios


def watch_input_toggles(
    backend: BaseGpioBackend,
    monitored_pins: List[int],
    colors: AnsiColors,
    interval: float = 0.02,
    debounce: float = 0.0,
) -> None:
    """Ueberwacht alle uebergebenen Input-GPIOs und gibt Pegelwechsel im Terminal aus."""
    if not monitored_pins:
        print("Keine Input-GPIOs zum Ueberwachen vorhanden.")
        return

    pin_summary = ", ".join(f"GPIO {p}" for p in monitored_pins)
    print(colors.bold(f"Ueberwache {len(monitored_pins)} Input-GPIO(s): {pin_summary}"))
    print("Warte auf Pegelwechsel (Toggeln)... Beenden mit Strg+C.\n")

    last_levels = backend.read_levels(monitored_pins)
    last_event_time: Dict[int, float] = {pin: 0.0 for pin in monitored_pins}

    try:
        while True:
            time.sleep(interval)
            current_levels = backend.read_levels(monitored_pins)
            now_mono = time.monotonic()

            for pin in monitored_pins:
                old_lvl = last_levels.get(pin)
                new_lvl = current_levels.get(pin)
                if new_lvl is None:
                    continue
                if old_lvl is None:
                    last_levels[pin] = new_lvl
                    continue

                if new_lvl != old_lvl:
                    last_levels[pin] = new_lvl
                    if debounce > 0.0 and (now_mono - last_event_time[pin]) < debounce:
                        continue
                    last_event_time[pin] = now_mono

                    timestamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
                    phys = BCM_TO_PHYSICAL_PIN.get(pin)
                    phys_str = f"Pin {phys:<2}" if phys is not None else "Pin --"

                    if new_lvl == 1:
                        edge = colors.green("LOW (0) -> HIGH (1) [RISING]")
                    else:
                        edge = colors.yellow("HIGH (1) -> LOW (0) [FALLING]")

                    print(
                        f"[{timestamp}] {colors.bold(f'GPIO {pin:<2}')} ({phys_str}) getoggelt: {edge}",
                        flush=True,
                    )
    except KeyboardInterrupt:
        print("\nUeberwachung durch Benutzer beendet.")


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Zeigt den Zustand der Raspberry-Pi-GPIO-Pins und meldet Toggles an Input-Pins."
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Nur aktuellen GPIO-Zustand ausgeben und direkt beenden.",
    )
    parser.add_argument(
        "--only-inputs",
        action="store_true",
        help="In der Statustabelle nur als GPIO Input initialisierte Pins anzeigen.",
    )
    parser.add_argument(
        "--pins",
        type=int,
        nargs="+",
        metavar="GPIO",
        help="Optional: nur bestimmte BCM-GPIO-Nummern (0-27) pruefen/ueberwachen.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.02,
        help="Abfrageintervall beim Ueberwachen in Sekunden (Standard: 0.02).",
    )
    parser.add_argument(
        "--debounce",
        type=float,
        default=0.0,
        help="Optionale Entprellzeit pro Pin in Sekunden (Standard: 0.0).",
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "pinctrl", "raspi-gpio", "gpiomem"),
        default="auto",
        help="Zu verwendendes Lese-Backend (Standard: auto).",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Farbige Terminal-Ausgabe deaktivieren.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    colors = AnsiColors(enabled=(sys.stdout.isatty() and not args.no_color))

    if args.pins is not None:
        invalid = [p for p in args.pins if p < 0 or p > 27]
        if invalid:
            print(f"Fehler: Ungueltige BCM-GPIO-Nummer(n) (erlaubt 0..27): {invalid}", file=sys.stderr)
            return 2
        target_gpios = sorted(set(args.pins))
    else:
        target_gpios = DEFAULT_GPIOS

    if args.interval <= 0:
        print("Fehler: --interval muss groesser als 0 sein.", file=sys.stderr)
        return 2
    if args.debounce < 0:
        print("Fehler: --debounce darf nicht negativ sein.", file=sys.stderr)
        return 2

    try:
        backend = create_backend(args.backend)
    except RuntimeError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1

    try:
        states = backend.read_states(target_gpios)
        input_gpios = print_gpio_table(
            states=states,
            backend_name=backend.name,
            colors=colors,
            only_inputs=args.only_inputs,
        )

        if args.once:
            return 0

        watch_input_toggles(
            backend=backend,
            monitored_pins=input_gpios,
            colors=colors,
            interval=args.interval,
            debounce=args.debounce,
        )
        return 0
    finally:
        backend.close()


if __name__ == "__main__":
    sys.exit(main())
