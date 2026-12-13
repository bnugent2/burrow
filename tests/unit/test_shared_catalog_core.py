from contextlib import contextmanager
from dataclasses import replace

import pytest

from burrow.catalog.shared import (
    INDEX,
    Bundle,
    CatalogError,
    CatalogIndex,
    bundle_path,
    canonical,
    checked_bundle,
    digest,
    release_order,
)
from burrow.catalog.store import MessageDraft
from burrow.catalog.transport import S3, Artifact, CatalogSource
from burrow.catalog.workspace import (
    SharedCatalogs,
    init_directory,
    masked_entry,
    validate_directory,
)
from burrow.cli.catalog import catalog_main
from burrow.core.masking import MaskRule


class Remote:
    def __init__(self):
        self.files = {}
        self.online = True

    @contextmanager
    def connect(self, source):
        if not self.online:
            raise CatalogError("offline")
        yield self

    def read(self, path, limit):
        return self.files.get(path)

    def publish(self, publication, *, direct):
        if self.files.get(INDEX) != publication.parent:
            raise CatalogError("concurrent publish")
        self.files[publication.path] = Artifact(publication.bundle)
        self.files[INDEX] = Artifact(publication.index)
        return f"Published {publication.version}"


def draft(**changes):
    return replace(
        MessageDraft(
            "amqp",
            "",
            "test",
            '{"Customer":{"Email":"fixture@example.test"},"Internal":"hide"}',
            title="Baseline",
            key="sample",
            masks=["/Customer/Email"],
        ),
        **changes,
    )


def prepare(catalogs, keys=("sample",), bump="patch"):
    return catalogs.review_release(
        "team",
        catalog_id="team-fixtures",
        name="Team fixtures",
        bump=bump,
        notes="Fixture changes",
        minimum="0.0.0",
        keys=set(keys),
    )


def test_two_profiles_publish_review_sync_pin_and_rollback_offline(tmp_path):
    remote = Remote()
    maintainer = SharedCatalogs(tmp_path / "maintainer.json", remote.connect)
    reader = SharedCatalogs(tmp_path / "reader.json", remote.connect)
    source = CatalogSource("team", "git", "ssh://git@example.test/org/fixtures.git")
    for workspace in (maintainer, reader):
        workspace.add(source)
    maintainer.catalog.save(draft())
    first = prepare(maintainer)
    assert first.bundle.version == "0.0.1"
    assert first.warnings == []
    assert "Published" in maintainer.publish(first)
    candidate = reader.review("team")
    assert reader.cached(reader.state("team")) is None
    assert [entry["change"] for entry in candidate.changes] == ["added"]
    reader.apply(candidate)
    original = reader.get("team", "sample")
    projected = masked_entry(original, (MaskRule("json", "/Internal"),))
    assert "fixture@example.test" not in projected["payload_json"]
    assert "hide" not in projected["payload_json"]

    local = reader.copy("team", "sample")
    assert local.key != original.key and local.masks == original.masks
    reader.catalog.save(replace(local, title="Edited locally"))
    assert reader.get("team", "sample").title == "Baseline"

    second = prepare(reader, (local.key,))
    conflicting = prepare(maintainer)
    assert conflicting.bundle.version == second.bundle.version == "0.0.2"
    assert second.changes == [{"change": "changed", "key": "sample", "title": "Edited locally"}]
    reader.publish(second)
    with pytest.raises(CatalogError, match="concurrent"):
        maintainer.publish(conflicting)
    assert reader.check("team") == "0.0.2"
    pinned = reader.review("team", "0.0.2")
    reader.apply(pinned)
    assert reader.state("team").pin == "0.0.2"
    with pytest.raises(CatalogError, match="changed after review"):
        reader.apply(pinned)
    remote.online = False
    reader.apply(reader.review_rollback("team"))
    assert reader.state("team").pin == "0.0.1"
    assert reader.get("team", "sample").title == "Baseline"
    assert reader.versions("team") == ["0.0.1", "0.0.2"]


