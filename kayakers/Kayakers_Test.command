#!/bin/sh
# Doppelklick startet das Testprogramm für Kayakers.nl, dieses Fenster zum Beenden schließen.
cd "$(dirname "$0")" && exec python3 kayakers_test.py
