"""Publish previously verified artifacts on an authorized GitLab release job."""

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from package_index import read_package_index

tag = os.getenv("CI_COMMIT_TAG", "")
if os.getenv("CI_COMMIT_REF_PROTECTED") != "true" or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
    sys.exit("Publishing requires a protected GitLab release tag.")

raw_index = os.getenv("ARTIFACTORY_PYPI_PUBLISH_URL") or read_package_index()
index = raw_index.strip().rstrip("/").removesuffix("/simple")
endpoint = urlsplit(index)
if (
    endpoint.scheme != "https"
    or not endpoint.hostname
    or endpoint.username is not None
    or endpoint.query
    or endpoint.fragment
    or not endpoint.path
):
    sys.exit("Set a credential-free HTTPS Artifactory PyPI deploy endpoint.")
password = os.getenv("ARTIFACTORY_PYPI_PASSWORD")
if not password:
    sys.exit("Set the protected Artifactory deployment password or token.")

artifacts = sorted([*Path("dist").glob("*.whl"), *Path("dist").glob("*.tar.gz")])
expected = dict(
    (name, digest)
    for digest, name in (
        line.split(maxsplit=1) for line in Path("SHA256SUMS").read_text().splitlines()
    )
)
if len(artifacts) != 2 or any(
    hashlib.sha256(item.read_bytes()).hexdigest() != expected.get(item.as_posix())
    for item in artifacts
):
    sys.exit("Release artifacts did not match their recorded checksums.")

env = dict(os.environ)
env.pop("UV_PUBLISH_TOKEN", None)
env["UV_PUBLISH_USERNAME"] = os.getenv("ARTIFACTORY_PYPI_USERNAME", "")
env["UV_PUBLISH_PASSWORD"] = password
subprocess.run(  # noqa: S603 - validated endpoint and repository build artifacts
    [  # noqa: S607 - pinned uv
        "uv",
        "publish",
        "--publish-url",
        index,
        "--check-url",
        index + "/simple",
        *map(str, artifacts),
    ],
    env=env,
    check=True,
)
