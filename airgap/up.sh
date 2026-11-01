#!/bin/sh
# Bring the air-gapped site up and wire Forgejo, its admin and the runner together. Safe to re-run.
set -eu
cd "$(dirname "$0")"
mkdir -p .secrets data/mirror
chmod 700 .secrets

# site CA: inside, the public package hosts resolve to the mirror, which answers for them with a cert from this CA.
# The Dagger engine installs the CA into every container it runs. Only the public cert leaves .secrets/.
if [ ! -f .secrets/tls/mirror.crt ]; then
  mkdir -p .secrets/tls
  openssl req -x509 -newkey rsa:3072 -nodes -days 825 -subj "/CN=airgap rehearsal site CA" \
    -keyout .secrets/tls/site-ca.key -out .secrets/tls/site-ca.crt 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=mirror" -keyout .secrets/tls/mirror.key -out .secrets/tls/mirror.csr 2>/dev/null
  printf 'subjectAltName=DNS:mirror,DNS:pypi.org,DNS:files.pythonhosted.org,DNS:proxy.golang.org,DNS:huggingface.co\nextendedKeyUsage=serverAuth\n' > .secrets/tls/ext.cnf
  openssl x509 -req -in .secrets/tls/mirror.csr -CA .secrets/tls/site-ca.crt -CAkey .secrets/tls/site-ca.key -CAcreateserial \
    -days 825 -extfile .secrets/tls/ext.cnf -out .secrets/tls/mirror.crt 2>/dev/null
  chmod 644 .secrets/tls/mirror.key  # nginx in the container runs as another uid
fi

docker compose up -d

echo "waiting for forgejo"
until docker compose exec -T forgejo curl -sf http://localhost:3000/api/healthz >/dev/null 2>&1; do sleep 2; done

if [ ! -f .secrets/admin-password ]; then
  openssl rand -hex 16 > .secrets/admin-password
  docker compose exec -T forgejo forgejo admin user create --admin --username site-admin \
    --email site-admin@forgejo.invalid --password "$(cat .secrets/admin-password)" --must-change-password=false
fi

# offline runner registration: both sides get the same 40-hex secret, no token round-trip through the UI
if ! docker compose exec -T runner test -f /data/.runner 2>/dev/null; then
  [ -f .secrets/runner-secret ] || openssl rand -hex 20 > .secrets/runner-secret
  docker compose exec -T forgejo forgejo forgejo-cli actions register --name airgap-runner \
    --labels airgap --secret "$(cat .secrets/runner-secret)" >/dev/null  # prints a uuid derived from the secret
  docker compose exec -T runner forgejo-runner create-runner-file --connect --instance http://forgejo:3000 \
    --name airgap-runner --secret "$(cat .secrets/runner-secret)"
fi

echo
echo "forgejo   http://localhost:3000  (site-admin / .secrets/admin-password)"
echo "registry  localhost:5000         (import pushes)"
echo "mirror    http://localhost:8081"
echo "egress check from inside:"
# (not pypi.org: inside, that name is the mirror)
docker compose exec -T forgejo sh -c 'curl -s -m 5 -o /dev/null https://github.com && echo "  github.com REACHABLE (not air-gapped!)" || echo "  github.com unreachable (ok)"'
