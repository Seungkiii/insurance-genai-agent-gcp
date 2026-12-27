#!/bin/sh
# One-time: a kind cluster with the model files mounted, the model servers, and the current commit as stable.
#   EMBED_GGUF=/path/embed.gguf CHAT_GGUF=/path/chat.gguf ./deploy/kind/up.sh
# Needs kind, kubectl, docker (Docker Desktop memory 12 GB is comfortable; the two model servers take ~2.5 GB).
set -eu
cd "$(dirname "$0")/../.."
: "${EMBED_GGUF:?path to the embedding GGUF (the CI gate file)}" "${CHAT_GGUF:?path to the chat GGUF}"
K="kubectl --context kind-insurance -n insurance"  # never the current context: it may be a real cluster

models=$HOME/.cache/insurance-kind/models  # kind mounts one folder; both files under fixed names
mkdir -p "$models"
ln "$EMBED_GGUF" "$models/embed.gguf" 2>/dev/null || cp "$EMBED_GGUF" "$models/embed.gguf"
ln "$CHAT_GGUF" "$models/chat.gguf" 2>/dev/null || cp "$CHAT_GGUF" "$models/chat.gguf"

kind get clusters | grep -qx insurance || kind create cluster --name insurance --config - <<EOF
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
  - role: control-plane
    extraMounts: [{ hostPath: $models, containerPath: /models, readOnly: true }]
    extraPortMappings: [{ containerPort: 30080, hostPort: 18080, listenAddress: 127.0.0.1 }]
EOF

IMAGE=insurance-agent:$(git rev-parse --short HEAD)
docker build -q -t "$IMAGE" .
# the node's containerd cannot pull through a TLS-inspecting proxy and a digest-pulled image has no tag to load:
# pull by the CI gate's digest here, give it a local name, load that (manifests never pull)
LLAMA=ghcr.io/ggml-org/llama.cpp@sha256:4b7be0376002b4450a357a109bab804093ff9251193cc75ed4ce0cb39953ff5c
docker image inspect "$LLAMA" >/dev/null 2>&1 || docker pull -q "$LLAMA"
docker tag "$LLAMA" insurance/llama.cpp:b11718
docker image inspect nginx:1.30.6-alpine >/dev/null 2>&1 || docker pull -q nginx:1.30.6-alpine
for image in "$IMAGE" insurance/llama.cpp:b11718 nginx:1.30.6-alpine; do
  kind load docker-image "$image" --name insurance
done
sed "s|IMAGE|$IMAGE|" deploy/kind/base.yaml | kubectl --context kind-insurance apply -f -
$K rollout status deploy/embedder deploy/generator deploy/models deploy/app --timeout=300s
echo "stable: $IMAGE at http://127.0.0.1:18080 (next: ./deploy/kind/canary.sh)"
