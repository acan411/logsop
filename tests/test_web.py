import io
import json
import re
import shutil
import time
import zipfile
from pathlib import Path

import pytest
import yaml

from adapters.storage.config_store import build_config
from adapters.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path):
    shutil.copytree(
        ROOT / "rules",
        tmp_path / "rules",
        ignore=shutil.ignore_patterns(".trash"),
    )
    config = build_config(tmp_path, {})
    app = create_app(config, token="test-token")
    return app.test_client()


def _headers():
    return {"X-Logsop-Token": "test-token"}


def test_index_injects_token(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "test-token" in response.get_data(as_text=True)


def test_api_requires_token(client):
    assert client.get("/api/rules").status_code == 401
    assert client.get("/api/rules", headers=_headers()).status_code == 200


def test_list_rules(client):
    payload = client.get("/api/rules", headers=_headers()).get_json()
    rules = {rule["id"]: rule for rule in payload["rules"]}
    assert "4a1eedb3" in rules
    assert rules["c388e049"]["tags"] == ["os", "disk"]
    assert "c388e049.yaml" in payload["files"]


def test_validate_endpoint(client):
    bad = "schema_version: 1\nrules:\n  - id: bad\n"
    payload = client.post(
        "/api/validate", json={"content": bad, "name": "x.yaml"}, headers=_headers()
    ).get_json()
    assert payload["ok"] is False
    assert payload["problems"]


def test_save_rule_file(client, tmp_path):
    name = "c388e049.yaml"
    content = (tmp_path / "rules" / name).read_text(encoding="utf-8")
    before = yaml.safe_load(content)["meta"]
    payload = client.post(
        "/api/rules/file",
        json={"name": name, "content": content},
        headers=_headers(),
    ).get_json()
    assert payload["saved"] is True

    saved = yaml.safe_load((tmp_path / "rules" / name).read_text(encoding="utf-8"))
    assert saved["rules"][0]["id"] == "c388e049"
    assert saved["meta"]["created_at"] == before["created_at"]
    assert saved["meta"]["updated_at"]


def test_create_and_update_rule(client, tmp_path):
    rule = {
        "title": "表单规则",
        "severity": "low",
        "match": {"any": ["hello"]},
        "explain": "x",
        "action": "y",
        "enabled": True,
    }
    first = client.post("/api/rules", json={"rule": rule}, headers=_headers())
    assert first.status_code == 200, first.get_json()
    rule_id = first.get_json()["id"]
    assert re.fullmatch(r"[0-9a-f]{8}", rule_id)

    created = yaml.safe_load(
        (tmp_path / "rules" / f"{rule_id}.yaml").read_text(encoding="utf-8")
    )["meta"]
    assert created["created_at"]
    assert created["updated_at"]

    rule["title"] = "表单规则改名"
    second = client.put(
        f"/api/rules/{rule_id}", json={"rule": rule}, headers=_headers()
    )
    assert second.status_code == 200, second.get_json()

    text = (tmp_path / "rules" / f"{rule_id}.yaml").read_text(encoding="utf-8")
    saved_rules = yaml.safe_load(text)["rules"]
    assert [item["id"] for item in saved_rules] == [rule_id]
    assert "表单规则改名" in text
    updated = yaml.safe_load(text)["meta"]
    assert updated["created_at"] == created["created_at"]
    assert updated["updated_at"] >= created["updated_at"]

    listed = client.get("/api/rules", headers=_headers()).get_json()["rules"]
    assert listed[-1]["id"] == rule_id

    detail = client.get(f"/api/rules/{rule_id}", headers=_headers()).get_json()
    assert detail["created_at"] == created["created_at"]
    assert detail["updated_at"] >= created["updated_at"]


def test_create_rule_generates_unique_id(client):
    rule = {
        "title": "Auto ID",
        "severity": "low",
        "match": {"any": ["hello"]},
        "explain": "x",
        "action": "y",
        "enabled": True,
    }
    first_id = client.post(
        "/api/rules", json={"rule": rule}, headers=_headers()
    ).get_json()["id"]
    second_id = client.post(
        "/api/rules", json={"rule": rule}, headers=_headers()
    ).get_json()["id"]

    assert re.fullmatch(r"[0-9a-f]{8}", first_id)
    assert re.fullmatch(r"[0-9a-f]{8}", second_id)
    assert first_id != second_id


def test_try_run(client):
    rule = {
        "id": "app.demo.try",
        "title": "试跑",
        "severity": "high",
        "match": {"any": ["boom"]},
        "explain": "x",
        "action": "y",
    }
    payload = client.post(
        "/api/try",
        json={"rule": rule, "sample": "2026-12-01 10:00:00 boom\n"},
        headers=_headers(),
    ).get_json()
    assert payload["hit"] is True
    assert payload["count"] == 1


def test_upload_scan_allowed_when_log_dir_configured(client, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    client.post("/api/settings", json={"log_dir": str(logs)}, headers=_headers())

    data = {"files": (io.BytesIO(b"2026-12-01 10:00:00 java.lang.OutOfMemoryError\n"), "app.log")}
    uploaded = client.post(
        "/api/upload", data=data, content_type="multipart/form-data", headers=_headers()
    ).get_json()

    response = client.post(
        "/api/scan",
        json={"paths": [uploaded["dir"]], "formats": ["md"]},
        headers=_headers(),
    )
    assert response.status_code == 202


def test_scan_recursive_directory(client, tmp_path):
    logs = tmp_path / "logs"
    sub = logs / "20261208"
    sub.mkdir(parents=True)
    (sub / "app.log").write_text(
        "2026-12-01 10:00:00 java.lang.OutOfMemoryError\n", encoding="utf-8"
    )
    client.post("/api/settings", json={"log_dir": str(logs)}, headers=_headers())

    response = client.post(
        "/api/scan",
        json={"paths": [str(sub)], "formats": ["md"]},
        headers=_headers(),
    )
    assert response.status_code == 202
    task_id = response.get_json()["task_id"]

    for _ in range(50):
        task = client.get(f"/api/tasks/{task_id}", headers=_headers()).get_json()
        if task["status"] in ("done", "failed"):
            break
        time.sleep(0.1)

    assert task["status"] == "done", task
    assert task["findings"] >= 1


def test_scan_rejects_over_file_limit(tmp_path):
    shutil.copytree(
        ROOT / "rules",
        tmp_path / "rules",
        ignore=shutil.ignore_patterns(".trash"),
    )
    logs = tmp_path / "logs"
    sub = logs / "day"
    sub.mkdir(parents=True)
    for name in ("a.log", "b.log"):
        (sub / name).write_text("2026-12-01 10:00:00 java.lang.OutOfMemoryError\n", encoding="utf-8")

    config = build_config(
        tmp_path,
        {"scan": {"log_dir": str(logs), "log_dirs": [str(logs)], "max_files": 1}},
    )
    app = create_app(config, token="test-token")
    client = app.test_client()

    response = client.post(
        "/api/scan", json={"paths": [str(sub)]}, headers=_headers()
    )
    assert response.status_code == 400
    assert "上限" in response.get_json()["error"]


def test_upload_and_async_scan(client, tmp_path):
    data = {"files": (io.BytesIO(b"2026-12-01 10:00:00 java.lang.OutOfMemoryError\n"), "app.log")}
    uploaded = client.post(
        "/api/upload", data=data, content_type="multipart/form-data", headers=_headers()
    ).get_json()
    assert uploaded["paths"]

    response = client.post(
        "/api/scan",
        json={"paths": [uploaded["dir"]], "formats": ["md"]},
        headers=_headers(),
    )
    assert response.status_code == 202
    task_id = response.get_json()["task_id"]

    for _ in range(50):
        task = client.get(f"/api/tasks/{task_id}", headers=_headers()).get_json()
        if task["status"] in ("done", "failed"):
            break
        time.sleep(0.1)

    assert task["status"] == "done", task
    assert task["findings"] >= 1
    assert "md" in task["reports"]
    assert "html" in task["reports"]

    download = client.get(
        f"/api/reports/{task_id}/download?fmt=md&token=test-token"
    )
    assert download.status_code == 200
    assert "日志巡检报告" in download.get_data(as_text=True)

    view = client.get(f"/api/reports/{task_id}/view?fmt=md&token=test-token")
    assert view.status_code == 200
    assert "attachment" not in view.headers.get("Content-Disposition", "")
    assert "日志巡检报告" in view.get_data(as_text=True)


def test_export_all(client):
    response = client.get("/api/rules/export?ids=&token=test-token")
    assert response.status_code == 200
    assert response.data[:2] == b"PK"


def test_soft_delete_restore_and_purge(client):
    deleted = client.delete("/api/rules/4a1eedb3", headers=_headers())
    assert deleted.status_code == 200
    assert deleted.get_json()["files"] == ["4a1eedb3.yaml"]

    remaining = {rule["id"] for rule in client.get("/api/rules", headers=_headers()).get_json()["rules"]}
    assert "4a1eedb3" not in remaining

    items = client.get("/api/trash", headers=_headers()).get_json()["items"]
    assert len(items) == 1
    entry_id = items[0]["entry_id"]
    assert items[0]["rule_id"] == "4a1eedb3"
    assert items[0]["rule"]["id"] == "4a1eedb3"

    restored = client.post(f"/api/trash/{entry_id}/restore", headers=_headers())
    assert restored.status_code == 200
    assert client.get("/api/trash", headers=_headers()).get_json()["items"] == []
    restored_ids = {rule["id"] for rule in client.get("/api/rules", headers=_headers()).get_json()["rules"]}
    assert "4a1eedb3" in restored_ids

    client.delete("/api/rules/4a1eedb3", headers=_headers())
    entry_id = client.get("/api/trash", headers=_headers()).get_json()["items"][0]["entry_id"]
    purged = client.delete(f"/api/trash/{entry_id}", headers=_headers())
    assert purged.status_code == 200
    assert client.get("/api/trash", headers=_headers()).get_json()["items"] == []


def test_toggle_rule_enabled(client):
    off = client.patch(
        "/api/rules/4a1eedb3/enabled",
        json={"enabled": False},
        headers=_headers(),
    )
    assert off.status_code == 200
    rules = {rule["id"]: rule for rule in client.get("/api/rules", headers=_headers()).get_json()["rules"]}
    assert rules["4a1eedb3"]["enabled"] is False

    on = client.patch(
        "/api/rules/4a1eedb3/enabled",
        json={"enabled": True},
        headers=_headers(),
    )
    assert on.status_code == 200
    rules = {rule["id"]: rule for rule in client.get("/api/rules", headers=_headers()).get_json()["rules"]}
    assert rules["4a1eedb3"]["enabled"] is True

    missing = client.patch(
        "/api/rules/app.demo.missing/enabled",
        json={"enabled": True},
        headers=_headers(),
    )
    assert missing.status_code == 404


def test_settings_roundtrip(client, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    saved = client.post(
        "/api/settings",
        json={"log_dir": str(logs), "keep_days": 7},
        headers=_headers(),
    ).get_json()
    assert saved["log_dir"] == str(logs)
    assert saved["keep_days"] == 7

    payload = client.get("/api/settings", headers=_headers()).get_json()
    assert payload == {
        "log_dir": str(logs),
        "log_dirs": [str(logs)],
        "keep_days": 7,
        "scan_max_files": 500,
        "scan_max_total_gb": 2,
    }

    config_text = (tmp_path / "config" / "local.config.yaml").read_text(encoding="utf-8")
    assert "log_dir:" in config_text
    assert "log_dirs:" in config_text
    assert not (tmp_path / "config" / "logsop.config.yaml").exists()


def test_common_dirs_add_switch_remove(client, tmp_path):
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()

    saved = client.post(
        "/api/settings",
        json={"log_dirs": [str(dir_a), str(dir_b)], "log_dir": str(dir_a)},
        headers=_headers(),
    ).get_json()
    assert saved["log_dirs"] == [str(dir_a), str(dir_b)]
    assert saved["log_dir"] == str(dir_a)

    switched = client.post(
        "/api/settings", json={"log_dir": str(dir_b)}, headers=_headers()
    ).get_json()
    assert switched["log_dir"] == str(dir_b)
    assert switched["log_dirs"] == [str(dir_a), str(dir_b)]

    removed = client.post(
        "/api/settings",
        json={"log_dirs": [str(dir_b)], "log_dir": str(dir_b)},
        headers=_headers(),
    ).get_json()
    assert removed["log_dirs"] == [str(dir_b)]

    missing = client.post(
        "/api/settings",
        json={"log_dirs": [str(tmp_path / "missing")]},
        headers=_headers(),
    )
    assert missing.status_code == 400


def test_browse_restricted_to_configured_dir(client, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "app.log").write_text("x\n", encoding="utf-8")
    client.post("/api/settings", json={"log_dir": str(logs)}, headers=_headers())

    inside = client.get(
        f"/api/browse?path={logs}", headers=_headers()
    ).get_json()
    assert inside["files"] == ["app.log"]

    outside = client.get(f"/api/browse?path={tmp_path}", headers=_headers())
    assert outside.status_code == 403


def test_history_list_preview_delete(client, tmp_path):
    day = tmp_path / "reports" / "20261208"
    day.mkdir(parents=True)
    stem = "scan_20261208_101500_demo"
    (day / f"{stem}.md").write_text("# 报告\n", encoding="utf-8")
    (day / f"{stem}.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-12-08 10:15:00",
                "scope": "demo",
                "summary": {"findings": 3},
            }
        ),
        encoding="utf-8",
    )

    items = client.get("/api/reports/history", headers=_headers()).get_json()["items"]
    assert len(items) == 1
    entry = items[0]
    assert entry["scope"] == "demo"
    assert entry["findings"] == 3
    assert sorted(entry["formats"]) == ["json", "md"]

    inline = client.get(
        f"/api/reports/history/file?name={entry['id']}.md&inline=1&token=test-token"
    )
    assert inline.status_code == 200
    assert "attachment" not in inline.headers.get("Content-Disposition", "")
    inline.close()

    removed = client.delete(
        f"/api/reports/history?name={entry['id']}", headers=_headers()
    )
    assert removed.status_code == 200
    assert client.get("/api/reports/history", headers=_headers()).get_json()["items"] == []


def test_history_batch_delete_and_zip(client, tmp_path):
    day = tmp_path / "reports" / "20261209"
    day.mkdir(parents=True)
    stems = ["scan_20261209_090000_alpha", "scan_20261209_091500_beta"]
    for stem, scope in zip(stems, ["alpha", "beta"]):
        (day / f"{stem}.md").write_text(f"# {scope}\n", encoding="utf-8")
        (day / f"{stem}.json").write_text(
            json.dumps(
                {
                    "generated_at": "2026-12-09 09:00:00",
                    "scope": scope,
                    "summary": {"findings": 1},
                }
            ),
            encoding="utf-8",
        )

    items = client.get("/api/reports/history", headers=_headers()).get_json()["items"]
    assert len(items) == 2
    names = ",".join(item["id"] for item in items)

    zipped = client.get(
        f"/api/reports/history/zip?names={names}&fmt=md&token=test-token"
    )
    assert zipped.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zipped.data)) as archive:
        assert sorted(archive.namelist()) == sorted(f"{stem}.md" for stem in stems)

    removed = client.delete(
        f"/api/reports/history?names={names}", headers=_headers()
    )
    assert removed.status_code == 200
    assert removed.get_json()["removed"] == 4
    assert client.get("/api/reports/history", headers=_headers()).get_json()["items"] == []


