#!/bin/sh
# Release the current commit: CI gate → one canary pod → smoke on the canary → promote → smoke on stable,
# and undo the promotion if that last check fails. Stable pods are never touched until the canary passed.
#   ./deploy/kind/canary.sh            # after ./deploy/kind/up.sh
#   SKIP_GATE=1 ./deploy/kind/canary.sh   # skip `dagger call check` (already green for this commit)
set -eu
cd "$(dirname "$0")/../.."
K="kubectl --context kind-insurance -n insurance"  # never the current context: it may be a real cluster
IMAGE=insurance-agent:$(git rev-parse --short HEAD)$(git diff --quiet HEAD -- app requirements.txt Dockerfile || echo -dirty)

smoke() {  # $1 = Service URL; prints the job's log, returns its verdict
  $K delete job smoke --ignore-not-found --wait=true >/dev/null
  sed -e "s|IMAGE|$IMAGE|" -e "s|TARGET|$1|" deploy/kind/smoke-job.yaml | $K apply -f - >/dev/null
  while :; do  # wait for either end: `kubectl wait` on one condition would sit out the timeout on the other
    ok=$($K get job smoke -o jsonpath='{.status.succeeded}')
    bad=$($K get job smoke -o jsonpath='{.status.failed}')
    [ -n "$ok$bad" ] && break
    sleep 3
  done
  $K logs job/smoke
  [ "$ok" = 1 ]
}

drop_canary() { $K delete -f deploy/kind/canary.yaml --ignore-not-found >/dev/null; }

[ "${SKIP_GATE:-}" = 1 ] || dagger call check
docker build -q -t "$IMAGE" .
kind load docker-image "$IMAGE" --name insurance
$K create configmap smoke --from-file=smoke.py=deploy/smoke.py --dry-run=client -o yaml | $K apply -f - >/dev/null

echo "== canary $IMAGE"
sed "s|IMAGE|$IMAGE|" deploy/kind/canary.yaml | $K apply -f - >/dev/null
if ! $K rollout status deploy/app-canary --timeout=180s; then
  drop_canary; echo "rolled back: canary never became ready"; exit 1
fi
if ! smoke http://app-canary:8080; then
  drop_canary; echo "rolled back: canary failed the smoke check (stable untouched)"; exit 1
fi

echo "== promote"
$K set image deploy/app app="$IMAGE" >/dev/null
$K rollout status deploy/app --timeout=180s
drop_canary
# through the user Service: two stable pods with their own records, so this relies on smoke.py keeping one
# keep-alive connection (one pod) for the whole check
if ! smoke http://app:8080; then
  $K rollout undo deploy/app >/dev/null
  $K rollout status deploy/app --timeout=180s
  echo "rolled back: stable failed the smoke check after promotion, undone to the previous image"; exit 1
fi
echo "released $IMAGE"