def test_shared_manifest_is_strict_and_keeps_templates_and_masks(tmp_path):
    bundle = Bundle(
        "team-fixtures",
        "Team",
        "1.0.0",
        "0.0.0",
        "First",
        (draft(body='{"Number":{{sequence}}}', templated=True),),
    )
    raw = bundle.encode()
    assert Bundle.decode(raw) == bundle
    assert "shared_key" not in raw.decode()
    assert bundle_path(bundle.version) == "versions/1.0.0.json"
    assert release_order("1.0.0-rc.2") < release_order("1.0.0-rc.11") < release_order("1.0.0")
    for invalid in ("../1.0.0", "1.00.0", "1.0.0-01", "1.0.0/..", "not-a-version"):
        with pytest.raises(CatalogError):
            bundle_path(invalid)
    index = CatalogIndex("team-fixtures", {bundle.version: digest(raw)})
    with pytest.raises(CatalogError, match="integrity"):
        checked_bundle(index, bundle.version, raw + b" ")
    with pytest.raises(CatalogError, match="duplicate"):
        CatalogIndex.decode(b'{"id":"a","id":"b","versions":{}}')
    with pytest.raises(CatalogError, match="requires Burrow"):
        Bundle.decode(replace(bundle, min_burrow="999.0.0").encode())
    with pytest.raises(CatalogError, match="Entry 2"):
        replace(bundle, messages=bundle.messages * 2).encode()
    assert (
        Bundle.decode(replace(bundle, format_version=1, messages=(draft(),)).encode())
        .messages[0]
        .masks
        == []
    )

    init_directory(tmp_path, index.id)
    before = tmp_path / "previous.json"
    before.write_bytes((tmp_path / INDEX).read_bytes())
    (tmp_path / INDEX).write_bytes(index.encode())
    (tmp_path / "versions").mkdir()
    (tmp_path / bundle_path(bundle.version)).write_bytes(raw)
    assert validate_directory(tmp_path, before) == (1, [])
    before.write_bytes(CatalogIndex(index.id, {bundle.version: "0" * 64}).encode())
    with pytest.raises(CatalogError, match="immutable"):
        validate_directory(tmp_path, before)


@pytest.mark.parametrize(
    ("kind", "url"),
    [
        ("https", "http://example.test/cat"),
        ("https", "https://token@example.test/cat"),
        ("git", "file:///tmp/catalog.git"),
        ("git", "ssh://git:secret@example.test/repo.git"),
        ("s3", "s3://bucket/a/../b"),
        ("artifactory", "https://example.test/catalog/?token=abc"),
    ],
)
def test_rejects_untrusted_source_names_and_urls(kind, url):
    with pytest.raises(CatalogError):
        CatalogSource("team", kind, url).validate()


def test_hosted_bundle_cli_requires_confirmation_and_reports_warnings(
    tmp_path, monkeypatch, capsys
):
    remote = Remote()
    path = tmp_path / "settings.json"
    catalogs = SharedCatalogs(path, remote.connect)
    catalogs.catalog.save(draft(body='{"Password":"fixture"}'))
    monkeypatch.setattr("burrow.cli.catalog.SharedCatalogs", lambda _path: catalogs)
    assert catalog_main(["add", "team", "artifactory", "https://example.test/catalog"]) == 0
    out = tmp_path / "bundles"
    args = [
        "publish",
        "team",
        "--id",
        "team-fixtures",
        "--name",
        "Fixtures",
        "--all",
        "--notes",
        "New examples",
        "--output",
        str(out),
    ]
    assert catalog_main([*args, "--dry-run"]) == 0
    assert "sensitive payload" in capsys.readouterr().out
    assert not out.exists()
    assert catalog_main([*args, "--confirm"]) == 1
    assert catalog_main([*args, "--confirm", "--acknowledge-warnings"]) == 0
    assert (out / INDEX).exists() and len(list((out / "versions").iterdir())) == 1
    assert catalog_main(["validate", str(out), "--fail-on-warnings"]) == 1
    for file in [out / INDEX, *list((out / "versions").iterdir())]:
        remote.files[file.relative_to(out).as_posix()] = Artifact(file.read_bytes())
    assert catalog_main(["sync", "team", "--dry-run"]) == 0
    assert catalogs.state("team").current is None
    assert catalog_main(["sync", "team", "--confirm"]) == 0
    assert catalogs.state("team").current == "0.0.1"


def test_s3_writes_index_last_and_checks_conflict(monkeypatch, tmp_path):
    s3 = object.__new__(S3)
    s3.bucket = "fixtures"
    s3.prefix = "team"
    writes = []
    s3.client = type(
        "MockClient", (), {"put_object": lambda self, **fields: writes.append(fields)}
    )()
    remote = Remote()
    catalogs = SharedCatalogs(tmp_path / "fake.json", remote.connect)
    catalogs.add(CatalogSource("team", "s3", "s3://fixtures/team"))
    catalogs.catalog.save(draft())
    release = prepare(catalogs).release
    monkeypatch.setattr(s3, "read", remote.read)
    assert s3.publish(release, direct=False) == "Published 0.0.1 to S3."
    assert [(write["Key"], write["IfNoneMatch"]) for write in writes] == [
        ("team/versions/0.0.1.json", "*"),
        ("team/catalog-index.json", "*"),
    ]

    class Conflict(Exception):
        response = {"Error": {"Code": "PreconditionFailed"}}

    remote.files[INDEX] = Artifact(canonical({"id": "team-fixtures", "versions": {}}), '"prior"')
    release = prepare(catalogs).release

    def collide(**fields):
        writes.append(fields)
        if fields["Key"] == "team/catalog-index.json":
            raise Conflict

    monkeypatch.setattr(s3.client, "put_object", collide)
    with pytest.raises(CatalogError, match="index changed"):
        s3.publish(release, direct=False)
    assert writes[-1]["IfMatch"] == '"prior"'
