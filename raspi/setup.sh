#!/usr/bin/env bash
# =============================================================================
# setup.sh - Einrichtung eines neuen Raspberry Pi für das Kanu-Polo Bedienpult
# =============================================================================
#
# Bereitet einen frisch installierten Raspberry Pi (Raspberry Pi OS) komplett vor:
# Pakete, Schnittstellen, Boot-LED, Python-Bibliotheken, Software aus GitHub
# und den Autostart-Dienst. Das Skript kann beliebig oft ausgeführt werden:
# Jeder Schritt prüft selbst, was schon erledigt ist.
#
# Auf einem neuen Pi (ohne git) holen und starten:
#   curl -fsSL https://raw.githubusercontent.com/croeh/Panel32x16/main/raspi/setup.sh -o setup.sh
#   chmod +x setup.sh
#   sudo ./setup.sh
#
# Aufruf:
#   sudo ./setup.sh                 alle Standard-Schritte ausführen
#   sudo ./setup.sh software        nur einzelne Schritte (mehrere möglich)
#   ./setup.sh --list               verfügbare Schritte anzeigen
#
# Einstellungen überschreiben (ohne das Skript zu ändern):
#   sudo BOOT_LED_GPIO=12 REPO_BRANCH=dev ./setup.sh
#
# -----------------------------------------------------------------------------
# NEUE KONFIGURATION HINZUFÜGEN
#   1. Eine Funktion  step_<name>()  schreiben (siehe Abschnitt SCHRITTE).
#      Hilfsfunktionen: log, config_txt_block, apt_install, need_reboot, as_user
#   2. Den Namen in DEFAULT_STEPS eintragen (oder in OPTIONAL_STEPS, wenn der
#      Schritt nur auf ausdrücklichen Aufruf laufen soll).
#   3. Eine Zeile Beschreibung in STEP_INFO ergänzen.
# =============================================================================

set -euo pipefail

# =============================================================================
# EINSTELLUNGEN
# =============================================================================
PI_USER="${PI_USER:-${SUDO_USER:-polo}}"            # Benutzer, unter dem die Software läuft
PI_HOME="$(getent passwd "$PI_USER" | cut -d: -f6 || true)"

REPO_URL="${REPO_URL:-https://github.com/croeh/Panel32x16.git}"
REPO_BRANCH="${REPO_BRANCH:-main}"
REPO_DIR="${REPO_DIR:-${PI_HOME}/Panel32x16}"      # Git-Klon
DEPLOY_DIR="${DEPLOY_DIR:-${PI_HOME}}"             # Hier laufen die Skripte (watchdog.py erwartet /home/polo)

BOOT_LED_GPIO="${BOOT_LED_GPIO:-16}"               # LED direkt am GPIO, blinkt ab Kernel-Start
BACKLIGHT_GPIO="${BACKLIGHT_GPIO:-18}"             # ILI9341-Backlight (HIGH = an)
SERVICE_NAME="watchdog.service"

# GPIOs (BCM), die von Display, I2C, SPI, Tastern und Schaltern belegt sind
USED_GPIOS=(2 3 8 9 10 11 13 14 15 17 18 22 23 24 25 26 27)

APT_PACKAGES=(
	git rsync i2c-tools python3-pip
	python3-smbus2 python3-spidev python3-pil
	python3-gpiozero python3-lgpio python3-rpi-lgpio
	fonts-dejavu
)
PIP_PACKAGES=(luma.lcd)                            # nicht als apt-Paket verfügbar
PIP_TEST_PACKAGES=(                                # nur für die Testskripte ili941_*.py
	adafruit-blinka adafruit-circuitpython-rgb-display
	adafruit-circuitpython-ili9341 adafruit-circuitpython-display-text
)

# =============================================================================
# SCHRITTE: Reihenfolge und Beschreibung
# =============================================================================
DEFAULT_STEPS=(packages interfaces bootled python software service shutdown)
OPTIONAL_STEPS=(testtools)

declare -A STEP_INFO=(
	[packages]="apt-Pakete installieren (git, i2c-tools, Python-Bibliotheken, Schriften)"
	[interfaces]="I2C und SPI einschalten, Benutzer in die Gruppen gpio/i2c/spi"
	[bootled]="Status-LED an GPIO ${BOOT_LED_GPIO}: blinkt beim Booten, an = Schlaf, aus = Software läuft"
	[python]="Python-Pakete per pip: ${PIP_PACKAGES[*]}"
	[software]="Software aus GitHub laden (${REPO_BRANCH}) und nach ${DEPLOY_DIR} kopieren"
	[service]="Autostart-Dienst ${SERVICE_NAME} (watchdog.py) einrichten"
	[shutdown]="Herunterfahren per Drehregler erlauben (sudo-Regel) + Backlight danach aus"
	[testtools]="(optional) Adafruit-Bibliotheken für die ILI9341-Testskripte"
)

