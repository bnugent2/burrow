"""Shared catalog cache and workflows used by the terminal, CLI and MCP."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing, suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time_ns
from uuid import uuid4

from burrow.catalog.shared import (
    INDEX,
    MAX_INDEX,
    Bundle,
    CatalogError,
    CatalogIndex,
    bundle_path,
    changes,
    checked_bundle,
    new_release,
    release_order,
    updated_index,
    warnings,
)
from burrow.catalog.store import MAX_COLLECTION_BYTES, Catalog, MessageDraft
from burrow.catalog.transport import (
    Artifact,
    CatalogSource,
    Publication,
    Transport,
    TransportFactory,
    transport,
)
from burrow.core.masking import MaskRule
from burrow.core.models import Delivery, Source, terminal_text
from burrow.query.engine import QueryMessage, project

KEEP_RELEASES = 8


@dataclass(frozen=True)
class SourceState:
    source: CatalogSource
    revision: str
    current: str | None
    pin: str | None
    index: CatalogIndex | None


@dataclass(frozen=True)
class SyncReview:
    state: SourceState
    pin: str | None
    index: CatalogIndex
    bundle: Bundle
    raw: bytes
    changes: list[dict[str, str]]


@dataclass(frozen=True)
class ReleaseReview:
    source: CatalogSource
    bundle: Bundle
    release: Publication
    changes: list[dict[str, str]]
    warnings: list[str]


class SharedCatalogs:
    def __init__(self, settings_path: Path, connect: TransportFactory = transport) -> None:
        self.path = settings_path.with_suffix(".remote-catalogs.sqlite3")
        self.catalog = Catalog(settings_path.with_suffix(".messages.sqlite3"))
        self.connect = connect

    def db(self, *, read_only: bool = False) -> sqlite3.Connection:
        if read_only:
            return sqlite3.connect(self.path.absolute().as_uri() + "?mode=ro", uri=True)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        db = sqlite3.connect(self.path)
        try:
            db.executescript(
                """
                PRAGMA foreign_keys=ON;
                CREATE TABLE IF NOT EXISTS sources (
                    alias TEXT PRIMARY KEY,
                    config TEXT NOT NULL,
                    revision TEXT NOT NULL,
                    current TEXT,
                    pinned TEXT,
                    catalog_index BLOB
                );
                CREATE TABLE IF NOT EXISTS cache (
                    alias TEXT NOT NULL REFERENCES sources(alias) ON DELETE CASCADE,
                    version TEXT NOT NULL,
                    updated INTEGER NOT NULL,
                    bundle BLOB NOT NULL,
                    PRIMARY KEY (alias, version)
                );
                """
            )
        except sqlite3.Error:
            db.close()
            raise
        return db

    @staticmethod
    def decode_state(row: tuple) -> SourceState:
        config, revision, current, pin, cached_index = row
        return SourceState(
            CatalogSource(**json.loads(config)),
            revision,
            current,
            pin,
            CatalogIndex.decode(cached_index) if cached_index is not None else None,
        )

    def sources(self) -> list[SourceState]:
        if not self.path.is_file():
            return []
        with closing(self.db(read_only=True)) as db:
            rows = db.execute(
                "SELECT config, revision, current, pinned, catalog_index FROM sources ORDER BY alias"
            ).fetchall()
        return [self.decode_state(row) for row in rows]

    def state(self, alias: str) -> SourceState:
        for state in self.sources():
            if state.source.alias == alias:
                return state
        raise CatalogError("Choose a configured shared catalog source.")

    def add(self, source: CatalogSource) -> None:
        source.validate()
        try:
            with closing(self.db()) as db, db:
                db.execute(
                    "INSERT INTO sources (alias, config, revision) VALUES (?, ?, ?)",
                    (source.alias, json.dumps(asdict(source)), uuid4().hex),
                )
        except sqlite3.IntegrityError:
            raise CatalogError("That source alias is already configured.") from None

    def remove(self, alias: str) -> None:
        self.state(alias)
        with closing(self.db()) as db, db:
            db.execute("DELETE FROM sources WHERE alias = ?", (alias,))

    def set_startup(self, alias: str, enabled: bool) -> None:
        with closing(self.db()) as db, db:
            result = db.execute(
                "UPDATE sources SET config = json_set(config, '$.startup', json(?)), revision = ? "
                "WHERE alias = ?",
                ("true" if enabled else "false", uuid4().hex, alias),
            )
            if not result.rowcount:
                raise CatalogError("Choose a configured shared catalog source.")

    def cached(self, state: SourceState, version: str | None = None) -> Bundle | None:
        version = version or state.current
        if version is None or state.index is None:
            return None
        raw = self.cached_raw(state.source.alias, version)
        return checked_bundle(state.index, version, raw) if raw is not None else None

    def cached_raw(self, alias: str, version: str) -> bytes | None:
        with closing(self.db(read_only=True)) as db:
            row = db.execute(
                "SELECT bundle FROM cache WHERE alias = ? AND version = ?", (alias, version)
            ).fetchone()
        return row[0] if row else None

    def versions(self, alias: str) -> list[str]:
        self.state(alias)
        with closing(self.db(read_only=True)) as db:
            rows = db.execute(
                "SELECT version FROM cache WHERE alias = ? ORDER BY updated DESC", (alias,)
            ).fetchall()
        return [row[0] for row in rows]

    def check(self, alias: str) -> str | None:
        state = self.state(alias)
        with self.connect(state.source) as remote:
            index, _ = read_index(remote)
        verify_history(state.index, index)
        chosen = state.pin or index.latest
        return chosen if chosen != state.current else None

    def review(self, alias: str, version: str | None = None) -> SyncReview:
        state = self.state(alias)
        pin = state.pin if version is None else None if version == "latest" else version
        if pin is not None:
            release_order(pin)
        with self.connect(state.source) as remote:
            index, _ = read_index(remote)
            verify_history(state.index, index)
            chosen = pin or index.latest
            if chosen is None:
                raise CatalogError("The source has no releases yet.")
            raw, bundle = fetch_bundle(remote, index, chosen)
        return SyncReview(state, pin, index, bundle, raw, changes(self.cached(state), bundle))

    def review_rollback(self, alias: str, version: str | None = None) -> SyncReview:
        state = self.state(alias)
        selected = version or next(
            (value for value in self.versions(alias) if value != state.current), ""
        )
        if not selected or selected == state.current or state.index is None:
            raise CatalogError("Choose an earlier cached release.")
        raw = self.cached_raw(alias, selected)
        if raw is None:
            raise CatalogError("That release is unavailable offline. Sync it first.")
        bundle = checked_bundle(state.index, selected, raw)
        return SyncReview(
            state, selected, state.index, bundle, raw, changes(self.cached(state), bundle)
        )

    def apply(self, review: SyncReview) -> None:
        alias = review.state.source.alias
        version = review.bundle.version
        with closing(self.db()) as db, db:
            result = db.execute(
                "UPDATE sources SET current = ?, pinned = ?, catalog_index = ?, revision = ? "
                "WHERE alias = ? AND revision = ?",
                (
                    version,
                    review.pin,
                    review.index.encode(),
                    uuid4().hex,
                    alias,
                    review.state.revision,
                ),
            )
            if not result.rowcount:
                raise CatalogError("This source changed after review. Preview it again.")
            db.execute(
                "INSERT INTO cache (alias, version, updated, bundle) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (alias, version) DO UPDATE SET updated = excluded.updated",
                (alias, version, time_ns(), review.raw),
            )
            db.execute(
                "DELETE FROM cache WHERE alias = ? AND version NOT IN "
                "(SELECT version FROM cache WHERE alias = ? ORDER BY updated DESC LIMIT ?)",
                (alias, alias, KEEP_RELEASES),
            )

    def get(self, alias: str, key: str) -> MessageDraft:
        bundle = self.cached(self.state(alias))
        if bundle is not None:
            for entry in bundle.messages:
                if entry.key == key:
                    return entry
        raise CatalogError(
            "That shared entry is unavailable. Sync the source or select another entry."
        )

    def copy(self, alias: str, key: str) -> MessageDraft:
        state = self.state(alias)
        bundle = self.cached(state)
        entry = (
            next((draft for draft in bundle.messages if draft.key == key), None) if bundle else None
        )
        if bundle is None or entry is None:
            raise CatalogError(
                "That shared entry is unavailable. Sync the source or select another entry."
            )
        draft = replace(entry, key=uuid4().hex, shared_catalog=bundle.id, shared_key=entry.key)
        self.catalog.save(draft)
        return draft

    def review_release(
        self,
        alias: str,
        *,
        catalog_id: str,
        name: str,
        bump: str,
        notes: str,
        minimum: str,
        keys: set[str],
    ) -> ReleaseReview:
        state = self.state(alias)
        with self.connect(state.source) as remote:
            index, parent = read_index(remote, initial_id=catalog_id)
            verify_history(state.index, index)
            previous = fetch_bundle(remote, index, index.latest)[1] if index.latest else None
        entries = [entry for entry in self.catalog.entries() if entry.key in keys]
        if len(entries) != len(keys):
            raise CatalogError("One or more selected local entries no longer exist.")
        bundle = new_release(index, name, bump, notes, minimum, entries)
        raw = bundle.encode()
        index_raw = updated_index(index, bundle, raw).encode()
        publication = Publication(
            bundle_path(bundle.version), raw, index_raw, parent, bundle.version
        )
        return ReleaseReview(
            state.source, bundle, publication, changes(previous, bundle), warnings(bundle)
        )

    def publish(
        self, review: ReleaseReview, *, direct: bool = False, output: Path | None = None
    ) -> str:
        source = self.state(review.source.alias).source
        if source != review.source:
            raise CatalogError("This source changed after review. Prepare the release again.")
        if source.kind in {"https", "artifactory"}:
            if output is None or direct:
                raise CatalogError("Choose an output directory for the HTTPS bundle and index.")
            with self.connect(source) as remote:
                if remote.read(INDEX, MAX_INDEX) != review.release.parent:
                    raise CatalogError("The hosted catalog changed. Review the release again.")
            write_bundle(output, review.release)
            return (
                f"Prepared {review.bundle.version}. Upload the versioned bundle before the index."
            )
        if output is not None or (direct and source.kind != "git"):
            raise CatalogError("Output is for hosted bundles. Direct push is a Git option.")
        with self.connect(source) as remote:
            return remote.publish(review.release, direct=direct)

    def tag(self, alias: str, version: str) -> str:
        source = self.state(alias).source
        if source.kind != "git":
            raise CatalogError("Only Git catalog releases have tags.")
        with self.connect(source) as remote:
            index, _ = read_index(remote)
            if index.latest != version:
                raise CatalogError("Tag the latest merged release on the configured branch.")
            fetch_bundle(remote, index, version)
            return remote.tag(version)


def verify_history(previous: CatalogIndex | None, incoming: CatalogIndex) -> None:
    if previous is not None and (
        previous.id != incoming.id
        or any(incoming.versions.get(key) != value for key, value in previous.versions.items())
    ):
        raise CatalogError("The index removed or changed an immutable release or catalog ID.")


def read_index(remote: Transport, initial_id: str = "") -> tuple[CatalogIndex, Artifact | None]:
    artifact = remote.read(INDEX, MAX_INDEX)
    if artifact is None:
        if not initial_id:
            raise CatalogError("The source has no index. Set a catalog ID for its first release.")
        index = CatalogIndex(initial_id, {})
        index.encode()
        return index, None
    index = CatalogIndex.decode(artifact.data)
    if initial_id and initial_id != index.id:
        raise CatalogError("The catalog ID must match the existing index.")
    return index, artifact


def fetch_bundle(remote: Transport, index: CatalogIndex, version: str) -> tuple[bytes, Bundle]:
    if version not in index.versions:
        raise CatalogError("That release is absent from the catalog index.")
    result = remote.read(bundle_path(version), MAX_COLLECTION_BYTES)
    if result is None:
        raise CatalogError("The catalog index points to a missing release.")
    return result.data, checked_bundle(index, version, result.data)


def masked_entry(draft: MessageDraft, rules: tuple[MaskRule, ...]) -> dict:
    from burrow.core.amqp_payload import prepare_body

    body = draft.body.encode()
    props: dict = {}
    if draft.kind == "amqp":
        mode = str(draft.options.get("format", "json"))
        metadata = str(draft.options.get("properties") or "{}")
        if mode == "base64":
            body, props = prepare_body(draft.body, mode, metadata)
        else:
            props = json.loads(metadata)
            props.setdefault("content_type", "application/json" if mode == "json" else "text/plain")
    else:
        props["content_type"] = (
            "application/lsj" if draft.options.get("format") == "hds-lsj" else "application/json"
        )
    delivery = Delivery(
        "", draft.exchange, draft.routing_key, body, json.dumps(draft.with_masks(props))
    )
    return project(QueryMessage(1, Source("Catalog", ""), None, delivery), rules)


def read_file(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise CatalogError("The shared catalog exceeds the size limit.")
    return raw


def write_file(path: Path, raw: bytes, *, overwrite: bool = False) -> None:
    with NamedTemporaryFile(dir=path.parent, prefix=".burrow-", delete=False) as staged:
        temporary = Path(staged.name)
        try:
            staged.write(raw)
            staged.close()
            if overwrite:
                temporary.replace(path)
            else:
                os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def init_directory(root: Path, catalog_id: str) -> None:
    raw = CatalogIndex(catalog_id, {}).encode()
    root.mkdir(parents=True, exist_ok=True)
    write_file(root / INDEX, raw)


def validate_directory(root: Path, previous_index: Path | None = None) -> tuple[int, list[str]]:
    if (root / INDEX).is_symlink() or (root / "versions").is_symlink():
        raise CatalogError("Catalog files cannot be symbolic links.")
    index = CatalogIndex.decode(read_file(root / INDEX, MAX_INDEX))
    if previous_index is not None:
        verify_history(CatalogIndex.decode(read_file(previous_index, MAX_INDEX)), index)
    detected = []
    for version in index.versions:
        path = root / bundle_path(version)
        if path.is_symlink():
            raise CatalogError("Catalog files cannot be symbolic links.")
        raw = read_file(path, MAX_COLLECTION_BYTES)
        bundle = checked_bundle(index, version, raw, compatible=False)
        detected.extend(f"{version}: {warning}" for warning in warnings(bundle))
    return len(index.versions), detected


def write_bundle(root: Path, publication: Publication) -> None:
    root.mkdir(parents=True, exist_ok=True)
    versions = root / "versions"
    if versions.is_symlink():
        raise CatalogError("Choose an output directory with a regular versions folder.")
    versions.mkdir(exist_ok=True)
    lock = root / ".burrow-catalog.lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise CatalogError("Another bundle writer is using this directory.") from None
    try:
        index_file = root / INDEX
        if index_file.is_symlink():
            raise CatalogError("Catalog files cannot be symbolic links.")
        existing = read_file(index_file, MAX_INDEX) if index_file.exists() else None
        expected = publication.parent.data if publication.parent else None
        if existing not in (None, expected, publication.index):
            raise CatalogError("The output directory contains a different catalog index.")
        path = root / publication.path
        if path.is_symlink() or (
            path.exists() and read_file(path, MAX_COLLECTION_BYTES) != publication.bundle
        ):
            raise CatalogError("The output version already contains a different bundle.")
        if not path.exists():
            write_file(path, publication.bundle)
        write_file(index_file, publication.index, overwrite=existing is not None)
    finally:
        with suppress(OSError):
            lock.rmdir()


def review_text(review: SyncReview | ReleaseReview) -> str:
    bundle = review.bundle
    count = len(bundle.messages)
    lines = [f"{bundle.name} · {bundle.version} · {count} {'entry' if count == 1 else 'entries'}"]
    if isinstance(review, ReleaseReview):
        lines.append(f"Source {review.source.alias} · {review.source.url}")
    if bundle.release_notes:
        lines.extend(("", bundle.release_notes))
    lines.append("")
    lines.extend(
        f"{row['change'].title()} · {row['title']} ({row['key']})" for row in review.changes
    )
    if not review.changes:
        lines.append("No entry changes.")
    if isinstance(review, ReleaseReview) and review.warnings:
        lines.extend(("", *review.warnings))
    return terminal_text("\n".join(lines), multiline=True)
