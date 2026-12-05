"""Config parsing, the doctor, and LaunchAgent rendering."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from codex_agent_bridge.config import ConfigError, load_config
from codex_agent_bridge.doctor import collect_findings
from codex_agent_bridge.plist import CHAT_LABEL, WEBHOOK_LABEL, prepare_agents, render_plist
from tests.helpers import load_settings, write_config

ROOT = Path(__file__).resolve().parents[1]


class ConfigAndPlistTest(unittest.TestCase):
    def test_example_config_has_placeholders_and_no_inline_secret(self):
        example = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(example["chat"]["thread_id"], "YOUR_THREAD_ID")
        self.assertEqual(example["webhook"]["url"], "https://example.com/webhook")
        self.assertTrue(example["chat"]["watch_dir"].startswith("~"))
        self.assertTrue(example["webhook"]["watch_dir"].startswith("~"))
        keys = _keys(example)
        self.assertIn("secret_file", keys)
        self.assertNotIn("secret", [key.lower() for key in keys])
        settings = load_config(str(ROOT / "config.example.json"))
        findings = collect_findings(settings)
        messages = "\n".join(item.message for item in findings if item.level == "error")
        self.assertIn("YOUR_THREAD_ID", messages)
        self.assertIn("example", messages)

    def test_inline_secret_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_config(tmp)
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            data["webhook"]["secret"] = "do-not-put-this-here"
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_http_is_limited_to_a_local_test_listener(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_config(tmp, webhook={"url": "http://127.0.0.1:8765/hook"})
            self.assertEqual(load_config(path).webhook.url, "http://127.0.0.1:8765/hook")
            path = write_config(tmp, webhook={"url": "http://hooks.example.test/hook"})
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_toml_config_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_path = write_config(tmp)
            settings = load_config(json_path)
            toml_path = os.path.join(tmp, "config.toml")
            with open(toml_path, "w", encoding="utf-8") as handle:
                handle.write(
                    "\n".join(
                        [
                            'redact_keywords = ["CODES"]',
                            "stability_seconds = 0",
                            f'state_dir = "{settings.state_dir}"',
                            f'log_dir = "{settings.log_dir}"',
                            "",
                            "[chat]",
                            "enabled = true",
                            f'watch_dir = "{settings.chat.watch_dir}"',
                            f'queue_dir = "{settings.chat.queue_dir}"',
                            'prefix = "NOTE_"',
                            'thread_id = "thread-example"',
                            'codex_bin = "/usr/bin/true"',
                            "",
                            "[webhook]",
                            "enabled = true",
                            f'watch_dir = "{settings.webhook.watch_dir}"',
                            'prefix = "RESULT_"',
                            'url = "https://hooks.example.test/webhook"',
                            f'secret_file = "{settings.webhook.secret_file}"',
                            'folder_label = "Outbox"',
                            "",
                        ]
                    )
                )
            loaded = load_config(toml_path)
            self.assertEqual(loaded.chat.thread_id, "thread-example")
            self.assertEqual(loaded.redact_keywords, ["CODES"])
            self.assertEqual(loaded.stability_seconds, 0)

    def test_protected_folder_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            protected = os.path.join(tmp, "Documents", "Inbox")
            settings = load_settings(tmp, chat={"watch_dir": protected})
            messages = [item.message for item in collect_findings(settings, tmp)]
            self.assertTrue(any("Documents" in message for message in messages))

    def test_render_escapes_paths_and_uses_the_example_label(self):
        template = (ROOT / "templates" / "launchagent.plist.template").read_text(encoding="utf-8")
        rendered = render_plist(
            template,
            {
                "LABEL": CHAT_LABEL,
                "PYTHON": "/usr/bin/python3",
                "PROGRAM": "/tmp/example/codex-agent-bridge",
                "MODE": "chat",
                "HOME": "/tmp/example",
                "CONFIG_PATH": "/tmp/example/config.json",
                "WATCH_DIR": "/tmp/example/Inbox & Notes",
                "START_INTERVAL": "300",
                "LOG_OUT": "/tmp/example/chat.out",
                "LOG_ERR": "/tmp/example/chat.err",
            },
        )
        self.assertIn(CHAT_LABEL, rendered)
        self.assertIn("Inbox &amp; Notes", rendered)
        self.assertNotIn("@@", rendered)
        shell = (ROOT / "install.sh").read_text(encoding="utf-8")
        shell += (ROOT / "uninstall.sh").read_text(encoding="utf-8")
        self.assertIn(CHAT_LABEL, shell)
        self.assertIn(WEBHOOK_LABEL, shell)

    def test_prepare_writes_a_plist_for_a_ready_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(tmp)
            agent_dir = os.path.join(tmp, "agents")
            actions = prepare_agents(
                settings,
                python_bin="/usr/bin/python3",
                program=os.path.join(tmp, "codex-agent-bridge"),
                agent_dir=agent_dir,
                template_path=str(ROOT / "templates" / "launchagent.plist.template"),
                home=tmp,
            )
            labels = [label for action, label in actions if action == "load"]
            self.assertEqual(labels, [CHAT_LABEL, WEBHOOK_LABEL])
            plist = Path(agent_dir, f"{CHAT_LABEL}.plist").read_text(encoding="utf-8")
            self.assertIn(settings.chat.watch_dir, plist)
            self.assertIn("chat", plist)
            self.assertTrue(os.path.isdir(settings.chat.watch_dir))
            mode = os.stat(settings.state_dir).st_mode
            self.assertEqual(stat.S_IMODE(mode), 0o700)


def _keys(value):
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            found.append(key)
            found.extend(_keys(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_keys(item))
    return found


if __name__ == "__main__":
    unittest.main()
