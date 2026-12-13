"""Bounded Git, HTTPS and optional S3 access for shared catalog artifacts."""

from __future__ import annotations

import io
import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Callable, Generator, Iterable
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import httpx

from burrow.catalog.shared import INDEX, MAX_INDEX, SLUG, CatalogError

REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_/-]{0,119}\Z")
HOST = re.compile(r"[^\s\\\x00-\x1f\x7f]+\Z")


def clean_url(value: str, schemes: tuple[str, ...], *, ssh_user: bool = False) -> None:
    parts = urlsplit(value)
    if (
        not HOST.fullmatch(value)
        or parts.scheme not in schemes
        or not parts.hostname
        or parts.password is not None
        or (parts.username is not None and not (ssh_user and parts.scheme == "ssh"))
        or parts.query
        or parts.fragment
        or any(part in (".", "..") for part in unquote(parts.path).split("/"))
        or any(c in unquote(parts.path) for c in "\r\n\\")
    ):
        raise CatalogError(
            "Use a catalog URL without inline credentials, query strings or traversal."
        )
    if parts.username is not None and not re.fullmatch(r"[A-Za-z0-9_.-]+", parts.username):
        raise CatalogError("Use an SSH account name without special characters.")
    _ = parts.port


@dataclass(frozen=True)
class CatalogSource:
    alias: str
    kind: str
    url: str
    branch: str = "main"
    endpoint: str = ""
    direct: bool = False
    startup: bool = True

    def validate(self) -> None:
        if not SLUG.fullmatch(self.alias):
            raise CatalogError(
                "Use a source alias of up to 64 lowercase letters, digits, or hyphens."
            )
        match self.kind:
            case "git":
                clean_url(self.url, ("https", "ssh"), ssh_user=True)
                if (
                    not REF.fullmatch(self.branch)
                    or "//" in self.branch
                    or self.branch.endswith("/")
                ):
                    raise CatalogError("Enter a simple Git release branch name.")
            case "https" | "artifactory":
                clean_url(self.url, ("https",))
            case "s3":
                clean_url(self.url, ("s3",))
                parts = urlsplit(self.url)
                if parts.port is not None or not re.fullmatch(
                    r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", parts.netloc
                ):
                    raise CatalogError("Enter an S3 bucket and optional prefix.")
                if self.endpoint:
                    clean_url(self.endpoint, ("https",))
            case _:
                raise CatalogError("Choose git, https, artifactory, or s3.")
        if (self.kind != "git" and self.direct) or (self.kind != "s3" and self.endpoint):
            raise CatalogError("Direct push is a Git option and endpoint is an S3 option.")


@dataclass(frozen=True)
class Artifact:
    data: bytes
    etag: str = ""


@dataclass(frozen=True)
class Publication:
    path: str
    bundle: bytes
    index: bytes
    parent: Artifact | None
    version: str


class Transport(Protocol):
    def read(self, path: str, limit: int) -> Artifact | None: ...

    def publish(self, release: Publication, *, direct: bool) -> str: ...

    def tag(self, version: str) -> str: ...


class Download:
    def __init__(self, source: CatalogSource) -> None:
        self.source = source

    def read(self, path: str, limit: int) -> Artifact | None:
        netrc = Path.home() / ("_netrc" if os.name == "nt" else ".netrc")
        try:
            auth = httpx.NetRCAuth(str(netrc)) if netrc.is_file() else None
            with (
                httpx.Client(auth=auth, timeout=8, follow_redirects=False) as client,
                client.stream("GET", self.source.url.rstrip("/") + "/" + path) as response,
            ):
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                return Artifact(read_limited(response.iter_bytes(chunk_size=65536), limit))
        except (httpx.HTTPError, OSError, ValueError) as exc:
            if isinstance(exc, CatalogError):
                raise
            raise CatalogError(
                "HTTPS catalog could not be read. Check the URL, CA trust, and credentials in netrc."
            ) from None

    def publish(self, release: Publication, *, direct: bool) -> str:
        raise CatalogError("Prepare a local bundle for HTTPS or Artifactory hosting.")

    def tag(self, version: str) -> str:
        raise CatalogError("Only Git catalog releases have tags.")


def read_limited(chunks: Iterable[bytes], limit: int) -> bytes:
    buffer = io.BytesIO()
    deadline = monotonic() + 30
    for chunk in chunks:
        if buffer.tell() + len(chunk) > limit:
            raise CatalogError("The shared catalog exceeds the size limit.")
        if monotonic() > deadline:
            raise CatalogError("Catalog download timed out.")
        buffer.write(chunk)
    return buffer.getvalue()


