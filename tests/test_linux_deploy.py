from __future__ import annotations

import importlib.util
import sqlite3
import tarfile
from pathlib import Path

import pytest

from mpp.security.key_escrow import export_key, import_key, key_fingerprint

ROOT = Path(__file__).resolve().parents[1]


def _load(relative: str):
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SAMPLE = """# comment kept
[telegram]
bot_enabled = true
proxy_url = "socks5h://127.0.0.1:10808"
require_vpn_isolation = false

[proxy]
enabled = true
required = true
type = "socks5"
host = "127.0.0.1"
socks_port = 11000
http_port = 11001

[cloud]
enabled = true
"""


def test_prepare_settings_direct_mode_disables_windows_tunnel():
    module = _load("deploy/linux/prepare_settings.py")
    text = module.patch_settings(SAMPLE, mode="direct")
    assert 'proxy_url = ""' in text
    assert "enabled = false" in text
    assert "required = false" in text
    assert "# comment kept" in text
    # The cloud section keeps its own enabled flag.
    assert "[cloud]\nenabled = true" in text
    assert "socks5h://127.0.0.1:10808" not in text


def test_prepare_settings_proxy_mode_points_to_server_listener():
    module = _load("deploy/linux/prepare_settings.py")
    text = module.patch_settings(
        SAMPLE, mode="proxy", proxy_url="socks5h://127.0.0.1:1080"
    )
    assert 'proxy_url = ""' in text
    assert "[proxy]\nenabled = true\nrequired = true\ntype = \"socks5\"" in text
    assert "socks_port = 1080" in text
    assert "127.0.0.1" in text


def test_prepare_settings_rejects_bad_proxy_url():
    module = _load("deploy/linux/prepare_settings.py")
    with pytest.raises(ValueError):
        module.patch_settings(SAMPLE, mode="proxy", proxy_url="mtproto://x")
    with pytest.raises(ValueError):
        module.patch_settings(SAMPLE, mode="proxy", proxy_url="")


def test_import_key_writes_env_without_touching_other_lines(tmp_path):
    module = _load("deploy/linux/import-key.py")
    key = bytes(range(32))
    escrow = tmp_path / "escrow.json"
    export_key(key, escrow, "correct-horse-battery")
    loaded = import_key(escrow, "correct-horse-battery")
    assert loaded == key

    env = tmp_path / ".env"
    env.write_text("MPP_CLOUD_URL=https://example.test\nMPP_MASTER_KEY=\n", encoding="utf-8")
    module.write_env_key(loaded, env)
    lines = env.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "MPP_CLOUD_URL=https://example.test"
    assert lines[1] == f"MPP_MASTER_KEY={key.hex()}"
    assert len(lines) == 2
    assert key_fingerprint(loaded) == key_fingerprint(key)


def _make_trees(tmp_path: Path):
    project = tmp_path / "project"
    (project / "mpp").mkdir(parents=True)
    (project / "mpp" / "cli.py").write_text("# cli\n", encoding="utf-8")
    (project / "deploy" / "linux").mkdir(parents=True)
    (project / "deploy" / "linux" / "install.sh").write_text("# install\n", encoding="utf-8")
    (project / "config").mkdir()
    (project / "config" / "settings.example.toml").write_text("[app]\n", encoding="utf-8")
    (project / ".env").write_text("SHOULD_NOT_SHIP=1\n", encoding="utf-8")
    (project / "tests").mkdir()
    (project / "tests" / "test_x.py").write_text("pass\n", encoding="utf-8")
    (project / "data").mkdir()
    (project / "data" / "mpp.db").write_text("not shipped", encoding="utf-8")
    (project / "cloud").mkdir()
    (project / "cloud" / "worker.js").write_text("// no\n", encoding="utf-8")

    live = tmp_path / "live"
    (live / "data" / "keys").mkdir(parents=True)
    (live / "data" / "keys" / "master.key").write_bytes(b"dpapi")
    (live / "data" / "backups").mkdir()
    (live / "data" / "backups" / "old.enc").write_bytes(b"enc")
    (live / "data" / "branding").mkdir()
    (live / "data" / "branding" / "logo.png").write_bytes(b"png")
    (live / "data" / "engine-alive.json").write_text("{}", encoding="utf-8")
    (live / "data" / "engine-id.txt").write_text("abc123\n", encoding="utf-8")
    db = sqlite3.connect(live / "data" / "mpp.db")
    db.execute("CREATE TABLE t (v TEXT)")
    db.execute("INSERT INTO t VALUES ('live-row')")
    db.commit()
    db.close()
    (live / "config" / "proxy").mkdir(parents=True)
    (live / "config" / "proxy" / "tunnel.source").write_text("secret", encoding="utf-8")
    (live / "config" / "settings.toml").write_text("[telegram]\n", encoding="utf-8")
    (live / ".env").write_text("MPP_CLOUD_URL=https://example.test\n", encoding="utf-8")
    return project, live


