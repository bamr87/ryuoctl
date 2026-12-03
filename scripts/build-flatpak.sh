#!/usr/bin/env bash
# Build the Flatpak (desktop app + command line + background service) and
# install it for the current user.
#
#   scripts/build-flatpak.sh            build and install
#   scripts/build-flatpak.sh --bundle   also write dist/ryuoctl.flatpak, a single
#                                       file you can copy to another PC and install
#                                       with `flatpak install --user ryuoctl.flatpak`
#
# Needs flatpak, the flathub remote and either flatpak-builder or the
# org.flatpak.Builder Flatpak. The first build compiles protobuf and adb
# (a few minutes); later builds reuse them.
set -euo pipefail
cd "$(dirname "$0")/.."

app_id=io.github.bamr87.Ryuoctl
manifest=packaging/flatpak/$app_id.yml
out=build/flatpak
bundle=0
[ "${1:-}" = "--bundle" ] && bundle=1

if command -v flatpak-builder >/dev/null; then
  fb=(flatpak-builder)
elif flatpak info org.flatpak.Builder >/dev/null 2>&1; then
  fb=(flatpak run --command=flatpak-builder org.flatpak.Builder)
else
  echo "flatpak-builder not found; install it with: flatpak install flathub org.flatpak.Builder" >&2
  exit 1
fi

for ref in org.gnome.Platform//51 org.gnome.Sdk//51; do
  flatpak info "$ref" >/dev/null 2>&1 || flatpak install -y --noninteractive flathub "$ref"
done

mkdir -p "$out"
"${fb[@]}" --force-clean --ccache \
  --state-dir="$out/state" --repo="$out/repo" "$out/app" "$manifest"

# Install with this system's flatpak, not with flatpak-builder --install: run
# from the org.flatpak.Builder Flatpak, that uses the sandbox's own flatpak,
# which writes its path (/app/bin/flatpak, missing on the host) into the
# exported launcher, and the app then won't start from the menu.
remote=ryuoctl-origin
url="file://$PWD/$out/repo"
if grep -qx "$remote" <<<"$(flatpak --user remotes --columns=name)"; then
  flatpak --user remote-modify --no-gpg-verify --url="$url" "$remote"
else
  flatpak --user remote-add --no-gpg-verify "$remote" "$url"
fi
if [ "$(flatpak --user info --show-origin "$app_id" 2>/dev/null)" = "$remote" ]; then
  flatpak --user update -y --noninteractive "$app_id"
else
  flatpak --user install -y --noninteractive --reinstall "$remote" "$app_id"
fi

if [ "$bundle" = 1 ]; then
  mkdir -p dist
  # --runtime-repo lets `flatpak install` fetch the GNOME runtime on a PC without it
  flatpak build-bundle --runtime-repo=https://flathub.org/repo/flathub.flatpakrepo \
    "$out/repo" dist/ryuoctl.flatpak "$app_id"
  ( cd dist && sha256sum ryuoctl.flatpak > ryuoctl.flatpak.sha256 )
  echo "wrote dist/ryuoctl.flatpak"
fi
echo "installed $app_id; start it from the app menu or with: flatpak run $app_id"