class Git:
    def __init__(self, source: CatalogSource, directory: Path) -> None:
        self.directory = directory
        self.ref = f"refs/heads/{source.branch}"
        self.direct = source.direct
        executable = shutil.which("git")
        if not executable:
            raise CatalogError("Install Git and make it available on PATH.")
        self.program = executable
        try:
            configured_ssh = shlex.split(os.environ.get("GIT_SSH_COMMAND", "ssh"))
        except ValueError:
            configured_ssh = []
        if not configured_ssh or Path(configured_ssh[0]).name not in {"ssh", "ssh.exe"}:
            configured_ssh = ["ssh"]
        ssh = shlex.join(
            [
                configured_ssh[0],
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                *configured_ssh[1:],
            ]
        )
        self.env = {
            key: value
            for key, value in os.environ.items()
            if key not in {"GIT_SSL_NO_VERIFY", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
        } | {
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "Never",
            "GIT_ASKPASS": "",
            "SSH_ASKPASS_REQUIRE": "never",
            "GIT_SSH_COMMAND": ssh,
            "GIT_ALLOW_PROTOCOL": "https:ssh",
        }
        hook_dir = directory / "empty-hooks"
        hook_dir.mkdir()
        self.config = (
            "-c",
            f"core.hooksPath={hook_dir}",
            "-c",
            "core.askPass=",
            "-c",
            "http.sslVerify=true",
            "-c",
            f"http.{source.url}.sslVerify=true",
            "-c",
            "http.followRedirects=false",
            "-c",
            f"http.{source.url}.followRedirects=false",
            "-c",
            "push.followTags=false",
            "-c",
            "commit.gpgSign=false",
        )
        self.command("init", "--bare", "--quiet", "--template=")
        self.command("remote", "add", "origin", source.url)
        exists = self.command("ls-remote", "--exit-code", "origin", self.ref, missing=2)
        self.base = None
        if exists is not None:
            self.command(
                "fetch",
                "--quiet",
                "--depth=1",
                "--no-tags",
                "--no-recurse-submodules",
                "origin",
                self.ref,
            )
            self.base = self.object_id("rev-parse", "FETCH_HEAD")

    def command(
        self, *args: str, data: bytes | None = None, missing: int | None = None
    ) -> bytes | None:
        try:
            result = subprocess.run(  # noqa: S603 - fixed command, validated arguments, no shell
                (self.program, *self.config, *args),
                input=data if data is not None else b"",
                capture_output=True,
                cwd=self.directory,
                env=self.env,
                timeout=30,
                check=False,
            )
        except OSError, subprocess.TimeoutExpired:
            raise CatalogError(
                "Git could not finish. Check access, SSH host trust, and connectivity."
            ) from None
        if result.returncode and result.returncode == missing:
            return None
        if result.returncode:
            if args[0] == "push":
                raise CatalogError(
                    "Git rejected the push. Check permissions, branch protection, or concurrent changes."
                )
            if args[0] == "commit-tree":
                raise CatalogError(
                    "Git could not prepare the commit. Configure Git user.name and user.email."
                )
            raise CatalogError(
                "Git could not read the repository. Verify SSH host keys or sign in with your HTTPS credential helper."
            )
        return result.stdout

    def object_id(self, *args: str, data: bytes | None = None) -> str:
        result = self.command(*args, data=data)
        return (result or b"").strip().decode("ascii")

    def read(self, path: str, limit: int) -> Artifact | None:
        if self.base is None:
            return None
        expression = f"{self.base}:{path}"
        size = self.command("cat-file", "-s", expression, missing=128)
        if size is None:
            return None
        if int(size) > limit:
            raise CatalogError("The shared catalog exceeds the size limit.")
        data = self.command("cat-file", "blob", expression)
        return Artifact(data or b"")

    def publish(self, release: Publication, *, direct: bool) -> str:
        if direct and not self.direct:
            raise CatalogError("Enable direct push on this source before publishing directly.")
        if not direct and self.base is None:
            raise CatalogError("Create the release branch in Git before opening a review branch.")
        if self.read(INDEX, MAX_INDEX) != release.parent:
            raise CatalogError("The catalog changed. Review the release again.")
        if self.read(release.path, len(release.bundle)) is not None:
            raise CatalogError("This immutable release already exists on the Git branch.")
        if self.base is not None:
            self.command("read-tree", self.base)
        for path, data in ((release.path, release.bundle), (INDEX, release.index)):
            blob = self.object_id("hash-object", "-w", "--stdin", data=data)
            self.command("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
        tree = self.object_id("write-tree")
        parent = ("-p", self.base) if self.base is not None else ()
        commit = self.object_id(
            "commit-tree", tree, *parent, "-m", f"feat(catalog): release {release.version}"
        )
        if direct:
            tag = f"refs/tags/v{release.version}"
            self.command("push", "--atomic", "origin", f"{commit}:{self.ref}", f"{commit}:{tag}")
            return f"Published and tagged v{release.version}."
        branch = f"burrow/catalog/v{release.version}-{uuid4().hex[:10]}"
        self.command("push", "origin", f"{commit}:refs/heads/{branch}")
        return f"Pushed {branch}. Open a merge request to {self.ref.removeprefix('refs/heads/')}."

    def tag(self, version: str) -> str:
        if self.base is None:
            raise CatalogError("The configured Git release branch does not exist.")
        self.command("push", "origin", f"{self.base}:refs/tags/v{version}")
        return f"Tagged v{version} on the release branch."


class S3:
    def __init__(self, source: CatalogSource) -> None:
        try:
            boto3 = import_module("boto3")
            config = import_module("botocore.config")
        except ImportError:
            raise CatalogError("Install Burrow with the s3 extra to use S3 catalogs.") from None
        address = urlsplit(source.url)
        self.bucket = address.netloc
        self.prefix = unquote(address.path.strip("/"))
        self.client: Any
        try:
            self.client = boto3.client(
                "s3",
                endpoint_url=source.endpoint or None,
                config=config.Config(
                    connect_timeout=4,
                    read_timeout=6,
                    retries={"total_max_attempts": 2},
                    s3={"addressing_style": "path"} if source.endpoint else None,
                ),
            )
        except Exception:
            raise CatalogError(
                "Could not initialize S3. Check your AWS profile, credentials and region."
            ) from None

    def key(self, path: str) -> str:
        return f"{self.prefix}/{path}" if self.prefix else path

    def read(self, path: str, limit: int) -> Artifact | None:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=self.key(path))
            with closing(response["Body"]) as body:
                if response["ContentLength"] > limit:
                    raise CatalogError("The shared catalog exceeds the size limit.")
                return Artifact(read_limited(body.iter_chunks(65536), limit), response["ETag"])
        except CatalogError:
            raise
        except Exception as exc:
            code = self.error_code(exc)
            if code in {"NoSuchKey", "NotFound", "404"}:
                return None
            raise CatalogError(
                "S3 catalog could not be read. Check the bucket, credentials, and CA trust."
            ) from None

    @staticmethod
    def error_code(exc: Exception) -> str:
        return getattr(exc, "response", {}).get("Error", {}).get("Code", "")

    def put(self, path: str, raw: bytes, etag: str = "") -> None:
        condition = {"IfMatch": etag} if etag else {"IfNoneMatch": "*"}
        self.client.put_object(
            Bucket=self.bucket,
            Key=self.key(path),
            Body=raw,
            ContentType="application/json",
            **condition,
        )

    def publish(self, release: Publication, *, direct: bool) -> str:
        if self.read(INDEX, MAX_INDEX) != release.parent:
            raise CatalogError("The S3 catalog changed. Review the release again.")
        try:
            self.put(release.path, release.bundle)
        except Exception as exc:
            if self.error_code(exc) not in {"412", "PreconditionFailed"}:
                raise CatalogError(
                    "S3 could not upload the immutable release. Verify conditional-write support."
                ) from None
            existing = self.read(release.path, len(release.bundle))
            if existing is None or existing.data != release.bundle:
                raise CatalogError(
                    "Another publisher reserved this version. Choose a new version."
                ) from None
        try:
            self.put(INDEX, release.index, release.parent.etag if release.parent else "")
        except Exception as exc:
            if self.error_code(exc) in {
                "409",
                "412",
                "404",
                "PreconditionFailed",
                "ConditionalRequestConflict",
            }:
                raise CatalogError(
                    "The S3 index changed while publishing. Review the latest release again."
                ) from None
            raise CatalogError(
                "S3 could not update the index. Check permissions and conditional-write support."
            ) from None
        return f"Published {release.version} to S3."

    def tag(self, version: str) -> str:
        raise CatalogError("Only Git catalog releases have tags.")


@contextmanager
def transport(source: CatalogSource) -> Generator[Transport]:
    source.validate()
    if source.kind == "git":
        with TemporaryDirectory(prefix="burrow-catalog-") as directory:
            yield Git(source, Path(directory))
    elif source.kind == "s3":
        remote = S3(source)
        try:
            yield remote
        finally:
            remote.client.close()
    else:
        yield Download(source)


TransportFactory = Callable[[CatalogSource], AbstractContextManager[Transport]]
