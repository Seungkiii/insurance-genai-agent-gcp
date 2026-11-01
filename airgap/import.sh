#!/bin/sh
# Import the bundle into the site. Run on the import PC, which reaches the site only through the bastion.
# Needs skopeo. Verifies checksums before anything goes in.
set -eu
cd "$(dirname "$0")"
OUT=bundle/out
REG=localhost:5000

echo "verify mirror files"
(cd "$OUT" && shasum -a 256 -c --quiet mirror.SHA256SUMS)
mkdir -p data/mirror
cp -R "$OUT/mirror/." data/mirror/

grep -v '^[[:space:]]*#' bundle/images.txt | while read -r src flag; do
  [ -n "$src" ] || continue
  archive=$(printf '%s' "${src%%@*}" | sed 's/[^A-Za-z0-9._-]\{1,\}/_/g').tar
  dest=${src#*/}       # drop the registry host: the engine mirrors map docker.io/ghcr.io onto this registry
  dest=${dest%%@*}     # push under the tag; with every platform copied the index digest stays the same
  from="oci-archive:$OUT/images/$archive"; all=""
  if [ "${flag:-}" = all ]; then from="dir:$OUT/images/${archive%.tar}.dir"; all="--all --preserve-digests"; fi
  echo "push $dest"
  skopeo copy -q $all --dest-tls-verify=false "$from" "docker://$REG/$dest"
done
echo "push airgap/ci-tools:1"
skopeo copy -q --dest-tls-verify=false "docker-archive:$OUT/images/airgap_ci-tools_1.tar" "docker://$REG/airgap/ci-tools:1"

python3 preflight.py --site
