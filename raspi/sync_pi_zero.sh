#!/usr/bin/env bash


#chmod +x ~/sync_pi_zero.sh
#~/sync_pi_zero.sh

set -euo pipefail

#Simulation der software
DRY_RUN="false"

# === KONFIGURATION ANPASSEN ===
PI_USER="polo"
PI_HOST="192.168.1.226"
PI_SSH_PORT="22"
PI_SSH_KEY="$HOME/.ssh/id_ed25519"
PI_SSH_PUB="${PI_SSH_KEY}.pub"

REMOTE_DIR="/home/polo/"
LOCAL_DIR="/Volumes/LAUFWERK_B/Projekte/Spielstandsanzeige/Panel32x16/rp2350_scorboard/raspi/"
LOG_FILE="$HOME/Library/Logs/sync_pi_zero.log"


SSH_SETUP="false"
# ==============================

for arg in "$@"; do
    case "$arg" in
        --ssh_setup)
            SSH_SETUP="true"
            ;;
        --dry-run)
            DRY_RUN="true"
            ;;
        *)
            echo "Unbekannte Option: $arg"
            echo "Verwendung: $0 [--ssh_setup] [--dry-run]"
            exit 1
            ;;
    esac
done

mkdir -p "$LOCAL_DIR" "$(dirname "$LOG_FILE")"

log() {
    printf "[%s] %s\n" "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG_FILE"
}

setup_ssh_key() {
    log "Starte SSH-Key-Setup für ${PI_USER}@${PI_HOST}:${PI_SSH_PORT}..."

    mkdir -p "$HOME/.ssh"
    chmod 700 "$HOME/.ssh"


    if [[ ! -f "$PI_SSH_KEY" ]]; then
        log "Kein SSH-Key unter '$PI_SSH_KEY' gefunden. Erstelle neuen ed25519-Key..."
        ssh-keygen -t ed25519 -f "$PI_SSH_KEY" -N "" -C "macmini-to-pizero"
    else
        log "Vorhandener SSH-Key unter '$PI_SSH_KEY' wird verwendet."
    fi

    if [[ ! -f "$PI_SSH_PUB" ]]; then
        log "FEHLER: Public Key '$PI_SSH_PUB' fehlt."
        exit 1
    fi

    log "Übertrage Public Key auf ${PI_USER}@${PI_HOST} (Passwort von '${PI_USER}' wird ggf. abgefragt)..."
    cat "$PI_SSH_PUB" | ssh -p "$PI_SSH_PORT" "${PI_USER}@${PI_HOST}" \
        "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"

    log "Teste passwortlosen SSH-Login..."
    if ssh -p "$PI_SSH_PORT" -i "$PI_SSH_KEY" -o BatchMode=yes -o ConnectTimeout=10 "${PI_USER}@${PI_HOST}" "true"; then
        log "SSH-Setup erfolgreich: Passwortloser Login funktioniert."
    else
        log "FEHLER: Passwortloser Login hat noch nicht geklappt. Prüfe Berechtigungen auf dem Pi Zero."
        exit 1
    fi
}

if [[ "$SSH_SETUP" == "true" ]]; then
    setup_ssh_key
    exit 0
fi

RSYNC_BIN="rsync"
if command -v /opt/homebrew/bin/rsync >/dev/null 2>&1; then
    RSYNC_BIN="/opt/homebrew/bin/rsync"
fi

SSH_CMD="ssh -p ${PI_SSH_PORT} -i ${PI_SSH_KEY} -o BatchMode=yes -o ConnectTimeout=10"

RSYNC_OPTS=(
    -avz
    --update
    --modify-window=2
    --exclude=".*"
    --exclude="Panel32x16/"   # Git-Klon von setup.sh auf dem Pi
    --exclude="backup/"       # Sicherungen von setup.sh auf dem Pi
    --include="*/"
    --include="*.py"
    --include="*.json" 
    --include="*.ini"
    --include="*.sh"
    --exclude="*"
    -e "$SSH_CMD"
)

if [[ "$DRY_RUN" == "true" ]]; then
    RSYNC_OPTS+=(--dry-run)
fi

log "Starte bidirektionalen Sync: ${PI_USER}@${PI_HOST}:${REMOTE_DIR} <-> ${LOCAL_DIR}"

if ! ssh -p "$PI_SSH_PORT" -i "$PI_SSH_KEY" -o BatchMode=yes -o ConnectTimeout=5 "${PI_USER}@${PI_HOST}" "true" >/dev/null 2>&1; then
    log "FEHLER: Pi Zero (${PI_USER}@${PI_HOST}) nicht per SSH erreichbar. Nutze ggf. '$0 --ssh_setup'."
    exit 1
fi

log "Schritt 1/2: Pi -> Mac mini"
"$RSYNC_BIN" "${RSYNC_OPTS[@]}" "${PI_USER}@${PI_HOST}:${REMOTE_DIR}" "$LOCAL_DIR" 2>&1 | tee -a "$LOG_FILE"

log "Schritt 2/2: Mac mini -> Pi"
"$RSYNC_BIN" "${RSYNC_OPTS[@]}" "$LOCAL_DIR" "${PI_USER}@${PI_HOST}:${REMOTE_DIR}" 2>&1 | tee -a "$LOG_FILE"

log "Synchronisation abgeschlossen."