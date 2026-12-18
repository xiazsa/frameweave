"""Exercise the public build offline with a disposable SQLite database."""
import io
import json
import os
import secrets
import sys
import uuid
import zipfile
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image


@pytest.fixture(scope="module")
def platform(tmp_path_factory):
    root = tmp_path_factory.mktemp("frameweave")
    if "server.app" in sys.modules:
        pytest.fail("Run in a fresh Python process to avoid an existing database connection.")
    keep = {k: v for k, v in os.environ.items()
            if not k.startswith(("COMFYLAN_", "FRAMEWEAVE_", "OPENAI_", "CANVAS_"))}
    with patch.dict(os.environ, {**keep, "COMFYLAN_DATA": str(root)}, clear=True):
        from server import app, bootstrap
        assert app.DATA.resolve() == root.resolve()
        passphrase = secrets.token_urlsafe(24)
        with patch("builtins.input", return_value="operator"), \
                patch("getpass.getpass", return_value=passphrase):
            bootstrap.main()
            with pytest.raises(SystemExit):
                bootstrap.main()
        with TestClient(app.app) as client:
            assert client.get("/api/me").status_code == 401
            assert client.get("/api/health").is_success
            login = client.post("/api/login", json={"name": "operator", "password": passphrase})
            assert login.is_success
            yield client, root
            assert client.post("/api/logout").is_success
            assert client.get("/api/me").status_code == 401


def test_studio_and_permissions(platform):
    client, _ = platform
    me = client.get("/api/me").json()
    assert me["role"] == "admin" and "password" not in me
    assert client.get("/api/presets").json()
    assert client.get("/api/privacy/status").json()["enabled"] is False
    assert client.post("/api/privacy/enable").status_code == 503
    assert client.post("/api/logout", headers={"Origin": "https://example.invalid"}).status_code == 403
    for route in ("jobs", "workers", "canvases", "canvas-status", "canvas-assets", "storage",
                  "account/notices/image26-single", "lab/works", "developer/models"):
        response = client.get("/api/" + route)
        assert response.is_success, (route, response.status_code)
    for service in ("canvas-agent", "canvas-text"):
        assert not client.get(f"/api/{service}/status").json()["available"]
    assert not client.get("/api/admin/api-retry/preview").json()["configured"]
    assert client.post("/api/admin/api-retry/submit", json={"ids": []}).status_code == 503
    if client.get("/api/canvas-status").json()["available"]:
        assert client.get("/api/canvas-app/").is_success


def test_upload_and_isolation(platform):
    client, _ = platform
    buf = io.BytesIO()
    Image.new("RGB", (96, 96), "#18745F").save(buf, "PNG")
    uploaded = client.post("/api/uploads", files={"file": ("demo.png", buf.getvalue(), "image/png")})
    assert uploaded.is_success
    path = uploaded.json()["url"]
    assert Image.open(io.BytesIO(client.get(path).content)).size == (96, 96)
    with TestClient(client.app) as guest:
        assert guest.get(path).status_code == 401
        assert guest.get("/api/developer/keys").status_code == 401


def test_developer_key_lifecycle(platform):
    client, _ = platform
    assert client.get("/api/developer").is_success
    assert client.get("/api/developer/openapi.json").json()["paths"]
    result = client.get("/api/developer/skill")
    with zipfile.ZipFile(io.BytesIO(result.content)) as bundle:
        assert set(bundle.namelist()) == {"frameweave-generate/SKILL.md",
                                         "frameweave-generate/references/guide.md"}
    issued = client.post("/api/developer/keys", json={"label": "offline smoke test"})
    assert issued.status_code == 201
    payload = issued.json()
    auth = {"Authorization": "Bearer " + payload["key"]}
    assert payload["key"] not in client.get("/api/developer/keys").text
    allowed = client.get("/api/v1/models", headers=auth).status_code
    assert allowed == 200
    assert client.delete("/api/developer/keys/" + payload["id"]).is_success
    denied = client.get("/api/v1/models", headers=auth).status_code
    assert denied in (401, 403)


