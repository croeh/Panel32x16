#!/usr/bin/env bash
# hotspot_test.sh - schaltet am Pi vorübergehend ein offenes Zuschauer-WLAN ein und misst mit.
#
#   sudo bash hotspot_test.sh [Minuten] [Name]     Standard: 10 Minuten, "Kanupolo"
#   sudo bash hotspot_test.sh --aufraeumen         nur nötig, wenn der Test hart abgebrochen wurde
#   bash hotspot_test.sh --regeln                  zeigt nur die Firewall-Regeln
#
# Das WLAN des Bedienpults (wlan0) bleibt verbunden, der Hotspot läuft daneben auf uap0 (gleicher Kanal).
# Zuschauer erreichen nur die Web-Anzeige: kein Internet, kein Panel, kein SSH.
# Nach Ablauf, bei Strg+C und bei abgerissener SSH-Verbindung wird alles zurückgesetzt.
# Am besten über das Kabel anmelden (eth0), nicht über WLAN.

set -u
export LC_ALL=C PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

AP=uap0
STA=wlan0
CON=kanupolo-hotspot-test
IP=10.42.0.1
WEB_PORT=8080
REDIRECT_PORT=8081
TABLE=kanupolo_test
DNS_FILE=/etc/NetworkManager/dnsmasq-shared.d/kanupolo-test.conf
STATE_DIR=/run/kanupolo-hotspot-test
LOG=/home/polo/hotspot_test.log
INTERVAL=5

