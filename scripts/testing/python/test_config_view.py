#!/usr/bin/env python3
"""Tests for config-view.py (#3833, step 4 / #603 case 17).

unittest style so the static CI job (``python3 -m unittest discover -s
scripts/testing/python``) picks it up.

Everything runs against temporary fixture files: no real ~/.claude.json or
~/.claude/settings.json is ever read, and nothing is written outside a temp
directory. The mask rules (whitelist + secret-deny) are asserted with a
fixture that PLANTS secrets where a whitelist widening mistake would copy
them: if the guards regress, these tests fail before any leak ships.
"""

import importlib.util
import io
import json
import os
import tempfile
import unittest
import warnings
from contextlib import redirect_stdout, redirect_stderr

_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "..", "diagnostic", "config-view.py",
)
_SPEC = importlib.util.spec_from_file_location("config_view", _SCRIPT)
config_view = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(config_view)

SETTINGS = {
    "env": {
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-5-5[1m]",
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "claude-sonnet-5-5[1m]",
        "ANTHROPIC_BASE_URL": "http://127.0.0.1:3000",
        "ANTHROPIC_CUSTOM_HEADERS": "X-Claudish-Machine: x\nx-proxy-key: LEAKED",
        "VLLM_API_KEY": "sk-leaked",
        "EMBEDDING_API_KEY": "sk-leaked",
        "API_TIMEOUT_MS": "600000",
        "MCP_TIMEOUT": "300000",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "230000",
        "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "95",
        "ENABLE_TOOL_SEARCH": "true",
        "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet",
        "SOME_UNRELATED_THING": "not-published",
    },
    "permissions": {
        "mode": "auto-approve",
        "deny": ["AskUserQuestion", "NotebookEdit", "EnterPlanMode"],
    },
    "model": "sonnet",
    "outputStyle": "Proactive",
    "effortLevel": "xhigh",
    "disableBundledSkills": True,
    "disableRemoteControl": True,
    "syncClaudeAiSkills": False,
    "hooks": {"PreToolUse": [{"hooks": [{"command": "node C:\\machine\\specific.js"}]}]},
    "modelSettings": {"claude-sonnet-5-5": {"effortLevel": "xhigh"}},
}

CLAUDE_JSON = {
    "mcpServers": {
        "roo-state-manager": {"command": "node"},
        "sk-agent": {"command": "powershell"},
        "playwright": {"command": "node"},
    },
    "projects": {
        "d:\\dev\\roo-extensions": {
            "mcpServers": {"project-only": {"command": "node"}},
        },
    },
}


class CollectConfigTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.claude_json = os.path.join(self.root, "claude.json")
        self.settings = os.path.join(self.root, "settings.json")
        with open(self.claude_json, "w", encoding="utf-8") as handle:
            json.dump(CLAUDE_JSON, handle)
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(SETTINGS, handle)

    def tearDown(self):
        self._tmp.cleanup()

    def _collect(self):
        return config_view.collect_config(self.claude_json, self.settings)

    def test_whitelist_extraction(self):
        config = self._collect()
        self.assertEqual(
            config["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"], "claude-opus-5-5[1m]"
        )
        self.assertEqual(config["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "230000")
        self.assertEqual(config["env"]["ENABLE_TOOL_SEARCH"], "true")
        self.assertEqual(config["env"]["API_TIMEOUT_MS"], "600000")
        self.assertEqual(config["env"]["MCP_TIMEOUT"], "300000")

    def test_secrets_never_copied(self):
        """Whitelist + secret-deny double guard: planted secrets stay out."""
        config = self._collect()
        joined = json.dumps(config)
        for forbidden in ("LEAKED", "CUSTOM_HEADERS", "VLLM_API_KEY",
                          "EMBEDDING_API_KEY", "x-proxy-key"):
            self.assertNotIn(forbidden, joined)

    def test_unrelated_env_not_copied(self):
        config = self._collect()
        self.assertNotIn("SOME_UNRELATED_THING", config["env"])

    def test_mcp_names_sorted_project_entries_excluded(self):
        config = self._collect()
        self.assertEqual(
            config["mcpServers"], ["playwright", "roo-state-manager", "sk-agent"]
        )

    def test_permissions_identity_flags(self):
        config = self._collect()
        self.assertEqual(config["permissions"]["mode"], "auto-approve")
        self.assertEqual(
            config["permissions"]["deny"],
            ["AskUserQuestion", "EnterPlanMode", "NotebookEdit"],
        )
        self.assertEqual(config["model"], "sonnet")
        self.assertEqual(config["outputStyle"], "Proactive")
        self.assertEqual(config["flags"]["disableBundledSkills"], True)
        # claude.ai sync switches (Q-87, 30/11): a False is published as False,
        # an absent key stays absent (absence is itself the drift signal).
        self.assertIs(config["flags"]["syncClaudeAiSkills"], False)
        self.assertNotIn("syncClaudeAiPlugins", config["flags"])
        self.assertNotIn("modelSettings", config)
        # #6033 : les hooks sont publies (event / matcher / noms de scripts).
        self.assertEqual(
            config["hooks"],
            [{"event": "PreToolUse", "matcher": "", "scripts": ["specific.js"]}],
        )

    def test_missing_files_yield_absence_not_error(self):
        config = config_view.collect_config(
            os.path.join(self.root, "nope.json"),
            os.path.join(self.root, "nope-settings.json"),
        )
        self.assertEqual(config["mcpServers"], [])
        self.assertEqual(config["env"], {})
        self.assertIsNone(config["model"])


class HooksPublicationTest(unittest.TestCase):
    """#6033 : les hooks sortent comme (event, matcher, noms de scripts).

    Jamais la commande brute : elle porte le chemin local du siege, et un siege
    peut cabler ce qu'il veut. Un nom de fichier n'est pas une valeur.
    """

    SETTINGS = {
        "hooks": {
            "__hooks_semantics__": "ENSURE-add only (#4258): not a hook list",
            "PreToolUse": [
                {"hooks": [{"type": "command",
                            "command": 'node "D:/repo/scripts/hooks/echo-loop-counter.js"'}]},
                {"matcher": "Bash",
                 "hooks": [{"type": "command",
                            "command": 'node "D:/repo/scripts/hooks/guard-bash-composite.js"'}]},
                {"matcher": "*",
                 "hooks": [{"type": "command",
                            "command": 'node "D:/repo/scripts/hooks/user-words-journal.js"'}]},
            ],
            "SessionStart": [
                {"hooks": [{"type": "command",
                            "command": 'node "D:/repo/scripts/hooks/user-words-journal.js"'},
                           {"type": "command",
                            "command": 'node "D:/repo/scripts/hooks/condensation-loop.js"'}]},
            ],
            "Stop": [
                {"hooks": [{"type": "prompt", "prompt": "remember the user words"}]},
            ],
        },
    }

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.claude_json = os.path.join(self.root, "claude.json")
        self.settings = os.path.join(self.root, "settings.json")
        with open(self.claude_json, "w", encoding="utf-8") as handle:
            json.dump(CLAUDE_JSON, handle)
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(self.SETTINGS, handle)

    def tearDown(self):
        self._tmp.cleanup()

    def _hooks(self):
        return config_view.collect_config(self.claude_json, self.settings)["hooks"]

    def test_only_names_are_published(self):
        hooks = self._hooks()
        self.assertEqual(
            hooks,
            [
                {"event": "PreToolUse", "matcher": "",
                 "scripts": ["echo-loop-counter.js"]},
                {"event": "PreToolUse", "matcher": "Bash",
                 "scripts": ["guard-bash-composite.js"]},
                {"event": "PreToolUse", "matcher": "",
                 "scripts": ["user-words-journal.js"]},
                {"event": "SessionStart", "matcher": "",
                 "scripts": ["condensation-loop.js", "user-words-journal.js"]},
                {"event": "Stop", "matcher": "", "scripts": []},
            ],
        )

    def test_the_raw_command_never_leaves_the_seat(self):
        joined = json.dumps(self._hooks())
        for forbidden in ("node ", "D:/repo", "D:\\repo", "command", "prompt",
                          "remember the user words"):
            self.assertNotIn(forbidden, joined)

    def test_the_semantics_note_is_not_a_hook(self):
        events = [entry["event"] for entry in self._hooks()]
        self.assertNotIn("__hooks_semantics__", events)

    def test_settings_without_hooks_section_yields_an_empty_list(self):
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump({"env": {}}, handle)
        self.assertEqual(self._hooks(), [])

    def test_unreadable_settings_leave_hooks_unmeasured(self):
        """A settings.json that cannot be read is NOT "no hook wired": the
        section is absent so the reader reports the hooks NOT MEASURED
        instead of claiming every canonical hook missing."""
        config = config_view.collect_config(
            self.claude_json, os.path.join(self.root, "nope.json")
        )
        self.assertNotIn("hooks", config)

    def test_basenames_are_lowercased_and_folded(self):
        """The deployer compares commands lower-cased: an upper-case script
        is the same hook, never a missing one."""
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump({"hooks": {"PreToolUse": [{"hooks": [
                {"type": "command",
                 "command": 'node "D:/repo/GUARD-BASH-COMPOSITE.JS"'}
            ]}]}}, handle)
        self.assertEqual(
            self._hooks(),
            [{"event": "PreToolUse", "matcher": "",
              "scripts": ["guard-bash-composite.js"]}],
        )

    def test_an_argument_that_ends_like_a_script_is_not_a_name(self):
        """Revue de #6038 : un nom publié est un nom de fichier — lettres,
        chiffres, ``_``, ``.``, ``-``. Un mot qui finit comme un script mais
        porte autre chose (`--cle=VALEUR.js`) est un argument avec sa valeur :
        il ne quitte pas le siège, valeur comprise."""
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump({"hooks": {"PreToolUse": [{"hooks": [
                {"type": "command",
                 "command": 'node "D:/repo/scripts/hooks/guard-bash-composite.js" '
                            '--cle=VALEUR.js --reporter=x.js,'}
            ]}]}}, handle)
        hooks = self._hooks()
        self.assertEqual(
            hooks,
            [{"event": "PreToolUse", "matcher": "",
              "scripts": ["guard-bash-composite.js"]}],
        )
        self.assertNotIn("VALEUR", json.dumps(hooks))
        self.assertNotIn("reporter", json.dumps(hooks))

    def test_a_value_behind_a_directory_is_not_a_name(self):
        """Revue de #6047 : le token était coupé au ``/`` AVANT le contrôle
        du nom — ``--cle=dossier/VALEUR.js`` publiait ``valeur.js``, la valeur
        avec. Chaque segment du chemin doit être un nom plat."""
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump({"hooks": {"PreToolUse": [{"hooks": [
                {"type": "command",
                 "command": 'node "D:/repo/scripts/hooks/guard-bash-composite.js" '
                            '--cle=dossier/VALEUR.js'}
            ]}]}}, handle)
        hooks = self._hooks()
        self.assertEqual(
            hooks,
            [{"event": "PreToolUse", "matcher": "",
              "scripts": ["guard-bash-composite.js"]}],
        )
        self.assertNotIn("VALEUR", json.dumps(hooks))

    def test_the_argument_of_a_long_option_is_not_a_name(self):
        """``--cle VALEUR.js`` : le mot qui suit une option longue est son
        argument — un nom de fichier qui est une valeur ne quitte pas le siège."""
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump({"hooks": {"PreToolUse": [{"hooks": [
                {"type": "command",
                 "command": 'node "D:/repo/scripts/hooks/guard-bash-composite.js" '
                            '--cle VALEUR.js'}
            ]}]}}, handle)
        hooks = self._hooks()
        self.assertEqual(
            hooks,
            [{"event": "PreToolUse", "matcher": "",
              "scripts": ["guard-bash-composite.js"]}],
        )
        self.assertNotIn("VALEUR", json.dumps(hooks))

    def test_the_value_of_a_short_option_is_still_published(self):
        """Seule l'option LONGUE prend le mot suivant : ``-File x.ps1`` est la
        forme réelle d'un hook PowerShell — son script doit rester publié."""
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump({"hooks": {"PreToolUse": [{"hooks": [
                {"type": "command",
                 "command": 'pwsh -ExecutionPolicy Bypass -NoProfile '
                            '-File D:/repo/scripts/claude/roosync-statusline.ps1'}
            ]}]}}, handle)
        self.assertEqual(
            self._hooks(),
            [{"event": "PreToolUse", "matcher": "",
              "scripts": ["roosync-statusline.ps1"]}],
        )

    def test_the_module_compiles_without_a_syntax_warning(self):
        """Le docstring portait ``[\\w.-]+`` dans une chaîne NON brute :
        Python 3.12+ avertit (SyntaxWarning) au chargement."""
        with open(_SCRIPT, "r", encoding="utf-8") as handle:
            source = handle.read()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            compile(source, _SCRIPT, "exec")
        syntax_warnings = [item for item in caught
                           if issubclass(item.category, SyntaxWarning)]
        self.assertEqual(
            syntax_warnings, [],
            "SyntaxWarning: " + "; ".join(str(item.message)
                                          for item in syntax_warnings),
        )

    def test_a_reference_segment_is_not_a_value(self):
        """Un segment qui REFERENCES n'est pas une valeur : le placeholder du
        gabarit (``<<repo>>``) et une variable (``$CLAUDE_PLUGIN_ROOT``) doivent
        laisser le nom du script publie — sinon la flotte lit un hook manquant
        qui est cable."""
        for command in (
            'node "<<repo>>/scripts/hooks/guard-bash-composite.js"',
            'node "$CLAUDE_PLUGIN_ROOT/scripts/hooks/guard-bash-composite.js"',
            'node "${PLUGIN_ROOT}/scripts/hooks/guard-bash-composite.js"',
        ):
            with open(self.settings, "w", encoding="utf-8") as handle:
                json.dump({"hooks": {"PreToolUse": [{"hooks": [
                    {"type": "command", "command": command}
                ]}]}}, handle)
            self.assertEqual(
                self._hooks(),
                [{"event": "PreToolUse", "matcher": "",
                  "scripts": ["guard-bash-composite.js"]}],
                command,
            )

    def test_a_lone_object_is_one_entry_not_a_malformed_section(self):
        """The deployer wraps both hook levels in @(...): a single object is
        a one-entry hook, not nothing — dropping it would report a hook the
        deployment never re-adds as missing."""
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump({"hooks": {"PreToolUse": {
                "matcher": "Bash",
                "hooks": {"type": "command",
                          "command": 'node "D:/repo/scripts/hooks/guard-bash-composite.js"'},
            }}}, handle)
        self.assertEqual(
            self._hooks(),
            [{"event": "PreToolUse", "matcher": "Bash",
              "scripts": ["guard-bash-composite.js"]}],
        )

    def test_a_matcher_or_event_outside_the_alphabet_is_not_copied(self):
        """The matcher is display-only, never judged: a value that is not a
        tool-name pattern (a path, a sentence) is replaced by a placeholder,
        and an event key that is not an identifier is dropped."""
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump({"hooks": {
                "PreToolUse": [{"matcher": "C:\\Users\\jsboi\\tok",
                                "hooks": [{"type": "command",
                                           "command": 'node "D:/repo/a.js"'}]}],
                "C:\\Users\\jsboi\\evil": [{"hooks": [
                    {"type": "command", "command": 'node "D:/repo/b.js"'}]}],
            }}, handle)
        hooks = self._hooks()
        self.assertEqual(
            hooks,
            [{"event": "PreToolUse", "matcher": config_view.MATCHER_OTHER,
              "scripts": ["a.js"]}],
        )
        self.assertNotIn("jsboi", json.dumps(hooks))


class MainTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.claude_json = os.path.join(self.root, "claude.json")
        self.settings = os.path.join(self.root, "settings.json")
        with open(self.claude_json, "w", encoding="utf-8") as handle:
            json.dump(CLAUDE_JSON, handle)
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(SETTINGS, handle)
        self.shared = os.path.join(self.root, "shared")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = config_view.main(list(extra))
        return code, out.getvalue(), err.getvalue()

    def test_default_is_dry_run_writes_nothing(self):
        code, out, err = self._run(
            "--claude-json", self.claude_json, "--settings", self.settings
        )
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertFalse(os.path.exists(self.shared))
        payload = json.loads(out)
        self.assertIn("generatedAt", payload)
        self.assertIn("config", payload)

    def test_write_creates_snapshot(self):
        code, out, err = self._run(
            "--write", "--shared-path", self.shared,
            "--claude-json", self.claude_json, "--settings", self.settings,
        )
        self.assertEqual(code, 0)
        target_dir = os.path.join(self.shared, "config-view")
        names = [n for n in os.listdir(target_dir) if n.endswith(".json")]
        self.assertEqual(len(names), 1)
        with open(os.path.join(target_dir, names[0]), "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        self.assertEqual(payload["schemaVersion"], "1.1.0")
        self.assertIn("ANTHROPIC_DEFAULT_OPUS_MODEL", payload["config"]["env"])
        self.assertNotIn("ANTHROPIC_CUSTOM_HEADERS", payload["config"]["env"])

    def test_write_requires_shared_path(self):
        os.environ.pop("ROOSYNC_SHARED_PATH", None)
        code, out, err = self._run(
            "--write", "--claude-json", self.claude_json, "--settings", self.settings
        )
        self.assertEqual(code, 1)
        self.assertIn("requires --shared-path", err)


if __name__ == "__main__":
    unittest.main()
