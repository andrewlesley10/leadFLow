from pathlib import Path

import pytest

from leadflow.config import Settings, get_settings


@pytest.fixture(autouse=True)
def cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    for key, value in {
        "HUBSPOT_SERVICE_KEY": "test-only",
        "LEADFLOW_LIVE_HUBSPOT": "false",
        "LEADFLOW_WEB_ENABLED": "false",
        "LEADFLOW_AI_ENABLED": "false",
        "LEADFLOW_DATA_DIR": str(tmp_path / "runs"),
        "LEADFLOW_INPUT_DIR": str(tmp_path),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("LEADFLOW_EXISTING_CONTACTS", raising=False)
    get_settings.cache_clear()
    return get_settings()
