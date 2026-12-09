import pytest
import yaml

from adapters.storage.rules_store import load_rule_set, upsert_rule_in_file
from adapters.storage.trash_store import (
    list_trash,
    purge_trash,
    restore_trash,
    soft_delete_rule,
    trash_dir,
)


def _document(rule_id: str = "app.demo.boom") -> str:
    return f"""schema_version: 1
meta:
  name: demo
  author: tester
  version: 1
rules:
  - id: {rule_id}
    title: 演示错误
    severity: high
    match:
      any:
        - Boom
    explain: 演示用规则
    action: 按文档处理
"""


def test_soft_delete_moves_rule_into_trash(tmp_path):
    (tmp_path / "app.yaml").write_text(_document(), encoding="utf-8")

    result = soft_delete_rule(tmp_path, "app.demo.boom")

    assert result["files"] == ["app.yaml"]
    assert not (tmp_path / "app.yaml").exists()
    items = list_trash(tmp_path)
    assert len(items) == 1
    assert items[0]["rule_id"] == "app.demo.boom"
    assert items[0]["severity"] == "high"
    assert (trash_dir(tmp_path) / f"{result['entry_id']}.yaml").is_file()


def test_soft_delete_keeps_other_rules(tmp_path):
    (tmp_path / "app.yaml").write_text(_document(), encoding="utf-8")
    other = yaml.safe_load(_document("app.demo.other"))["rules"][0]
    upsert_rule_in_file(tmp_path / "app.yaml", other)

    soft_delete_rule(tmp_path, "app.demo.boom")

    rule_set = load_rule_set(tmp_path)
    assert [item.id for item in rule_set.rules] == ["app.demo.other"]


def test_restore_returns_rule_to_original_file(tmp_path):
    (tmp_path / "app.yaml").write_text(_document(), encoding="utf-8")
    entry_id = soft_delete_rule(tmp_path, "app.demo.boom")["entry_id"]

    files = restore_trash(tmp_path, entry_id)

    assert files == ["app.yaml"]
    assert list_trash(tmp_path) == []
    assert [item.id for item in load_rule_set(tmp_path).rules] == ["app.demo.boom"]


def test_restore_refuses_existing_id(tmp_path):
    (tmp_path / "app.yaml").write_text(_document(), encoding="utf-8")
    entry_id = soft_delete_rule(tmp_path, "app.demo.boom")["entry_id"]
    (tmp_path / "app.yaml").write_text(_document(), encoding="utf-8")

    with pytest.raises(FileExistsError):
        restore_trash(tmp_path, entry_id)

    assert len(list_trash(tmp_path)) == 1


def test_purge_removes_trash_file_only(tmp_path):
    (tmp_path / "app.yaml").write_text(_document(), encoding="utf-8")
    entry_id = soft_delete_rule(tmp_path, "app.demo.boom")["entry_id"]

    purge_trash(tmp_path, entry_id)

    assert list_trash(tmp_path) == []
    assert not (trash_dir(tmp_path) / f"{entry_id}.yaml").exists()
    assert not (tmp_path / "app.yaml").exists()


def test_soft_delete_removes_duplicate_ids_across_files(tmp_path):
    (tmp_path / "a.yaml").write_text(_document(), encoding="utf-8")
    (tmp_path / "b.yaml").write_text(_document(), encoding="utf-8")

    result = soft_delete_rule(tmp_path, "app.demo.boom")

    assert sorted(result["files"]) == ["a.yaml", "b.yaml"]
    assert not (tmp_path / "a.yaml").exists()
    assert not (tmp_path / "b.yaml").exists()
    items = list_trash(tmp_path)
    assert len(items) == 1
    assert sorted(items[0]["files"]) == ["a.yaml", "b.yaml"]


def test_soft_delete_missing_rule_raises(tmp_path):
    (tmp_path / "app.yaml").write_text(_document(), encoding="utf-8")

    with pytest.raises(LookupError):
        soft_delete_rule(tmp_path, "app.demo.nope")