def _batch_rule(rule_id: str) -> bytes:
    return (
        "schema_version: 1\n"
        "meta:\n  name: batch\n  author: tester\n  version: 1\n"
        "rules:\n"
        f"  - id: {rule_id}\n"
        f"    title: 批量 {rule_id}\n"
        "    severity: low\n"
        "    match:\n      any:\n        - BatchMarker\n"
        "    explain: 批量导入演示\n"
        "    action: 无需处理\n"
    ).encode("utf-8")


def test_import_multiple_files(client):
    response = client.post(
        "/api/rules/import",
        data={
            "strategy": "skip",
            "files": [
                (io.BytesIO(_batch_rule("app.demo.batch_a")), "batch_a.yaml"),
                (io.BytesIO(_batch_rule("app.demo.batch_b")), "batch_b.yaml"),
                (io.BytesIO(b"schema_version: 1\nrules: [\n"), "broken.yaml"),
            ],
        },
        headers=_headers(),
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert sorted(payload["added"]) == ["app.demo.batch_a", "app.demo.batch_b"]
    assert len(payload["failed"]) == 1
    assert payload["failed"][0]["id"] == "broken.yaml"
    assert len(payload["files"]) == 3
    assert any(item["name"] == "broken.yaml" and item["failed"] == 1 for item in payload["files"])


def _builtin_yaml(rule_id: str, title: str) -> str:
    return (
        "schema_version: 1\n"
        "meta:\n"
        f"  name: {rule_id}\n"
        "  author: logsop\n"
        "  version: 1\n"
        "rules:\n"
        f"- id: {rule_id}\n"
        f"  title: {title}\n"
        "  severity: low\n"
        "  match:\n"
        "    any:\n"
        "    - hello\n"
        "  explain: x\n"
        "  action: y\n"
        "  enabled: true\n"
    )


def _write_builtin(tmp_path: Path, rule_id: str, title: str = "内置规则") -> None:
    defaults = tmp_path / "defaults" / "rules"
    defaults.mkdir(parents=True, exist_ok=True)
    (defaults / f"{rule_id}.yaml").write_text(
        _builtin_yaml(rule_id, title), encoding="utf-8"
    )


def _listed(client) -> dict:
    payload = client.get("/api/rules", headers=_headers()).get_json()
    return {rule["id"]: rule for rule in payload["rules"]}


def test_builtin_rule_marked_and_restored(client, tmp_path):
    rule_id = "abc12345"
    _write_builtin(tmp_path, rule_id, "默认标题")
    (tmp_path / "rules" / f"{rule_id}.yaml").write_text(
        _builtin_yaml(rule_id, "被改过"), encoding="utf-8"
    )
    user_id = "user1234"
    (tmp_path / "rules" / f"{user_id}.yaml").write_text(
        _builtin_yaml(user_id, "用户规则"), encoding="utf-8"
    )

    listed = _listed(client)
    assert listed[rule_id]["origin"] == "builtin"
    assert listed[rule_id]["modified"] is True
    assert listed[user_id]["origin"] == "user"

    response = client.post(f"/api/rules/{rule_id}/restore", headers=_headers())
    assert response.status_code == 200, response.get_json()
    text = (tmp_path / "rules" / f"{rule_id}.yaml").read_text(encoding="utf-8")
    assert "默认标题" in text
    assert _listed(client)[rule_id]["modified"] is False


def test_builtin_restore_recreates_deleted_rule(client, tmp_path):
    rule_id = "def67890"
    _write_builtin(tmp_path, rule_id, "重建规则")

    response = client.post(f"/api/rules/{rule_id}/restore", headers=_headers())
    assert response.status_code == 200, response.get_json()
    assert (tmp_path / "rules" / f"{rule_id}.yaml").is_file()
    listed = _listed(client)
    assert listed[rule_id]["origin"] == "builtin"
    assert listed[rule_id]["modified"] is False


def test_restore_all_builtin_skips_unmodified(client, tmp_path):
    _write_builtin(tmp_path, "aaa11111", "改动规则")
    _write_builtin(tmp_path, "bbb22222", "原样规则")
    (tmp_path / "rules" / "aaa11111.yaml").write_text(
        _builtin_yaml("aaa11111", "改坏标题"), encoding="utf-8"
    )
    (tmp_path / "rules" / "bbb22222.yaml").write_text(
        _builtin_yaml("bbb22222", "原样规则"), encoding="utf-8"
    )

    payload = client.post("/api/rules/restore-builtin", headers=_headers()).get_json()
    assert payload["restored"] == ["aaa11111"]
    assert "bbb22222" in payload["skipped"]


def test_builtin_summary_and_sync_missing(client, tmp_path):
    _write_builtin(tmp_path, "aaa11111", "改动规则")
    _write_builtin(tmp_path, "bbb22222", "缺失规则")
    (tmp_path / "rules" / "aaa11111.yaml").write_text(
        _builtin_yaml("aaa11111", "改坏标题"), encoding="utf-8"
    )
    assert not (tmp_path / "rules" / "bbb22222.yaml").exists()

    payload = client.get("/api/rules", headers=_headers()).get_json()
    summary = payload["builtin_summary"]
    assert summary["baseline"] == 2
    assert summary["missing"] == 1
    assert summary["modified"] == 1
    assert summary["runtime"] == len(payload["rules"])

    client.post("/api/rules/restore-builtin", headers=_headers())

    assert (tmp_path / "rules" / "bbb22222.yaml").is_file()
    summary = client.get("/api/rules", headers=_headers()).get_json()["builtin_summary"]
    assert summary["missing"] == 0
    assert summary["modified"] == 0


def test_restore_rejects_user_rule(client):
    response = client.post("/api/rules/user0001/restore", headers=_headers())
    assert response.status_code == 404
