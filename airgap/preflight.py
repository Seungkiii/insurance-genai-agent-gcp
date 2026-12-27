#!/usr/bin/env python3
"""Import preflight: does the bundle (or the site) hold everything the pipeline will reach for?

  python3 airgap/preflight.py          # before import: pipeline references vs bundle/images.txt and bundle/out/mirror
  python3 airgap/preflight.py --site   # after import: the same list against the site registry and mirror

Exit 1 with the missing items listed. The point is to fail here, on the import PC, rather than mid-pipeline on site.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
MIRROR = HERE / "bundle/out/mirror"
IMAGE = re.compile(r'"((?:[a-z0-9.-]+(?::\d+)?/)?[a-z0-9._/-]+:[A-Za-z0-9._-]+(?:@sha256:[0-9a-f]{64})?)"')
URL = re.compile(r'"(https://[^"\s]+)"')


def full(ref: str) -> str:
    """python:3.12-slim -> docker.io/library/python:3.12-slim"""
    first = ref.split("/")[0]
    if "/" not in ref:
        return f"docker.io/library/{ref}"
    return ref if "." in first or ":" in first else f"docker.io/{ref}"


def referenced() -> tuple[set[str], set[str], set[tuple[str, str]]]:
    main = (REPO / "ci/src/insurance_ci/main.py").read_text()
    joined = re.sub(r'"\s*\n\s*"', "", main)  # implicit string concatenation across lines
    consts = re.findall(r'^[A-Z][A-Z0-9_]* = \(?(".*?")\)?\s*(?:#.*)?$', joined, re.M)  # module constants only
    images = {full(m) for c in consts for m in IMAGE.findall(c) if not m.startswith("http")}
    images |= {full(l.split()[1]) for l in (REPO / "Dockerfile").read_text().splitlines() if l.startswith("FROM ")}
    urls = set(URL.findall(joined))
    reqs = {tuple(l.split("[")[0].split("==")) if "[" not in l else (l.split("[")[0], l.split("==")[1])
            for l in (REPO / "requirements.txt").read_text().split() if "==" in l}
    return images, urls, reqs


def bundled_images() -> set[str]:
    return {l.split("#")[0].split()[0] for l in (HERE / "bundle/images.txt").read_text().splitlines() if l.split("#")[0].strip()}


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def in_index(index_html: str, name: str, version: str) -> bool:
    stem = re.sub(r"[-_.]+", "_", name).lower() + "-" + version
    return any(f.lower().startswith(stem + "-") or f.lower().startswith(stem + ".")
               for f in re.findall(r">([^<]+)</a>", index_html))


def http_ok(url: str, host: str | None = None, method: str = "HEAD", accept: str | None = None) -> bool:
    req = urllib.request.Request(url, method=method, headers={k: v for k, v in (("Host", host), ("Accept", accept)) if v})
    try:
        with urllib.request.urlopen(req, timeout=10):
            return True
    except (urllib.error.URLError, OSError):
        return False


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--site", action="store_true", help="check the site registry (localhost:5000) and mirror (localhost:8081)")
    a = p.parse_args()
    images, urls, reqs = referenced()
    missing = []

    for ref in sorted(images - bundled_images()):
        missing.append(f"image not in bundle/images.txt: {ref}")
    if a.site:
        manifest = "application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json," \
                   "application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json"
        for ref in sorted(bundled_images()):
            repo, _, rest = ref.split("/", 1)[1].partition(":")
            tag, _, digest = rest.partition("@")
            for want in filter(None, [tag, digest]):
                if not http_ok(f"http://localhost:5000/v2/{repo}/manifests/{want}", accept=manifest):
                    missing.append(f"registry lacks {repo}:{want}")

    def mirror_has(host: str, path: str) -> bool:
        if a.site:
            return http_ok(f"http://localhost:8081{path}", host=host)
        return (MIRROR / host / path.lstrip("/")).is_file()

    for url in sorted(urls):
        u = urlparse(url)
        if not mirror_has(u.hostname, u.path):
            missing.append(f"file not mirrored: {url}")

    for name, version in sorted(reqs):
        path = f"/simple/{norm(name)}/index.html"
        if a.site:
            try:
                req = urllib.request.Request(f"http://localhost:8081{path}", headers={"Host": "pypi.org"})
                body = urllib.request.urlopen(req, timeout=10).read().decode()
            except (urllib.error.URLError, OSError):
                body = ""
        else:
            f = MIRROR / "pypi.org" / path.lstrip("/")
            body = f.read_text() if f.is_file() else ""
        if not in_index(body, name, version):
            missing.append(f"pypi mirror lacks {name}=={version}")

    if not (MIRROR / "proxy.golang.org").is_dir() and not a.site:
        missing.append("Go module mirror (proxy.golang.org) not built: bundle/build.py files")

    where = "site" if a.site else "bundle"
    if missing:
        print(f"preflight ({where}): {len(missing)} missing", *missing, sep="\n  ")
        return 1
    print(f"preflight ({where}): ok - {len(images)} images, {len(urls)} files, {len(reqs)} pinned requirements")
    return 0


if __name__ == "__main__":
    sys.exit(main())