regeln() {
	cat <<EOF
table inet $TABLE {
	chain prerouting {
		type nat hook prerouting priority dstnat; policy accept;
		iifname "$AP" udp dport 53 redirect to :53
		iifname "$AP" tcp dport 53 redirect to :53
		iifname "$AP" tcp dport 80 redirect to :$REDIRECT_PORT
	}
	chain input {
		type filter hook input priority filter; policy accept;
		iifname != "$AP" accept
		ct state established,related accept
		udp dport { 53, 67 } accept
		tcp dport { 53, $WEB_PORT, $REDIRECT_PORT } accept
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

say() { local t; t="$(date +%H:%M:%S) $*"; echo "$t" >>"$LOG"; echo "$t" 2>/dev/null || true; }

aufraeumen() {
	trap '' INT TERM HUP PIPE
	[[ -f "$STATE_DIR/redirect.pid" ]] && kill "$(cat "$STATE_DIR/redirect.pid")" 2>/dev/null
	nmcli connection delete "$CON" >/dev/null 2>&1
	iw dev "$AP" del 2>/dev/null
	nft delete table inet "$TABLE" 2>/dev/null
	rm -f "$DNS_FILE"
	[[ -f "$STATE_DIR/ip_forward" ]] && cat "$STATE_DIR/ip_forward" >/proc/sys/net/ipv4/ip_forward
	[[ -f "$STATE_DIR/power_save" ]] && iw dev "$STA" set power_save "$(cat "$STATE_DIR/power_save")" 2>/dev/null
	rm -rf "$STATE_DIR"
	return 0
}

ende() {
	aufraeumen
	if ip link show "$AP" >/dev/null 2>&1; then
		say "ACHTUNG: $AP ist noch da. Ein Neustart des Pi entfernt es."
	else
		say "Hotspot aus, alles zurückgesetzt."
	fi
	chown polo:polo "$LOG" 2>/dev/null
}

[[ "${1:-}" == "--regeln" ]] && { regeln; exit 0; }
[[ $EUID -eq 0 ]] || { echo "Bitte mit sudo starten: sudo bash $0"; exit 1; }
[[ "${1:-}" == "--aufraeumen" ]] && { aufraeumen; echo "Aufgeräumt."; exit 0; }

MINUTES="${1:-10}"
SSID="${2:-Kanupolo}"
[[ "$MINUTES" =~ ^[1-9][0-9]?$ ]] || { echo "Minuten: 1 bis 99"; exit 1; }
(( ${#SSID} >= 1 && ${#SSID} <= 32 )) || { echo "Name: 1 bis 32 Zeichen"; exit 1; }
[[ -d "$STATE_DIR" ]] && { echo "Reste eines früheren Tests oder Test läuft schon. Sonst: sudo bash $0 --aufraeumen"; exit 1; }
ip link show "$AP" >/dev/null 2>&1 && { echo "$AP gibt es schon, Abbruch."; exit 1; }
ip -4 route | grep -q '^10\.42\.0\.' && { echo "Das Netz 10.42.0.x wird schon benutzt, Abbruch."; exit 1; }
curl -s -m 5 -o /dev/null "http://127.0.0.1:$WEB_PORT/state" \
	|| { echo "Die Web-Anzeige antwortet nicht. Bitte Bedienpult starten und Web-Anzeige einschalten."; exit 1; }

: >"$LOG"
mkdir -p "$STATE_DIR"
trap ende EXIT
trap 'exit 130' INT TERM HUP
cat /proc/sys/net/ipv4/ip_forward >"$STATE_DIR/ip_forward"
iw dev "$STA" get power_save 2>/dev/null | awk '{print $NF}' >"$STATE_DIR/power_save"
START="$(date '+%Y-%m-%d %H:%M:%S')"

kanal() { iw dev "$1" info 2>/dev/null | awk '$1=="channel"{print $2; exit}'; }
verbunden() { iw dev "$STA" link 2>/dev/null | grep -q '^Connected'; }

CH="$(kanal "$STA")"
if verbunden; then say "Bedienpult-WLAN verbunden, Kanal ${CH:-?}."; else CH=6; say "Bedienpult-WLAN nicht verbunden, Hotspot auf Kanal 6."; fi
CH="${CH:-6}"

# Firewall zuerst, damit der Hotspot nie ungeschützt läuft
regeln | nft -f - || { say "Firewall-Regeln nicht gesetzt, Abbruch."; exit 1; }
echo "address=/#/$IP" >"$DNS_FILE"          # jeder Name führt zum Pi
iw dev "$STA" set power_save off 2>/dev/null

MAC="$(cat /sys/class/net/$STA/address)"
iw dev "$STA" interface add "$AP" type __ap addr "be:${MAC#*:}" \
	|| { say "Der WLAN-Chip lässt keinen zweiten Anschluss zu, Abbruch."; exit 1; }
nmcli device set "$AP" managed yes 2>/dev/null
sleep 2
nmcli connection add save no type wifi ifname "$AP" con-name "$CON" autoconnect no ssid "$SSID" \
	802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel "$CH" 802-11-wireless.powersave 2 \
	ipv4.method shared ipv4.addresses "$IP/24" ipv6.method disabled >>"$LOG" 2>&1 \
	|| { say "Hotspot nicht angelegt, Einzelheiten in $LOG"; exit 1; }
nmcli --wait 40 connection up "$CON" ifname "$AP" >>"$LOG" 2>&1 \
	|| { say "Hotspot startet nicht, Einzelheiten in $LOG"; journalctl -u NetworkManager -u wpa_supplicant --since "$START" --no-pager | tail -40 >>"$LOG"; exit 1; }

# leitet jede Anfrage auf Port 80 zur Web-Anzeige; daran erkennen Handys eine "Anmeldeseite"
runuser -u polo -- python3 -c '
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class H(BaseHTTPRequestHandler):
    timeout = 5
    def do_GET(self):
        self.send_response(302)
        self.send_header("Location", sys.argv[3])
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()
    do_HEAD = do_POST = do_GET
    def log_message(self, *a): pass
ThreadingHTTPServer((sys.argv[1], int(sys.argv[2])), H).serve_forever()
' "$IP" "$REDIRECT_PORT" "http://$IP:$WEB_PORT/" >>"$LOG" 2>&1 &
echo $! >"$STATE_DIR/redirect.pid"

say "Hotspot \"$SSID\" läuft auf Kanal $(kanal "$AP") für $MINUTES Minuten. Beenden: Strg+C"
say "Seite von Hand öffnen: http://$IP:$WEB_PORT oder http://kanupolo.live"

max_h=0; max_z=0; lost=0; pings=0; off=0
end=$((SECONDS + MINUTES * 60))
while (( SECONDS < end )); do
	h="$(iw dev "$AP" station dump 2>/dev/null | grep -c '^Station')"
	z="$(ss -Htn state established "( sport = :$WEB_PORT )" | grep -c '10\.42\.0\.[0-9]*:[0-9]* *$')"
	(( h > max_h )) && max_h=$h
	(( z > max_z )) && max_z=$z
	if verbunden; then
		gw="$(ip -4 route show default dev "$STA" | awk '{print $3; exit}')"
		w="verbunden, Kanal $(kanal "$STA")"
		if [[ -n "$gw" ]]; then
			pings=$((pings + 1))
			ms="$(ping -I "$STA" -c 1 -W 2 "$gw" 2>/dev/null | sed -n 's/.*time=\([0-9.]*\).*/\1/p')"
			if [[ -n "$ms" ]]; then w="$w, Router ${ms} ms"; else w="$w, Router antwortet nicht"; lost=$((lost + 1)); fi
		fi
	else
		w="GETRENNT"; off=$((off + 1))
	fi
	say "Handys $h (max $max_h) | Zuschauer $z (max $max_z) | Bedienpult-WLAN: $w | Last $(cut -d' ' -f1 /proc/loadavg)"
	sleep "$INTERVAL"
done

say "Ergebnis: höchstens $max_h Handys und $max_z Zuschauer gleichzeitig; Bedienpult-WLAN ${off}x getrennt, $lost von $pings Pings verloren."
fw="$(journalctl -k --since "$START" --no-pager 2>/dev/null | grep -i brcmf | tail -15)"
[[ -n "$fw" ]] && { say "Meldungen des WLAN-Treibers stehen in $LOG"; echo "$fw" >>"$LOG"; }
exit 0
