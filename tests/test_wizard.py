"""Tests for the interactive wizard.

The rule these exist for: **client work must default to read-only.** Widening access on
someone else's data should require answering a question, not tabbing past a default. That
rule lives in the wizard, so it has to be pinned here.
"""

from __future__ import annotations

import io
from collections.abc import Iterator

import pytest
from rich.console import Console

from bqlooker.config import Settings
from bqlooker.environment import Environment
from bqlooker.wizard import run_wizard


class ScriptedPrompts:
    """Feeds the wizard a fixed sequence of answers instead of a human."""

    def __init__(self, answers: list[str], confirmations: list[bool]) -> None:
        self._answers: Iterator[str] = iter(answers)
        self._confirmations: Iterator[bool] = iter(confirmations)
        self.asked: list[str] = []
        self.confirmed: list[str] = []

    def ask(self, prompt: str = "", **kwargs: object) -> str:
        self.asked.append(prompt)
        try:
            answer = next(self._answers)
        except StopIteration:  # pragma: no cover - a scripting mistake in a test
            raise AssertionError(f"wizard asked an unscripted question: {prompt!r}") from None
        # An empty scripted answer means "accept the offered default", the way pressing
        # enter does.
        if answer == "" and "default" in kwargs:
            return str(kwargs["default"])
        return answer

    def confirm(self, prompt: str = "", **kwargs: object) -> bool:
        self.confirmed.append(prompt)
        try:
            return next(self._confirmations)
        except StopIteration:  # pragma: no cover - a scripting mistake in a test
            raise AssertionError(f"wizard asked an unscripted confirmation: {prompt!r}") from None


@pytest.fixture
def console() -> Console:
    """A console writing to an in-memory buffer.

    Deliberately not the null device: opening it uses the platform's default encoding, which
    on Windows is cp1252 and cannot encode the arrows the preview table prints.
    """
    return Console(file=io.StringIO(), width=100)


def _run(
    monkeypatch: pytest.MonkeyPatch,
    console: Console,
    settings: Settings,
    answers: list[str],
    confirmations: list[bool],
) -> tuple[Environment, ScriptedPrompts]:
    scripted = ScriptedPrompts(answers, confirmations)
    monkeypatch.setattr("bqlooker.wizard.Prompt.ask", scripted.ask)
    monkeypatch.setattr("bqlooker.wizard.Confirm.ask", scripted.confirm)
    return run_wizard(console, settings, "standard"), scripted


def test_client_work_defaults_to_read_only(
    monkeypatch: pytest.MonkeyPatch, console: Console, settings: Settings
) -> None:
    environment, _ = _run(
        monkeypatch,
        console,
        settings,
        answers=["Acme Q3", "acme", "acme-analytics-4821", "US", "Acme Corp", "ry@example.com"],
        confirmations=[True, False],  # is a client? yes.  needs write? no.
    )

    assert environment.consultant_role == "READER"
    assert [grant.role for grant in environment.consultant_grants()] == ["READER"]


def test_client_work_only_gets_write_access_when_explicitly_confirmed(
    monkeypatch: pytest.MonkeyPatch, console: Console, settings: Settings
) -> None:
    environment, scripted = _run(
        monkeypatch,
        console,
        settings,
        answers=["Acme Q3", "acme", "acme-analytics-4821", "US", "Acme Corp", "ry@example.com"],
        confirmations=[True, True],  # is a client? yes.  needs write? yes.
    )

    assert environment.consultant_role == "WRITER"
    assert any("write access" in prompt for prompt in scripted.confirmed)


def test_an_internal_environment_gets_write_access_without_being_asked(
    monkeypatch: pytest.MonkeyPatch, console: Console, settings: Settings
) -> None:
    # It is the operator's own project; asking permission to write to it is noise.
    environment, scripted = _run(
        monkeypatch,
        console,
        settings,
        answers=["Wolfpack Internal", "wolfpack", "wp-analytics-1", "US", "ry@example.com"],
        confirmations=[False],  # is a client? no.
    )

    assert environment.consultant_role == "WRITER"
    assert environment.client_name == ""
    assert not any("write access" in prompt for prompt in scripted.confirmed)


def test_no_consultant_email_means_no_grant_and_no_write_question(
    monkeypatch: pytest.MonkeyPatch, console: Console, settings: Settings
) -> None:
    environment, scripted = _run(
        monkeypatch,
        console,
        settings,
        answers=["Acme Q3", "acme", "acme-analytics-4821", "US", "Acme Corp", ""],
        confirmations=[True],  # is a client? yes. No email, so no write question.
    )

    assert environment.consultant_email == ""
    assert environment.consultant_grants() == []
    assert not any("write access" in prompt for prompt in scripted.confirmed)


def test_the_slug_defaults_to_a_slugified_display_name(
    monkeypatch: pytest.MonkeyPatch, console: Console, settings: Settings
) -> None:
    environment, _ = _run(
        monkeypatch,
        console,
        settings,
        answers=["Acme Corp. — Q3 Analysis", "", "acme-analytics-4821", "US", ""],
        confirmations=[False],
    )

    assert environment.slug == "acme_corp_q3_analysis"


def test_the_wizard_writes_nothing_on_its_own(
    monkeypatch: pytest.MonkeyPatch, console: Console, settings: Settings
) -> None:
    # Collecting configuration and mutating state are separate concerns; the caller saves.
    _run(
        monkeypatch,
        console,
        settings,
        answers=["Acme Q3", "acme", "acme-analytics-4821", "US", ""],
        confirmations=[False],
    )

    assert Environment.list_slugs(settings) == []