# =============================================================================
# HILFSFUNKTIONEN
# =============================================================================
REBOOT_REQUIRED=0
RUN_STAMP="$(date +%Y%m%d-%H%M%S)"   # gemeinsamer Zeitstempel für alle Sicherungen dieses Laufs
CONFIG_BACKED_UP=0

log()  { printf '\033[1;34m[setup]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[  ok ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn ]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[FEHLER]\033[0m %s\n' "$*" >&2; exit 1; }

need_reboot() { REBOOT_REQUIRED=1; }

# Befehl als PI_USER ausführen (nicht als root), z. B. für git und pip
as_user() { sudo -u "$PI_USER" -H "$@"; }

apt_install() {
	local missing=()
	for pkg in "$@"; do
		dpkg -s "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
	done
	if ((${#missing[@]} == 0)); then
		ok "Alle Pakete bereits installiert."
		return
	fi
	log "Installiere: ${missing[*]}"
	apt-get update -qq
	DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${missing[@]}"
}

find_config_txt() {
	if [[ -n "${CONFIG_TXT:-}" ]]; then echo "$CONFIG_TXT"; return; fi
	for f in /boot/firmware/config.txt /boot/config.txt; do
		[[ -f "$f" ]] && { echo "$f"; return; }
	done
	die "config.txt nicht gefunden."
}

# config_txt_block <name> <zeile>...
# Schreibt einen eigenen, markierten Block in die config.txt. Ein vorhandener Block
# gleichen Namens wird ersetzt, so entstehen bei mehrfachem Aufruf keine Dubletten.
# Der Block beginnt mit [all], damit er nicht in einem Abschnitt wie [pi4] landet.
config_txt_block() {
	local name="$1"; shift
	local cfg begin end new_block current tmp
	cfg="$(find_config_txt)"
	begin="# >>> setup.sh: ${name}"
	end="# <<< setup.sh: ${name}"
	new_block="$(printf '%s\n[all]\n' "$begin"; printf '%s\n' "$@"; printf '%s' "$end")"

	current="$(awk -v b="$begin" -v e="$end" '$0==b{f=1} f{print} $0==e{f=0}' "$cfg")"
	if [[ "$current" == "$new_block" ]]; then
		ok "config.txt: Block '${name}' ist aktuell."
		return
	fi

	# Nur einmal pro Lauf sichern, damit die Sicherung den Zustand vor allen Änderungen enthält
	if ((CONFIG_BACKED_UP == 0)); then
		cp -p "$cfg" "${cfg}.bak.${RUN_STAMP}"
		CONFIG_BACKED_UP=1
	fi
	tmp="$(mktemp)"
	awk -v b="$begin" -v e="$end" '$0==b{skip=1} !skip{print} $0==e{skip=0}' "$cfg" > "$tmp"
	# Leerzeilen am Dateiende entfernen, dann Block anhängen
	sed -e :a -e '/^\n*$/{$d;N;ba' -e '}' "$tmp" > "${tmp}.2"
	{ cat "${tmp}.2"; printf '\n%s\n' "$new_block"; } > "$tmp"
	cat "$tmp" > "$cfg"          # Inhalt ersetzen, Rechte der config.txt bleiben
	rm -f "$tmp" "${tmp}.2"
	ok "config.txt: Block '${name}' eingetragen (Sicherung: ${cfg}.bak.${RUN_STAMP})."
	need_reboot
}

# =============================================================================
# SCHRITTE
# =============================================================================
step_packages() {
	apt_install "${APT_PACKAGES[@]}"
}

step_interfaces() {
	if command -v raspi-config >/dev/null 2>&1; then
		# 0 = einschalten; raspi-config passt die vorhandenen Zeilen in config.txt an
		[[ "$(raspi-config nonint get_i2c)" == "0" ]] || { raspi-config nonint do_i2c 0; need_reboot; }
		[[ "$(raspi-config nonint get_spi)" == "0" ]] || { raspi-config nonint do_spi 0; need_reboot; }
		ok "I2C und SPI sind eingeschaltet."
	else
		warn "raspi-config fehlt - trage I2C/SPI direkt in config.txt ein."
		config_txt_block interfaces "dtparam=i2c_arm=on" "dtparam=spi=on"
		grep -qx "i2c-dev" /etc/modules || echo "i2c-dev" >> /etc/modules
	fi

	for grp in gpio i2c spi; do
		getent group "$grp" >/dev/null || continue
		if ! id -nG "$PI_USER" | tr ' ' '\n' | grep -qx "$grp"; then
			usermod -aG "$grp" "$PI_USER"
			log "Benutzer ${PI_USER} zur Gruppe ${grp} hinzugefügt."
			need_reboot
		fi
	done
	ok "Gruppen für ${PI_USER} sind gesetzt."
}

step_bootled() {
	[[ "$BOOT_LED_GPIO" =~ ^[0-9]+$ ]] && ((BOOT_LED_GPIO <= 27)) \
		|| die "BOOT_LED_GPIO='${BOOT_LED_GPIO}' ist ungültig (0..27)."
	for used in "${USED_GPIOS[@]}"; do
		((BOOT_LED_GPIO != used)) \
			|| die "GPIO ${BOOT_LED_GPIO} ist schon belegt. Frei sind z. B. 5, 6, 12, 16."
	done
	# Blinkt ab Kernel-Start; danach steuert watchdog.py sie über /sys/class/leds/bootled/
	config_txt_block bootled \
		"dtoverlay=gpio-led,gpio=${BOOT_LED_GPIO},label=bootled,trigger=heartbeat"

	# Die LED-Dateien gehören root. Damit watchdog.py (läuft als ${PI_USER}) sie schalten
	# darf, bekommt die Gruppe gpio per udev-Regel Schreibrechte.
	local rule="/etc/udev/rules.d/99-bootled.rules"
	local rule_content='SUBSYSTEM=="leds", KERNEL=="bootled", ACTION=="add", RUN+="/bin/chgrp gpio /sys%p/brightness /sys%p/trigger", RUN+="/bin/chmod g+w /sys%p/brightness /sys%p/trigger"'
	if [[ -f "$rule" && "$(cat "$rule")" == "$rule_content" ]]; then
		ok "udev-Regel für die Boot-LED ist aktuell."
	else
		printf '%s\n' "$rule_content" > "$rule"
		udevadm control --reload-rules
		ok "udev-Regel geschrieben: ${rule}"
	fi
	# Sofort anwenden, falls die LED schon existiert (sonst greift die Regel beim nächsten Boot)
	if [[ -d /sys/class/leds/bootled ]]; then
		udevadm trigger --action=add --subsystem-match=leds --sysname-match=bootled
		udevadm settle
		ok "Schreibrechte für die Gruppe gpio auf /sys/class/leds/bootled gesetzt."
	fi
}

step_python() {
	# Raspberry Pi OS schützt die System-Python-Installation; --user installiert nach ~/.local
	as_user pip3 install --user --break-system-packages --upgrade "${PIP_PACKAGES[@]}"
	ok "Python-Pakete installiert: ${PIP_PACKAGES[*]}"
}

step_testtools() {
	as_user pip3 install --user --break-system-packages --upgrade "${PIP_TEST_PACKAGES[@]}"
	ok "Test-Bibliotheken installiert."
}

step_software() {
	command -v git >/dev/null 2>&1 || die "git fehlt - zuerst Schritt 'packages' ausführen."

	if [[ -d "${REPO_DIR}/.git" ]]; then
		log "Aktualisiere ${REPO_DIR} (${REPO_BRANCH}) ..."
		as_user git -C "$REPO_DIR" fetch --quiet origin
		as_user git -C "$REPO_DIR" checkout --quiet "$REPO_BRANCH"
		as_user git -C "$REPO_DIR" pull --quiet --ff-only origin "$REPO_BRANCH" \
			|| die "git pull nicht möglich (lokale Änderungen in ${REPO_DIR}?)."
	else
		log "Klone ${REPO_URL} nach ${REPO_DIR} ..."
		as_user git clone --quiet --branch "$REPO_BRANCH" "$REPO_URL" "$REPO_DIR"
	fi
	ok "Software-Stand: $(as_user git -C "$REPO_DIR" log -1 --format='%h %s')"

	# Skripte dorthin kopieren, wo watchdog.py und der Dienst sie erwarten.
	# Dateien, die dabei überschrieben würden, werden vorher gesichert.
	local backup_dir="${PI_HOME}/backup/${RUN_STAMP}"
	as_user rsync -a --backup --backup-dir="$backup_dir" \
		--exclude='__pycache__/' --exclude='.DS_Store' --exclude='._*' \
		"${REPO_DIR}/raspi/" "${DEPLOY_DIR}/"
	[[ -d "$backup_dir" ]] && log "Überschriebene Dateien gesichert in ${backup_dir}"
	ok "Skripte nach ${DEPLOY_DIR} kopiert."
}

step_service() {
	local unit="/etc/systemd/system/${SERVICE_NAME}"
	local content
	content="$(cat <<EOF
[Unit]
Description=Startet und überwacht Zielsoftware über GPIO23
After=multi-user.target

[Service]
Type=simple
User=${PI_USER}
WorkingDirectory=${DEPLOY_DIR}
ExecStart=/usr/bin/python3 ${DEPLOY_DIR}/watchdog.py
Restart=always
RestartSec=3
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
)"
	if [[ -f "$unit" && "$(cat "$unit")" == "$content" ]]; then
		ok "${SERVICE_NAME} ist aktuell."
	else
		[[ -f "$unit" ]] && cp -p "$unit" "${unit}.bak.${RUN_STAMP}"
		printf '%s\n' "$content" > "$unit"
		systemctl daemon-reload
		ok "${SERVICE_NAME} geschrieben."
	fi
	systemctl enable --quiet "$SERVICE_NAME"
	ok "${SERVICE_NAME} startet automatisch beim Booten."
	if systemctl is-active --quiet "$SERVICE_NAME"; then
		systemctl restart "$SERVICE_NAME"
		ok "${SERVICE_NAME} neu gestartet (neue Software aktiv)."
	fi
}

step_shutdown() {
	# 1. sudo-Regel: PI_USER darf genau diesen einen Befehl ohne Passwort ausführen
	#    (Drehregler-Taster 5 s halten -> Bedienpult1.py bzw. watchdog.py fahren herunter)
	local rule="/etc/sudoers.d/020-kanupolo-shutdown"
	local rule_content="${PI_USER} ALL=(root) NOPASSWD: /usr/sbin/shutdown -h now"
	if [[ -f "$rule" && "$(cat "$rule")" == "$rule_content" ]]; then
		ok "sudo-Regel für das Herunterfahren ist aktuell."
	else
		local tmp
		tmp="$(mktemp)"
		printf '%s\n' "$rule_content" > "$tmp"
		visudo -cf "$tmp" >/dev/null || { rm -f "$tmp"; die "sudo-Regel ungültig - nichts geändert."; }
		install -m 0440 -o root -g root "$tmp" "$rule"
		rm -f "$tmp"
		ok "sudo-Regel geschrieben: ${rule}"
	fi

	# 2. Am Ende des Herunterfahrens das Backlight ausschalten. Danach bleibt der Pi unter Strom,
	#    und ein offener Backlight-Pin würde das Display über den Pull-up wieder einschalten.
	local hook_dir="/usr/lib/systemd/system-shutdown"
	local hook="${hook_dir}/kanupolo-backlight-off"
	local hook_content
	hook_content="#!/bin/sh
# Angelegt von setup.sh: läuft als letzter Schritt beim Herunterfahren (als root).
# Display-Backlight (GPIO${BACKLIGHT_GPIO}) bis zum Stromreset aus.
/usr/bin/pinctrl set ${BACKLIGHT_GPIO} op dl 2>/dev/null || true"
	if [[ -f "$hook" && "$(cat "$hook")" == "$hook_content" ]]; then
		ok "Backlight-Abschaltung beim Herunterfahren ist aktuell."
	else
		mkdir -p "$hook_dir"
		printf '%s\n' "$hook_content" > "$hook"
		chmod 0755 "$hook"
		ok "Backlight-Abschaltung beim Herunterfahren eingerichtet: ${hook}"
	fi
}

# =============================================================================
# ABLAUF
# =============================================================================
list_steps() {
	echo "Standard-Schritte (in dieser Reihenfolge):"
	for s in "${DEFAULT_STEPS[@]}"; do printf '  %-11s %s\n' "$s" "${STEP_INFO[$s]}"; done
	echo "Optionale Schritte (nur auf Aufruf):"
	for s in "${OPTIONAL_STEPS[@]}"; do printf '  %-11s %s\n' "$s" "${STEP_INFO[$s]}"; done
}

main() {
	if [[ "${1:-}" == "--list" || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
		list_steps
		exit 0
	fi

	((EUID == 0)) || die "Bitte mit sudo ausführen: sudo $0 $*"
	[[ -n "$PI_HOME" && -d "$PI_HOME" ]] || die "Benutzer '${PI_USER}' oder sein Home-Verzeichnis fehlt."

	local steps=("$@")
	((${#steps[@]} > 0)) || steps=("${DEFAULT_STEPS[@]}")

	for s in "${steps[@]}"; do
		declare -F "step_${s}" >/dev/null || { list_steps; die "Unbekannter Schritt: '${s}'"; }
	done

	log "Benutzer: ${PI_USER} | Schritte: ${steps[*]}"
	for s in "${steps[@]}"; do
		echo
		log "=== ${s}: ${STEP_INFO[$s]:-}"
		"step_${s}"
	done

	echo
	ok "Einrichtung abgeschlossen."
	if ((REBOOT_REQUIRED)); then
		warn "Neustart nötig, damit alle Änderungen wirksam werden: sudo reboot"
	fi
}

main "$@"