def test_duplicate_guard_without_worker(platform):
    client, root = platform
    config = root / "subscription-config.json"
    # No credentials, agent or network. Enable only the queue admission check.
    config.write_text(json.dumps({"enabled": True, "shared": True}), encoding="utf-8")
    try:
        body = {"request_key": uuid.uuid4().hex, "preset": "codex-image-v1",
                "prompt": "Blue triangle on a white background"}
        first = client.post("/api/jobs", json=body)
        assert first.is_success, first.status_code
        assert client.post("/api/jobs", json=body).json()["id"] == first.json()["id"]
        body["request_key"] = uuid.uuid4().hex
        assert client.post("/api/jobs", json=body).status_code == 409
        body["prompt"] = "A green circle"
        assert client.post("/api/jobs", json=body).is_success
    finally:
        config.unlink(missing_ok=True)


@pytest.mark.parametrize("name", ["mountains", "sunrise"])
def test_lab_samples(platform, name):
    client, _ = platform
    assert client.get(f"/api/lab/sample/{name}.webp").is_success
    result = client.post("/api/lab/convert", json={"source": name})
    assert result.is_success
    svg = client.get("/api/lab/result/" + result.json()["id"])
    assert svg.is_success and b"<svg" in svg.content
    live = client.post("/api/lab/convert", json={"source": name, "live": True})
    assert live.status_code == 503


def test_capacity_lease(platform):
    from server.shared_capacity import acquire
    with acquire("api", 1):
        assert acquire("api", 1) is None
    with acquire("api", 1):
        pass


def test_canvas_revisions_and_account_boundaries(platform):
    client, _ = platform
    pid = uuid.uuid4().hex
    url = "/api/canvases/" + pid
    project = {"id": pid, "title": "Sketch", "nodes": [], "connections": []}
    document = {"revision": 0, "project": project}
    assert client.put(url, json=document).json()["revision"] == 1
    assert client.put(url, json=document).status_code == 409
    assert client.get(url).json()["project"] == project

    initial = secrets.token_urlsafe(20)
    creator = {"name": "creator", "password": initial}
    assert client.post("/api/users", json=creator).is_success
    peer = TestClient(client.app)
    try:
        login = peer.post("/api/login", json=creator).json()
        assert login["requires_password_change"]
        assert peer.get("/api/presets").status_code == 403
        creator["password"] = secrets.token_urlsafe(20)
        changed = peer.post("/api/password", json={"current": initial, "new": creator["password"]})
        assert changed.is_success
        assert peer.get("/api/me").status_code == 401
        assert peer.post("/api/login", json=creator).json()["requires_name"]
        assert peer.post("/api/profile/name", json={"real_name": "Demo Artist"}).is_success
        assert peer.get("/api/presets").is_success
        assert peer.get("/api/users").status_code == 403
        assert peer.get(url).status_code == 403
        access = f"/api/admin/users/{login['id']}/canvas-access"
        assert client.put(access, json={"enabled": True}).is_success
        assert peer.get("/api/canvases").is_success
        assert peer.get(url).status_code == 404
        assert peer.put(url, json={**document, "revision": 1}).status_code == 404
        assert client.get(url).json()["revision"] == 1
    finally:
        peer.close()


def test_identical_reuploads_and_concurrent_submissions(platform):
    import concurrent.futures
    client, root = platform
    config = root / "subscription-config.json"
    config.write_text(json.dumps({"enabled": True, "shared": True}), encoding="utf-8")
    try:
        data = io.BytesIO()
        Image.new("RGB", (96, 96), "#F29A61").save(data, "PNG")

        def upload(path, name):
            return client.post(path, files={
                "file": (name, data.getvalue(), "image/png")
            }).json()["id"]

        def submit(mid):
            body = {"request_key": uuid.uuid4().hex, "preset": "codex-edit-v1",
                    "prompt": "Use a neutral background", "image_ids": [mid]}
            return client.post("/api/jobs", json=body).status_code

        refs = [upload("/api/uploads", "reference.png"),
                upload("/api/canvas-assets/images", "new-name.png")]
        assert refs[0] != refs[1]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            outcomes = list(pool.map(submit, refs * 2))
        assert sorted(outcomes) == [200, 409, 409, 409]
    finally:
        config.unlink(missing_ok=True)
