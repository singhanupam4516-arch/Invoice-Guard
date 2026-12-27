"""Settings that were pasted badly must not stop the server."""
import json
import os
import subprocess
import sys

import pytest

from app import config, db as db_module

NAMES = ["MONGODB_URI", "LLM_PROVIDER", "LLM_MODEL", "GROQ_API_KEY", "MAX_RUNS_PER_DAY"]


def load(**values):
    """Read config.py in a fresh process with only these settings."""
    env = {k: v for k, v in os.environ.items() if k not in NAMES}
    code = ("import os, json; from app import config as c; "
            "print(json.dumps([c.MONGODB_URI, c.LLM_PROVIDER, c.LLM_MODEL, c.MAX_RUNS_PER_DAY, os.getenv('GROQ_API_KEY')]))")
    # Blank instead of missing, so a developer's own .env cannot fill the gaps.
    out = subprocess.run([sys.executable, "-c", code], env={**env, **dict.fromkeys(NAMES, ""), **values}, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_blank_settings_use_the_defaults():
    assert load()[:4] == ["memory://", "demo", "", 200]


def test_stray_spaces_and_quotes_are_removed():
    got = load(MONGODB_URI=' "mongodb+srv://u:p@host/"\n', LLM_PROVIDER=" Groq ", GROQ_API_KEY=" key\n")
    assert got == ["mongodb+srv://u:p@host/", "groq", "openai/gpt-oss-120b", 200, "key"]


def test_bad_uri_message_does_not_show_the_password(monkeypatch):
    monkeypatch.setattr(config, "MONGODB_URI", "MONGODB_URI=mongodb+srv://u:secret@host/")
    db_module.get_client.cache_clear()
    with pytest.raises(RuntimeError) as error:
        db_module.get_client()
    db_module.get_client.cache_clear()
    assert "must start with" in str(error.value) and "secret" not in str(error.value)
