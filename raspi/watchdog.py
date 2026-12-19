

# Zusammenfassung der Funktionsweise:
# - Startet beim Booten/Skriptstart einmalig /home/polo/Bedienpult.py (sofern RESET_PIN  nicht auf LOW liegt).
# - Beim Booten der software wird unterschieden ob das Programm eine Simulation startet oder normal abläuft.
# - Nutzt SIM_PIN (GPIO24, Pull-up, LOW = aktiv): Bei LOW wird mit "--sim /home/polo/simulation.json" gestartet,
#   bei HIGH ohne "--sim".
# - Liegt RESET_PIN (GPIO23, Pull-up) mindestens 2 Sekunden ununterbrochen auf LOW, werden der verwaltete
#   Prozess und alle weiteren laufenden Instanzen von Bedienpult.py beendet; es bleibt gestoppt,
#   solange RESET_PIN auf LOW bleibt (kurzes LOW unter 2 Sekunden wird ignoriert).
# - Wechselt RESET_PIN danach wieder auf HIGH, wird Bedienpult1.py passend zum aktuellen SIM_PIN-Status
#   neu gestartet.
# - Im Schlafzustand (RESET_PIN LOW) ist das ILI9341 aus: Bedienpult1.py schaltet beim Beenden
#   Display + Backlight ab, danach hält der Watchdog das Backlight (GPIO18) auf AUS.
# - Status-LED (Boot-LED aus setup.sh, /sys/class/leds/bootled):
#     blinkt  = Pi bootet (Kernel-Heartbeat) bzw. Watchdog wird beendet
#     an      = Schlafzustand (RESET_PIN aktiv, Software gestoppt)
#     aus     = Bedienpult1.py läuft
# - Manueller Start im Schlafzustand (z. B. per ssh: python3 Bedienpult1.py, um die Ausgaben zu sehen):
#   Der Watchdog erkennt die Instanz, gibt Display/Backlight frei und schaltet die Status-LED aus -
#   wie beim Start über RESET_PIN. Nach dem Beenden (Strg+C) kehrt er in den Schlafzustand zurück.
# - Herunterfahren im Schlafzustand: Drehregler-Taster (GPIO13) 8 s halten -> shutdown -h now.
#   Ab 3 s blinkt die Status-LED (5 s Countdown), Loslassen bricht ab. Läuft Bedienpult1.py, übernimmt es selbst den Taster.
#   Einschalten danach nur per Stromreset.

import os
import signal
import subprocess
import threading
import time
import lgpio
from gpiozero import Button

TARGET_SCRIPT = "/home/polo/Bedienpult1.py"
SIM_FILE = "/home/polo/simulation.json"

RESET_PIN = 23
SIM_PIN = 24  # Simulations-GPIO mit internem Pull-up (LOW = Simulation aktiv)
BOUNCE_TIME = 0.05
HOLD_SECONDS = 2.0

# ILI9341 Backlight: wird im Schlafzustand vom Watchdog aktiv auf AUS gehalten,
# da der Pin nach dem Beenden von Bedienpult1.py sonst offen (floatend) ist.
BACKLIGHT_PIN = 18
BACKLIGHT_ACTIVE_HIGH = True  # True = HIGH schaltet das Backlight ein
GPIOCHIP = 0                  # Pi Zero W: alle GPIOs liegen auf /dev/gpiochip0

# Drehregler-Taster: im Schlafzustand 3 s + 5 s Countdown halten = Pi herunterfahren
ENCODER_BUTTON_PIN = 13
SHUTDOWN_COUNTDOWN_AFTER_SEC = 3.0  # ab hier blinkt die Status-LED
SHUTDOWN_HOLD_SEC = 8.0             # wie in Bedienpult1.py
SHUTDOWN_CMD = ["sudo", "-n", "/usr/sbin/shutdown", "-h", "now"]  # erlaubt per setup.sh (Schritt shutdown)

# Status-LED: wird von setup.sh als Kernel-LED angelegt (dtoverlay gpio-led, label=bootled).
# Schreibrechte für die Gruppe gpio kommen aus der udev-Regel, die setup.sh anlegt.
STATUS_LED = "/sys/class/leds/bootled"


def set_status_led(mode: str):
	"""mode: 'on', 'off' oder 'blink'. Fehlt die LED, passiert nichts."""
	if not os.path.isdir(STATUS_LED):
		return
	try:
		if mode == "blink":
			with open(f"{STATUS_LED}/trigger", "w") as f:
				f.write("heartbeat")
		else:
			with open(f"{STATUS_LED}/trigger", "w") as f:
				f.write("none")
			with open(f"{STATUS_LED}/brightness", "w") as f:
				f.write("1" if mode == "on" else "0")
	except OSError as exc:
		print(f"Status-LED konnte nicht gesetzt werden ({mode}): {exc} - setup.sh (Schritt bootled) ausgeführt?", flush=True)


