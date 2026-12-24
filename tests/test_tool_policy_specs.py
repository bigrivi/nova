"""Fine-grained ``Name(spec)`` tool rules: tighten only, per call."""

from __future__ import annotations

import json

import pytest

from nova.tools.tool_policy import ToolPolicy, load_tool_policy


class TestSpecParsing:
    def test_a_valid_spec_is_stored_separately(self, tmp_path) -> None:
        policy = ToolPolicy({"Edit(src/**)": "ask", "read": "allow"})

        assert policy._spec_rules == [("edit", "src/**", "ask")]
        assert policy._rules == {"read": "allow"}
        assert policy.effect_for("edit") == "allow", "specs never unregister"

    def test_name_matching_is_case_insensitive(self, tmp_path) -> None:
        policy = ToolPolicy({"EDIT(src/**)": "ask"})

        assert (
            policy.effect_for_call("edit", {"filePath": "src/a.ts"}, str(tmp_path))
            == "ask"
        )

    @pytest.mark.parametrize("bad", ["Edit()", "Edit(src/**", "(src/**)", "Edit)"])
    def test_a_malformed_spec_degrades_to_a_plain_rule(self, bad: str) -> None:
        policy = ToolPolicy({bad: "ask"})

        assert policy._spec_rules == []
        assert policy._rules == {bad: "ask"}, "kept verbatim, no crash"

    def test_an_invalid_effect_drops_the_spec(self) -> None:
        policy = ToolPolicy({"Edit(src/**)": "sometimes"})

        assert policy._spec_rules == []
        assert policy._rules == {}

    def test_edit_alias_covers_write(self, tmp_path) -> None:
        policy = ToolPolicy({"Edit(src/**)": "ask"})

        assert (
            policy.effect_for_call("write", {"filePath": "src/a.ts"}, str(tmp_path))
            == "ask"
        )
        assert (
            policy.effect_for_call("write", {"filePath": "docs/a.md"}, str(tmp_path))
            == "allow"
        )

    def test_read_alias_covers_the_search_family(self, tmp_path) -> None:
        policy = ToolPolicy({"Read(.env)": "deny"})

        assert (
            policy.effect_for_call(
                "grep", {"pattern": "x", "path": "src/.env"}, str(tmp_path)
            )
            == "deny"
        )
        assert (
            policy.effect_for_call(
                "read_image", {"file_path": "src/.env"}, str(tmp_path)
            )
            == "deny"
        )
        assert (
            policy.effect_for_call("edit", {"filePath": "src/.env"}, str(tmp_path))
            == "ask"
        ), "edit is untouched by Read(...) but .env still asks"

    def test_has_rule_for_sees_specs(self) -> None:
        policy = ToolPolicy({"Edit(src/**)": "ask"})

        assert policy.has_rule_for("edit")
        assert policy.has_rule_for("write")
        assert not policy.has_rule_for("read")
        assert bool(policy)


