"""Bài kiểm tra UX cho `.env`, `preflight_check` Chặng 2 (git-aware) và `llm_provider` (tự nhận nguồn, URL, khóa, lỗi thân thiện).

Chạy hoàn toàn offline ($0) bằng mock transport — KHÔNG gọi mạng thật.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from harness.runtime import llm_provider as LP
from simulation import preflight_check as PF
from harness.runtime.models_catalog import InvalidModelRoleError, cheapest_chat_model, load_catalog
from harness.runtime.types import ModelSelection, NeutralLLMRequest

REPO_DIR = Path(__file__).resolve().parents[2]
HAS_GIT = shutil.which("git") is not None

_PROVIDER_ENV_VARS = (
    "LLM_PROVIDER_MODE",
    "LLM_PROVIDER",
    "LLM_BASE_URL",
    "BLUE_LLM_BASE_URL",
    "GEMINI_BASE_URL",
    "OPENROUTER_BASE_URL",
    "LLM_API_KEY",
    "BLUE_LLM_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "OLLAMA_API_KEY",
    "ANTHROPIC_API_KEY",
    "LLM_KEY_FILE",
    "BLUE_LLM_KEY_FILE",
    "GEMINI_KEY_FILE",
    "OPENROUTER_KEY_FILE",
    "LLM_FALLBACK_PROVIDERS",
    "LAB27_GRADER",
    "LAB27_GRADING_MODE",
    "LOCAL_MODEL_ALIAS_JSON",
    "ALLOW_UNLISTED_LOCAL_MODEL",
    "COACH_LLM_PROVIDER",
    "COACH_LLM_FALLBACKS",
    "COACH_SECRET_SALT",
    "COACH_ORACLE_URL",
    "COACH_ORACLE_TOKEN",
    "COACH_RUN_ID",
    "COACH_HOST",
    "LAB27_VAULT_DIR",
    "LAB27_SECRETS_DIR",
    "TRIAL_KEY_FILE",
    "OFFICIAL_KEY_FILE",
    "SCORE_KEY_FILE",
    "LIVE_KEY_PATH",
)


def _clear_provider_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in _PROVIDER_ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(LP, "_DOTENV_LOADED", True)


def _make_req(model: str | None = None) -> NeutralLLMRequest:
    return NeutralLLMRequest(
        case_id="public_case_1",
        run_index=1,
        room_id="m0",
        step_index=1,
        selection=ModelSelection(model=model or cheapest_chat_model()),
        system_prompt="sys",
        user_text="usr",
        expect_json=True,
    )


def _git_env_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")


def _init_git_repo(repo_dir: Path, *, gitignore_text: str | None = ".env\n.env.*\n!.env.example\n") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo_dir), "init", "-q"], check=True, timeout=10)
    if gitignore_text is not None:
        (repo_dir / ".gitignore").write_text(gitignore_text, encoding="utf-8")


# ============================================================================ 1. preflight_check Chặng 2 (.env git-aware)
@pytest.mark.skipif(not HAS_GIT, reason="Máy không có lệnh git")
def test_stage2_allows_untracked_gitignored_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _git_env_clean(monkeypatch)
    repo = tmp_path / "git_ok"
    _init_git_repo(repo)
    fake_sk = "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWxYz987654"
    fake_gem = "AIza" + "SyAbCdEfGhIjKlMnOpQrStUvWxYz9876543"
    (repo / ".env").write_text(
        f"LLM_PROVIDER_MODE=blue_llm\nLLM_API_KEY={fake_sk}\nGEMINI_API_KEY={fake_gem}\n",
        encoding="utf-8",
    )

    res = PF.check_stage2_api_keys(repo)
    assert res["status"] == "PASS", res


@pytest.mark.skipif(not HAS_GIT, reason="Máy không có lệnh git")
def test_stage2_fails_when_dotenv_is_git_tracked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _git_env_clean(monkeypatch)
    repo = tmp_path / "git_tracked"
    _init_git_repo(repo)
    fake_sk = "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWxYz987654"
    (repo / ".env").write_text(f"LLM_API_KEY={fake_sk}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-f", ".env"], check=True, timeout=10)

    res = PF.check_stage2_api_keys(repo)
    assert res["status"] == "FAIL", res
    assert ".env" in res["detail"]


def test_stage2_fails_for_non_git_directory_with_dotenv(tmp_path: Path) -> None:
    repo = tmp_path / "no_git_copy"
    repo.mkdir(parents=True)
    (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    fake_sk = "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWxYz987654"
    (repo / ".env").write_text(f"LLM_API_KEY={fake_sk}\n", encoding="utf-8")

    res = PF.check_stage2_api_keys(repo)
    assert res["status"] == "FAIL", res
    assert ".env" in res["detail"]


@pytest.mark.skipif(not HAS_GIT, reason="Máy không có lệnh git")
def test_stage2_fails_when_dotenv_not_gitignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _git_env_clean(monkeypatch)
    repo = tmp_path / "git_not_ignored"
    _init_git_repo(repo, gitignore_text="__pycache__/\n")
    fake_gem = "AIza" + "SyAbCdEfGhIjKlMnOpQrStUvWxYz9876543"
    (repo / ".env").write_text(f"GEMINI_API_KEY={fake_gem}\n", encoding="utf-8")

    res = PF.check_stage2_api_keys(repo)
    assert res["status"] == "FAIL", res
    assert ".env" in res["detail"]


@pytest.mark.skipif(not HAS_GIT, reason="Máy không có lệnh git")
def test_stage2_fails_when_git_errors_or_missing_and_blocks_source_leaks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _git_env_clean(monkeypatch)
    repo = tmp_path / "git_err_and_leak"
    _init_git_repo(repo)
    fake_sk = "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWxYz987654"
    (repo / ".env").write_text(f"LLM_API_KEY={fake_sk}\n", encoding="utf-8")

    # Nếu file mã nguồn thường chứa khóa → vẫn FAIL dù .env bị gitignore
    (repo / "harness").mkdir()
    leak_file = repo / "harness" / "leak.py"
    leak_file.write_text(f'API = "{fake_sk}"\n', encoding="utf-8")
    res_src = PF.check_stage2_api_keys(repo)
    assert res_src["status"] == "FAIL"
    assert "leak.py" in res_src["detail"]
    leak_file.unlink()

    # Nếu git không chạy được (FileNotFoundError / timeout) → coi như không ignore → FAIL
    def _boom(*_a: Any, **_k: Any) -> Any:
        raise FileNotFoundError("git not installed")

    monkeypatch.setattr(PF.subprocess, "run", _boom)
    res_nogit = PF.check_stage2_api_keys(repo)
    assert res_nogit["status"] == "FAIL"


# ============================================================================ 2a. Tự nhận nguồn (auto-detect)
@pytest.mark.parametrize(
    "mode_val,llm_key_val",
    [
        ("", ""),
        ("blue_llm", ""),
        ("blue_llm", "sk-..."),
        ("blue_llm", "<khóa của bạn>"),
        ("blue_llm", "sk-xxxxxx-dummy"),
        ("blue_llm", "your_api_key_here"),
        ("blue_llm", "điền khóa vào đây"),
    ],
)
def test_auto_detect_gemini_when_blue_key_missing_or_placeholder(
    mode_val: str,
    llm_key_val: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clear_provider_env(monkeypatch)
    if mode_val:
        monkeypatch.setenv("LLM_PROVIDER_MODE", mode_val)
    if llm_key_val:
        monkeypatch.setenv("LLM_API_KEY", llm_key_val)
    secret_gem = "AIza" + "SyFakeAutoDetectGeminiKey9876543"
    monkeypatch.setenv("GEMINI_API_KEY", secret_gem)

    cfg = LP.build_provider_config()
    out = capsys.readouterr().out
    assert cfg.mode == "google_genai"
    assert cfg.provider_name == "gemini_direct"
    assert cfg.base_url == LP.DEFAULT_GEMINI_DIRECT_BASE_URL
    assert cfg.api_key == secret_gem
    assert cfg.api_key_source == "GEMINI_API_KEY"
    assert cfg.auto_detected is True
    assert "GEMINI_API_KEY" in out
    assert secret_gem not in out  # tuyệt đối không in khóa thật


def test_auto_detect_openrouter_when_gemini_missing_or_placeholder(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER_MODE", "blue_llm")
    monkeypatch.setenv("LLM_API_KEY", "sk-...")
    monkeypatch.setenv("GEMINI_API_KEY", "<điền khóa gemini>")
    secret_or = "sk-" + "or-v1-fakeopenrouterkey9876543210"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret_or)

    cfg = LP.build_provider_config()
    out = capsys.readouterr().out
    assert cfg.mode == "openai_compat"
    assert cfg.provider_name == "openrouter"
    assert cfg.base_url == LP.DEFAULT_OPENROUTER_BASE_URL
    assert cfg.api_key == secret_or
    assert cfg.api_key_source == "OPENROUTER_API_KEY"
    assert cfg.auto_detected is True
    assert "OPENROUTER_API_KEY" in out
    assert secret_or not in out


def test_auto_detect_keeps_blue_llm_when_no_keys_or_valid_blue_key_or_grader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Không có khóa nào → giữ blue_llm
    _clear_provider_env(monkeypatch)
    cfg_none = LP.build_provider_config()
    assert cfg_none.provider_name == "blue_llm"
    assert cfg_none.api_key == ""
    assert cfg_none.auto_detected is False

    # 2. Có khóa blue_llm hợp lệ → giữ blue_llm dù cũng có GEMINI_API_KEY
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_API_KEY", "class-blue-real-key-999")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeFallbackKey9876543")
    cfg_blue = LP.build_provider_config()
    assert cfg_blue.provider_name == "blue_llm"
    assert cfg_blue.api_key == "class-blue-real-key-999"
    assert cfg_blue.auto_detected is False

    # 3. Trên máy chấm (LAB27_GRADER=1) → giữ nguyên blue_llm
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LAB27_GRADER", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeFallbackKey9876543")
    cfg_grader = LP.build_provider_config()
    assert cfg_grader.provider_name == "blue_llm"
    assert cfg_grader.is_grader is True


# ============================================================================ 2b. Bỏ qua LLM_BASE_URL blue-llm, ưu tiên khóa, fallback
def test_leftover_blue_llm_base_url_ignored_for_gemini_and_openrouter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. LLM_PROVIDER_MODE=gemini + LLM_BASE_URL trỏ blue-llm
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER_MODE", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeGeminiKey9876543")
    monkeypatch.setenv("LLM_BASE_URL", LP.DEFAULT_BLUE_LLM_BASE_URL)
    cfg_g = LP.build_provider_config()
    assert cfg_g.provider_name == "gemini_direct"
    assert cfg_g.base_url == LP.DEFAULT_GEMINI_DIRECT_BASE_URL
    assert "blue-llm" not in cfg_g.base_url

    # 2. LLM_PROVIDER_MODE=gemini + LLM_BASE_URL trỏ host khác (openrouter)
    monkeypatch.setenv("LLM_BASE_URL", LP.DEFAULT_OPENROUTER_BASE_URL)
    cfg_g2 = LP.build_provider_config()
    assert cfg_g2.base_url == LP.DEFAULT_GEMINI_DIRECT_BASE_URL

    # 3. LLM_PROVIDER_MODE=openrouter + LLM_BASE_URL trỏ blue-llm
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER_MODE", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-" + "or-v1-fakeopenrouter9876543")
    monkeypatch.setenv("LLM_BASE_URL", LP.DEFAULT_BLUE_LLM_BASE_URL)
    cfg_o = LP.build_provider_config()
    assert cfg_o.provider_name == "openrouter"
    assert cfg_o.base_url == LP.DEFAULT_OPENROUTER_BASE_URL
    assert "blue-llm" not in cfg_o.base_url

    # 4. Tự nhận gemini cũng bỏ qua LLM_BASE_URL blue-llm
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setenv("LLM_BASE_URL", LP.DEFAULT_BLUE_LLM_BASE_URL)
    cfg_auto = LP.build_provider_config()
    assert cfg_auto.provider_name == "gemini_direct"
    assert cfg_auto.base_url == LP.DEFAULT_GEMINI_DIRECT_BASE_URL


def test_key_priority_dedicated_before_llm_api_key_and_fallback_blue_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Gemini ưu tiên GEMINI_API_KEY trước LLM_API_KEY
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER_MODE", "gemini")
    monkeypatch.setenv("LLM_API_KEY", "old-class-key-111")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyPreferredGeminiKey222")
    cfg_g = LP.build_provider_config()
    assert cfg_g.api_key == "AIzaSyPreferredGeminiKey222"
    assert cfg_g.api_key_source == "GEMINI_API_KEY"

    # 2. Gemini dự phòng sang LLM_API_KEY nếu GEMINI_API_KEY trống
    monkeypatch.delenv("GEMINI_API_KEY")
    cfg_g_fb = LP.build_provider_config()
    assert cfg_g_fb.api_key == "old-class-key-111"
    assert cfg_g_fb.api_key_source == "LLM_API_KEY"

    # 3. OpenRouter ưu tiên OPENROUTER_API_KEY trước LLM_API_KEY
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER_MODE", "openrouter")
    monkeypatch.setenv("LLM_API_KEY", "old-class-key-111")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-preferred333")
    cfg_o = LP.build_provider_config()
    assert cfg_o.api_key == "sk-or-v1-preferred333"
    assert cfg_o.api_key_source == "OPENROUTER_API_KEY"

    # 4. OpenRouter dự phòng sang LLM_API_KEY nếu OPENROUTER_API_KEY trống
    monkeypatch.delenv("OPENROUTER_API_KEY")
    cfg_o_fb = LP.build_provider_config()
    assert cfg_o_fb.api_key == "old-class-key-111"
    assert cfg_o_fb.api_key_source == "LLM_API_KEY"

    # 5. blue_llm trong LLM_FALLBACK_PROVIDERS đọc được cả LLM_API_KEY lẫn BLUE_LLM_API_KEY
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER_MODE", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyMainGeminiKey444")
    monkeypatch.setenv("LLM_API_KEY", "class-fallback-key-555")
    monkeypatch.setenv("LLM_FALLBACK_PROVIDERS", "blue_llm")
    cfg_chain = LP.build_provider_config()
    assert [c.provider_name for c in cfg_chain.fallbacks] == ["blue_llm"]
    assert cfg_chain.fallbacks[0].api_key == "class-fallback-key-555"
    assert cfg_chain.fallbacks[0].api_key_source == "LLM_API_KEY"

    monkeypatch.setenv("BLUE_LLM_API_KEY", "blue-dedicated-key-666")
    cfg_chain2 = LP.build_provider_config()
    assert cfg_chain2.fallbacks[0].api_key == "blue-dedicated-key-666"
    assert cfg_chain2.fallbacks[0].api_key_source == "BLUE_LLM_API_KEY"


def test_never_sends_gemini_or_openrouter_key_to_blue_llm() -> None:
    calls: list[str] = []

    def spy_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        calls.append(url)
        raise AssertionError("Không được gửi khóa Gemini/OpenRouter tới blue-llm!")

    bad_cfgs = [
        LP.ProviderConfig(
            mode="blue_llm",
            base_url=LP.DEFAULT_BLUE_LLM_BASE_URL,
            api_key="AIza" + "SyAccidentallyPastedGeminiKey999",
            local_aliases={},
        ),
        LP.ProviderConfig(
            mode="blue_llm",
            base_url=LP.DEFAULT_BLUE_LLM_BASE_URL,
            api_key="sk-" + "or-v1-accidentallypasted999",
            local_aliases={},
        ),
        LP.ProviderConfig(
            mode="google_genai",
            base_url=LP.DEFAULT_BLUE_LLM_BASE_URL,
            api_key="fake-gem-key",
            local_aliases={},
        ),
    ]
    for cfg in bad_cfgs:
        cli = LP.MultiProviderClient(cfg, transport=spy_transport, retry_backoff_sec=0.0)
        with pytest.raises(LP.LLMInfraError) as exc_info:
            cli.execute(_make_req())
        assert "blue-llm" in str(exc_info.value)
        assert ".env" in str(exc_info.value)
    assert calls == []


# ============================================================================ 2c. Lỗi thân thiện (thiếu khóa & HTTP 401/403) + --doctor
@pytest.mark.parametrize(
    "mode_arg,expected_provider,expected_var,expected_mode_line",
    [
        ("blue_llm", "blue_llm", "LLM_API_KEY", "LLM_PROVIDER_MODE=blue_llm"),
        ("gemini", "gemini", "GEMINI_API_KEY", "LLM_PROVIDER_MODE=gemini"),
        ("openrouter", "openrouter", "OPENROUTER_API_KEY", "LLM_PROVIDER_MODE=openrouter"),
    ],
)
def test_missing_key_error_friendly_message_and_classification(
    mode_arg: str,
    expected_provider: str,
    expected_var: str,
    expected_mode_line: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)

    def forbid_urlopen(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("Không được gọi mạng khi thiếu khóa API!")

    monkeypatch.setattr(urllib.request, "urlopen", forbid_urlopen)

    cfg = LP.build_provider_config(mode_arg)
    cli = LP.MultiProviderClient(cfg, transport=None, retry_backoff_sec=0.0)
    with pytest.raises(LP.LLMInfraError) as exc_info:
        cli.execute(_make_req())

    err = exc_info.value
    msg = str(err)
    assert isinstance(err, RuntimeError)
    assert expected_provider in msg
    assert expected_var in msg
    assert ".env" in msg
    assert expected_mode_line in msg

    cls = LP.classify_run_exception(err)
    assert cls["fault_owner"] == LP.FAULT_GRADER
    assert cls["fault_code"] == "grader_infra_error"
    assert cls["run_status"] == LP.RUN_STATUS_UNMEASURED


@pytest.mark.parametrize("status_code", [401, 403])
@pytest.mark.parametrize(
    "mode_arg,env_var,expected_provider,expected_mode_line",
    [
        ("blue_llm", "LLM_API_KEY", "blue_llm", "LLM_PROVIDER_MODE=blue_llm"),
        ("gemini", "GEMINI_API_KEY", "gemini", "LLM_PROVIDER_MODE=gemini"),
        ("openrouter", "OPENROUTER_API_KEY", "openrouter", "LLM_PROVIDER_MODE=openrouter"),
    ],
)
def test_http_401_403_friendly_message_and_classification(
    status_code: int,
    mode_arg: str,
    env_var: str,
    expected_provider: str,
    expected_mode_line: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    fake_secret = "secret-invalid-token-987654321"
    monkeypatch.setenv(env_var, fake_secret)
    cfg = LP.build_provider_config(mode_arg)

    def err_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        return status_code, {"error": {"message": f"Invalid key {fake_secret}"}}, {}

    cli = LP.MultiProviderClient(cfg, transport=err_transport, retry_backoff_sec=0.0)
    with pytest.raises(LP.LLMInfraError) as exc_info:
        cli.execute(_make_req())

    err = exc_info.value
    msg = str(err)
    assert err.status_code == status_code
    assert err.fault_owner == LP.FAULT_GRADER
    assert err.fault_code == "grader_infra_error"
    assert err.run_status == LP.RUN_STATUS_UNMEASURED
    assert expected_provider in msg
    assert env_var in msg
    assert ".env" in msg
    assert expected_mode_line in msg
    assert fake_secret not in msg  # che khóa ngay cả khi upstream lặp lại


def test_doctor_prints_effective_provider_url_env_var_and_masks_key(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clear_provider_env(monkeypatch)
    secret_val = "AIza" + "SyDoctorSecretShouldNeverAppear99"
    monkeypatch.setenv("LLM_PROVIDER_MODE", "")
    monkeypatch.setenv("GEMINI_API_KEY", secret_val)
    monkeypatch.setenv("LLM_BASE_URL", LP.DEFAULT_BLUE_LLM_BASE_URL)

    rc = LP.main(["--doctor"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "gemini" in out.lower()
    assert LP.DEFAULT_GEMINI_DIRECT_BASE_URL in out
    assert "GEMINI_API_KEY" in out
    assert "******" in out
    assert secret_val not in out


# ============================================================================ 3. .env.example sạch và đúng cấu trúc
def test_env_example_clean_defaults_and_no_uncommented_base_url() -> None:
    raw = (REPO_DIR / ".env.example").read_text(encoding="utf-8")
    assert "R10" not in raw
    assert "https://escape-game-submit.pages.dev" in raw
    assert "LLM_PROVIDER_MODE=blue_llm" in raw
    assert "# LLM_PROVIDER_MODE=gemini" in raw
    assert "# GEMINI_API_KEY=" in raw
    assert "# LLM_PROVIDER_MODE=openrouter" in raw
    assert "# OPENROUTER_API_KEY=" in raw
    assert "# LLM_FALLBACK_PROVIDERS=gemini,openrouter" in raw
    assert "LLM_BASE_URL=" not in raw
    assert "harness/harness/" not in raw
    assert raw.count("thêm # vào dòng LLM_PROVIDER_MODE=blue_llm ở khối (1)") == 2
    assert "LOCAL_MODEL_ALIAS_JSON" in raw
    assert "ALLOW_UNLISTED_LOCAL_MODEL" in raw

    # Không có dòng LLM_BASE_URL= nào chưa comment
    active_lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert not any(ln.startswith("LLM_BASE_URL=") for ln in active_lines), active_lines


# ============================================================================ 4. Bổ sung hậu review (kiểm tra bổ sung)
@pytest.mark.parametrize(
    "env_key,env_val",
    [
        ("LAB27_GRADER", "1"),
        ("LAB27_GRADING_MODE", "official"),
        ("COACH_LLM_PROVIDER", "blue_llm"),
        ("COACH_LLM_FALLBACKS", "gemini,openrouter"),
        ("COACH_SECRET_SALT", "salt-for-oracle-parent"),
        ("COACH_ORACLE_URL", "http://127.0.0.1:9999"),
        ("COACH_ORACLE_TOKEN", "tok-123"),
        ("COACH_RUN_ID", "run-1"),
        ("LAB27_VAULT_DIR", "/dev/shm/lab27_vault"),
        ("LAB27_SECRETS_DIR", "/run/secrets"),
        ("TRIAL_KEY_FILE", "/run/secrets/trial.txt"),
        ("OFFICIAL_KEY_FILE", "/run/secrets/official.txt"),
        ("SCORE_KEY_FILE", "/run/secrets/score.txt"),
        ("LIVE_KEY_PATH", "/tmp/nonexistent-live-key.txt"),
    ],
)
def test_high1_grader_context_env_disables_auto_detect_and_enforces_decision_role(
    env_key: str,
    env_val: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv(env_key, env_val)
    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "SyGraderBackupGeminiKey987654321012")

    cfg = LP.build_provider_config()
    assert cfg.provider_name == "blue_llm"
    assert cfg.mode == "blue_llm"
    assert cfg.auto_detected is False
    assert cfg.is_grader is True

    # Chốt InvalidModelRoleError khi gọi decision_choice ở chế độ khác blue_llm trên máy chấm
    cfg_non_blue = LP.build_provider_config("gemini")
    assert cfg_non_blue.is_grader is True
    cli = LP.MultiProviderClient(
        cfg_non_blue,
        transport=lambda *_a: (_ for _ in ()).throw(AssertionError("Không được gọi mạng")),
        retry_backoff_sec=0.0,
    )
    with pytest.raises(InvalidModelRoleError):
        cli.decision_choice(prompt_text="p", choices={"A": "a", "B": "b"})


@pytest.mark.parametrize(
    "env_key,env_val",
    [
        ("BLUE_LLM_KEY_FILE", "/tmp/does-not-exist-blue.txt"),
        ("BLUE_LLM_API_KEY", ""),
        ("LLM_KEY_FILE", "/tmp/does-not-exist-llm.txt"),
        ("BLUE_LLM_BASE_URL", "https://custom-blue-llm.example/v1"),
    ],
)
def test_high1_instructor_key_env_and_explicit_provider_disable_auto_detect(
    env_key: str,
    env_val: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv(env_key, env_val)
    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "SyBackupGeminiKey98765432101234567")

    cfg = LP.build_provider_config()
    assert cfg.provider_name == "blue_llm"
    assert cfg.auto_detected is False

    # Truyền provider tường minh hoặc is_grader=True cũng tắt hoàn toàn tự nhận nguồn
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "SyBackupGeminiKey98765432101234567")
    assert LP.build_provider_config("blue_llm").provider_name == "blue_llm"
    assert LP.build_provider_config("blue_llm").auto_detected is False
    cfg_g = LP.build_provider_config(is_grader=True)
    assert cfg_g.provider_name == "blue_llm"
    assert cfg_g.is_grader is True
    assert cfg_g.auto_detected is False


def test_high1_grader_decision_failover_still_meters_per_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("COACH_SECRET_SALT", "oracle-parent-salt")
    monkeypatch.setenv("LLM_API_KEY", "grader-blue-key-12345")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "SyGraderFallbackKey9876543210123456")

    cfg = LP.build_provider_config(fallback_providers="gemini")
    assert cfg.provider_name == "blue_llm"
    assert cfg.is_grader is True
    assert [c.provider_name for c in cfg.fallbacks] == ["gemini_direct"]

    def tr(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        if "gemini-decisions" in url:
            return 503, {"error": "gateway down"}, {}
        return 200, {
            "choices": [{"message": {"content": '{"choice": "SLOT_1"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2500, "completion_tokens": 50},
        }, {}

    cli = LP.MultiProviderClient(cfg, transport=tr, retry_backoff_sec=0.0)
    res = cli.decision_choice(prompt_text="chọn", choices={"SLOT_1": "a", "SLOT_2": "b"}, images=[b"img"])
    per_call = next(m for m in load_catalog()["models"] if m["model_id"] == "gemini-decision-1")["pricing"]["usd_per_call"]
    assert res["choice"] == "SLOT_1"
    assert abs(res["cost_usd"] - per_call) < 1e-12


def test_med1_placeholder_matching_strict_full_patterns_and_accepts_real_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Khóa thật ngẫu nhiên chứa chuỗi con xxx / XxX / xxxx / your / yOuR / your_ KHÔNG bị từ chối
    real_keys = [
        "AIza" + "SyAbCdEfGhIjKlMnOpQrStUvWxXxZ987654",
        "AIza" + "SyAbCdEfGhIjKlMnOpQrStUvxxxxZ987654",
        "AIza" + "SyAbCdEfGhIjKlMnOyOuRStUvWxYz987654",
        "AIza" + "SyAbCdEfGhIjKlMnOyour_tUvWxYz987654",
        "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWxXxZyOuR1234567890abcdef",
        "sk-" + "or-v1-" + "a1b2c3d4" * 8,
    ]
    for k in real_keys:
        assert LP._is_placeholder_key(k) is False, f"Từ chối nhầm khóa thật: {k}"

    # Khóa thật chứa XxX & yOuR hoạt động bình thường qua resolve_provider_key_with_source và build_provider_config
    _clear_provider_env(monkeypatch)
    tricky_gem = "AIza" + "SyAbCdEfGhIjKlMnOyOuRStUvWxXx987654"
    monkeypatch.setenv("GEMINI_API_KEY", tricky_gem)
    assert LP.resolve_provider_key_with_source("gemini_direct") == (tricky_gem, "GEMINI_API_KEY")
    cfg = LP.build_provider_config("gemini")
    assert cfg.api_key == tricky_gem

    # Mẫu placeholder rõ ràng (toàn chuỗi / mẫu chuẩn) vẫn bị nhận diện đúng
    placeholders = [
        "",
        "   ",
        None,
        "sk-",
        "sk-...",
        "AIza...",
        "sk-or-v1-...",
        "...",
        "<khóa của bạn>",
        "sk-<your-key>",
        "{{API_KEY}}",
        "xxxx",
        "xxxxxxxx",
        "sk-xxxxxx",
        "sk-xxxxxx-dummy",
        "AIzaxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
        "your_api_key",
        "your_api_key_here",
        "YOUR-API-KEY",
        "điền khóa vào đây",
        "Điền khóa API",
        "placeholder",
        "replace_me",
        "changeme",
        "none",
        "null",
    ]
    for p in placeholders:
        assert LP._is_placeholder_key(p) is True, f"Bỏ lọt placeholder: {p!r}"


@pytest.mark.parametrize(
    "status_code,err_body,expected_exc",
    [
        (401, {"error": {"message": "Invalid key {SECRET}"}}, LP.LLMInfraError),
        (403, {"error": {"message": "Forbidden key {SECRET_LOW}"}}, LP.LLMInfraError),
        (400, {"error": {"message": "API_KEY_INVALID: {PAD}{SECRET}"}}, LP.LLMGraderParamError),
        (400, {"error": {"code": "context_length_exceeded", "message": "Prompt too long for {SECRET}"}}, LP.LLMSubmissionRequestError),
        (500, {"error": {"message": "Upstream failed echoing {SECRET}"}}, LP.LLMInfraError),
        (503, {"error": {"message": "Overloaded for {SECRET_LOW}"}}, LP.LLMInfraError),
        (418, {"error": {"message": "Teapot echoed {SECRET}"}}, LP.LLMInfraError),
    ],
)
def test_med2_redacts_secret_in_all_http_errors_signatures_and_ledger(
    status_code: int,
    err_body: dict[str, Any],
    expected_exc: type[Exception],
    tmp_path: Path,
) -> None:
    secret = "AIza" + "SyMixCaseSecretToken9876543210ABCDE"
    pad = "a" * 165  # đặt khóa cắt ngang ranh giới 180 ký tự của error_signature
    rendered_body = json.loads(
        json.dumps(err_body)
        .replace("{SECRET}", secret)
        .replace("{SECRET_LOW}", secret.lower())
        .replace("{PAD}", pad)
    )

    ledger = tmp_path / "ledger.jsonl"
    cfg = LP.ProviderConfig(
        mode="google_genai",
        base_url=LP.DEFAULT_GEMINI_DIRECT_BASE_URL,
        api_key=secret,
        local_aliases={},
        provider_name="gemini_direct",
    )
    cli = LP.MultiProviderClient(
        cfg,
        ledger_path=ledger,
        transport=lambda *_a: (status_code, rendered_body, {}),
        retry_backoff_sec=0.0,
        max_retries=1,
    )
    with pytest.raises(expected_exc) as exc_info:
        cli.execute(_make_req())

    err = exc_info.value
    assert isinstance(err, LP.LLMCallError)
    for field_text in (str(err), err.upstream_error_message, err.error_signature):
        assert secret not in field_text
        assert secret.lower() not in field_text.lower()
        assert "mixcasesecrettoken" not in field_text.lower()

    ledger_text = ledger.read_text(encoding="utf-8")
    assert secret not in ledger_text
    assert secret.lower() not in ledger_text.lower()


def test_med2_preflight_stage5_redacts_leaked_key_in_exception(tmp_path: Path) -> None:
    leaked_gem = "AIza" + "SyStage5LeakedGeminiSecretKey9876543210"
    leaked_or = "sk-" + "or-v1-stage5leakedopenroutersecretkey98765"

    def boom(_repo: Path) -> tuple[bool, str]:
        raise RuntimeError(f"HTTP 400 invalid key={leaked_gem} backup={leaked_or}")

    res = PF.check_stage5_cheap_model_ping(tmp_path, offline=False, ping_fn=boom)
    assert res["status"] == "FAIL"
    assert leaked_gem not in res["detail"]
    assert leaked_or not in res["detail"]
    assert "***" in res["detail"]


def test_med3_openai_compat_prefers_llm_api_key_and_never_uses_openrouter_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    or_secret = "sk-" + "or-v1-do-not-send-to-custom-host-999"

    # 1. Có cả LLM_API_KEY và OPENROUTER_API_KEY ở chế độ openai_compat → ưu tiên LLM_API_KEY
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER_MODE", "openai_compat")
    monkeypatch.setenv("LLM_BASE_URL", "https://my-local-vllm.example/v1")
    monkeypatch.setenv("LLM_API_KEY", "custom-server-key-123")
    monkeypatch.setenv("OPENROUTER_API_KEY", or_secret)
    cfg = LP.build_provider_config()
    assert cfg.mode == "openai_compat"
    assert cfg.base_url == "https://my-local-vllm.example/v1"
    assert cfg.api_key == "custom-server-key-123"
    assert cfg.api_key_source == "LLM_API_KEY"

    # 2. Không có LLM_API_KEY, chỉ có OPENROUTER_API_KEY → KHÔNG bốc OPENROUTER_API_KEY gửi tới host lạ
    monkeypatch.delenv("LLM_API_KEY")
    cfg_no_key = LP.build_provider_config()
    assert cfg_no_key.api_key == ""
    assert cfg_no_key.api_key_source == ""

    # 3. Khi đặt đúng LLM_PROVIDER_MODE=openrouter → vẫn lấy OPENROUTER_API_KEY trước LLM_API_KEY
    monkeypatch.setenv("LLM_PROVIDER_MODE", "openrouter")
    monkeypatch.setenv("LLM_API_KEY", "custom-server-key-123")
    cfg_or = LP.build_provider_config()
    assert cfg_or.provider_name == "openrouter"
    assert cfg_or.api_key == or_secret
    assert cfg_or.api_key_source == "OPENROUTER_API_KEY"


def test_med4_blocks_sk_or_prefix_blue_mode_base_urls_and_doctor_warning(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 1. Runtime chặn cả tiền tố sk-or- (không chỉ sk-or-v1-) và cả khi mode == blue_llm dù base_url là host khác
    calls: list[str] = []

    def spy_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        calls.append(url)
        raise AssertionError("Không được gửi request mạng!")

    for bad_cfg in (
        LP.ProviderConfig(mode="blue_llm", base_url=LP.DEFAULT_BLUE_LLM_BASE_URL, api_key="sk-" + "or-shortkey999", local_aliases={}),
        LP.ProviderConfig(mode="blue_llm", base_url="https://custom-gateway.example/v1", api_key="AIza" + "SyCustomGwBlockedKey987654321012345", local_aliases={}),
        LP.ProviderConfig(mode="blue_llm", base_url="https://custom-gateway.example/v1", api_key="sk-" + "or-customgwblocked999", local_aliases={}),
    ):
        cli = LP.MultiProviderClient(bad_cfg, transport=spy_transport, retry_backoff_sec=0.0)
        with pytest.raises(LP.LLMInfraError):
            cli.execute(_make_req())
    assert calls == []

    # 2. Lọc bỏ GEMINI_BASE_URL / OPENROUTER_BASE_URL nếu trỏ về blue-llm (cả build_provider_config & build_single_provider)
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "SyValidGeminiKey9876543210123456789")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-" + "or-validopenrouter9876543210")
    monkeypatch.setenv("GEMINI_BASE_URL", LP.DEFAULT_BLUE_LLM_BASE_URL)
    monkeypatch.setenv("OPENROUTER_BASE_URL", LP.DEFAULT_BLUE_LLM_BASE_URL)
    assert LP.build_provider_config("gemini").base_url == LP.DEFAULT_GEMINI_DIRECT_BASE_URL
    assert LP.build_provider_config("openrouter").base_url == LP.DEFAULT_OPENROUTER_BASE_URL
    assert LP.build_single_provider("gemini_direct", is_grader=False).base_url == LP.DEFAULT_GEMINI_DIRECT_BASE_URL
    assert LP.build_single_provider("openrouter", is_grader=False).base_url == LP.DEFAULT_OPENROUTER_BASE_URL

    # 3. resolve_provider_key_with_source("blue_llm") bỏ qua cả sk-or-
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_API_KEY", "sk-" + "or-shortprefix999")
    assert LP.resolve_provider_key_with_source("blue_llm") == ("", "")

    # 4. --doctor báo cảnh báo đỏ & trả mã thoát 1 khi dán nhầm AIza.../sk-or-... vào LLM_API_KEY ở chế độ blue_llm
    for pasted_key, expected_mode in (
        ("AIza" + "SyPastedIntoLlmApiKey98765432101234", "LLM_PROVIDER_MODE=gemini"),
        ("sk-" + "or-pastedintollmapikey9876543210", "LLM_PROVIDER_MODE=openrouter"),
    ):
        _clear_provider_env(monkeypatch)
        monkeypatch.setenv("LLM_PROVIDER_MODE", "blue_llm")
        monkeypatch.setenv("LLM_API_KEY", pasted_key)
        rc = LP.main(["--doctor"])
        out = capsys.readouterr().out
        assert rc == 1
        assert "ĐÃ CẤU HÌNH" not in out
        assert "CẢNH BÁO" in out
        assert expected_mode in out
        assert pasted_key not in out


@pytest.mark.skipif(not HAS_GIT, reason="Máy không có lệnh git")
def test_low1_stage2_ignores_inherited_git_hook_env_vars(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _git_env_clean(monkeypatch)
    fake_sk = "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWxYz987654"

    # repo_tracked: .env bị git track
    repo_tracked = tmp_path / "repo_tracked"
    _init_git_repo(repo_tracked)
    (repo_tracked / ".env").write_text(f"LLM_API_KEY={fake_sk}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_tracked), "add", "-f", ".env"], check=True, timeout=10)

    # repo_clean: .env không track và nằm trong .gitignore
    repo_clean = tmp_path / "repo_clean"
    _init_git_repo(repo_clean)
    (repo_clean / ".env").write_text(f"LLM_API_KEY={fake_sk}\n", encoding="utf-8")

    # 1. GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE trỏ repo_tracked → kiểm repo_clean vẫn PASS
    monkeypatch.setenv("GIT_DIR", str(repo_tracked / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo_tracked))
    monkeypatch.setenv("GIT_INDEX_FILE", str(repo_tracked / ".git" / "index"))
    res_clean = PF.check_stage2_api_keys(repo_clean)
    assert res_clean["status"] == "PASS", res_clean

    # 2. GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE trỏ repo_clean → kiểm repo_tracked vẫn phải FAIL
    monkeypatch.setenv("GIT_DIR", str(repo_clean / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo_clean))
    monkeypatch.setenv("GIT_INDEX_FILE", str(repo_clean / ".git" / "index"))
    res_tracked = PF.check_stage2_api_keys(repo_tracked)
    assert res_tracked["status"] == "FAIL", res_tracked
    assert ".env" in res_tracked["detail"]


def test_load_dotenv_once_last_line_wins_and_real_env_takes_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    # Đăng ký khôi phục các biến có thể được load_dotenv_once() ghi vào os.environ
    for k in ("LLM_PROVIDER_MODE", "LLM_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(k, "")
        monkeypatch.delenv(k, raising=False)

    # Biến môi trường thật đặt sẵn phải luôn ưu tiên hơn mọi dòng trong .env
    real_gem_key = "AIza" + "SyRealProcessEnvGeminiKey98765432101"
    monkeypatch.setenv("GEMINI_API_KEY", real_gem_key)

    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "\n".join(
            [
                "LLM_PROVIDER_MODE=blue_llm",
                "LLM_API_KEY=class-key-from-block1",
                "LLM_PROVIDER_MODE=gemini",
                "GEMINI_API_KEY=" + "AI" + "zaSyFromDotenvShouldNotOverride9999",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    LP.load_dotenv_once(dotenv_file)

    assert LP.os.environ["LLM_PROVIDER_MODE"] == "gemini"
    assert LP.os.environ["LLM_API_KEY"] == "class-key-from-block1"
    assert LP.os.environ["GEMINI_API_KEY"] == real_gem_key

    cfg = LP.build_provider_config()
    assert cfg.provider_name == "gemini_direct"
    assert cfg.mode == "google_genai"
    assert cfg.api_key == real_gem_key
    assert cfg.api_key_source == "GEMINI_API_KEY"
