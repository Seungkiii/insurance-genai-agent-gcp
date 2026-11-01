#!/usr/bin/env python3
"""Build the import bundle on a machine with internet. Output: airgap/bundle/out/ (mirror tree, image archives, SHA256SUMS).

  python3 airgap/bundle/build.py files  [--ca extra-root.pem]   # PyPI, Go modules, model file
  python3 airgap/bundle/build.py images                          # image archives (needs skopeo)

The mirror tree is laid out by public host name (pypi.org/, files.pythonhosted.org/, proxy.golang.org/, huggingface.co/)
because inside the site those names resolve to the mirror; see airgap/README.md for why.
--ca: a TLS-inspecting proxy on the build machine; containers used here need its root to reach the internet.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
OUT = HERE / "out"
MIRROR = OUT / "mirror"
ARCH = "arm64"           # the rehearsal runs on Apple silicon; add amd64 here for an x86 site
PY_APP, PY_RUNTIME = "cp312", "cp314"   # app image python, Dagger Python SDK runtime python
DAGGER = "v0.21.11"      # Go modules the Python SDK runtime builds against, from this tag
GO_IMAGE = "golang:1.26"
# the engine's codegen runs `go get dagger.io/dagger@<this>` (a commit of github.com/dagger/dagger-go-sdk, not the tag);
# it is a constant in the engine binary: grep -ao the 40-hex next to dagger.io in /usr/local/bin/dagger-engine
GO_SDK_COMMIT = "2dbebdf7a7405d33d7c8962bba6b5f6ca17d5697"
EMBED_GGUF = ("https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/370f27d7550e0def9b39c1f16d3fbaa13aa67728/"
              "Qwen3-Embedding-0.6B-Q8_0.gguf")
EMBED_SHA256 = "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"


def run(*cmd: str, **kw) -> str:
    return subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE, **kw).stdout  # stderr to the terminal


def fetch(url: str, sha256: str) -> None:
    dest = MIRROR / urlparse(url).hostname / urlparse(url).path.lstrip("/")
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == sha256:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    run("curl", "-fsSL", "--retry", "3", "-o", str(dest), url)  # curl: uses the OS trust store on macOS
    got = hashlib.sha256(dest.read_bytes()).hexdigest()
    if got != sha256:
        dest.unlink()
        sys.exit(f"sha256 mismatch for {url}: {got}")


def wheel_fits(filename: str, py: str) -> bool:
    if filename.endswith("-none-any.whl"):
        return True
    tags = filename[:-4].split("-")[-3:]  # python, abi, platform
    pyok = tags[0] in (py, "py3") or tags[1] == "abi3" and tags[0] <= py
    return pyok and not tags[1].endswith("t") and "manylinux" in tags[2] and ("aarch64" if ARCH == "arm64" else "x86_64") in tags[2]


def lock_files(lock: Path, py: str) -> list[tuple[str, str, str]]:
    """(name, url, sha256) for every package in a uv.lock, keeping only distributions this site can install."""
    out = []
    for pkg in tomllib.loads(lock.read_text())["package"]:
        if "source" in pkg and "registry" not in pkg["source"]:
            continue  # the project itself and path/editable sources
        wheels = [w for w in pkg.get("wheels", []) if wheel_fits(w["url"].rsplit("/", 1)[1], py)]
        dists = wheels or ([pkg["sdist"]] if "sdist" in pkg else [])
        out += [(pkg["name"], d["url"], d["hash"].removeprefix("sha256:")) for d in dists]
    return out


def app_files(ca: Path | None) -> list[tuple[str, str, str]]:
    """What `pip install -r requirements.txt` picks for the app image (python 3.12, linux/ARCH)."""
    cmd = ["docker", "run", "--rm", "--platform", f"linux/{ARCH}", "-v", f"{REPO}/requirements.txt:/req.txt:ro"]
    if ca:
        cmd += ["-v", f"{ca}:/ca.pem:ro", "-e", "PIP_CERT=/ca.pem"]
    report = run(*cmd, "python:3.12-slim", "sh", "-c",
                 "pip install -q --dry-run --ignore-installed --report /tmp/r.json -r /req.txt >/dev/null && cat /tmp/r.json")
    return [(i["metadata"]["name"], i["download_info"]["url"], i["download_info"]["archive_info"]["hashes"]["sha256"])
            for i in json.loads(report)["install"]]


def pypi(ca: Path | None) -> int:
    files = app_files(ca)
    for lock in (REPO / "ci/uv.lock", REPO / "ci/sdk/uv.lock"):
        files += lock_files(lock, PY_RUNTIME)
    index: dict[str, set[str]] = {}
    for name, url, sha in sorted(set(files)):
        fetch(url, sha)
        norm = re.sub(r"[-_.]+", "-", name).lower()
        index.setdefault(norm, set()).add(f'<a href="{html.escape(url)}#sha256={sha}">{url.rsplit("/", 1)[1]}</a><br/>')
    simple = MIRROR / "pypi.org/simple"
    for norm, links in index.items():
        (simple / norm).mkdir(parents=True, exist_ok=True)
        (simple / norm / "index.html").write_text("<!DOCTYPE html><html><body>\n" + "\n".join(sorted(links)) + "\n</body></html>\n")
    (simple / "index.html").write_text("<!DOCTYPE html><html><body>\n"
                                       + "\n".join(f'<a href="{n}/">{n}</a><br/>' for n in sorted(index)) + "\n</body></html>\n")
    return len(set(files))


def gomod(ca: Path | None) -> None:
    """Go modules the site engine downloads when it builds the Python SDK runtime (itself a Go-SDK Dagger module).

    The engine's codegen rewrites that module's go.mod before `go get`, so the set is only known after the same codegen
    runs: `dagger develop` on the runtime source at the engine's tag, on an engine of that version, then download.
    """
    src = OUT / "dagger-src"
    if not src.exists():
        run("git", "clone", "-q", "--depth", "1", "--branch", DAGGER, "--filter=blob:none", "--sparse",
            "https://github.com/dagger/dagger.git", str(src))
        run("git", "-C", str(src), "sparse-checkout", "set", "sdk/python/runtime")
    work = src / "sdk/python/runtime"
    # needs the dagger CLI and an internet-facing engine at DAGGER (behind a TLS proxy: one that trusts its root)
    run("dagger", "develop", cwd=work)
    trust = "cp /ca.pem /usr/local/share/ca-certificates/extra.crt && update-ca-certificates >/dev/null && " if ca else ""
    gopath = OUT / "gopath"  # outside the module: inside, the next `dagger develop` uploads it and tidy reads it as packages
    cmd = ["docker", "run", "--rm", "-v", f"{work}:/w", "-w", "/w", "-v", f"{gopath}:/gopath", "-e", "GOPATH=/gopath",
           "-e", "GOFLAGS=-modcacherw"]
    if ca:
        cmd += ["-v", f"{ca}:/ca.pem:ro"]
    # same post-commands as the codegen; its `go mod tidy` also wants the test dependencies of every dependency
    run(*cmd, GO_IMAGE, "sh", "-c", trust + f"go mod download && go get dagger.io/dagger@{GO_SDK_COMMIT} && go mod tidy && go mod download")
    dest = MIRROR / "proxy.golang.org"
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(gopath / "pkg/mod/cache/download", dest)  # this directory is already a GOPROXY file layout
    # checksum DB through the proxy (GOPROXY protocol): signed by sum.golang.org itself, so a static copy still verifies
    sumdb = dest / "sumdb/sum.golang.org"
    shutil.copy(gopath / "pkg/sumdb/sum.golang.org/latest", sumdb / "latest")
    (sumdb / "supported").write_text("")
    # `go get mod@<commit>` asks the proxy for <commit>.info; a static mirror only has files named by version
    for info in (dest / "dagger.io/dagger/@v").glob("v*.info"):
        if json.loads(info.read_text()).get("Origin", {}).get("Hash") == GO_SDK_COMMIT:
            shutil.copy(info, info.with_name(f"{GO_SDK_COMMIT}.info"))


def files(a) -> None:
    ca = Path(a.ca).resolve() if a.ca else None
    print(f"pypi: {pypi(ca)} distributions")
    gomod(ca)
    print("go: Python SDK runtime modules")
    fetch(EMBED_GGUF, EMBED_SHA256)
    print("huggingface: embedding model")
    sums = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(OUT)}"
            for p in sorted(MIRROR.rglob("*")) if p.is_file()]
    (OUT / "mirror.SHA256SUMS").write_text("\n".join(sums) + "\n")
    print(f"{len(sums)} files, {sum(p.stat().st_size for p in MIRROR.rglob('*') if p.is_file()) / 1e6:.0f} MB -> {OUT}")


def image_lines() -> list[tuple[str, bool]]:
    lines = [l.split("#")[0].split() for l in (HERE / "images.txt").read_text().splitlines()]
    return [(l[0], len(l) > 1 and l[1] == "all") for l in lines if l]


def archive_name(src: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", src.split("@")[0]) + ".tar"


def images(_a) -> None:
    if not shutil.which("skopeo"):
        sys.exit("skopeo not found (brew install skopeo)")
    (OUT / "images").mkdir(parents=True, exist_ok=True)
    for src, every in image_lines():
        # digest-pinned: `dir:` keeps the manifest byte for byte. oci-archive converts a Docker manifest list to an OCI
        # index, which changes the digest the pipeline asks for (docker.io/library/alpine@sha256:beef… did exactly that)
        dest = OUT / "images" / (archive_name(src).removesuffix(".tar") + ".dir" if every else archive_name(src))
        if dest.exists():
            continue
        part = dest.with_name(dest.name + ".part")
        shutil.rmtree(part, ignore_errors=True) if every else part.unlink(missing_ok=True)
        plat = ["--all", "--preserve-digests"] if every else ["--override-os", "linux", "--override-arch", ARCH]
        pinned = re.sub(r":[^/:@]+@", "@", src)  # skopeo refuses name:tag@digest; the digest is what we want
        print(f"skopeo copy {pinned}", flush=True)
        subprocess.run(["skopeo", "copy", "-q", *plat, f"docker://{pinned}", f"{'dir' if every else 'oci-archive'}:{part}"],
                       check=True)
        part.rename(dest)  # a broken copy is not mistaken for a finished one
    subprocess.run(["docker", "build", "-q", "-t", "airgap/ci-tools:1", str(HERE.parent / "ci-tools")], check=True)
    subprocess.run(["docker", "save", "-o", str(OUT / "images/airgap_ci-tools_1.tar"), "airgap/ci-tools:1"], check=True)


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(required=True)
    f = sub.add_parser("files")
    f.add_argument("--ca", help="extra root CA (PEM) for containers behind a TLS-inspecting proxy")
    f.set_defaults(fn=files)
    sub.add_parser("images").set_defaults(fn=images)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
