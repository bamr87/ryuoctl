#!/usr/bin/env bash
# Install ryuoctl for the current user, no root needed.
#
#   curl -fsSL https://raw.githubusercontent.com/bamr87/ryuoctl/main/install.sh | bash
#   curl -fsSL .../install.sh | bash -s -- --service     # also start the background service
#   ./install.sh --from dist/ryuoctl.pyz                 # install a local build
#
# Puts a single file at ~/.local/bin/ryuoctl. Works on SteamOS and other
# read-only-root distributions: nothing outside your home directory is touched.
set -euo pipefail

REPO="bamr87/ryuoctl"
BIN_DIR="${RYUOCTL_BIN_DIR:-$HOME/.local/bin}"
from=""
service=0
version="latest"

while [ $# -gt 0 ]; do
  case "$1" in
    --service) service=1 ;;
    --from) from="$2"; shift ;;
    --version) version="$2"; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
  echo "Python 3.11 or newer is required (found $(python3 --version))" >&2; exit 1; }

mkdir -p "$BIN_DIR"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

if [ -n "$from" ]; then
  cp "$from" "$tmp/ryuoctl.pyz"
else
  if [ "$version" = "latest" ]; then
    base="https://github.com/$REPO/releases/latest/download"
  else
    base="https://github.com/$REPO/releases/download/$version"
  fi
  echo "downloading ryuoctl ($version)..."
  curl -fsSL "$base/ryuoctl.pyz" -o "$tmp/ryuoctl.pyz"
  curl -fsSL "$base/ryuoctl.pyz.sha256" -o "$tmp/ryuoctl.pyz.sha256"
  ( cd "$tmp" && sha256sum -c ryuoctl.pyz.sha256 >/dev/null ) || {
    echo "checksum mismatch; not installing" >&2; exit 1; }
fi

install -m 0755 "$tmp/ryuoctl.pyz" "$BIN_DIR/ryuoctl"
echo "installed $BIN_DIR/ryuoctl ($("$BIN_DIR/ryuoctl" --version))"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "note: add $BIN_DIR to your PATH" ;; esac

"$BIN_DIR/ryuoctl" status --no-probe || true
if [ "$service" = 1 ]; then
  "$BIN_DIR/ryuoctl" service install
else
  echo
  echo "next: ryuoctl service install    # keep the screen fed in the background"
fi
