"""Command line entry point for the agent-to-Codex bridge."""

from __future__ import annotations

import os
import sys

from codex_agent_bridge import __version__
from codex_agent_bridge.chat import run as run_chat
from codex_agent_bridge.config import ConfigError, load_config, mode_paths
from codex_agent_bridge.doctor import collect_findings
from codex_agent_bridge.engine import StateError, file_digest, list_matching_files, name_is_redacted, read_state
from codex_agent_bridge.plist import prepare_agents
from codex_agent_bridge.webhook import run as run_webhook

USAGE = """\
codex-agent-bridge — two-way bridge between any AI agent and an open Codex chat

Usage:
  codex-agent-bridge chat
  codex-agent-bridge webhook
  codex-agent-bridge seed [chat|webhook|all]
  codex-agent-bridge dry-run [chat|webhook]
  codex-agent-bridge test
  codex-agent-bridge prepare-install --python PATH --program PATH --agent-dir PATH --template PATH

Options:
  --config PATH    Config file. Defaults to $CODEX_AGENT_BRIDGE_CONFIG or
                   ~/.config/codex-agent-bridge/config.json
"""


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    try:
        return _dispatch(argv)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except StateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _dispatch(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help", "help"}:
        print(USAGE, end="")
        return 0
    if argv[0] in {"-V", "--version"}:
        print(__version__)
        return 0
    config_path, args = _take_config(argv)
    if not args:
        print(USAGE, end="")
        return 2
    command = args[0]
    settings = None if command == "prepare-install" else load_config(config_path)
    if command == "chat":
        _require_no_extra(args)
        run_chat(settings)
        return 0
    if command == "webhook":
        _require_no_extra(args)
        run_webhook(settings)
        return 0
    if command == "seed":
        which = args[1] if len(args) > 1 else "all"
        if which not in {"chat", "webhook", "all"} or len(args) > 2:
            raise ConfigError("seed expects chat, webhook, or all")
        return _seed(settings, which)
    if command == "dry-run":
        which = args[1] if len(args) > 1 else ""
        if which not in {"chat", "webhook"} or len(args) > 2:
            raise ConfigError("dry-run expects chat or webhook")
        return _dry_run(settings, which)
    if command == "test":
        _require_no_extra(args)
        return _test(settings)
    if command == "prepare-install":
        return _prepare_install(config_path, args[1:])
    raise ConfigError(f"unknown command {command}")


def _seed(settings, which: str) -> int:
    modes = ["chat", "webhook"] if which == "all" else [which]
    for mode in modes:
        section = settings.chat if mode == "chat" else settings.webhook
        if not section.enabled:
            print(f"{mode}: disabled")
            continue
        runner = run_chat if mode == "chat" else run_webhook
        result = runner(settings, seed=True, emit_notification=lambda _text: None)
        print(f"{mode}: seeded {result['seeded']} files")
    return 0


def _dry_run(settings, mode: str) -> int:
    section = settings.chat if mode == "chat" else settings.webhook
    if not section.enabled:
        print(f"{mode}: disabled")
        return 0
    state_path, _lock_path, _log_path = mode_paths(settings, mode)
    initialized = False
    seen = {}
    if os.path.exists(state_path):
        state = read_state(state_path)
        initialized = bool(state.get("initialized"))
        seen = state["files"]
    try:
        files = list_matching_files(section.watch_dir, section.prefix)
    except OSError:
        print(f"error: cannot read {section.watch_dir}", file=sys.stderr)
        return 1
    if not files:
        print(f"{mode}: no matching files")
        return 0
    for name, path in files:
        if not initialized:
            print(f"will-seed\t{name}")
            continue
        try:
            digest = file_digest(path)
        except OSError:
            print(f"unreadable\t{name}")
            continue
        redacted = name_is_redacted(name, settings.redact_keywords)
        if seen.get(name) == digest:
            status = "seen"
        elif redacted and mode == "chat":
            status = "redacted"
        elif redacted:
            status = "pending-redacted"
        else:
            status = "pending"
        print(f"{status}\t{name}")
    return 0


def _test(settings) -> int:
    print(f"codex-agent-bridge {__version__}")
    findings = collect_findings(settings)
    for finding in findings:
        print(f"{finding.level}: {finding.message}")
    if any(finding.level == "error" for finding in findings):
        return 1
    print("Ready.")
    return 0


def _prepare_install(config_path: str | None, args: list[str]) -> int:
    options = {
        "python": sys.executable,
        "program": "",
        "agent-dir": os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents"),
        "template": "",
        "home": os.path.expanduser("~"),
    }
    index = 0
    while index < len(args):
        token = args[index]
        if not token.startswith("--") or index + 1 >= len(args):
            raise ConfigError("prepare-install could not parse its options")
        key = token[2:]
        if key not in options:
            raise ConfigError(f"unknown option {token}")
        options[key] = args[index + 1]
        index += 2
    if not options["program"] or not options["template"]:
        raise ConfigError("prepare-install needs --program and --template")
    settings = load_config(config_path)
    actions = prepare_agents(
        settings,
        python_bin=options["python"],
        program=options["program"],
        agent_dir=options["agent-dir"],
        template_path=options["template"],
        home=options["home"],
    )
    for action, label in actions:
        print(f"{action} {label}")
    return 0


def _take_config(argv: list[str]) -> tuple[str | None, list[str]]:
    config_path = None
    rest = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--config":
            if index + 1 >= len(argv):
                raise ConfigError("--config needs a path")
            config_path = argv[index + 1]
            index += 2
            continue
        if token.startswith("--config="):
            config_path = token.split("=", 1)[1]
            index += 1
            continue
        rest.append(token)
        index += 1
    if config_path is None and not os.environ.get("CODEX_AGENT_BRIDGE_CONFIG"):
        # load_config falls back to the default path. Keep that behavior.
        return None, rest
    return config_path, rest


def _require_no_extra(args: list[str]) -> None:
    if len(args) != 1:
        raise ConfigError(f"{args[0]} does not take extra arguments")


if __name__ == "__main__":
    raise SystemExit(main())
