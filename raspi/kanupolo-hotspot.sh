#!/usr/bin/env bash
# kanupolo-hotspot.sh - offenes Zuschauer-WLAN für die Web-Anzeige (WLAN Live View).
#
# Läuft als root im Dienst kanupolo-hotspot.service. "setup.sh hotspot" kopiert das Skript nach
# /usr/local/sbin/kanupolo-hotspot (gehört root); das Bedienpult darf den Dienst nur neu starten und stoppen.
# Von Hand:  sudo systemctl restart|stop kanupolo-hotspot      Meldungen: journalctl -u kanupolo-hotspot
#
# Der Hotspot läuft auf uap0 neben dem WLAN des Bedienpults (wlan0), immer auf demselben Kanal.
# Zuschauer erreichen nur die Web-Anzeige: kein Internet, kein Panel, kein SSH.
#   (ohne Option)   einschalten und überwachen, bis der Dienst gestoppt wird
#   --aufraeumen    alles zurücksetzen (ruft der Dienst beim Stoppen selbst auf)
#   --regeln        nur die Firewall-Regeln ausgeben

set -u
export LC_ALL=C.UTF-8 PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

AP=uap0
STA=wlan0
CON=kanupolo-hotspot
IP=10.42.0.1                  # wie HOTSPOT_IP in webanzeige.py
WEB_PORT=8080
TABLE=kanupolo_hotspot
DNS_FILE=/etc/NetworkManager/dnsmasq-shared.d/kanupolo-hotspot.conf
RUN_DIR=/run/kanupolo-hotspot
CONFIG="${KANUPOLO_CONFIG:-/home/polo/WebAnzeige.ini}"
CHECK_SEC=5
CHANNEL_EVERY=3               # Kanal nur bei jeder 3. Prüfung vergleichen

regeln() {
	cat <<EOF
table inet $TABLE {
	chain prerouting {
		type nat hook prerouting priority dstnat; policy accept;
		iifname "$AP" udp dport 53 redirect to :53
		iifname "$AP" tcp dport 53 redirect to :53
		iifname "$AP" tcp dport 80 redirect to :$WEB_PORT
	}
	chain input {
		type filter hook input priority filter; policy accept;
		iifname != "$AP" accept
		ct state established,related accept
		udp dport { 53, 67 } accept
		tcp dport { 53, $WEB_PORT } accept
		icmp type echo-request accept
		meta l4proto tcp reject with tcp reset
		drop
	}
	chain forward {
		type filter hook forward priority filter; policy accept;
		iifname "$AP" meta l4proto tcp reject with tcp reset
		iifname "$AP" drop
		oifname "$AP" drop
	}
}
EOF
}

# Status für das Menü (hotspot.py): an | startet | WLAN aus | Fehler
status() {
	[[ "$(cat "$RUN_DIR/status" 2>/dev/null)" == "$1" ]] && return
	echo "$1" >"$RUN_DIR/status"
	echo "Status: $1"
}

aufraeumen() {
	nmcli connection delete "$CON" >/dev/null 2>&1
	iw dev "$AP" del 2>/dev/null
	nft delete table inet "$TABLE" 2>/dev/null
	rm -f "$DNS_FILE"
	[[ -f "$RUN_DIR/ip_forward" ]] && cat "$RUN_DIR/ip_forward" >/proc/sys/net/ipv4/ip_forward
	[[ -f "$RUN_DIR/power_save" ]] && iw dev "$STA" set power_save "$(cat "$RUN_DIR/power_save")" 2>/dev/null
	rm -rf "$RUN_DIR"
	return 0
}

hotspot_name() {
	local n
	n="$(sed -n 's/^hotspot_name *= *//p' "$CONFIG" 2>/dev/null | head -1 | tr -d '\000-\037\177')"
	n="${n%"${n##*[![:space:]]}"}"
	(( $(printf %s "$n" | wc -c) <= 32 )) || n=""
	printf %s "${n:-Kanupolo}"
}

kanal() { iw dev "$1" info 2>/dev/null | awk '$1=="channel"{print $2; exit}'; }
sta_kanal() { iw dev "$STA" link 2>/dev/null | grep -q '^Connected' && kanal "$STA"; }
funk_an() { [[ "$(nmcli radio wifi 2>/dev/null)" == enabled ]]; }
laeuft() { [[ "$(nmcli -g GENERAL.STATE device show "$AP" 2>/dev/null)" == 100* ]]; }

einschalten() {     # einschalten <Kanal>
	if ! ip link show "$AP" >/dev/null 2>&1; then
		local mac
		mac="$(cat "/sys/class/net/$STA/address")" || return 1
		iw dev "$STA" interface add "$AP" type __ap addr "be:${mac#*:}" || return 1
		nmcli device set "$AP" managed yes >/dev/null 2>&1
		sleep 2
	fi
	nmcli connection delete "$CON" >/dev/null 2>&1
	nmcli connection add save no type wifi ifname "$AP" con-name "$CON" autoconnect no ssid "$SSID" \
		802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel "$1" 802-11-wireless.powersave 2 \
		ipv4.method shared ipv4.addresses "$IP/24" ipv6.method disabled >/dev/null || return 1
	nmcli --wait 40 connection up "$CON" ifname "$AP" >/dev/null || return 1
	iw dev "$STA" set power_save off 2>/dev/null
	echo "Hotspot \"$SSID\" läuft auf Kanal $1."
}

case "${1:-}" in
	--regeln) regeln; exit 0 ;;
	--name) hotspot_name; echo; exit 0 ;;
esac
[[ $EUID -eq 0 ]] || { echo "Nur als root (sudo)."; exit 1; }
aufraeumen                    # auch vor dem Start: Reste eines Absturzes
[[ "${1:-}" == "--aufraeumen" ]] && exit 0

mkdir -p "$RUN_DIR"
status "startet"
cat /proc/sys/net/ipv4/ip_forward >"$RUN_DIR/ip_forward"
iw dev "$STA" get power_save 2>/dev/null | awk '{print $NF}' >"$RUN_DIR/power_save"
SSID="$(hotspot_name)"

# Firewall zuerst, damit der Hotspot nie ungeschützt läuft
regeln | nft -f - || { status "Fehler"; echo "Firewall-Regeln nicht gesetzt."; exit 1; }
echo "address=/#/$IP" >"$DNS_FILE"          # jeder Name führt zum Pi

# Im Normalfall nur ein Blick in /sys: nmcli kostet auf dem Pi Zero je 0,3 s Rechenzeit und bremst das Bedienpult.
round=0
while true; do
	state=""
	[[ -r "/sys/class/net/$AP/operstate" ]] && read -r state <"/sys/class/net/$AP/operstate"
	if [[ "$state" == up && "$(<"$RUN_DIR/status")" == an ]] && (( ++round % CHANNEL_EVERY )); then
		sleep "$CHECK_SEC"
		continue
	fi
	if [[ "$state" != up ]] && ! funk_an; then
		status "WLAN aus"
	else
		want="$(sta_kanal)"
		# Anderer Kanal als das Bedienpult-WLAN geht nicht: Der Hotspot zieht um. Ohne WLAN bleibt er, wo er ist.
		if { [[ "$state" != up || "$(<"$RUN_DIR/status")" != an ]] && ! laeuft; } || [[ -n "$want" && "$want" != "$(kanal "$AP")" ]]; then
			status "startet"
			ch="${want:-6}"
			(( ch <= 13 )) || ch=6
			if einschalten "$ch"; then status "an"; else status "Fehler"; sleep 10; fi
		else
			status "an"
		fi
	fi
	sleep "$CHECK_SEC"
done
