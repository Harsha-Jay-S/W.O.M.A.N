"""Guard against non-interactive auto-execution (the --yes / tty footgun)."""

import pytest

import woman_revamp.cli as cli


# ── Unit: the pure decision helper ────────────────────────────────────────────

@pytest.mark.parametrize(
    "interactive,yes,danger,expected",
    [
        (True,  False, 0.0,  "prompt"),   # normal interactive → show menu
        (True,  True,  0.0,  "execute"),  # --yes at a tty → skip menu, run
        (False, False, 0.0,  "print"),    # piped, no --yes → DON'T run (footgun closed)
        (False, True,  0.0,  "execute"),  # piped + --yes → opt-in run
        (False, True,  0.90, "refuse"),   # piped + --yes + dangerous → refuse
        (True,  True,  0.90, "execute"),  # tty + --yes → run (user is watching)
    ],
)
def test_resolve_action_mode(interactive, yes, danger, expected):
    assert cli.resolve_action_mode(interactive, yes, danger) == expected


# ── Integration: the wiring inside main() ─────────────────────────────────────

class _FakeCompleted:
    returncode = 0


def _run(monkeypatch, argv, *, interactive):
    """Run cli.main(argv) with subprocess.run captured and stdin tty faked."""
    calls = []
    monkeypatch.setattr(
        cli.subprocess, "run", lambda *a, **k: calls.append((a, k)) or _FakeCompleted()
    )
    monkeypatch.setattr(
        cli.sys, "stdin",
        type("_S", (), {"isatty": staticmethod(lambda: interactive)})(),
    )
    # Avoid writing to ~/.cache during the execute path.
    import woman_revamp.query_history as qh
    monkeypatch.setattr(qh, "append_history", lambda *a, **k: None)
    rc = cli.main(argv)
    return rc, calls


def test_noninteractive_without_yes_does_not_execute(monkeypatch):
    rc, calls = _run(monkeypatch, ["find", "python", "files"], interactive=False)
    assert calls == [], "command must NOT run non-interactively without --yes"
    assert rc == 0


def test_noninteractive_with_yes_executes(monkeypatch):
    rc, calls = _run(monkeypatch, ["--yes", "find", "python", "files"], interactive=False)
    assert len(calls) == 1, "command should run when --yes is passed"


@pytest.mark.parametrize(
    "flags,result,expected_status,expected_calls",
    [
        ([], "echo fixture", 0, 0),
        (["--dry-run", "--yes"], "echo fixture", 0, 0),
        (["--yes"], "echo fixture", 0, 1),
        ([], "", 1, 0),
        (["--yes"], "```sh\necho fixture\n```", 1, 0),
    ],
)
def test_ai_fallback_uses_the_same_execution_guard(
    monkeypatch, flags, result, expected_status, expected_calls
):
    monkeypatch.setattr(cli, "rank_candidates", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        cli.WomanConfig, "load", lambda: cli.WomanConfig(ai_provider="openai")
    )
    monkeypatch.setattr(
        "woman_revamp.indexer.providers.fetch_provider_text", lambda *args: result
    )
    rc, calls = _run(monkeypatch, [*flags, "fixture query"], interactive=False)
    assert rc == expected_status
    assert len(calls) == expected_calls


def test_json_is_clean_with_redirected_output(monkeypatch, capsys):
    import json

    monkeypatch.setattr(
        cli, "run_setup", lambda: pytest.fail("setup prompted during JSON query")
    )
    monkeypatch.setattr(
        cli, "show_banner", lambda: pytest.fail("banner printed during JSON query")
    )
    monkeypatch.setattr(cli, "auto_detect_lean_mode", lambda: False)
    rc, calls = _run(monkeypatch, ["--json", "find python files"], interactive=True)
    assert rc == 0
    assert calls == []
    assert isinstance(json.loads(capsys.readouterr().out), list)


def test_plain_confirmation_eof_cancels(monkeypatch):
    import sys

    from woman_revamp.ui import prompt_command_action

    def eof(prompt):
        raise EOFError

    monkeypatch.setitem(sys.modules, "questionary", None)
    monkeypatch.setattr("builtins.input", eof)
    assert prompt_command_action("echo fixture") == "cancel"


def test_redo_requires_interactive_confirmation(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        "woman_revamp.query_history.last_executed",
        lambda: SimpleNamespace(rendered="echo fixture"),
    )
    monkeypatch.setattr(
        cli, "prompt_command_action", lambda *args: pytest.fail("redo prompted")
    )
    rc, calls = _run(monkeypatch, ["redo"], interactive=False)
    assert rc == 0
    assert calls == []


def test_redo_review_never_executes(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        "woman_revamp.query_history.last_executed",
        lambda: SimpleNamespace(rendered="echo fixture"),
    )
    monkeypatch.setattr(cli.sys, "stdout", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli, "get_console", lambda: SimpleNamespace(print=lambda *a: None))
    monkeypatch.setattr("builtins.print", lambda *args, **kwargs: None)
    actions = iter(["review", "cancel"])
    monkeypatch.setattr(cli, "prompt_command_action", lambda *args: next(actions))
    rc, calls = _run(monkeypatch, ["redo"], interactive=True)
    assert rc == 0
    assert calls == []
