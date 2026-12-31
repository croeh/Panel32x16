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
#   sudo ./setup.sh                 Auswahlmenü (Schritte, Alles, Taster erkennen, Status, Neustart ...)
#   sudo ./setup.sh all             alle Standard-Schritte ohne Menü (neuer Pi)
#   sudo ./setup.sh software        nur einzelne Schritte ohne Menü (mehrere möglich)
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

# Netzwerk (Schritt network): feste IP am Kabel, damit der Pi den Pico auch ohne DHCP-Server
# (Turnier: nur der PoE-Switch) erreicht. Das Internet läuft bevorzugt über WLAN (Metrik 600 < 700).
LAN_DEVICE="${LAN_DEVICE:-eth0}"
LAN_ADDRESS="${LAN_ADDRESS:-192.168.1.226/24}"
LAN_GATEWAY="${LAN_GATEWAY:-192.168.1.1}"
LAN_DNS="${LAN_DNS:-192.168.1.1}"
LAN_ROUTE_METRIC="${LAN_ROUTE_METRIC:-700}"
WIFI_COUNTRY="${WIFI_COUNTRY:-DE}"
HOTSPOT_SERVICE="kanupolo-hotspot.service"          # Zuschauer-WLAN, gesteuert von hotspot.py
HOTSPOT_HELPER="/usr/local/sbin/kanupolo-hotspot"
HOTSPOT_SUDO_RULE="/etc/sudoers.d/021-kanupolo-hotspot"
LOGIND_CONF="/etc/systemd/logind.conf.d/50-kanupolo.conf"
POLKIT_RULE="/etc/polkit-1/rules.d/50-kanupolo-networkmanager.rules"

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
DEFAULT_STEPS=(packages interfaces bootled python software service shutdown network hotspot spielstand)
OPTIONAL_STEPS=(testtools)

declare -A STEP_INFO=(
	[packages]="apt-Pakete installieren (git, i2c-tools, Python-Bibliotheken, Schriften)"
	[interfaces]="I2C und SPI einschalten, Benutzer in die Gruppen gpio/i2c/spi"
	[bootled]="Status-LED an GPIO ${BOOT_LED_GPIO}: blinkt beim Booten, an = Schlaf, aus = Software läuft"
	[python]="Python-Pakete per pip: ${PIP_PACKAGES[*]}"
	[software]="Software aus GitHub laden (${REPO_BRANCH}) und nach ${DEPLOY_DIR} kopieren"
	[service]="Autostart-Dienst ${SERVICE_NAME} (watchdog.py) einrichten"
	[shutdown]="Herunterfahren per Drehregler erlauben (sudo-Regel) + Backlight danach aus"
	[network]="WLAN für das Bedienpult freigeben (polkit), Land ${WIFI_COUNTRY}, feste IP ${LAN_ADDRESS} an ${LAN_DEVICE}"
	[hotspot]="Zuschauer-WLAN (WLAN Live View): Dienst ${HOTSPOT_SERVICE} und sudo-Regel"
	[spielstand]="Gesicherten Spielstand beim Abmelden von ssh behalten (logind: RemoveIPC=no)"
	[testtools]="(optional) Adafruit-Bibliotheken für die ILI9341-Testskripte"
)

# =============================================================================
# HILFSFUNKTIONEN
# =============================================================================
RUN_STAMP="$(date +%Y%m%d-%H%M%S)"   # gemeinsamer Zeitstempel für alle Sicherungen dieses Laufs
# Schritte laufen in einer Subshell (ein Fehler beendet dann nur den Schritt, nicht das Menü).
# Deshalb wird "Neustart nötig" über eine Datei gemerkt statt über eine Variable.
REBOOT_FLAG="$(mktemp /tmp/setup-reboot.XXXXXX)"; rm -f "$REBOOT_FLAG"
trap 'rm -f "$REBOOT_FLAG"' EXIT

log()  { printf '\033[1;34m[setup]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[  ok ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn ]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[FEHLER]\033[0m %s\n' "$*" >&2; exit 1; }

need_reboot() { touch "$REBOOT_FLAG"; }

HAVE_WHIPTAIL=0
command -v whiptail >/dev/null 2>&1 && HAVE_WHIPTAIL=1