class TestPathSpecs:
    def test_no_slash_matches_any_segment_at_any_depth(self, tmp_path) -> None:
        policy = ToolPolicy({"Read(.env)": "deny"})

        assert (
            policy.effect_for_call("read", {"filePath": "a/b/c/.env"}, str(tmp_path))
            == "deny"
        )
        assert (
            policy.effect_for_call("read", {"filePath": "a/b/c/.envrc"}, str(tmp_path))
            == "allow"
        ), "no spec hit and not a credential name (.envrc has no dot suffix)"

    def test_no_slash_glob_matches_basename(self, tmp_path) -> None:
        policy = ToolPolicy({"Read(*.env)": "deny"})

        assert (
            policy.effect_for_call("read", {"filePath": "x/y/prod.env"}, str(tmp_path))
            == "deny"
        )

    def test_relative_pattern_matches_workspace_relative_path(self, tmp_path) -> None:
        policy = ToolPolicy({"Edit(src/**)": "ask"})

        assert (
            policy.effect_for_call("edit", {"filePath": "src/deep/a.ts"}, str(tmp_path))
            == "ask"
        )
        assert (
            policy.effect_for_call("edit", {"filePath": "other/a.ts"}, str(tmp_path))
            == "allow"
        )

    def test_double_star_slash_may_match_zero_directories(self, tmp_path) -> None:
        policy = ToolPolicy({"Edit(src/**/a.ts)": "ask"})

        assert (
            policy.effect_for_call("edit", {"filePath": "src/a.ts"}, str(tmp_path))
            == "ask"
        )
        assert (
            policy.effect_for_call("edit", {"filePath": "src/x/y/a.ts"}, str(tmp_path))
            == "ask"
        )

    def test_leading_slash_anchors_at_the_workspace_root(self, tmp_path) -> None:
        policy = ToolPolicy({"Edit(/src/**)": "ask"})

        assert (
            policy.effect_for_call("edit", {"filePath": "src/a.ts"}, str(tmp_path))
            == "ask"
        )
        assert (
            policy.effect_for_call(
                "edit", {"filePath": "nested/src/a.ts"}, str(tmp_path)
            )
            == "allow"
        ), "anchored: a nested src is not the root src"

    def test_an_absolute_pattern_matches_outside_the_workspace(self, tmp_path) -> None:
        outside = tmp_path.parent / "spec-outside"
        policy = ToolPolicy({f"Write({outside}/**)": "deny"})
        ws = tmp_path / "ws"

        assert (
            policy.effect_for_call(
                "write", {"filePath": str(outside / "a.txt")}, str(ws)
            )
            == "deny"
        )

    def test_a_tilde_pattern_expands_to_home(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        policy = ToolPolicy({"Write(~/outside/**)": "deny"})
        ws = tmp_path / "ws"

        assert (
            policy.effect_for_call(
                "write",
                {"filePath": str(tmp_path / "outside" / "a.txt")},
                str(ws),
            )
            == "deny"
        )

    def test_no_path_argument_means_no_hit(self, tmp_path) -> None:
        policy = ToolPolicy({"Edit(src/**)": "deny"})

        assert policy.effect_for_call("edit", {}, str(tmp_path)) == "allow"


class TestSpecJudgementOrder:
    def test_spec_deny_beats_name_allow_and_spec_allow(self, tmp_path) -> None:
        policy = ToolPolicy(
            {
                "write": "allow",
                "Write(src/**)": "deny",
                "Write(src/a.ts)": "allow",
            }
        )

        assert (
            policy.effect_for_call("write", {"filePath": "src/a.ts"}, str(tmp_path))
            == "deny"
        )

    @pytest.mark.parametrize("configured", ["ask", "deny"])
    def test_spec_allow_never_widens_a_name_gate(
        self, configured: str, tmp_path
    ) -> None:
        policy = ToolPolicy({"write": configured, "Write(src/**)": "allow"})

        assert (
            policy.effect_for_call("write", {"filePath": "src/a.ts"}, str(tmp_path))
            == configured
        )

    def test_spec_ask_triggers_under_a_name_allow(self, tmp_path) -> None:
        policy = ToolPolicy({"Edit(src/**)": "ask"})

        assert (
            policy.effect_for_call("edit", {"filePath": "src/a.ts"}, str(tmp_path))
            == "ask"
        )

    def test_spec_allow_skips_the_boundary_ask(self, tmp_path) -> None:
        outside = tmp_path.parent / "spec-allowed"
        ws = tmp_path / "ws"
        target = str(outside / "a.txt")
        policy = ToolPolicy({f"Write({outside}/**)": "allow"})

        assert policy.effect_for_call("write", {"filePath": target}, str(ws)) == "allow"
        assert (
            ToolPolicy().effect_for_call("write", {"filePath": target}, str(ws))
            == "ask"
        ), "without the spec the existing boundary behaviour is unchanged"

    def test_a_generic_spec_allow_still_asks_about_a_credential(self, tmp_path) -> None:
        policy = ToolPolicy({"Edit(**)": "allow"})

        assert (
            policy.effect_for_call("edit", {"filePath": ".env"}, str(tmp_path)) == "ask"
        )
        policy2 = ToolPolicy({"Edit(src/**)": "allow"})
        assert (
            policy2.effect_for_call("edit", {"filePath": "src/.env"}, str(tmp_path))
            == "ask"
        )

    def test_a_spec_naming_the_credential_file_allows_it(self, tmp_path) -> None:
        policy = ToolPolicy({"Edit(.env.local)": "allow"})

        assert (
            policy.effect_for_call("edit", {"filePath": ".env.local"}, str(tmp_path))
            == "allow"
        )
        policy2 = ToolPolicy({"Edit(src/.env)": "allow"})
        assert (
            policy2.effect_for_call("edit", {"filePath": "src/.env"}, str(tmp_path))
            == "allow"
        )


class TestShellSpecs:
    def test_shell_deny_hits_a_plain_command(self, tmp_path) -> None:
        policy = ToolPolicy({"Shell(rm *)": "deny"})

        assert (
            policy.effect_for_call("shell", {"command": "rm -rf x"}, str(tmp_path))
            == "deny"
        )
        assert (
            policy.effect_for_call("shell", {"command": "ls -la"}, str(tmp_path))
            == "allow"
        )

    def test_shell_deny_hits_a_later_subcommand(self, tmp_path) -> None:
        policy = ToolPolicy({"Shell(rm *)": "deny"})

        for command in ("ls && rm -rf x", "make; rm -rf x", "cat f | rm -rf x"):
            assert (
                policy.effect_for_call("shell", {"command": command}, str(tmp_path))
                == "deny"
            ), command

    def test_shell_spec_also_covers_code_run(self, tmp_path) -> None:
        policy = ToolPolicy({"Shell(rm *)": "deny"})

        assert (
            policy.effect_for_call("code_run", {"command": "rm -rf x"}, str(tmp_path))
            == "deny"
        )

    def test_shell_match_is_whole_string_no_implicit_star(self, tmp_path) -> None:
        policy = ToolPolicy({"Shell(rm)": "deny"})

        assert (
            policy.effect_for_call("shell", {"command": "rm"}, str(tmp_path)) == "deny"
        )
        assert (
            policy.effect_for_call("shell", {"command": "rm x"}, str(tmp_path))
            == "allow"
        ), "the pattern needs its own trailing ' *' to cover arguments"

    def test_shell_ask_spec(self, tmp_path) -> None:
        policy = ToolPolicy({"Shell(git push *)": "ask"})

        assert (
            policy.effect_for_call(
                "shell", {"command": "git push origin main"}, str(tmp_path)
            )
            == "ask"
        )

    @pytest.mark.parametrize("configured", ["ask", "deny"])
    def test_shell_allow_spec_never_widens(self, configured: str, tmp_path) -> None:
        policy = ToolPolicy({"shell": configured, "Shell(ls *)": "allow"})

        assert (
            policy.effect_for_call("shell", {"command": "ls -la"}, str(tmp_path))
            == configured
        )


class TestGenericToolSpecs:
    def test_a_mcp_spec_matches_a_string_argument(self, tmp_path) -> None:
        policy = ToolPolicy({"mcp__github__get_issue(42)": "deny"})

        assert (
            policy.effect_for_call(
                "mcp__github__get_issue", {"id": "42"}, str(tmp_path)
            )
            == "deny"
        )
        assert (
            policy.effect_for_call("mcp__github__get_issue", {"id": "7"}, str(tmp_path))
            == "allow"
        )
        assert policy.effect_for("mcp__github__get_issue") == "allow"


class TestLoadingFromFile:
    def test_specs_load_end_to_end(self, tmp_path) -> None:
        path = tmp_path / "permissions.json"
        path.write_text(
            json.dumps(
                {
                    "tools": {
                        "Edit(src/**)": "ask",
                        "Shell(rm *)": "deny",
                        "Read(.env*)": "ask",
                    }
                }
            ),
            encoding="utf-8",
        )

        policy = load_tool_policy(path)

        assert (
            policy.effect_for_call("edit", {"filePath": "src/a.ts"}, str(tmp_path))
            == "ask"
        )
        assert (
            policy.effect_for_call("shell", {"command": "rm -rf x"}, str(tmp_path))
            == "deny"
        )
        assert (
            policy.effect_for_call(
                "read", {"filePath": "prod/.env.local"}, str(tmp_path)
            )
            == "ask"
        )
        assert policy.has_rule_for("edit")
