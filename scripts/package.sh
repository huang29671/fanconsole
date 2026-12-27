#!/usr/bin/env bash
# Build in a fresh staging directory without touching the checkout or old releases.
set -euo pipefail
cd "$(dirname "$0")/.."
for tool in python3 fnpack sha256sum; do
    command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 1; }
done
version=$(awk '$1 == "version" {print $3}' manifest)
python3 -B scripts/validate_repo.py
out="fanconsole_${version}_arm.fpk"
if [[ -e "$out" || -e "$out.sha256" ]]; then
    echo "Move existing $out and its .sha256 file before rebuilding." >&2
    exit 1
fi
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage"/{app,cmd,config,wizard}
cp manifest "$stage/"
cp config/{privilege,resource} "$stage/config/"
cp app/{engine,control}.py "$stage/app/"
cp -R app/{ui,www,overlay} "$stage/app/"
cp app/ui/images/icon_64.png "$stage/ICON.PNG"
cp app/ui/images/icon_256.png "$stage/ICON_256.PNG"
cp cmd/{main,{config,install,uninstall,upgrade}_{init,callback}} "$stage/cmd/"
for hook in "$stage"/cmd/*; do
    bash -n "$hook"
    chmod 755 "$hook"
done
(cd "$stage" && fnpack build -d .)
python3 -B scripts/validate_repo.py --fpk "$stage/fanconsole.fpk"
cp "$stage/fanconsole.fpk" "$out"
sha256sum "$out" | tee "$out.sha256"
