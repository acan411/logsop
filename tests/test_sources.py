import gzip
import io
import shutil
import zipfile
from pathlib import Path

import yaml

from adapters.sources.archive import expand_archive
from adapters.sources.local import discover
from adapters.storage.rule_package import export_package, import_package

ROOT = Path(__file__).resolve().parents[1]


def test_gz_expansion(tmp_path):
    target = tmp_path / "app.log.gz"
    target.write_bytes(gzip.compress(b"2026-12-01 10:00:00 hello\n"))

    sources = expand_archive(target)

    assert len(sources) == 1
    assert sources[0].name == "app.log"
    assert b"hello" in sources[0].read_bytes()


def test_zip_expansion_and_safety(tmp_path):
    archive_path = tmp_path / "logs.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("svc/app.log", "line\n")
        archive.writestr("../evil.log", "bad\n")
        archive.writestr("__MACOSX/junk", "junk\n")

    sources = expand_archive(archive_path)

    assert [source.name for source in sources] == ["svc/app.log"]


def test_discover_expands_archive(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "a.log").write_text("x\n", encoding="utf-8")
    (logs / "b.log.gz").write_bytes(gzip.compress(b"y\n"))

    names = [source.name for source in discover([str(logs)])]

    assert names == ["a.log", "b.log"]


def test_rule_package_roundtrip(tmp_path):
    rules_dir = tmp_path / "rules"
    shutil.copytree(ROOT / "rules", rules_dir)
    sample_root = tmp_path / "cases"
    shutil.copytree(ROOT / "tests" / "cases" / "rules", sample_root)

    name, payload = export_package(
        ["c388e049", "ef106306"], rules_dir=rules_dir, sample_root=sample_root
    )
    assert name.endswith(".zip")
    source_meta = yaml.safe_load(
        (rules_dir / "c388e049.yaml").read_text(encoding="utf-8")
    )["meta"]
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert "manifest.yaml" in archive.namelist()
        exported = yaml.safe_load(archive.read("rules/c388e049.yaml"))
        assert exported["meta"]["created_at"] == source_meta["created_at"]
        assert exported["meta"]["updated_at"] == source_meta["updated_at"]

    fresh_rules = tmp_path / "fresh-rules"
    fresh_rules.mkdir()
    result = import_package(
        payload,
        name,
        rules_dir=fresh_rules,
        sample_root=tmp_path / "fresh-cases",
        strategy="skip",
    )

    assert set(result["added"]) == {"c388e049", "ef106306"}
    assert (fresh_rules / "c388e049.yaml").is_file()
    assert (fresh_rules / "ef106306.yaml").is_file()
    imported_meta = yaml.safe_load(
        (fresh_rules / "c388e049.yaml").read_text(encoding="utf-8")
    )["meta"]
    assert imported_meta["created_at"] == source_meta["created_at"]
