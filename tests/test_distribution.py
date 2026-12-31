"""Check the portable configuration and the allowlist before distribution."""

import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from checkit_server.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def clean(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("CHECKIT_", "OPENAI_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("OPENAI_API_KEY", "unrelated-synthetic-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unrelated.invalid/v1")
    monkeypatch.setenv("OPENAI_MODEL", "unrelated-model")
    monkeypatch.setenv("OPENAI_API_STYLE", "chat_completions")
    return monkeypatch


def test_template_has_no_destination_or_key(clean):
    entries = {}
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            k, v = line.split("=", 1)
            assert k.startswith("CHECKIT_") and k not in entries
            entries[k] = v
            clean.setenv(k, v)
    for name in ("BASE_URL", "MODEL", "API_KEY", "API_KEY_FILE"):
        assert entries["CHECKIT_" + name] == ""
    assert entries["CHECKIT_AUTH"] == "bearer"
    assert urlsplit(entries["CHECKIT_ORIGIN"]).hostname == "127.0.0.1"
    assert entries["CHECKIT_ALLOW_HTTP"] == "false"
    with pytest.raises(ValueError):
        Settings.load()


def test_only_operator_configuration_is_used(clean):
    with pytest.raises(ValueError):
        Settings.load()
    clean.setenv("CHECKIT_API_KEY", "team-synthetic-key")
    with pytest.raises(ValueError):
        Settings.load()
    clean.setenv("CHECKIT_BASE_URL", "https://team.invalid/v1")
    with pytest.raises(ValueError):
        Settings.load()
    clean.setenv("CHECKIT_MODEL", "team-model")
    cfg = Settings.load()
    assert cfg.provider.api_key == "team-synthetic-key"
    assert cfg.provider.api_style == "responses"
    assert cfg.destination == "https://team.invalid"
    assert "synthetic-key" not in repr(cfg)


def test_no_credentials_is_an_explicit_choice(clean):
    clean.setenv("CHECKIT_BASE_URL", "https://team.invalid/v1")
    clean.setenv("CHECKIT_MODEL", "team-model")
    with pytest.raises(ValueError):
        Settings.load()
    clean.setenv("CHECKIT_AUTH", "none")
    assert Settings.load().provider.api_key == ""
    for source in ("CHECKIT_API_KEY", "CHECKIT_API_KEY_FILE"):
        clean.setenv(source, "never-used")
        with pytest.raises(ValueError):
            Settings.load()
        clean.delenv(source)


@pytest.mark.parametrize(
    "field", ["CHECKIT_SITE", "CHECKIT_BASE_URL", "CHECKIT_MODEL", "CHECKIT_TIMEOUT"]
)
def test_sensitive_misconfiguration_redacted(clean, field):
    key = "unit-test-sensitive-value"
    clean.setenv("CHECKIT_BASE_URL", "https://team.invalid/v1")
    clean.setenv("CHECKIT_MODEL", "team-model")
    clean.setenv("CHECKIT_API_KEY", key)
    clean.setenv(field, "https://team.invalid/" + key)
    with pytest.raises(ValueError) as caught:
        Settings.load()
    assert key not in str(caught.value)


def test_secret_path_not_in_errors(clean, tmp_path):
    secret = tmp_path / "synthetic-private-path"
    clean.setenv("CHECKIT_API_KEY_FILE", str(secret))
    with pytest.raises(ValueError) as caught:
        Settings.load()
    assert secret.name not in str(caught.value)


def test_build_context_only_allows_named_distribution_files():
    rules = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert rules[0] == "**"
    files = set()
    for rule in rules[1:]:
        assert rule.startswith("!") and not set("*?[]").intersection(rule)
        filename = rule[1:]
        path = ROOT / filename
        assert path.is_file() and not path.is_symlink()
        assert path.resolve().is_relative_to(ROOT)
        if filename not in {"LICENSE", "THIRD_PARTY.md", "requirements.txt"}:
            assert filename.startswith("checkit_server/")
            assert path.suffix in {".py", ".md", ".js", ".css", ".html"}
        files.add(filename)
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8").replace("\\\n", " ")
    copies = set()
    for line in dockerfile.splitlines():
        if line.startswith("COPY "):
            copies.update(line.split()[1:-1])
    assert files == copies
