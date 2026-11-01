"""CI for the insurance agent: unit tests, a retrieval quality gate and an image scan, runnable the same way on a laptop,
GitHub Actions or an air-gapped runner.

  dagger call check                                   # everything CI runs
  dagger call baseline export --path=eval/baseline.json                            # after an intended retrieval change
"""
import asyncio
from typing import Annotated

import dagger
from dagger import DefaultPath, Doc, Ignore, dag, function, object_type

PYTHON = "python:3.12-slim"
TRIVY = "aquasec/trivy:0.76.0"
# llama.cpp batches embeddings; Ollama 0.40 on CPU embedded one text at a time (10m vs 80s for the cold gate)
LLAMA_CPP = "ghcr.io/ggml-org/llama.cpp:server-b11718@sha256:4b7be0376002b4450a357a109bab804093ff9251193cc75ed4ce0cb39953ff5c"
EMBED_MODEL = "qwen3-embedding-0.6b-q8_0"
EMBED_GGUF = ("https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/370f27d7550e0def9b39c1f16d3fbaa13aa67728/"
              "Qwen3-Embedding-0.6B-Q8_0.gguf")
# the file the baseline was measured with; a different file means different vectors, not a regression
EMBED_SHA256 = "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"

Source = Annotated[
    dagger.Directory,
    DefaultPath("/"),
    Ignore([".git", "**/__pycache__", "**/.pytest_cache", "eval/.cache", "ci/sdk", ".venv", "venv"]),
    Doc("repository root"),
]


@object_type
class InsuranceCi:
    def python_env(self, source: dagger.Directory) -> dagger.Container:
        return (
            dag.container()
            .from_(PYTHON)
            .with_exec(["sh", "-c", "apt-get update -qq && apt-get install -y -qq --no-install-recommends nodejs"
                                    " >/dev/null && rm -rf /var/lib/apt/lists/*"])
            .with_mounted_cache("/root/.cache/pip", dag.cache_volume("pip"))
            .with_file("/src/requirements.txt", source.file("requirements.txt"))
            .with_workdir("/src")
            .with_exec(["pip", "install", "-q", "-r", "requirements.txt"])
            .with_directory("/src", source)
        )

    @function
    async def test(self, source: Source) -> str:
        """Unit tests, offline."""
        return await self.python_env(source).with_exec(["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]).stdout()

    def embedder_service(self) -> dagger.Service:
        return (
            dag.container()
            .from_(LLAMA_CPP)
            .with_file("/models/embed.gguf", dag.http(EMBED_GGUF))
            .with_exec(["sh", "-c", f"echo '{EMBED_SHA256}  /models/embed.gguf' | sha256sum -c --quiet"
                                    " || { echo 'embedding model file differs from the baseline' >&2; exit 1; }"])
            # the image's healthcheck has no retries, so a busy runner failed it with 503 while the model was still loading
            .with_docker_healthcheck(["curl", "-f", "http://localhost:8080/health"], interval="2s", timeout="3s",
                                     start_period="10s", retries=90)
            .with_exposed_port(8080)
            .as_service(args=["/app/llama-server", "-m", "/models/embed.gguf", "--embedding", "--pooling", "last",
                              "-c", "8192", "-b", "2048", "-ub", "2048", "--parallel", "4", "--host", "0.0.0.0", "--port", "8080"])
        )

    def gate_env(self, source: dagger.Directory, *args: str) -> dagger.Container:
        return (
            self.python_env(source)
            .with_service_binding("embedder", self.embedder_service())
            .with_mounted_cache("/src/eval/.cache", dag.cache_volume("eval-embeddings-" + EMBED_MODEL))
            .with_exec(["python", "eval/retrieval_gate.py", "--embedder-url", "http://embedder:8080", "--model", EMBED_MODEL, *args])
        )

    @function
    async def retrieval_gate(self, source: Source) -> str:
        """Retrieval hit@3 on three synthetic corpora, no LLM. Fails if a set drops below eval/baseline.json."""
        return await self.gate_env(source).stdout()

    @function
    def baseline(self, source: Source) -> dagger.File:
        """Re-measure eval/baseline.json with the CI embedder, after an intended retrieval change."""
        return self.gate_env(source, "--update-baseline").file("eval/baseline.json")

    @function
    def build(self, source: Source) -> dagger.Container:
        """The runtime image from the repo Dockerfile."""
        return source.docker_build()

    @function
    async def scan(self, source: Source) -> str:
        """Trivy: fail on fixable HIGH/CRITICAL vulnerabilities in the runtime image."""
        return await (
            dag.container()
            .from_(TRIVY)
            .with_mounted_cache("/root/.cache/trivy", dag.cache_volume("trivy"))
            .with_mounted_file("/image.tar", self.build(source).as_tarball())
            .with_exec(["trivy", "image", "--input", "/image.tar", "--severity", "HIGH,CRITICAL", "--ignore-unfixed",
                        "--exit-code", "1", "--no-progress", "--scanners", "vuln"])
            .stdout()
        )

    @function
    async def check(self, source: Source) -> str:
        """Everything CI gates on, in parallel: tests, retrieval gate, image scan."""
        names = ["test", "retrieval-gate", "scan"]
        results = await asyncio.gather(self.test(source), self.retrieval_gate(source), self.scan(source),
                                       return_exceptions=True)
        report, failed = [], []
        for name, r in zip(names, results):  # report every check, not just the first failure
            if isinstance(r, dagger.ExecError):
                failed.append(name)
                r = r.stdout + r.stderr
            elif isinstance(r, BaseException):
                raise r
            tail = "\n".join(r.strip().splitlines()[-12:])
            report.append(f"== {name}: {'FAIL' if name in failed else 'ok'}\n{tail}")
        if failed:
            raise RuntimeError("\n\n".join(report) + f"\n\nfailed: {', '.join(failed)}")
        return "\n\n".join(report)
