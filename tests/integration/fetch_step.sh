#!/usr/bin/env bash
# step et step-ca pour test_pki_step_ca.py : versions et sommes fixées (amd64).
set -euo pipefail
dest=${1:?usage : fetch_step.sh DOSSIER}
readonly CLI=0.31.1 CA=0.31.0
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

fetch() { # dépôt version archive somme
  curl -fsSL --retry 3 -o "$tmp/$3" "https://github.com/smallstep/$1/releases/download/v$2/$3"
  echo "$4  $tmp/$3" | sha256sum -c -
  tar -xzf "$tmp/$3" -C "$tmp"
}

fetch cli "$CLI" "step_linux_${CLI}_amd64.tar.gz" \
  8144fbbfb63ed28516ede7d13c09c6d3f108b78cf127f6c0394a4d72ae545cb0
fetch certificates "$CA" "step-ca_linux_${CA}_amd64.tar.gz" \
  becdf68fc6c6385db0c9f3f896884a98e17eae0ad860f1d03267d07fea72cfe3
mkdir -p "$dest"
install -m 0755 "$tmp/step_${CLI}/bin/step" "$tmp/step-ca" "$dest/"
