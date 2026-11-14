#!/usr/bin/env bash
# Build dist/ryuoctl.pyz: one self-contained file, stdlib only, Python >= 3.11.
set -euo pipefail
cd "$(dirname "$0")/.."
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cp -r src/ryuoctl "$stage/"
cp LICENSE NOTICE.md "$stage/ryuoctl/"
find "$stage" -name __pycache__ -prune -exec rm -rf {} +
mkdir -p dist
python3 -m zipapp "$stage" -o dist/ryuoctl.pyz -p '/usr/bin/env python3' -m 'ryuoctl.cli:main' -c
chmod +x dist/ryuoctl.pyz
( cd dist && sha256sum ryuoctl.pyz > ryuoctl.pyz.sha256 )
echo "built dist/ryuoctl.pyz ($(du -h dist/ryuoctl.pyz | cut -f1))"