def force_backlight_off():
	"""Backlight-Pin direkt auf AUS setzen, ohne ihn zu belegen. Ein freigegebener Pin wird zum
	offenen Eingang, dann leuchtet das Backlight über den Pull-up des Display-Moduls."""
	level = "dl" if BACKLIGHT_ACTIVE_HIGH else "dh"
	subprocess.run(["/usr/bin/pinctrl", "set", str(BACKLIGHT_PIN), "op", level], check=False)


def find_bedienpult_pids() -> list[int]:
	"""Findet alle laufenden Python-Prozesse von Bedienpult1.py - egal ob vom Watchdog
	mit vollem Pfad oder manuell gestartet (z. B. 'python3 Bedienpult1.py' im Home-Verzeichnis).
	Editoren wie 'nano Bedienpult1.py' werden nicht erfasst, da nur Python-Prozesse zählen."""
	name = os.path.basename(TARGET_SCRIPT)
	own_pid = os.getpid()
	pids = []
	for entry in os.listdir("/proc"):
		if not entry.isdigit() or int(entry) == own_pid:
			continue
		try:
			with open(f"/proc/{entry}/cmdline", "rb") as f:
				args = [a.decode(errors="ignore") for a in f.read().split(b"\0") if a]
		except OSError:
			continue  # Prozess inzwischen beendet
		if len(args) >= 2 and os.path.basename(args[0]).startswith("python") \
				and any(os.path.basename(a) == name for a in args[1:]):
			pids.append(int(entry))
	return pids


def build_target_cmd(sim_active: bool) -> list[str]:
	if sim_active:
		return ["/usr/bin/python3", TARGET_SCRIPT, "--sim", SIM_FILE]
	return ["/usr/bin/python3", TARGET_SCRIPT]


