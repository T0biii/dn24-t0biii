#!/usr/bin/env bash
# Testet die Verwaltung ohne root in einem eigenen Netz- und Mount-Namespace: echtes WireGuard,
# BIRD und nftables, dazu eine Gegenstelle. Am laufenden Router ändert sich nichts.
# Braucht nsd-checkzone im PATH oder NSD_CHECKZONE=/pfad.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
export REPO=$repo NSD_CHECKZONE=${NSD_CHECKZONE:-nsd-checkzone} KEEP=${KEEP:-}
exec unshare -Urnm --pid --fork --kill-child bash "$repo/tests/dn42-admin/inside.sh"