def test_server_bundle_contains_data_but_no_dpapi_key_or_repo_data(tmp_path):
    module = _load("scripts/linux/make_server_bundle.py")
    project, live = _make_trees(tmp_path)
    out = tmp_path / "bundle.tar.gz"
    result = module.build_bundle(project, live, out)
    assert out.is_file()
    assert result["source_files"] >= 3
    with tarfile.open(out) as archive:
        names = set(archive.getnames())
        db_file = archive.extractfile("app/data/mpp.db")
        assert db_file is not None
        extracted = tmp_path / "extracted.db"
        extracted.write_bytes(db_file.read())
    assert "app/mpp/cli.py" in names
    assert "app/deploy/linux/install.sh" in names
    assert "app/config/settings.toml" in names
    assert "app/.env" in names
    assert "app/data/engine-id.txt" in names
    assert "app/data/branding/logo.png" in names
    assert not any("keys/master.key" in n for n in names)
    assert not any("backups" in n for n in names)
    assert "app/data/engine-alive.json" not in names
    assert "app/config/settings.example.toml" in names
    assert not any(n == "app/tests" or n.startswith("app/tests/") for n in names)
    assert not any(n.startswith("app/cloud/") for n in names)
    assert not any(n.endswith("config/proxy") or "config/proxy/" in n for n in names)
    db = sqlite3.connect(extracted)
    try:
        assert db.execute("SELECT v FROM t").fetchone() == ("live-row",)
    finally:
        db.close()


def test_server_bundle_with_tunnel_is_opt_in(tmp_path):
    module = _load("scripts/linux/make_server_bundle.py")
    project, live = _make_trees(tmp_path)
    out = tmp_path / "bundle-tunnel.tar.gz"
    module.build_bundle(project, live, out, with_tunnel=True)
    with tarfile.open(out) as archive:
        names = set(archive.getnames())
    assert "app/config/proxy/tunnel.source" in names


def test_panel_profile_is_slim_and_switches_settings_to_direct(tmp_path):
    module = _load("scripts/linux/make_server_bundle.py")
    project, live = _make_trees(tmp_path)
    (project / "docs").mkdir()
    (project / "docs" / "GUIDE.md").write_text("# doc\n", encoding="utf-8")
    (project / "README.md").write_text("# readme\n", encoding="utf-8")
    (project / "assets").mkdir()
    (project / "assets" / "logo.png").write_bytes(b"png")
    (project / "scripts" / "linux").mkdir(parents=True)
    (project / "scripts" / "linux" / "tool.py").write_text("\n", encoding="utf-8")
    (project / "deploy" / "panel").mkdir(parents=True)
    (project / "deploy" / "panel" / "start-panel.sh").write_text("# start\n", encoding="utf-8")
    (project / "deploy" / "panel" / "requirements.txt").write_text("SQLAlchemy\n", encoding="utf-8")
    (project / "deploy" / "linux" / "prepare_settings.py").write_text(
        (ROOT / "deploy" / "linux" / "prepare_settings.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (live / "config" / "settings.toml").write_text(
        '[telegram]\nproxy_url = "socks5h://127.0.0.1:10808"\nrequire_vpn_isolation = false\n'
        '[proxy]\nenabled = true\nrequired = true\n',
        encoding="utf-8",
    )
    out = tmp_path / "panel-bundle.tar.gz"
    result = module.build_bundle(project, live, out, profile="panel")
    with tarfile.open(out) as archive:
        names = set(archive.getnames())
        settings_file = archive.extractfile("app/config/settings.toml")
        assert settings_file is not None
        settings = settings_file.read().decode("utf-8")
    assert "app/deploy/panel/start-panel.sh" in names
    assert "app/deploy/panel/requirements.txt" in names
    assert "app/deploy/linux/prepare_settings.py" in names
    assert "app/config/settings.toml" in names
    assert not any(n.startswith("app/docs") for n in names)
    assert not any(n.startswith("app/assets") for n in names)
    assert not any(n.startswith("app/scripts") for n in names)
    assert "app/README.md" not in names
    assert not any("config/proxy" in n for n in names)
    assert 'proxy_url = ""' in settings
    assert "enabled = false" in settings
    assert "required = false" in settings
    assert any("direct mode" in note for note in result["notes"])
    assert not any("tunnel profile" in note for note in result["notes"])