# ja/nein-Frage (whiptail oder Textzeile). Ohne Terminal (z. B. per Skript) gilt "ja".
ask_yes_no() {
	local text="$1"
	[[ -t 0 ]] || return 0
	if ((HAVE_WHIPTAIL)); then
		whiptail --title "Kanupolo-Bedienpult" --yesno "$text" 20 74
	else
		local a
		printf '%s [j/N] ' "$text"
		read -r a
		[[ "$a" == [jJyY]* ]]
	fi
}

pause() { [[ -t 0 ]] && read -r -p $'\nWeiter mit Enter ... ' _ || true; }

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
	[[ -f "${cfg}.bak.${RUN_STAMP}" ]] || cp -p "$cfg" "${cfg}.bak.${RUN_STAMP}"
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

# Dateien, die im Git-Klon (raspi/) und auf dem Pi (DEPLOY_DIR) vorhanden sind, aber unterschiedlich
deploy_differences() {
	[[ -d "${REPO_DIR}/raspi" ]] || return 0
	local f name
	for f in "${REPO_DIR}"/raspi/*; do
		[[ -f "$f" ]] || continue
		name="$(basename "$f")"
		[[ "$name" == "tasten.json" ]] && continue
		[[ -f "${DEPLOY_DIR}/${name}" ]] && ! cmp -s "$f" "${DEPLOY_DIR}/${name}" && echo "$name"
	done
	return 0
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

	# tasten.json gehört zur Verkabelung dieses Pi (tasten_finden.py) - eine vorhandene bleibt
	local keep=()
	[[ -f "${DEPLOY_DIR}/tasten.json" ]] && keep=(--exclude='tasten.json')

	# Schutz: Dateien auf dem Pi, die sich vom GitHub-Stand unterscheiden, erst nach Rückfrage überschreiben
	local changed
	changed="$(deploy_differences)"
	if [[ -n "$changed" ]]; then
		warn "Diese Dateien auf dem Pi weichen vom GitHub-Stand ab:"
		printf '        %s\n' $changed >&2
		if ! ask_yes_no "Diese Dateien auf dem Pi weichen vom GitHub-Stand ab und würden überschrieben:

$(printf '  %s\n' $changed)

Ist dort etwas Neueres als auf GitHub (z. B. noch nicht gepusht),
geht es verloren (eine Sicherung kommt nach ${PI_HOME}/backup/).

Trotzdem überschreiben?"; then
			warn "Software nicht kopiert - Dateien auf dem Pi bleiben unverändert."
			return 0
		fi
	fi

	# Skripte dorthin kopieren, wo watchdog.py und der Dienst sie erwarten.
	# Dateien, die dabei überschrieben würden, werden vorher gesichert.
	local backup_dir="${PI_HOME}/backup/${RUN_STAMP}"
	as_user rsync -a --backup --backup-dir="$backup_dir" "${keep[@]}" \
		--exclude='TeamNamen.ini*' --exclude='Einstellungen.ini*' --exclude='WebAnzeige.ini*' --exclude='__pycache__/' --exclude='.DS_Store' --exclude='._*' \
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
	#    (Drehregler-Taster 8 s halten -> Bedienpult1.py bzw. watchdog.py fahren herunter)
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

step_network() {
	command -v nmcli >/dev/null 2>&1 || die "nmcli fehlt - NetworkManager ist nicht installiert."
	systemctl is-active --quiet NetworkManager || die "NetworkManager läuft nicht."

	# 1. Verschlüsselung der gespeicherten WLAN-Kennwörter (wlan_store.py)
	apt_install python3-cryptography

	# 2. polkit-Regel: Bedienpult1.py (läuft als ${PI_USER}, ohne Anmeldesitzung) darf WLAN suchen,
	#    verbinden, Verbindungen anlegen/löschen und WLAN ein-/ausschalten - ohne Passwortabfrage.
	local rule_content
	rule_content="// Angelegt von setup.sh (Schritt network): WLAN-Setup im Bedienpult
polkit.addRule(function(action, subject) {
	var allowed = [
		\"org.freedesktop.NetworkManager.network-control\",
		\"org.freedesktop.NetworkManager.wifi.scan\",
		\"org.freedesktop.NetworkManager.enable-disable-wifi\",
		\"org.freedesktop.NetworkManager.settings.modify.system\",
		\"org.freedesktop.NetworkManager.settings.modify.own\"
	];
	if (subject.user == \"${PI_USER}\" && allowed.indexOf(action.id) >= 0) {
		return polkit.Result.YES;
	}
});"
	if [[ -f "$POLKIT_RULE" && "$(cat "$POLKIT_RULE")" == "$rule_content" ]]; then
		ok "polkit-Regel für das WLAN-Setup ist aktuell."
	else
		mkdir -p "$(dirname "$POLKIT_RULE")"
		local tmp
		tmp="$(mktemp)"
		printf '%s\n' "$rule_content" > "$tmp"
		install -m 0644 -o root -g root "$tmp" "$POLKIT_RULE"
		rm -f "$tmp"
		ok "polkit-Regel geschrieben: ${POLKIT_RULE} (wirkt sofort)"
	fi

	# 3. WLAN-Land (Funkvorschriften) und WLAN einschalten
	if command -v raspi-config >/dev/null 2>&1; then
		if [[ "$(raspi-config nonint get_wifi_country 2>/dev/null)" == "$WIFI_COUNTRY" ]]; then
			ok "WLAN-Land ist ${WIFI_COUNTRY}."
		else
			raspi-config nonint do_wifi_country "$WIFI_COUNTRY" >/dev/null && ok "WLAN-Land auf ${WIFI_COUNTRY} gesetzt."
		fi
	else
		warn "raspi-config fehlt - WLAN-Land nicht gesetzt."
	fi
	command -v rfkill >/dev/null 2>&1 && rfkill unblock wifi || true
	if [[ "$(nmcli radio wifi)" == "enabled" ]]; then
		ok "WLAN ist eingeschaltet."
	else
		nmcli radio wifi on && ok "WLAN eingeschaltet."
	fi

	# 4. Feste IP am Kabel: Die vorhandene Verbindung von ${LAN_DEVICE} wird umgestellt (nicht neu angelegt).
	local con
	con="$(nmcli -g GENERAL.CONNECTION device show "$LAN_DEVICE" 2>/dev/null || true)"
	[[ -n "$con" ]] || con="$(nmcli -t -f NAME,TYPE,DEVICE connection show | awk -F: -v d="$LAN_DEVICE" '$2=="802-3-ethernet" && ($3==d || $3=="") {print $1; exit}')"
	[[ -n "$con" ]] || die "Keine Kabelverbindung für ${LAN_DEVICE} gefunden."

	local want="manual|${LAN_ADDRESS}|${LAN_GATEWAY}|${LAN_DNS}|${LAN_ROUTE_METRIC}|${LAN_ROUTE_METRIC}"
	local have
	have="$(nmcli -g ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns,ipv4.route-metric,ipv6.route-metric connection show "$con" | paste -sd'|')"
	if [[ "$have" == "$want" ]]; then
		ok "${LAN_DEVICE} ('${con}') hat schon die feste IP ${LAN_ADDRESS}."
		return 0
	fi
	log "Bisher (${con}): ${have}"
	if ! ask_yes_no "Kabelnetz ${LAN_DEVICE} ('${con}') auf eine feste IP umstellen?

  Adresse : ${LAN_ADDRESS}
  Gateway : ${LAN_GATEWAY}  (Metrik ${LAN_ROUTE_METRIC}, WLAN wird fürs Internet bevorzugt)
  DNS     : ${LAN_DNS}

Die Adresse darf im Router nicht per DHCP an ein anderes Gerät gehen.
Eine ssh-Verbindung kann dabei kurz hängen."; then
		warn "Feste IP nicht eingestellt."
		return 0
	fi
	# Sicherung der bisherigen Einstellungen, um sie notfalls von Hand zurückzusetzen
	nmcli -g ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns,ipv4.route-metric connection show "$con" \
		> "/root/kanupolo-lan-vorher.${RUN_STAMP}.txt" || true
	nmcli connection modify "$con" \
		ipv4.method manual ipv4.addresses "$LAN_ADDRESS" ipv4.gateway "$LAN_GATEWAY" \
		ipv4.dns "$LAN_DNS" ipv4.route-metric "$LAN_ROUTE_METRIC" ipv6.route-metric "$LAN_ROUTE_METRIC" \
		connection.autoconnect yes
	# reapply ändert die laufende Verbindung, ohne sie abzubauen; klappt das nicht, neu aufbauen
	nmcli device reapply "$LAN_DEVICE" 2>/dev/null || nmcli connection up "$con" >/dev/null
	ok "${LAN_DEVICE}: feste IP ${LAN_ADDRESS} (vorher gesichert in /root/kanupolo-lan-vorher.${RUN_STAMP}.txt)"
}

step_hotspot() {
	command -v nmcli >/dev/null 2>&1 || die "nmcli fehlt - NetworkManager ist nicht installiert."
	apt_install dnsmasq-base nftables iw
	local src="${DEPLOY_DIR}/kanupolo-hotspot.sh"
	[[ -f "$src" ]] || die "${src} fehlt - zuerst Schritt 'software'."
	bash -n "$src" || die "${src} ist fehlerhaft - nichts geändert."

	# 1. Skript: Es läuft als root und darf deshalb nicht dem Benutzer gehören
	if cmp -s "$src" "$HOTSPOT_HELPER"; then
		ok "${HOTSPOT_HELPER} ist aktuell."
	else
		install -m 0755 -o root -g root "$src" "$HOTSPOT_HELPER"
		ok "Hotspot-Skript installiert: ${HOTSPOT_HELPER}"
	fi

	# 2. Dienst: startet nicht beim Booten, das Bedienpult schaltet ihn
	local unit="/etc/systemd/system/${HOTSPOT_SERVICE}" content
	content="# Angelegt von setup.sh (Schritt hotspot)
[Unit]
Description=Zuschauer-WLAN des Kanupolo-Bedienpults
After=NetworkManager.service

[Service]
Type=simple
Environment=KANUPOLO_CONFIG=${DEPLOY_DIR}/WebAnzeige.ini
ExecStart=${HOTSPOT_HELPER}
ExecStopPost=${HOTSPOT_HELPER} --aufraeumen
Nice=10
Restart=on-failure
RestartSec=10
TimeoutStopSec=20"
	if [[ -f "$unit" && "$(cat "$unit")" == "$content" ]]; then
		ok "${HOTSPOT_SERVICE} ist aktuell."
	else
		printf '%s\n' "$content" > "$unit"
		systemctl daemon-reload
		ok "${HOTSPOT_SERVICE} geschrieben."
	fi

	# 3. sudo-Regel: PI_USER darf genau diesen Dienst neu starten und stoppen
	local rule_content tmp
	rule_content="${PI_USER} ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block restart ${HOTSPOT_SERVICE}, /usr/bin/systemctl --no-block stop ${HOTSPOT_SERVICE}"
	if [[ -f "$HOTSPOT_SUDO_RULE" && "$(cat "$HOTSPOT_SUDO_RULE")" == "$rule_content" ]]; then
		ok "sudo-Regel für den Hotspot ist aktuell."
	else
		tmp="$(mktemp)"
		printf '%s\n' "$rule_content" > "$tmp"
		visudo -cf "$tmp" >/dev/null || { rm -f "$tmp"; die "sudo-Regel ungültig - nichts geändert."; }
		install -m 0440 -o root -g root "$tmp" "$HOTSPOT_SUDO_RULE"
		rm -f "$tmp"
		ok "sudo-Regel geschrieben: ${HOTSPOT_SUDO_RULE}"
	fi
	log "Das laufende Bedienpult schaltet den Hotspot in wenigen Sekunden ein (General Setup -> WLAN Live View)."
}

step_spielstand() {
	# Bedienpult1.py sichert das laufende Spiel in /dev/shm. Ohne diese Einstellung löscht systemd-logind
	# die Datei, sobald sich die letzte ssh-Sitzung des Benutzers abmeldet.
	local content="# Angelegt von setup.sh (Schritt spielstand): Spielstand in /dev/shm behalten
[Login]
RemoveIPC=no"
	if [[ -f "$LOGIND_CONF" && "$(cat "$LOGIND_CONF")" == "$content" ]]; then
		ok "Einstellung ist schon vorhanden."
	else
		mkdir -p "$(dirname "$LOGIND_CONF")"
		printf '%s\n' "$content" > "$LOGIND_CONF"
		ok "Einstellung geschrieben: ${LOGIND_CONF}"
	fi
	systemctl reload systemd-logind 2>/dev/null || true
	sleep 1
	if [[ "$(busctl get-property org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager RemoveIPC 2>/dev/null)" == "b false" ]]; then
		ok "Der gesicherte Spielstand bleibt beim Abmelden erhalten."
	else
		need_reboot
	fi
}

# =============================================================================
# WEITERE AKTIONEN (nur im Menü)
# =============================================================================
action_tasten() {
	local script="${DEPLOY_DIR}/tasten_finden.py"
	[[ -f "$script" ]] || { warn "${script} fehlt - zuerst Schritt 'software'."; return 0; }
	log "Taster erkennen. Bedienpult1.py darf nicht laufen: RESET in den Schlafzustand schalten."
	as_user python3 "$script" || warn "tasten_finden.py wurde mit Fehler beendet."
}

status_line() {  # status_line <ok 0/1> <text>
	if [[ "$1" == 1 ]]; then printf '  \033[1;32m✔\033[0m %s\n' "$2"; else printf '  \033[1;31m✘\033[0m %s\n' "$2"; fi
}

action_status() {
	local b
	echo "Status der Einrichtung (Benutzer ${PI_USER}):"
	[[ -e /dev/i2c-1 ]]      && b=1 || b=0; status_line $b "I2C aktiv (/dev/i2c-1)"
	[[ -e /dev/spidev0.0 ]]  && b=1 || b=0; status_line $b "SPI aktiv (/dev/spidev0.0)"
	local g missing_groups=""
	for g in gpio i2c spi; do id -nG "$PI_USER" | tr ' ' '\n' | grep -qx "$g" || missing_groups+=" $g"; done
	[[ -z "$missing_groups" ]] && b=1 || b=0; status_line $b "Benutzer in den Gruppen gpio/i2c/spi${missing_groups:+ (fehlt:${missing_groups})}"
	[[ -d /sys/class/leds/bootled ]] && b=1 || b=0; status_line $b "Status-LED (bootled) an GPIO ${BOOT_LED_GPIO}"
	as_user python3 -c 'import luma.lcd' 2>/dev/null && b=1 || b=0; status_line $b "Python-Paket luma.lcd"
	systemctl is-enabled --quiet "$SERVICE_NAME" 2>/dev/null && b=1 || b=0; status_line $b "${SERVICE_NAME} startet beim Booten"
	systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null && b=1 || b=0; status_line $b "${SERVICE_NAME} läuft"
	[[ -f /etc/sudoers.d/020-kanupolo-shutdown ]] && b=1 || b=0; status_line $b "Herunterfahren per Drehregler erlaubt (sudo-Regel)"
	[[ -x /usr/lib/systemd/system-shutdown/kanupolo-backlight-off ]] && b=1 || b=0; status_line $b "Backlight nach dem Herunterfahren aus"
	[[ -f "$POLKIT_RULE" ]] && b=1 || b=0; status_line $b "WLAN-Setup im Bedienpult erlaubt (polkit-Regel)"
	[[ "$(nmcli radio wifi 2>/dev/null)" == "enabled" ]] && b=1 || b=0; status_line $b "WLAN eingeschaltet"
	[[ -x "$HOTSPOT_HELPER" && -f "$HOTSPOT_SUDO_RULE" ]] && b=1 || b=0; status_line $b "Zuschauer-WLAN eingerichtet (${HOTSPOT_SERVICE}: $(systemctl is-active "$HOTSPOT_SERVICE" 2>/dev/null || true))"
	[[ -f "$LOGIND_CONF" ]] && b=1 || b=0; status_line $b "Spielstand bleibt beim Abmelden von ssh erhalten"
	local lan_con lan_method=""
	lan_con="$(nmcli -g GENERAL.CONNECTION device show "$LAN_DEVICE" 2>/dev/null || true)"
	[[ -n "$lan_con" ]] && lan_method="$(nmcli -g ipv4.method,ipv4.addresses connection show "$lan_con" 2>/dev/null | paste -sd' ' || true)"
	[[ "$lan_method" == manual* ]] && b=1 || b=0; status_line $b "Feste IP an ${LAN_DEVICE}: ${lan_method:-keine Verbindung}"
	echo "  Netzwerk: $(ip -4 -br addr | awk '$1!="lo"{printf "%s %s  ", $1, $3}')"
	if [[ -f "${DEPLOY_DIR}/tasten.json" ]]; then
		status_line 1 "Taster erkannt: $(grep -c '"addr"' "${DEPLOY_DIR}/tasten.json") von 7 (tasten.json)"
	else
		status_line 0 "Taster noch nicht erkannt (tasten.json fehlt)"
	fi
	if command -v i2cdetect >/dev/null 2>&1; then
		echo "  I2C-Geräte: $(i2cdetect -y 1 2>/dev/null | tail -n +2 | cut -c5- | tr -s ' -' ' ' | xargs)"
	fi

	echo
	echo "Software:"
	if [[ -d "${REPO_DIR}/.git" ]]; then
		local local_head remote_head
		local_head="$(as_user git -C "$REPO_DIR" log -1 --format='%h %s' 2>/dev/null)"
		echo "  Git-Klon ${REPO_DIR}: ${local_head}"
		remote_head="$(timeout 8 sudo -u "$PI_USER" -H git -C "$REPO_DIR" ls-remote origin "refs/heads/${REPO_BRANCH}" 2>/dev/null | cut -c1-7)"
		if [[ -z "$remote_head" ]]; then
			echo "  GitHub: nicht erreichbar"
		elif [[ "$remote_head" == "${local_head%% *}" ]]; then
			status_line 1 "Git-Klon entspricht GitHub (${REPO_BRANCH})"
		else
			status_line 0 "GitHub hat einen neueren Stand (${remote_head}) - Schritt 'software' holt ihn"
		fi
		local changed
		changed="$(deploy_differences)"
		if [[ -z "$changed" ]]; then
			status_line 1 "Dateien in ${DEPLOY_DIR} entsprechen dem Git-Klon"
		else
			status_line 0 "Dateien in ${DEPLOY_DIR}, die vom Git-Klon abweichen: $(echo $changed)"
		fi
	else
		status_line 0 "Git-Klon ${REPO_DIR} fehlt (Schritt 'software')"
	fi
	[[ -f "$REBOOT_FLAG" ]] && warn "Neustart nötig, damit alle Änderungen wirksam werden."
	return 0
}

action_reboot() {
	ask_yes_no "Raspberry Pi jetzt neu starten?" && { log "Neustart ..."; systemctl reboot; exit 0; }
	return 0
}

action_poweroff() {
	ask_yes_no "Raspberry Pi jetzt herunterfahren?

Einschalten danach nur per Stromreset." && { log "Fahre herunter ..."; systemctl poweroff; exit 0; }
	return 0
}

# =============================================================================
# ABLAUF
# =============================================================================
list_steps() {
	echo "Standard-Schritte (in dieser Reihenfolge, 'all' = alle):"
	for s in "${DEFAULT_STEPS[@]}"; do printf '  %-11s %s\n' "$s" "${STEP_INFO[$s]}"; done
	echo "Optionale Schritte (nur auf Aufruf):"
	for s in "${OPTIONAL_STEPS[@]}"; do printf '  %-11s %s\n' "$s" "${STEP_INFO[$s]}"; done
}

# Schritte nacheinander ausführen. Jeder läuft in einer Subshell: Ein Fehler bricht nur
# diesen Schritt ab, die übrigen laufen weiter. Rückgabe 1, wenn ein Schritt fehlschlug.
run_steps() {
	local s rc failed=()
	log "Benutzer: ${PI_USER} | Schritte: $*"
	for s in "$@"; do
		echo
		log "=== ${s}: ${STEP_INFO[$s]:-}"
		set +e
		( set -e; "step_${s}" )
		rc=$?
		set -e
		((rc == 0)) || { warn "Schritt '${s}' fehlgeschlagen."; failed+=("$s"); }
	done
	echo
	if ((${#failed[@]})); then
		warn "Fehlgeschlagen: ${failed[*]}"
	else
		ok "Einrichtung abgeschlossen."
	fi
	[[ -f "$REBOOT_FLAG" ]] && warn "Neustart nötig, damit alle Änderungen wirksam werden (Menü: Neustart)."
	((${#failed[@]} == 0))
}

# Schritte in fester Reihenfolge auswählen (Checkliste, nichts vorausgewählt)
choose_steps() {
	local all=("${DEFAULT_STEPS[@]}" "${OPTIONAL_STEPS[@]}") s chosen=()
	if ((HAVE_WHIPTAIL)); then
		local items=()
		for s in "${all[@]}"; do items+=("$s" "${STEP_INFO[$s]:0:60}" OFF); done
		local out
		out="$(whiptail --title "Einrichtungsschritte" --separate-output \
			--checklist "Leertaste = auswählen, Enter = ausführen" 20 78 ${#all[@]} \
			"${items[@]}" 3>&1 1>&2 2>&3)" || return 0
		mapfile -t chosen <<< "$out"
	else
		local i=1 nums
		for s in "${all[@]}"; do printf '  %d) %-11s %s\n' "$i" "$s" "${STEP_INFO[$s]}"; ((i++)); done
		read -r -p "Nummern eingeben (z. B. 1 3 7), leer = zurück: " nums
		for i in $nums; do
			[[ "$i" =~ ^[0-9]+$ ]] && ((i >= 1 && i <= ${#all[@]})) && chosen+=("${all[i-1]}")
		done
	fi
	# leere Einträge entfernen, Reihenfolge der Liste beibehalten
	local ordered=()
	for s in "${all[@]}"; do
		[[ " ${chosen[*]} " == *" $s "* ]] && ordered+=("$s")
	done
	((${#ordered[@]})) || { log "Nichts ausgewählt."; return 0; }
	run_steps "${ordered[@]}" || true
	pause
}

menu() {
	local choice
	while true; do
		if ((HAVE_WHIPTAIL)); then
			choice="$(whiptail --title "Kanupolo-Bedienpult - Einrichtung" --menu \
				"Benutzer: ${PI_USER}   Bitte wählen:" 20 74 8 \
				schritte "Einrichtungsschritte auswählen ..." \
				alles    "Alles (Neuinstallation: alle Standard-Schritte)" \
				tasten   "Taster am I/O-Expander erkennen (tasten_finden.py)" \
				status   "Status anzeigen" \
				neustart "Raspberry Pi neu starten" \
				aus      "Raspberry Pi herunterfahren" \
				ende     "Beenden" \
				3>&1 1>&2 2>&3)" || choice=ende
		else
			echo
			echo "=== Kanupolo-Bedienpult - Einrichtung (Benutzer ${PI_USER}) ==="
			echo "  1) Einrichtungsschritte auswählen"
			echo "  2) Alles (Neuinstallation)"
			echo "  3) Taster erkennen"
			echo "  4) Status anzeigen"
			echo "  5) Neustart"
			echo "  6) Herunterfahren"
			echo "  0) Beenden"
			read -r -p "Auswahl: " choice
			case "$choice" in
				1) choice=schritte ;; 2) choice=alles ;; 3) choice=tasten ;; 4) choice=status ;;
				5) choice=neustart ;; 6) choice=aus ;; 0|"") choice=ende ;; *) continue ;;
			esac
		fi
		clear 2>/dev/null || true
		case "$choice" in
			schritte) choose_steps ;;
			alles)
				if ask_yes_no "Alle Standard-Schritte ausführen?

$(printf '  %s\n' "${DEFAULT_STEPS[@]}")"; then
					run_steps "${DEFAULT_STEPS[@]}" || true
					pause
				fi ;;
			tasten)   action_tasten; pause ;;
			status)   action_status; pause ;;
			neustart) action_reboot ;;
			aus)      action_poweroff ;;
			ende)     break ;;
		esac
	done
	[[ -f "$REBOOT_FLAG" ]] && warn "Neustart nötig, damit alle Änderungen wirksam werden: sudo reboot"
	return 0
}

main() {
	if [[ "${1:-}" == "--list" || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
		list_steps
		exit 0
	fi

	((EUID == 0)) || die "Bitte mit sudo ausführen: sudo $0 $*"
	[[ -n "$PI_HOME" && -d "$PI_HOME" ]] || die "Benutzer '${PI_USER}' oder sein Home-Verzeichnis fehlt."

	# Ohne Angaben: Auswahlmenü
	if (($# == 0)); then
		[[ -t 0 ]] || die "Kein Terminal für das Menü - Schritte angeben, z. B.: sudo $0 all"
		menu
		exit 0
	fi

	local steps=("$@")
	[[ "${steps[*]}" == "all" ]] && steps=("${DEFAULT_STEPS[@]}")
	for s in "${steps[@]}"; do
		declare -F "step_${s}" >/dev/null || { list_steps; die "Unbekannter Schritt: '${s}'"; }
	done
	run_steps "${steps[@]}"
}

main "$@"
