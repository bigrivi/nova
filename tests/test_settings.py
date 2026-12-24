import json
import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import pytest

from nova.db import database as db_module
from nova.db.sqlite.repository import SqliteRepository
from nova.settings import Settings, configure_logging, get_settings, reload_settings


def _write_config(home: Path, payload: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def test_settings_transcription_defaults_to_disabled_groq(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "nova-tx-default"))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    settings = Settings.load_config()

    assert settings.transcription.provider == "groq"
    assert settings.transcription.api_key == ""
    assert settings.transcription.enabled is False
    assert settings.transcription.base_url == "https://api.groq.com/openai/v1"
    assert settings.transcription.model == "whisper-large-v3-turbo"
    assert settings.transcription.language == "zh"


def test_settings_transcription_from_config(monkeypatch, tmp_path):
    home = tmp_path / "nova-tx-config"
    _write_config(
        home,
        {
            "providers": {},
            "transcription": {
                "api_key": "gsk-test",
                "model": "whisper-large-v3",
                "language": "en",
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    settings = Settings.load_config()

    assert settings.transcription.enabled is True
    assert settings.transcription.api_key == "gsk-test"
    assert settings.transcription.provider == "groq"
    assert settings.transcription.base_url == "https://api.groq.com/openai/v1"
    assert settings.transcription.model == "whisper-large-v3"
    assert settings.transcription.language == "en"


def test_settings_transcription_env_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "nova-tx-env"))
    monkeypatch.setenv("GROQ_API_KEY", "gsk-env")
    settings = Settings.load_config()

    assert settings.transcription.enabled is True
    assert settings.transcription.api_key == "gsk-env"


def test_settings_transcription_invalid_block_raises(monkeypatch, tmp_path):
    home = tmp_path / "nova-tx-bad"
    _write_config(home, {"providers": {}, "transcription": ["groq"]})
    monkeypatch.setenv("NOVA_HOME", str(home))
    with pytest.raises(ValueError, match="transcription"):
        Settings.load_config()


def test_settings_defaults_create_config_file(monkeypatch, tmp_path):
    home = tmp_path / "nova-default-home"
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()

    assert settings.log_level == "INFO"
    assert settings.config_path == home / "config.json"
    assert settings.config_path.is_file()

    payload = json.loads(settings.config_path.read_text(encoding="utf-8"))
    assert "providers" in payload


def test_app_settings_from_config_file(monkeypatch, tmp_path):
    home = tmp_path / "nova-home"
    _write_config(
        home,
        {
            "model": "gpt-test",
            "model_provider": "wbz",
            "server": {
                "host": "0.0.0.0",
                "port": 9001,
                "log_level": "debug",
                "auth_user": "nova",
                "auth_password": "s3cret",
            },
            "providers": {
                "wbz": {
                    "type": "openai-compatible",
                    "name": "wbz",
                    "options": {
                        "base_url": "http://openai.local/v1",
                        "api_key": "secret",
                    },
                    "models": {
                        "gpt-test": {
                            "name": "gpt-test",
                            "tools": True,
                        }
                    },
                },
                "ollama": {
                    "type": "ollama",
                    "name": "Ollama (local)",
                    "options": {
                        "base_url": "http://ollama.local",
                    },
                    "models": {
                        "gemma4:26b": {
                            "name": "gemma4:26b",
                            "tools": True,
                        }
                    },
                },
                "openai": {
                    "type": "openai-compatible",
                    "name": "OpenAI Compatible",
                    "options": {
                        "base_url": "http://openai.cached/v1",
                        "api_key": "cached-key",
                    },
                    "models": {
                        "gpt-5.4": {
                            "name": "gpt-5.4",
                            "tools": True,
                        }
                    },
                },
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()

    assert settings.home == home
    assert settings.host == "0.0.0.0"
    assert settings.port == 9001
    assert settings.log_level == "DEBUG"
    assert settings.auth_user == "nova"
    assert settings.auth_password == "s3cret"
    assert settings.workspace_dir == home / "workspace"
    assert settings.logs_dir == home / "logs"
    assert settings.database_path == home / "nova.db"
    assert settings.skills_dir == home / "skills"
    assert settings.home.is_dir()
    assert settings.workspace_dir.is_dir()
    assert settings.logs_dir.is_dir()
    assert settings.skills_dir.is_dir()
    assert settings.database_path.parent.is_dir()
    assert settings.get_provider_api_key("wbz") == "secret"
    assert settings.paths.home == home
    assert settings.paths.database_path == home / "nova.db"
    assert settings.paths.skills_dir == home / "skills"
    assert settings.server.host == "0.0.0.0"
    assert settings.server.port == 9001


def test_settings_server_defaults_without_block(monkeypatch, tmp_path):
    home = tmp_path / "nova-server-default-home"
    _write_config(home, {"providers": {}})
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()

    assert settings.host == "127.0.0.1"
    assert settings.port == 51789
    assert settings.log_level == "INFO"
    assert settings.auth_user == ""
    assert settings.auth_password == ""


def test_settings_ignores_server_env_vars(monkeypatch, tmp_path):
    home = tmp_path / "nova-server-env-ignored-home"
    _write_config(
        home,
        {
            "providers": {},
            "server": {"host": "127.0.0.1", "port": 51789, "log_level": "INFO"},
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    monkeypatch.setenv("NOVA_HOST", "0.0.0.0")
    monkeypatch.setenv("NOVA_PORT", "9001")
    monkeypatch.setenv("NOVA_LOG_LEVEL", "debug")
    monkeypatch.setenv("NOVA_AUTH_USER", "env-user")
    monkeypatch.setenv("NOVA_AUTH_PASSWORD", "env-pass")

    settings = Settings.load_config()

    assert settings.host == "127.0.0.1"
    assert settings.port == 51789
    assert settings.log_level == "INFO"
    assert settings.auth_user == ""
    assert settings.auth_password == ""


@pytest.mark.parametrize(
    "server",
    [
        ["not-an-object"],
        {"port": "not-a-port"},
        {"port": 0},
        {"port": 99999},
    ],
)
def test_settings_rejects_invalid_server_block(monkeypatch, tmp_path, server):
    home = tmp_path / "nova-server-invalid-home"
    _write_config(home, {"providers": {}, "server": server})
    monkeypatch.setenv("NOVA_HOME", str(home))

    with pytest.raises(ValueError):
        Settings.load_config()


def test_settings_compaction_defaults(monkeypatch, tmp_path):
    home = tmp_path / "nova-compaction-default-home"
    _write_config(home, {"providers": {}})
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()
    comp = settings.compaction

    assert comp.output_reserve_tokens == 16000
    assert comp.summary_reserve_tokens == 8000
    assert comp.snip_max_chars == 2000
    assert comp.snip_tool_output_token_budget == 50000
    assert comp.snip_preserve_last_n_messages == 12
    assert comp.summary_keep_tokens == 20000
    assert comp.max_consecutive_failures == 3


def test_settings_compaction_from_config(monkeypatch, tmp_path):
    home = tmp_path / "nova-compaction-home"
    _write_config(
        home,
        {
            "providers": {},
            "compaction": {
                "output_reserve_tokens": 32000,
                "summary_reserve_tokens": 12000,
                "snip_max_chars": 4000,
                "snip_tool_output_token_budget": 90000,
                "snip_preserve_last_n_messages": 20,
                "summary_keep_tokens": 40000,
                "max_consecutive_failures": 5,
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()
    comp = settings.compaction

    assert comp.output_reserve_tokens == 32000
    assert comp.summary_reserve_tokens == 12000
    assert comp.snip_max_chars == 4000
    assert comp.snip_tool_output_token_budget == 90000
    assert comp.snip_preserve_last_n_messages == 20
    assert comp.summary_keep_tokens == 40000
    assert comp.max_consecutive_failures == 5


def test_settings_compaction_reads_the_deprecated_ratio(monkeypatch, tmp_path):
    """A config written before the budget was absolute still has to load.

    The ratio is converted against the default window, which is the closest
    available reading of what the author asked for, and warns so the value can be
    restated.
    """
    home = tmp_path / "nova-compaction-legacy-home"
    _write_config(
        home,
        {"providers": {}, "compaction": {"summary_keep_ratio": 0.3}},
    )
    monkeypatch.setenv("NOVA_HOME", str(home))

    comp = Settings.load_config().compaction

    assert comp.summary_keep_tokens == 0.3 * 128000


def test_settings_compaction_prefers_the_budget_over_the_deprecated_ratio(
    monkeypatch, tmp_path
):
    home = tmp_path / "nova-compaction-both-home"
    _write_config(
        home,
        {
            "providers": {},
            "compaction": {
                "summary_keep_ratio": 0.3,
                "summary_keep_tokens": 5000,
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))

    assert Settings.load_config().compaction.summary_keep_tokens == 5000


def test_settings_compaction_partial_config_keeps_defaults(monkeypatch, tmp_path):
    home = tmp_path / "nova-compaction-partial-home"
    _write_config(home, {"providers": {}, "compaction": {"summary_keep_tokens": 9000}})
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()
    comp = settings.compaction

    assert comp.summary_keep_tokens == 9000
    assert comp.output_reserve_tokens == 16000
    assert comp.snip_preserve_last_n_messages == 12


def test_settings_compaction_accepts_the_legacy_snip_key(monkeypatch, tmp_path):
    home = tmp_path / "nova-compaction-legacy-home"
    _write_config(
        home,
        {"providers": {}, "compaction": {"snip_preserve_last_n_turns": 7}},
    )
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()

    assert settings.compaction.snip_preserve_last_n_messages == 7


def test_settings_compaction_invalid_block_raises(monkeypatch, tmp_path):
    home = tmp_path / "nova-compaction-invalid-home"
    _write_config(home, {"providers": {}, "compaction": "not-an-object"})
    monkeypatch.setenv("NOVA_HOME", str(home))

    with pytest.raises(ValueError, match="'compaction' must be an object"):
        Settings.load_config()


def test_existing_config_is_not_overwritten(monkeypatch, tmp_path):
    home = tmp_path / "nova-existing-home"
    config_path = home / "config.json"
    original_payload = {
        "providers": {
            "wbz": {
                "type": "openai-compatible",
                "name": "wbz",
                "options": {
                    "base_url": "https://wbz.example/v1",
                },
                "models": {
                    "gpt-5.4": {
                        "name": "gpt-5.4",
                        "tools": True,
                    }
                },
            }
        },
    }
    _write_config(home, original_payload)
    monkeypatch.setenv("NOVA_HOME", str(home))
    monkeypatch.setenv("NOVA_PROVIDER", "ollama")
    monkeypatch.setenv("NOVA_MODEL", "gemma4:26b")

    Settings.load_config()

    assert json.loads(config_path.read_text(encoding="utf-8")) == original_payload


def test_settings_preserve_model_entry_keys(monkeypatch, tmp_path):
    home = tmp_path / "nova-model-key-home"
    _write_config(
        home,
        {
            "model": "gpt-5.4",
            "model_provider": "openai",
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "name": "OpenAI",
                    "options": {
                        "base_url": "https://api.openai.com/v1",
                        "api_key": "sk-example",
                    },
                    "models": {
                        "gpt-5.4": {
                            "name": "gpt-5.4",
                            "toolCalling": True,
                            "maxTokens": 128000,
                            "contextWindow": 200000,
                        }
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()
    model_config = settings.get_model_config("gpt-5.4", provider_name="openai")

    assert model_config["name"] == "gpt-5.4"
    assert model_config["toolCalling"] is True
    assert model_config["maxTokens"] == 128000
    assert model_config["contextWindow"] == 200000


def test_settings_model_level_request_options(monkeypatch, tmp_path):
    home = tmp_path / "nova-request-options-home"
    _write_config(
        home,
        {
            "model": "qwen",
            "model_provider": "openai",
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "name": "OpenAI Compatible",
                    "options": {
                        "base_url": "http://openai.local/v1",
                    },
                    "models": {
                        "qwen": {
                            "name": "Qwen/Qwen3.6-35B-A3B",
                            "chat_template_kwargs": {
                                "enable_thinking": False,
                            },
                        }
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()

    assert settings.get_request_options("qwen", provider_name="openai") == {
        "chat_template_kwargs": {
            "enable_thinking": False,
        },
    }


def test_settings_provider_level_extra_body_flattened(monkeypatch, tmp_path):
    home = tmp_path / "nova-provider-extra-body-home"
    _write_config(
        home,
        {
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "options": {
                        "base_url": "http://openai.local/v1",
                        "extra_body": {
                            "chat_template_kwargs": {"enable_thinking": False}
                        },
                    },
                    "models": {
                        "qwen": {"name": "Qwen/Qwen3-27B"},
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()
    assert settings.get_request_options("qwen", provider_name="openai") == {
        "chat_template_kwargs": {"enable_thinking": False},
    }


def test_settings_model_level_extra_body_flattened(monkeypatch, tmp_path):
    home = tmp_path / "nova-model-extra-body-home"
    _write_config(
        home,
        {
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "options": {"base_url": "http://openai.local/v1"},
                    "models": {
                        "qwen": {
                            "name": "Qwen/Qwen3-27B",
                            "extra_body": {
                                "chat_template_kwargs": {"enable_thinking": False}
                            },
                        }
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()
    assert settings.get_request_options("qwen", provider_name="openai") == {
        "chat_template_kwargs": {"enable_thinking": False},
    }


def test_settings_extra_body_model_overrides_provider_same_key(monkeypatch, tmp_path):
    home = tmp_path / "nova-extra-body-precedence-home"
    _write_config(
        home,
        {
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "options": {
                        "base_url": "http://openai.local/v1",
                        "extra_body": {
                            "chat_template_kwargs": {"enable_thinking": False}
                        },
                    },
                    "models": {
                        "qwen": {
                            "name": "Qwen/Qwen3-27B",
                            "extra_body": {
                                "chat_template_kwargs": {"enable_thinking": True}
                            },
                        }
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()
    assert settings.get_request_options("qwen", provider_name="openai") == {
        "chat_template_kwargs": {"enable_thinking": True},
    }


def test_settings_extra_body_deep_merged_different_nested_keys(monkeypatch, tmp_path):
    home = tmp_path / "nova-extra-body-deep-merge-home"
    _write_config(
        home,
        {
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "options": {
                        "base_url": "http://openai.local/v1",
                        "extra_body": {
                            "chat_template_kwargs": {"enable_thinking": False}
                        },
                    },
                    "models": {
                        "qwen": {
                            "name": "Qwen/Qwen3-27B",
                            "extra_body": {
                                "chat_template_kwargs": {"thinking_budget": 512}
                            },
                        }
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()
    assert settings.get_request_options("qwen", provider_name="openai") == {
        "chat_template_kwargs": {"enable_thinking": False, "thinking_budget": 512},
    }


def test_settings_plain_model_keys_still_pass_through_with_extra_body(
    monkeypatch, tmp_path
):
    home = tmp_path / "nova-plain-keys-regression-home"
    _write_config(
        home,
        {
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "options": {"base_url": "http://openai.local/v1"},
                    "models": {
                        "qwen": {
                            "name": "Qwen/Qwen3.6-35B-A3B",
                            "chat_template_kwargs": {"enable_thinking": False},
                        }
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()
    assert settings.get_request_options("qwen", provider_name="openai") == {
        "chat_template_kwargs": {"enable_thinking": False},
    }


def test_settings_extra_body_never_leaks_as_key(monkeypatch, tmp_path):
    home = tmp_path / "nova-extra-body-no-leak-home"
    _write_config(
        home,
        {
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "options": {
                        "base_url": "http://openai.local/v1",
                        "extra_body": {
                            "chat_template_kwargs": {"enable_thinking": False}
                        },
                    },
                    "models": {
                        "qwen": {
                            "name": "Qwen/Qwen3-27B",
                            "extra_body": {"custom_param": 123},
                        }
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()
    result = settings.get_request_options("qwen", provider_name="openai")
    assert "extra_body" not in result
    assert result == {
        "chat_template_kwargs": {"enable_thinking": False},
        "custom_param": 123,
    }


def test_settings_malformed_extra_body_string_is_ignored(monkeypatch, tmp_path):
    home = tmp_path / "nova-malformed-extra-body-home"
    _write_config(
        home,
        {
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "options": {
                        "base_url": "http://openai.local/v1",
                        "extra_body": "not-a-dict",
                    },
                    "models": {
                        "qwen": {
                            "name": "Qwen/Qwen3-27B",
                            "extra_body": "also-not-a-dict",
                            "chat_template_kwargs": {"enable_thinking": False},
                        }
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()
    result = settings.get_request_options("qwen", provider_name="openai")
    assert "extra_body" not in result
    assert result == {"chat_template_kwargs": {"enable_thinking": False}}


def test_reload_settings_reloads_config_file(monkeypatch, tmp_path):
    get_settings.cache_clear()
    home = tmp_path / "nova-reload-home"
    _write_config(
        home,
        {
            "model": "gemma4:26b",
            "model_provider": "ollama",
            "providers": {
                "ollama": {
                    "type": "ollama",
                    "name": "Ollama (local)",
                    "options": {
                        "base_url": "http://localhost:11434",
                    },
                    "models": {
                        "gemma4:26b": {
                            "name": "gemma4:26b",
                            "tools": True,
                        }
                    },
                }
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))

    first = get_settings()
    _write_config(
        home,
        {
            "model": "gpt-5.4",
            "model_provider": "openai",
            "providers": {
                "openai": {
                    "type": "openai-compatible",
                    "name": "OpenAI Compatible",
                    "options": {
                        "base_url": "https://api.openai.com/v1",
                    },
                    "models": {
                        "gpt-5.4": {
                            "name": "gpt-5.4",
                            "tools": True,
                        }
                    },
                }
            },
        },
    )

    refreshed = reload_settings()

    assert "ollama" in first.providers
    assert "openai" in refreshed.providers
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_ensure_db_uses_settings_database_path(monkeypatch, tmp_path):
    get_settings.cache_clear()
    home = tmp_path / "nova-db-home"
    monkeypatch.setenv("NOVA_HOME", str(home))
    db_module._db = None

    db = await db_module.ensure_db()

    assert isinstance(db, SqliteRepository)
    assert db.config.path == str(home / "nova.db")

    await db_module.close_db()
    get_settings.cache_clear()


def test_configure_logging_uses_daily_rotation_with_30_day_retention(
    monkeypatch, tmp_path
):
    home = tmp_path / "nova-log-home"
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()

    root = logging.getLogger()
    original_handlers = list(root.handlers)
    original_level = root.level

    try:
        configure_logging(settings)
        assert len(root.handlers) == 1
        handler = root.handlers[0]
        assert isinstance(handler, TimedRotatingFileHandler)
        assert Path(handler.baseFilename) == settings.paths.logs_dir / "nova.log"
        assert handler.when == "MIDNIGHT"
        assert handler.interval == 60 * 60 * 24
        assert handler.backupCount == 30
    finally:
        for handler in list(root.handlers):
            handler.close()
        root.handlers.clear()
        root.handlers.extend(original_handlers)
        root.setLevel(original_level)


def test_configure_logging_console_adds_stream_handler(monkeypatch, tmp_path):
    home = tmp_path / "nova-log-console"
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()

    root = logging.getLogger()
    original_handlers = list(root.handlers)
    original_level = root.level
    try:
        configure_logging(settings, console=True)
        assert any(isinstance(h, TimedRotatingFileHandler) for h in root.handlers)
        assert any(
            isinstance(h, logging.StreamHandler)
            and not isinstance(h, logging.FileHandler)
            for h in root.handlers
        )
    finally:
        for handler in list(root.handlers):
            handler.close()
        root.handlers.clear()
        root.handlers.extend(original_handlers)
        root.setLevel(original_level)


def test_settings_web_search_defaults_to_keyless_auto(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "nova-tx-ws-default"))
    names = (
        "EXA_API_KEY",
        "PARALLEL_API_KEY",
        "KEENABLE_API_KEY",
        "NOVA_EXA_API_KEY",
        "NOVA_PARALLEL_API_KEY",
        "NOVA_KEENABLE_API_KEY",
    )
    for name in names:
        monkeypatch.delenv(name, raising=False)
    settings = Settings.load_config()

    assert settings.web_search.provider == "auto"
    assert settings.web_search.exa_api_key == ""
    assert settings.web_search.parallel_api_key == ""
    assert settings.web_search.keenable_api_key == ""


def test_settings_web_search_from_config(monkeypatch, tmp_path):
    home = tmp_path / "nova-tx-ws-config"
    _write_config(
        home,
        {
            "providers": {},
            "web_search": {"provider": "parallel", "parallel_api_key": "par-key"},
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()

    assert settings.web_search.provider == "parallel"
    assert settings.web_search.parallel_api_key == "par-key"
    assert settings.web_search.exa_api_key == ""


def test_settings_web_search_keys_fall_back_to_env(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "nova-tx-ws-env"))
    monkeypatch.setenv("EXA_API_KEY", "env-exa")
    monkeypatch.setenv("PARALLEL_API_KEY", "env-parallel")
    monkeypatch.setenv("KEENABLE_API_KEY", "env-keenable")

    settings = Settings.load_config()

    assert settings.web_search.exa_api_key == "env-exa"
    assert settings.web_search.parallel_api_key == "env-parallel"
    assert settings.web_search.keenable_api_key == "env-keenable"


def test_settings_web_search_accepts_keenable_as_a_pinned_provider(
    monkeypatch, tmp_path
):
    home = tmp_path / "nova-tx-ws-keenable"
    _write_config(home, {"providers": {}, "web_search": {"provider": "keenable"}})
    monkeypatch.setenv("NOVA_HOME", str(home))

    settings = Settings.load_config()

    assert settings.web_search.provider == "keenable"


def test_settings_web_search_rejects_unknown_provider(monkeypatch, tmp_path):
    home = tmp_path / "nova-tx-ws-bad"
    _write_config(home, {"providers": {}, "web_search": {"provider": "bing"}})
    monkeypatch.setenv("NOVA_HOME", str(home))

    with pytest.raises(ValueError, match=r"web_search\.provider"):
        Settings.load_config()


def test_settings_web_search_rejects_non_object_block(monkeypatch, tmp_path):
    home = tmp_path / "nova-tx-ws-shape"
    _write_config(home, {"providers": {}, "web_search": "exa"})
    monkeypatch.setenv("NOVA_HOME", str(home))

    with pytest.raises(ValueError, match="'web_search' must be an object"):
        Settings.load_config()


def test_the_config_write_is_atomic(tmp_path) -> None:
    """A reader must never see half a file: the server re-reads on mtime change."""
    from nova.settings import _write_json

    path = tmp_path / "config.json"
    _write_json(path, {"providers": {}})

    assert json.loads(path.read_text(encoding="utf-8")) == {"providers": {}}
    assert list(tmp_path.iterdir()) == [path], "the temporary file must be gone"


def test_goals_defaults_to_unlimited_and_session_route(monkeypatch, tmp_path):
    from nova.settings import GoalSettings, _parse_goals_config

    assert _parse_goals_config(None) == GoalSettings()

    home = tmp_path / "nova-goals-default"
    _write_config(home, {"providers": {}})
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()

    assert settings.goals.judge_provider == ""
    assert settings.goals.judge_model == ""
    assert settings.goals.max_token_budget == 0
    assert settings.goals.blocker_recheck_seconds == (120.0, 300.0, 600.0)
    assert settings.goals.wait_poll_seconds == 5.0
    assert settings.goals.wait_max_seconds == 1800.0


def test_goals_parses_judge_override_and_ceiling(monkeypatch, tmp_path):
    home = tmp_path / "nova-goals-set"
    _write_config(
        home,
        {
            "providers": {},
            "goals": {
                "judge_provider": "cheap",
                "judge_model": "tiny",
                "max_token_budget": 500,
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()

    assert settings.goals.judge_provider == "cheap"
    assert settings.goals.judge_model == "tiny"
    assert settings.goals.max_token_budget == 500


@pytest.mark.parametrize(
    "payload",
    ["goals", [], 5, {"judge_provider": 5}, {"judge_model": ["x"]}],
)
def test_goals_rejects_malformed_blocks(payload):
    from nova.settings import _parse_goals_config

    with pytest.raises(ValueError, match="goals"):
        _parse_goals_config(payload)


def test_goals_parses_timing_fields():
    from nova.settings import _parse_goals_config

    parsed = _parse_goals_config(
        {
            "blocker_recheck_seconds": [1, 2.5],
            "wait_poll_seconds": 2,
            "wait_max_seconds": 60.5,
        }
    )

    assert parsed.blocker_recheck_seconds == (1.0, 2.5)
    assert all(isinstance(delay, float) for delay in parsed.blocker_recheck_seconds)
    assert parsed.wait_poll_seconds == 2.0
    assert parsed.wait_max_seconds == 60.5


@pytest.mark.parametrize(
    "payload",
    [
        {"blocker_recheck_seconds": "120"},
        {"blocker_recheck_seconds": []},
        {"blocker_recheck_seconds": [1] * 11},
        {"blocker_recheck_seconds": [True]},
        {"blocker_recheck_seconds": [0]},
        {"blocker_recheck_seconds": [-1.0]},
        {"blocker_recheck_seconds": ["120"]},
        {"wait_poll_seconds": True},
        {"wait_poll_seconds": 0},
        {"wait_poll_seconds": -1},
        {"wait_poll_seconds": "5"},
        {"wait_max_seconds": False},
        {"wait_max_seconds": 0.0},
        {"wait_max_seconds": -5},
        {"wait_max_seconds": [60]},
    ],
)
def test_goals_rejects_bad_timing_fields(payload):
    from nova.settings import _parse_goals_config

    with pytest.raises(ValueError, match="goals"):
        _parse_goals_config(payload)


def test_chat_service_passes_goals_timing_to_goal_runner(monkeypatch, tmp_path):
    from nova.server.chat_service import ChatService

    home = tmp_path / "nova-goals-timing"
    _write_config(
        home,
        {
            "providers": {},
            "goals": {
                "blocker_recheck_seconds": [7, 8],
                "wait_poll_seconds": 3,
                "wait_max_seconds": 44,
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    service = ChatService(settings=Settings.load_config())

    assert service._goal_runner._blocker_delays == (7.0, 8.0)
    assert service._goal_runner._wait_poll_seconds == 3.0
    assert service._goal_runner._wait_max_seconds == 44.0


@pytest.mark.parametrize("budget", [-1, True, False, "500", 1.5])
def test_goals_rejects_bad_budgets(budget):
    from nova.settings import _parse_goals_config

    with pytest.raises(ValueError, match="max_token_budget"):
        _parse_goals_config({"max_token_budget": budget})


def test_loops_defaults_and_parsing(monkeypatch, tmp_path):
    from nova.settings import LoopSettings, _parse_loops_config

    assert _parse_loops_config(None) == LoopSettings()
    assert _parse_loops_config({}) == LoopSettings()

    home = tmp_path / "nova-loops-set"
    _write_config(
        home,
        {
            "providers": {},
            "loops": {
                "min_interval_seconds": 45,
                "max_ticks": 0,
                "max_lifetime_days": 7,
                "self_paced_floor_seconds": 90,
                "self_paced_ceiling_seconds": 600,
            },
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()

    assert settings.loops.min_interval_seconds == 45
    assert settings.loops.max_ticks == 0
    assert settings.loops.max_lifetime_days == 7
    assert settings.loops.self_paced_floor_seconds == 90
    assert settings.loops.self_paced_ceiling_seconds == 600


@pytest.mark.parametrize(
    "field,value",
    [
        ("min_interval_seconds", -1),
        ("max_ticks", True),
        ("max_lifetime_days", "30"),
        ("self_paced_floor_seconds", 0),
        ("self_paced_ceiling_seconds", 1.5),
    ],
)
def test_loops_rejects_bad_fields(field, value):
    from nova.settings import _parse_loops_config

    with pytest.raises(ValueError, match=rf"loops\.{field}"):
        _parse_loops_config({field: value})


@pytest.mark.parametrize("payload", ["loops", [], 5])
def test_loops_rejects_malformed_blocks(payload):
    from nova.settings import _parse_loops_config

    with pytest.raises(ValueError, match="loops"):
        _parse_loops_config(payload)


def test_scratchpad_defaults_enabled(monkeypatch, tmp_path):
    from nova.settings import ScratchpadSettings, _parse_scratchpad_config

    assert _parse_scratchpad_config(None) == ScratchpadSettings()
    assert _parse_scratchpad_config({}) == ScratchpadSettings()
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "nova-scratch-default"))
    assert Settings.load_config().scratchpad == ScratchpadSettings()


def test_scratchpad_from_config(monkeypatch, tmp_path):
    home = tmp_path / "nova-scratch-config"
    _write_config(
        home,
        {
            "providers": {},
            "scratchpad": {"enabled": False, "warn_bytes": 42},
        },
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    settings = Settings.load_config()

    assert settings.scratchpad.enabled is False
    assert settings.scratchpad.warn_bytes == 42


@pytest.mark.parametrize("enabled", [0, 1, "false", None])
def test_scratchpad_rejects_non_boolean_enabled(enabled):
    from nova.settings import _parse_scratchpad_config

    with pytest.raises(ValueError, match=r"scratchpad\.enabled"):
        _parse_scratchpad_config({"enabled": enabled})


@pytest.mark.parametrize("warn_bytes", [-1, True, "1024", 1.5])
def test_scratchpad_rejects_bad_warn_bytes(warn_bytes):
    from nova.settings import _parse_scratchpad_config

    with pytest.raises(ValueError, match=r"scratchpad\.warn_bytes"):
        _parse_scratchpad_config({"warn_bytes": warn_bytes})
