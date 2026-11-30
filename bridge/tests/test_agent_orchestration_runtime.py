import importlib
import importlib.util
import json
import sys
from pathlib import Path


SERVER_PATH = Path(__file__).resolve().parents[1] / "server.py"
LLM_AGENT_ROOT = Path(__file__).resolve().parents[2] / "agent"


def load_server_module():
    spec = importlib.util.spec_from_file_location("mingli_server_agent_orchestration", SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_llm_agent_module():
    root = str(LLM_AGENT_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    return importlib.import_module("fortune_agents.llm_agent")


def test_group_usage_rotates_at_model_threshold(tmp_path):
    server = load_server_module()
    runtime = server.AgentOrchestrationRuntime(tmp_path, Path(__file__).resolve().parents[2] / "agent")
    runtime.thresholds["gpt-5.6-terra"] = 10

    event = runtime.record_group_usage("workgroup_a", token_units=11, model_key="gpt-5.6-terra")
    state = json.loads((tmp_path / "agent-orchestration-state.json").read_text(encoding="utf-8"))
    events = [
        json.loads(line)
        for line in (tmp_path / "agent-orchestration-events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert event["handoff"] is True
    assert state["groups"]["workgroup_a"]["shift"] == 2
    assert state["groups"]["workgroup_a"]["current_tokens"] == 0
    assert any(item["event"] == "threshold_handoff" for item in events)


def test_master_persona_strong_mode_for_objective_style_request(tmp_path):
    server = load_server_module()
    runtime = server.AgentOrchestrationRuntime(tmp_path, Path(__file__).resolve().parents[2] / "agent")
    ctx = server.UserContext("001", "user:primary", tmp_path / "users" / "001", tmp_path / "journal.json")

    persona = runtime.select_master_persona(ctx, "我想要你客观讲话，别拍马屁，直接给判断")

    assert persona["mode"] == "strong"
    assert persona["name"] == "王阳明"
    assert persona["confirmed_pool"] == ["庄子", "佛学", "王阳明"]
    assert "减少附和" in persona["directive"]


def test_explicit_backend_feedback_is_detected_without_silence_inference(tmp_path):
    server = load_server_module()
    runtime = server.AgentOrchestrationRuntime(tmp_path, Path(__file__).resolve().parents[2] / "agent")

    detected = runtime.detect_explicit_feedback("这部分后端优化不用落文件，直接设计并改动文件")

    assert detected is not None
    assert detected["event_type"] == "correction"
    assert detected["pattern_key"] == "bridge.direct_code_change_over_documentation"
    assert runtime.detect_explicit_feedback("继续") is None


def test_daily_maintenance_due_only_after_0230_and_once_per_day(tmp_path):
    server = load_server_module()
    runtime = server.AgentOrchestrationRuntime(tmp_path, Path(__file__).resolve().parents[2] / "agent")

    early = server.datetime(2026, 5, 26, 2, 29)
    due = server.datetime(2026, 5, 26, 2, 30)

    assert runtime.daily_maintenance_due(early) is False
    assert runtime.daily_maintenance_due(due) is True
    runtime.mark_daily_maintenance("2026-05-26", {"ok": True})
    assert runtime.daily_maintenance_due(due) is False


def test_chat_mode_command_enables_sticky_reading_and_can_clear(tmp_path):
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    backend._session_modes = {}
    backend._session_modes_lock = server.threading.Lock()
    ctx = server.UserContext("001", "user:primary", tmp_path / "users" / "001", tmp_path / "journal.json")

    opened = backend.resolve_chat_session_mode(ctx, "开启算命模式", session_id="browser-session")
    followup = backend.resolve_chat_session_mode(ctx, "事业呢", session_id="browser-session")
    cleared = backend.resolve_chat_session_mode(ctx, "切回普通聊天", session_id="browser-session")
    after_clear = backend.resolve_chat_session_mode(ctx, "事业呢", session_id="browser-session")

    assert opened["force_mode"] == "reading"
    assert opened["session_mode"]["sticky"] is True
    assert followup["force_mode"] == "reading"
    assert followup["session_mode"]["mode"] == "reading"
    assert cleared["force_mode"] == "chat"
    assert cleared["session_mode"]["mode"] == "chat"
    assert after_clear["force_mode"] == ""
    assert after_clear["session_mode"]["mode"] == "auto"


def test_fortune_composer_mode_forces_reading_without_keyword(tmp_path):
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    backend._session_modes = {}
    backend._session_modes_lock = server.threading.Lock()
    ctx = server.UserContext("001", "user:primary", tmp_path / "users" / "001", tmp_path / "journal.json")

    resolved = backend.resolve_chat_session_mode(
        ctx,
        "今年事业怎么走",
        session_id="browser-session",
        composer_mode="fortune",
    )
    chat_resolved = backend.resolve_chat_session_mode(
        ctx,
        "随便聊聊",
        session_id="browser-session",
        composer_mode="chat",
    )

    assert resolved["force_mode"] == "reading"
    assert resolved["session_mode"]["source"] == "ui_mode"
    assert chat_resolved["force_mode"] == ""
    assert chat_resolved["session_mode"]["mode"] == "auto"


def test_breakthrough_mode_normalization_accepts_only_blindspot():
    server = load_server_module()

    assert server.normalize_breakthrough_mode(None) == ""
    assert server.normalize_breakthrough_mode("") == ""
    assert server.normalize_breakthrough_mode("unknown") == ""
    assert server.normalize_breakthrough_mode("blindspot") == "blindspot"
    assert server.normalize_breakthrough_mode("blind-spot") == "blindspot"
    assert server.normalize_breakthrough_mode("socratic") == "blindspot"


def test_all_accounts_share_the_same_default_chat_model_policy(tmp_path, monkeypatch):
    monkeypatch.setenv("MINGLI_DEFAULT_CHAT_MODEL_CHOICE", "gpt-5.6-terra")
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)

    for user_id in ("001", "002", "003", "010"):
        ctx = server.UserContext(user_id, f"user:{user_id}", tmp_path / "users" / user_id, tmp_path / "journal.json")
        policy = backend._chat_model_policy(ctx)
        payload = {"llm": {"used": "codex-local", "provider": "codex-local", "model": "gpt-5.6-terra"}}
        backend._annotate_llm_model_policy(payload, policy)

        assert policy["policy_id"] == "user_selected_gpt56_terra"
        assert policy["model_choice"] == server.DEFAULT_CHAT_MODEL_CHOICE
        assert policy["response_model"] == "gpt-5.6-terra"
        assert policy["reasoning_effort"] == "high"
        assert payload["llm"]["model_choice"] == server.DEFAULT_CHAT_MODEL_CHOICE


def test_user_selected_model_choice_overrides_account_default(tmp_path, monkeypatch):
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    ctx = server.UserContext("001", "user:primary", tmp_path / "users" / "001", tmp_path / "journal.json")

    gpt_policy = backend._chat_model_policy(ctx, model_choice="gpt-5.6-terra")
    gpt_env = backend._account_llm_environment(ctx, gpt_policy)

    assert gpt_policy["policy_id"] == "user_selected_gpt56_terra"
    assert gpt_policy["provider"] == "codex-local"
    assert gpt_policy["model_choice"] == "gpt-5.6-terra"
    assert gpt_policy["response_model"] == "gpt-5.6-terra"
    assert gpt_policy["reasoning_effort"] == "high"
    assert gpt_env["DESTINY_LLM_PROVIDER"] == "codex-local"
    assert gpt_env["DESTINY_CHAT_LLM_TIMEOUT"] == "900"
    assert gpt_env["DESTINY_READING_LLM_TIMEOUT"] == "900"
    assert gpt_env["DESTINY_CODEX_MODEL"] == "gpt-5.6-terra"
    assert gpt_env["DESTINY_CODEX_FALLBACK_MODEL"] == "gpt-5.6-terra"
    assert gpt_env["DESTINY_CODEX_CHAT_REASONING_EFFORT"] == "high"
    assert gpt_env["DESTINY_CODEX_READING_REASONING_EFFORT"] == "high"
    assert backend._normalize_chat_model_choice("gpt-5.5") == "gpt-5.6-terra"

    sol_policy = backend._chat_model_policy(
        ctx,
        model_choice="gpt-5.6-sol",
        reasoning_effort="xhigh",
    )
    sol_env = backend._account_llm_environment(ctx, sol_policy)

    assert sol_policy["policy_id"] == "user_selected_gpt56_sol"
    assert sol_policy["response_model"] == "gpt-5.6-sol"
    assert sol_policy["reasoning_effort"] == "xhigh"
    assert sol_env["DESTINY_CODEX_MODEL"] == "gpt-5.6-sol"
    assert sol_env["DESTINY_CODEX_FALLBACK_MODEL"] == "gpt-5.6-sol"
    assert sol_env["DESTINY_CODEX_CHAT_REASONING_EFFORT"] == "xhigh"
    assert sol_env["DESTINY_CODEX_READING_REASONING_EFFORT"] == "xhigh"
    assert backend._normalize_chat_model_choice("gpt-5.6") == "gpt-5.6-sol"
    assert backend._normalize_chat_reasoning_effort("XHIGH") == "xhigh"
    assert backend._normalize_chat_reasoning_effort("invalid") == "high"

    secondary_ctx = server.UserContext("003", "user:003", tmp_path / "users" / "003", tmp_path / "journal.json")
    secondary_sol_policy = backend._chat_model_policy(
        secondary_ctx,
        model_choice="gpt-5.6-sol",
        reasoning_effort="xhigh",
    )
    secondary_sol_env = backend._account_llm_environment(secondary_ctx, secondary_sol_policy)
    assert secondary_sol_env["DESTINY_CODEX_CHAT_REASONING_EFFORT"] == "low"
    assert secondary_sol_env["DESTINY_CODEX_READING_REASONING_EFFORT"] == "medium"

    monkeypatch.setenv("MINGLI_DEEPSEEK_BASE_URL", "https://deepseek.example/v1/")
    monkeypatch.setenv("MINGLI_DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("MINGLI_DEEPSEEK_OPENAI_MODEL", "deepseek-v4-pro")
    deepseek_policy = backend._chat_model_policy(ctx, model_choice="deepseek-v4-pro")
    deepseek_env = backend._account_llm_environment(ctx, deepseek_policy)

    assert deepseek_policy["policy_id"] == "user_selected_deepseek_v4_pro"
    assert deepseek_policy["provider"] == "codewhale-deepseek"
    assert deepseek_policy["model_choice"] == "deepseek-v4-pro"
    assert deepseek_policy["response_model"] == "deepseek-v4-pro"
    assert deepseek_policy["supervision"]["enabled"] is False
    assert deepseek_env["DESTINY_LLM_PROVIDER"] == "codewhale-deepseek"
    assert deepseek_env["DESTINY_CHAT_LLM_TIMEOUT"] == "420"
    assert deepseek_env["DESTINY_READING_LLM_TIMEOUT"] == "600"
    assert deepseek_env["DESTINY_CODEWHALE_DEEPSEEK_SCRIPT"]
    assert deepseek_env["DESTINY_CODEWHALE_DEEPSEEK_WORKSPACE"].endswith(str(Path("users") / "001"))
    assert deepseek_env["DESTINY_CODEWHALE_DEEPSEEK_MODEL"] == "deepseek-v4-pro"
    assert deepseek_env["OPENAI_MODEL"] == "deepseek-v4-pro"


def test_non_primary_account_llm_environment_is_partitioned(tmp_path):
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    ctx = server.UserContext("003", "user:003", tmp_path / "users" / "003", tmp_path / "journal.json")
    policy = backend._chat_model_policy(ctx)

    env = backend._account_llm_environment(ctx, policy)

    assert env["DESTINY_CODEX_WORKDIR"].endswith(str(Path("users") / "003" / "codex-workdir"))
    assert env["DESTINY_CODEX_ADD_DIRS"].endswith(str(Path("users") / "003"))
    assert env["DESTINY_CODEX_EPHEMERAL"] == "true"
    assert env["DESTINY_CHAT_LLM_TIMEOUT"] == "900"
    assert env["DESTINY_READING_LLM_TIMEOUT"] == "900"
    assert env["MINGLI_ACCOUNT_PARTITION"] == "003"
    assert env["MINGLI_ACCOUNT_SUBJECT_ID"] == "user:003"


def test_non_primary_account_can_route_to_codewhale_deepseek_provider(tmp_path, monkeypatch):
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    ctx = server.UserContext("003", "user:003", tmp_path / "users" / "003", tmp_path / "journal.json")
    policy = backend._chat_model_policy(ctx, model_choice="deepseek-v4-pro")

    monkeypatch.setenv("MINGLI_DEEPSEEK_BASE_URL", "https://deepseek.example/v1/")
    monkeypatch.setenv("MINGLI_DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("MINGLI_DEEPSEEK_OPENAI_MODEL", "deepseek-v4-pro")
    env = backend._account_llm_environment(ctx, policy)

    assert env["DESTINY_LLM_PROVIDER"] == "codewhale-deepseek"
    assert env["DESTINY_CHAT_LLM_TIMEOUT"] == "420"
    assert env["DESTINY_CODEWHALE_DEEPSEEK_SCRIPT"]
    assert env["DESTINY_CODEWHALE_DEEPSEEK_WORKSPACE"].endswith(str(Path("users") / "003"))
    assert env["DESTINY_CODEWHALE_DEEPSEEK_MODEL"] == "deepseek-v4-pro"
    assert env["MINGLI_ACCOUNT_PARTITION"] == "003"


def test_non_primary_account_uses_partitioned_codewhale_workspace(tmp_path, monkeypatch):
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    ctx = server.UserContext("003", "user:003", tmp_path / "users" / "003", tmp_path / "journal.json")
    policy = backend._chat_model_policy(ctx, model_choice="deepseek-v4-pro")
    env_path = tmp_path / "deepseek.env"
    config_path = tmp_path / "config.toml"
    env_path.write_text("DEEPSEEK_API_KEY=test-key-from-codewhale\n", encoding="utf-8")
    config_path.write_text('base_url = "https://api.deepseek.test/beta"\n', encoding="utf-8")

    monkeypatch.delenv("MINGLI_DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("MINGLI_DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.setenv("MINGLI_DEEPSEEK_AGENT_ENV_PATH", str(env_path))
    monkeypatch.setenv("MINGLI_DEEPSEEK_CODEWHALE_CONFIG", str(config_path))

    env = backend._account_llm_environment(ctx, policy)

    assert env["DESTINY_LLM_PROVIDER"] == "codewhale-deepseek"
    assert env["DESTINY_CODEWHALE_DEEPSEEK_WORKSPACE"].endswith(str(Path("users") / "003"))
    assert env["DESTINY_CODEWHALE_DEEPSEEK_MODEL"] == "deepseek-v4-pro"


def test_user_status_reports_same_default_model_choice_for_all_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("MINGLI_DEFAULT_CHAT_MODEL_CHOICE", "gpt-5.6-terra")
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    backend.mock = False
    backend.project_root = tmp_path

    monkeypatch.setenv("DESTINY_CODEX_MODEL", "gpt-5.6-terra")
    monkeypatch.delenv("MINGLI_DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("MINGLI_DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.delenv("MINGLI_DEEPSEEK_OPENAI_MODEL", raising=False)

    primary = server.UserContext("001", "user:primary", tmp_path / "users" / "001", tmp_path / "journal.json")
    secondary = server.UserContext("003", "user:003", tmp_path / "users" / "003", tmp_path / "journal.json")
    primary_status = backend.user_status(primary)
    secondary_status = backend.user_status(secondary)

    assert primary_status["default_model_choice"] == server.DEFAULT_CHAT_MODEL_CHOICE
    assert secondary_status["default_model_choice"] == server.DEFAULT_CHAT_MODEL_CHOICE
    assert primary_status["model_choices"] == secondary_status["model_choices"]
    assert [item["id"] for item in primary_status["model_choices"]] == [
        "gpt-5.6-terra",
        "gpt-5.6-sol",
        "gpt-6-astra",
        "gpt-6.1-sol",
        "deepseek-v4-pro",
    ]
    assert [item["id"] for item in primary_status["reasoning_efforts"]] == ["low", "medium", "high", "xhigh", "max", "ultra"]
    assert primary_status["default_reasoning_effort"] == "high"
    assert primary_status["provider"] == secondary_status["provider"] == "codex-local"
    assert primary_status["model"] == secondary_status["model"] == "gpt-5.6-terra"


def test_llm_answerer_refreshes_chat_timeout_before_codex_call(monkeypatch):
    llm_agent = load_llm_agent_module()
    monkeypatch.setenv("DESTINY_LLM_PROVIDER", "codex-local")
    monkeypatch.setenv("DESTINY_CHAT_LLM_TIMEOUT", "420")
    answerer = llm_agent.LLMAnswerer(settings=None)
    captured = {}

    monkeypatch.setenv("DESTINY_CHAT_LLM_TIMEOUT", "30")
    monkeypatch.setattr(answerer, "_codex_nested_state", lambda provider: {"codex_nested_blocked": False})

    def fake_codex_call(**kwargs):
        captured["timeout"] = kwargs.get("timeout")
        return "ok"

    monkeypatch.setattr(answerer, "_call_codex_local", fake_codex_call)

    text, meta = answerer.generate("plain question", [], model_override="deepseek-v4-pro")

    assert text == "ok"
    assert meta["model"] == "deepseek-v4-pro"
    assert captured["timeout"] == 30


def test_llm_answerer_openai_provider_uses_model_override_and_chat_timeout(monkeypatch):
    llm_agent = load_llm_agent_module()
    monkeypatch.setenv("DESTINY_LLM_PROVIDER", "openai")
    monkeypatch.setenv("DESTINY_CHAT_LLM_TIMEOUT", "420")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    answerer = llm_agent.LLMAnswerer(settings=None)
    captured = {}

    monkeypatch.setenv("DESTINY_CHAT_LLM_TIMEOUT", "30")

    def fake_openai_call(**kwargs):
        captured["model_override"] = kwargs.get("model_override")
        captured["timeout"] = kwargs.get("timeout")
        return "ok"

    monkeypatch.setattr(answerer, "_call_openai", fake_openai_call)

    text, meta = answerer.generate("plain question", [], model_override="deepseek-v4-pro")

    assert text == "ok"
    assert meta["provider"] == "openai"
    assert meta["model"] == "deepseek-v4-pro"
    assert meta["model_override"] == "deepseek-v4-pro"
    assert captured == {"model_override": "deepseek-v4-pro", "timeout": 30}


def test_llm_answerer_codewhale_provider_uses_model_override_and_chat_timeout(monkeypatch, tmp_path):
    llm_agent = load_llm_agent_module()
    worker = tmp_path / "worker-exec.ps1"
    worker.write_text("param()\n", encoding="utf-8")
    monkeypatch.setenv("DESTINY_LLM_PROVIDER", "codewhale-deepseek")
    monkeypatch.setenv("DESTINY_CHAT_LLM_TIMEOUT", "420")
    monkeypatch.setenv("DESTINY_CODEWHALE_DEEPSEEK_SCRIPT", str(worker))
    monkeypatch.setenv("DESTINY_CODEWHALE_DEEPSEEK_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setenv("DESTINY_CODEWHALE_DEEPSEEK_MODEL", "deepseek-v4-pro")
    answerer = llm_agent.LLMAnswerer(settings=None)
    captured = {}

    monkeypatch.setenv("DESTINY_CHAT_LLM_TIMEOUT", "30")

    def fake_codewhale_call(**kwargs):
        captured["model"] = kwargs.get("model")
        captured["timeout"] = kwargs.get("timeout")
        return "ok"

    monkeypatch.setattr(answerer, "_call_codewhale_deepseek", fake_codewhale_call)

    text, meta = answerer.generate("plain question", [], model_override="deepseek-v4-pro")

    assert text == "ok"
    assert meta["used"] == "codewhale-deepseek"
    assert meta["provider"] == "codewhale-deepseek"
    assert meta["model"] == "deepseek-v4-pro"
    assert meta["model_override"] == "deepseek-v4-pro"
    assert captured == {"model": "deepseek-v4-pro", "timeout": 30}


def test_llm_answerer_runtime_overrides_reset_after_account_env(tmp_path, monkeypatch):
    llm_agent = load_llm_agent_module()
    default_workdir = tmp_path / "default-workdir"
    account_workdir = tmp_path / "users" / "003" / "codex-workdir"
    monkeypatch.setenv("DESTINY_LLM_PROVIDER", "codex-local")
    monkeypatch.setenv("DESTINY_CHAT_LLM_TIMEOUT", "420")
    monkeypatch.setenv("DESTINY_CODEX_WORKDIR", str(default_workdir))
    answerer = llm_agent.LLMAnswerer(settings=None)

    monkeypatch.setenv("DESTINY_LLM_PROVIDER", "openai")
    monkeypatch.setenv("DESTINY_CHAT_LLM_TIMEOUT", "30")
    monkeypatch.setenv("DESTINY_CODEX_WORKDIR", str(account_workdir))
    answerer._refresh_runtime_overrides()

    assert answerer.provider == "openai"
    assert answerer.chat_timeout == 30
    assert answerer.codex_workdir == account_workdir

    monkeypatch.delenv("DESTINY_LLM_PROVIDER")
    monkeypatch.delenv("DESTINY_CHAT_LLM_TIMEOUT")
    monkeypatch.delenv("DESTINY_CODEX_WORKDIR")
    answerer._refresh_runtime_overrides()

    assert answerer.provider == "codex-local"
    assert answerer.chat_timeout == 420
    assert answerer.codex_workdir == default_workdir


def test_quality_supervision_events_are_written_to_account_partition(tmp_path):
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    backend._supervision_lock = server.threading.Lock()
    ctx = server.UserContext("003", "user:003", tmp_path / "users" / "003", tmp_path / "journal.json")

    backend._append_supervision_event({"event": "quality_supervision_queued", "question_preview": "secret"}, ctx=ctx)

    account_path = tmp_path / "users" / "003" / "runtime" / "quality-supervision-events.jsonl"
    assert account_path.exists()
    assert json.loads(account_path.read_text(encoding="utf-8").strip())["event"] == "quality_supervision_queued"


def test_daily_gpt_log_review_prompt_omits_account_text_previews(tmp_path):
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)

    prompt = backend._build_daily_gpt_log_review_prompt(
        {"ok": True, "started_at": "a", "finished_at": "b", "user_count": 1},
        {
            "003": [
                {
                    "event": "quality_supervision_queued",
                    "event_id": "evt",
                    "user_id": "003",
                    "subject_id": "user:003",
                    "response_model": "deepseek-v4-pro",
                    "supervision_model": "deepseek-v4-pro",
                    "question_preview": "以后叫我千里，隐私内容",
                    "reply_preview": "含隐私的回复",
                }
            ]
        },
    )

    assert "quality_supervision_queued" in prompt
    assert "以后叫我千里" not in prompt
    assert "含隐私的回复" not in prompt


def test_preferred_name_is_extracted_and_persisted_per_account(tmp_path, monkeypatch):
    server = load_server_module()
    data_root = tmp_path / "data"
    monkeypatch.setattr(server, "DATA_ROOT", data_root)
    monkeypatch.setattr(server, "JOURNAL_PATH", data_root / "journal.json")
    ctx = server.UserContext("003", "user:003", data_root / "users" / "003", data_root / "users" / "003" / "journal.json")

    update = server.update_user_preferred_name_from_message(ctx, "以后叫我千里")

    assert update == {"preferred_name": "千里", "display_name": "千里", "changed": True}
    assert server.user_display_name("003") == "千里"

    server.ensure_user_memory_profile("003")
    profile = json.loads((data_root / "users" / "003" / "profile.json").read_text(encoding="utf-8"))
    assert profile["preferred_name"] == "千里"
    assert profile["display_name"] == "千里"


def test_chat_completion_records_deepseek_response_and_deepseek_inspection(tmp_path):
    server = load_server_module()
    runtime = server.AgentOrchestrationRuntime(tmp_path, Path(__file__).resolve().parents[2] / "agent")
    backend = server.MingliBackend.__new__(server.MingliBackend)
    ctx = server.UserContext("003", "user:003", tmp_path / "users" / "003", tmp_path / "journal.json")
    payload = {
        "reply": "ok",
        "llm": {
            "used": "codex-local",
            "provider": "codex-local",
            "model": "deepseek-v4-pro",
            "model_override": "deepseek-v4-pro",
            "supervision": {
                "enabled": True,
                "model": "deepseek-v4-pro",
                "mode": "async_post_chat_deepseek_quality_review",
                "blocking": False,
            },
        },
    }

    result = runtime.record_chat_completion(
        backend,
        ctx,
        question="plain question",
        payload=payload,
        master_persona={"id": "zhuangzi", "name": "z", "mode": "warm"},
    )

    events = [
        json.loads(line)
        for line in (tmp_path / "agent-orchestration-events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    chat_event = next(item for item in events if item["event"] == "chat_completion")
    inspection_event = next(item for item in events if item["event"] == "post_chat_inspection")

    assert result["groups"]["workgroup_a"]["model_key"] == "deepseek-v4-pro"
    assert result["groups"]["inspection"]["model_key"] == "deepseek-v4-pro"
    assert chat_event["model_key"] == "deepseek-v4-pro"
    assert inspection_event["model_key"] == "deepseek-v4-pro"
    assert inspection_event["metadata"]["response_model_key"] == "deepseek-v4-pro"
