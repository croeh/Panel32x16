#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="${SCRIPT_DIR}/raspi/"
RASPI_TARGET="${RASPI_TARGET:-polo@192.168.1.226:/home/polo/}"

# Kein --delete verwenden, da /home/polo/ weitere System- und Benutzerdateien enthaelt.
rsync -avz \
    --exclude '._*' \
    --exclude '.DS_Store' \
    --exclude '__pycache__/' \
    --exclude '*.py[cod]' \
    --exclude '.venv/' \
    --exclude 'venv/' \
    --exclude '.pytest_cache/' \
    "${SRC_DIR}" "${RASPI_TARGET}"