class ProcessSupervisor:
	def __init__(self, sim_button: Button):
		self.sim_button = sim_button
		self.proc = None
		self.lock = threading.Lock()
		self.hold_timer: threading.Timer | None = None
		# True = alle Instanzen wurden nach 2s LOW geschlossen; Neustart erfolgt erst bei HIGH
		self.awaiting_high_for_restart = False
		self.backlight_handle: int | None = None  # lgpio-Handle, solange der Watchdog GPIO18 hält
		self.manual_running = False  # True = im Schlafzustand wurde Bedienpult1.py manuell gestartet
		self.button_handle: int | None = None  # lgpio-Handle, solange der Watchdog den Drehregler-Taster hält
		self.button_down_since: float | None = None
		self.shutdown_blinking = False  # True = Countdown läuft, Status-LED blinkt
		self.shutting_down = False

	def hold_backlight_off(self):
		"""Backlight im Schlafzustand aktiv ausschalten (Pin gehört dann dem Watchdog).
		Bewusst lgpio direkt statt gpiozero: gpiozero gibt einen Pin beim close() nicht frei,
		sondern behält ihn als Eingang reserviert - dann kann Bedienpult1.py ihn nicht mehr nutzen."""
		if self.backlight_handle is not None:
			return
		off_level = 0 if BACKLIGHT_ACTIVE_HIGH else 1
		try:
			handle = lgpio.gpiochip_open(GPIOCHIP)
			try:
				lgpio.gpio_claim_output(handle, BACKLIGHT_PIN, off_level)
			except Exception:
				lgpio.gpiochip_close(handle)
				raise
			self.backlight_handle = handle
			print(f"Display-Backlight (GPIO{BACKLIGHT_PIN}) ausgeschaltet.", flush=True)
		except Exception as exc:
			print(f"Backlight konnte nicht ausgeschaltet werden: {exc}", flush=True)

	def release_backlight(self):
		"""Backlight-Pin vollständig freigeben, damit Bedienpult1.py ihn wieder ansteuern kann."""
		if self.backlight_handle is None:
			return
		try:
			lgpio.gpio_free(self.backlight_handle, BACKLIGHT_PIN)
		except Exception as exc:
			print(f"Backlight-Pin konnte nicht freigegeben werden: {exc}", flush=True)
		finally:
			lgpio.gpiochip_close(self.backlight_handle)
			self.backlight_handle = None

	def claim_button(self):
		"""Drehregler-Taster im Schlafzustand übernehmen (lgpio direkt, damit er sich sauber freigeben lässt)."""
		if self.button_handle is not None:
			return
		try:
			handle = lgpio.gpiochip_open(GPIOCHIP)
			try:
				lgpio.gpio_claim_input(handle, ENCODER_BUTTON_PIN, lgpio.SET_PULL_UP)
			except Exception:
				lgpio.gpiochip_close(handle)
				raise
			self.button_handle = handle
			self.button_down_since = None
		except Exception as exc:
			print(f"Drehregler-Taster (GPIO{ENCODER_BUTTON_PIN}) nicht verfügbar: {exc}", flush=True)

	def release_button(self):
		"""Taster freigeben, damit Bedienpult1.py ihn nutzen kann."""
		if self.button_handle is None:
			return
		try:
			lgpio.gpio_free(self.button_handle, ENCODER_BUTTON_PIN)
		except Exception as exc:
			print(f"Drehregler-Taster konnte nicht freigegeben werden: {exc}", flush=True)
		finally:
			lgpio.gpiochip_close(self.button_handle)
			self.button_handle = None
			self.button_down_since = None
			self.shutdown_blinking = False

	def enter_sleep_hw(self):
		"""Schlafzustand: Backlight aus halten, Taster übernehmen, Status-LED an."""
		self.hold_backlight_off()
		self.claim_button()
		set_status_led("on")

	def leave_sleep_hw(self):
		"""Pins für Bedienpult1.py freigeben."""
		self.release_button()
		self.release_backlight()

	def check_shutdown_button(self):
		"""Im Schlafzustand: Taster SHUTDOWN_HOLD_SEC gehalten -> herunterfahren."""
		with self.lock:
			if self.button_handle is None or self.shutting_down:
				return
			try:
				pressed = lgpio.gpio_read(self.button_handle, ENCODER_BUTTON_PIN) == 0
			except Exception:
				return
			now = time.monotonic()
			if not pressed:
				if self.shutdown_blinking:
					self.shutdown_blinking = False
					print("Herunterfahren abgebrochen (Taster losgelassen).", flush=True)
					set_status_led("on")
				self.button_down_since = None
				return
			if self.button_down_since is None:
				self.button_down_since = now
			elif now - self.button_down_since >= SHUTDOWN_HOLD_SEC:
				self.shutting_down = True
				self.shutdown_blinking = False
				print("Taster gehalten – fahre den Pi herunter.", flush=True)
				force_backlight_off()
				result = subprocess.run(SHUTDOWN_CMD, capture_output=True, text=True)
				if result.returncode != 0:
					self.shutting_down = False
					self.button_down_since = None
					set_status_led("on")
					print(f"Herunterfahren nicht erlaubt ({result.stderr.strip()}) – "
						  "einmal 'sudo ~/setup.sh shutdown' ausführen.", flush=True)
			elif not self.shutdown_blinking and now - self.button_down_since >= SHUTDOWN_COUNTDOWN_AFTER_SEC:
				self.shutdown_blinking = True
				rest = SHUTDOWN_HOLD_SEC - SHUTDOWN_COUNTDOWN_AFTER_SEC
				print(f"Drehregler-Taster gehalten – Herunterfahren in {rest:.0f} s, Loslassen bricht ab.", flush=True)
				set_status_led("blink")

	def is_sim_active(self) -> bool:
		# Bei pull_up=True ist is_pressed True, wenn der Pin auf LOW (GND) liegt
		return self.sim_button.is_pressed

	def start(self):
		if self.proc is not None and self.proc.poll() is None:
			return
		sim_active = self.is_sim_active()
		cmd = build_target_cmd(sim_active)
		modus = "SIMULATION" if sim_active else "NORMAL"
		self.leave_sleep_hw()
		set_status_led("off")
		print(f"Starte Software ({modus}): {' '.join(cmd)}", flush=True)
		self.proc = subprocess.Popen(cmd)

	def stop_managed_proc(self):
		if self.proc is None:
			return
		if self.proc.poll() is None:
			print(f"Beende verwaltete Software (PID {self.proc.pid})...", flush=True)
			self.proc.terminate()
			try:
				self.proc.wait(timeout=5)
			except subprocess.TimeoutExpired:
				print("Software reagiert nicht – erzwinge Beenden (SIGKILL).", flush=True)
				self.proc.kill()
				self.proc.wait()
		self.proc = None

	def stop_all_bedienpult(self):
		"""Beendet den verwalteten Prozess sowie alle übrigen Instanzen von Bedienpult1.py."""
		self.stop_managed_proc()

		try:
			other_pids = find_bedienpult_pids()  # erfasst auch manuell gestartete Instanzen
		except Exception as exc:
			print(f"Fehler beim Suchen weiterer Prozesse: {exc}", flush=True)
			other_pids = []

		if not other_pids:
			return

		print(f"Beende weitere Bedienpult-Prozesse: {other_pids}", flush=True)
		for pid in other_pids:
			try:
				os.kill(pid, signal.SIGTERM)
			except ProcessLookupError:
				pass
			except PermissionError:
				print(f"Keine Berechtigung, Prozess {pid} zu beenden (mit sudo gestartet?).", flush=True)

		time.sleep(1.0)

		for pid in other_pids:
			try:
				os.kill(pid, 0)  # Prüfen, ob Prozess noch existiert
				print(f"Prozess {pid} reagiert nicht – sende SIGKILL.", flush=True)
				os.kill(pid, signal.SIGKILL)
			except (ProcessLookupError, PermissionError):
				pass

	def _on_hold_timeout(self):
		with self.lock:
			self.hold_timer = None
			if self.awaiting_high_for_restart:
				return
			print(
				f"GPIO{RESET_PIN} war {HOLD_SECONDS:.1f}s auf LOW – schließe alle Bedienpult-Programme.",
				flush=True,
			)
			self.stop_all_bedienpult()
			self.manual_running = False
			self.enter_sleep_hw()
			self.awaiting_high_for_restart = True
			print(f"Warte darauf, dass GPIO{RESET_PIN} wieder auf HIGH wechselt...", flush=True)

	def on_pin_low(self):
		with self.lock:
			if self.awaiting_high_for_restart:
				return
			if self.hold_timer is not None:
				self.hold_timer.cancel()
			print(
				f"GPIO{RESET_PIN} auf LOW – starte {HOLD_SECONDS:.1f}s Timer zum Schließen...",
				flush=True,
			)
			self.hold_timer = threading.Timer(HOLD_SECONDS, self._on_hold_timeout)
			self.hold_timer.daemon = True
			self.hold_timer.start()

	def on_pin_high(self):
		with self.lock:
			if self.hold_timer is not None:
				self.hold_timer.cancel()
				self.hold_timer = None
				print(
					f"GPIO{RESET_PIN} vor Ablauf von {HOLD_SECONDS:.1f}s wieder auf HIGH – abgebrochen.",
					flush=True,
				)

			if self.awaiting_high_for_restart:
				self.awaiting_high_for_restart = False
				if self.manual_running:
					# Manuell gestartete Instanz läuft schon - keine zweite starten
					self.manual_running = False
					print(
						f"GPIO{RESET_PIN} wieder auf HIGH – manuell gestartete Software läuft bereits weiter.",
						flush=True,
					)
					return
				print(
					f"GPIO{RESET_PIN} wieder auf HIGH – starte Bedienpult entsprechend SIM-Pin neu.",
					flush=True,
				)
				self.start()

	def check_manual_instance(self):
		"""Im Schlafzustand: manuell gestartete Bedienpult1.py erkennen bzw. ihr Ende bemerken."""
		with self.lock:
			if not self.awaiting_high_for_restart:
				return
			running = bool(find_bedienpult_pids())
			if running and not self.manual_running:
				self.manual_running = True
				print("Manuell gestartete Bedienpult-Software erkannt – gebe Display frei.", flush=True)
				self.leave_sleep_hw()
				set_status_led("off")
			elif not running and self.manual_running:
				self.manual_running = False
				print("Manuell gestartete Software beendet – zurück im Schlafzustand.", flush=True)
				self.enter_sleep_hw()


