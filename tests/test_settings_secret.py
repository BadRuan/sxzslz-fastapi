"""SECRET_KEY fail-fast：生产漏配（保持内置占位串）必须拒绝启动；DEBUG / 测试环境放行。"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from pydantic import ValidationError

from app.settings import DEFAULT_SECRET_KEY, Settings


def _bare_env(**overrides):
    """去掉可能干扰判定的环境变量（置空 = 删除，避免 pydantic-settings 把 "" 当有效值），再叠加显式覆盖。"""
    env = {k: v for k, v in os.environ.items() if k not in ("SECRET_KEY", "DEBUG", "PYTEST_CURRENT_TEST")}
    for k, v in overrides.items():
        v = str(v)
        if v:
            env[k] = v
        else:
            env.pop(k, None)
    return env


def test_production_default_secret_key_rejected(monkeypatch):
    monkeypatch.setattr(Settings, "model_config", {**Settings.model_config, "env_file": None})
    for k in ("SECRET_KEY", "DEBUG"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    try:
        Settings()
    except ValidationError as exc:
        assert "SECRET_KEY" in str(exc)
    else:
        raise AssertionError("生产环境使用默认 SECRET_KEY 应 fail-fast")


def test_explicit_secret_key_accepted(monkeypatch):
    monkeypatch.setattr(Settings, "model_config", {**Settings.model_config, "env_file": None})
    monkeypatch.setenv("SECRET_KEY", "x" * 64)
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert Settings().SECRET_KEY == "x" * 64


def test_debug_allows_default_secret_key(monkeypatch):
    monkeypatch.setattr(Settings, "model_config", {**Settings.model_config, "env_file": None})
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setenv("DEBUG", "true")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert Settings().SECRET_KEY == DEFAULT_SECRET_KEY


def test_import_fails_in_production_subprocess():
    """子进程模拟生产：无 .env、无 SECRET_KEY/DEBUG → import app.settings 非零退出并提示密钥。"""
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        env = _bare_env(PYTHONPATH=str(root))
        proc = subprocess.run(
            [sys.executable, "-c", "import app.settings"],
            cwd=tmp,
            env=env,
            capture_output=True,
            text=True,
        )
    assert proc.returncode != 0
    assert "SECRET_KEY" in proc.stderr


def test_pytest_environment_always_allowed():
    """pytest 下（PYTEST_CURRENT_TEST 存在）允许缺省密钥——conftest 不注入密钥也能跑。"""
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        env = _bare_env(
            PYTHONPATH=str(root),
            PYTEST_CURRENT_TEST="tests/test_settings_secret.py::dummy (call)",
        )
        proc = subprocess.run(
            [sys.executable, "-c", "import app.settings; print('OK')"],
            cwd=tmp,
            env=env,
            capture_output=True,
            text=True,
        )
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout
