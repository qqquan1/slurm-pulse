from slurm_pulse.config import AppConfig, config_to_toml, init_config, load_config, save_config


def test_config_roundtrip(tmp_path):
    path = tmp_path / "config.toml"
    cfg = AppConfig(config_path=path)
    cfg.ssh.host = "gpu01.example.com"
    cfg.ssh.user = "alice"
    cfg.ssh.key_path = r"C:\Users\alice\.ssh\id_ed25519"
    cfg.monitor.poll_interval = 45
    save_config(cfg)

    loaded = load_config(path)
    assert loaded.ssh.host == "gpu01.example.com"
    assert loaded.ssh.user == "alice"
    assert loaded.ssh.key_path == r"C:\Users\alice\.ssh\id_ed25519"
    assert loaded.monitor.poll_interval == 45


def test_config_files_never_contain_plaintext_credentials(tmp_path):
    path = tmp_path / "config.toml"
    cfg = AppConfig(config_path=path)
    cfg.ssh.host = "gpu01.example.com"
    cfg.ssh.user = "alice"
    cfg.ssh.password = "FAKE-SSH-PASSWORD-1a2b3c"
    cfg.notify.bark_key = "FAKE-BARK-KEY-9z8y7x"

    save_config(cfg)
    text = path.read_text(encoding="utf-8")

    assert "FAKE-SSH-PASSWORD-1a2b3c" not in text
    assert "FAKE-BARK-KEY-9z8y7x" not in text
    assert "bark_key = \"\"" not in text
    assert "password" not in config_to_toml(cfg).lower().replace("passwords", "")


def test_init_config_does_not_overwrite(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("# keep me\n", encoding="utf-8")
    init_config(path)
    assert path.read_text(encoding="utf-8") == "# keep me\n"

    init_config(path, force=True)
    text = path.read_text(encoding="utf-8")
    assert "[ssh]" in text
    assert "bark_key" not in text