def main():
	taster = Button(RESET_PIN, pull_up=True, bounce_time=BOUNCE_TIME)
	sim_pin = Button(SIM_PIN, pull_up=True, bounce_time=BOUNCE_TIME)

	supervisor = ProcessSupervisor(sim_pin)

	if taster.is_pressed:
		# Falls GPIO23 beim Booten bereits auf LOW liegt, nicht sofort starten,
		# sondern erst wenn der Pin auf HIGH wechselt
		supervisor.awaiting_high_for_restart = True
		supervisor.enter_sleep_hw()
		print(
			f"Hinweis: GPIO{RESET_PIN} liegt beim Start auf LOW – warte auf HIGH zum Starten.",
			flush=True,
		)
	else:
		supervisor.start()

	taster.when_pressed = supervisor.on_pin_low
	taster.when_released = supervisor.on_pin_high

	# systemctl stop / Herunterfahren sendet SIGTERM -> wie Strg+C behandeln, damit finally läuft
	def _on_sigterm(signum, frame):
		raise SystemExit(0)
	signal.signal(signal.SIGTERM, _on_sigterm)

	try:
		while True:
			# Kurzes Intervall: Display muss freigegeben sein, bevor die manuell gestartete
			# Software es initialisiert (deren Start dauert auf dem Pi Zero einige Sekunden)
			supervisor.check_manual_instance()
			supervisor.check_shutdown_button()
			time.sleep(0.25)
	except KeyboardInterrupt:
		print("\nSupervisor wird beendet...", flush=True)
	finally:
		if supervisor.hold_timer is not None:
			supervisor.hold_timer.cancel()
		supervisor.stop_all_bedienpult()
		supervisor.leave_sleep_hw()
		force_backlight_off()  # auch beim Herunterfahren dunkel bleiben (endgültig: Skript aus setup.sh)
		set_status_led("blink")  # Watchdog beendet (z. B. beim Herunterfahren)
		taster.close()
		sim_pin.close()


if __name__ == "__main__":
	main()
