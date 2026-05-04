"""Unit tests for teams_bot.telemetry."""
from __future__ import annotations

import importlib
import logging
import sys

import pytest


def test_emit_event_calls_logger_info_with_extras(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Re-import to reset the singleton state across tests.
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    if "teams_bot.telemetry" in sys.modules:
        del sys.modules["teams_bot.telemetry"]
    telemetry = importlib.import_module("teams_bot.telemetry")

    captured: list[tuple[str, dict]] = []

    def fake_info(msg: str, *args: object, extra: dict | None = None, **_kw: object) -> None:  # noqa: ARG001
        captured.append((msg, extra or {}))

    logger = telemetry.get_logger()
    monkeypatch.setattr(logger, "info", fake_info)

    telemetry.emit_event(
        telemetry.EVT_CLARIFIER_ASKED,
        {"slot": "surface", "asked_count": 0},
        {"ms": 12.5},
    )

    assert len(captured) == 1
    name, extra = captured[0]
    assert name == telemetry.EVT_CLARIFIER_ASKED
    assert extra["custom_dimensions"] == {"slot": "surface", "asked_count": 0}
    assert extra["custom_measurements"] == {"ms": 12.5}


def test_emit_event_handles_missing_properties_and_measurements(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    if "teams_bot.telemetry" in sys.modules:
        del sys.modules["teams_bot.telemetry"]
    telemetry = importlib.import_module("teams_bot.telemetry")

    captured: list[dict] = []

    def fake_info(msg: str, *args: object, extra: dict | None = None, **_kw: object) -> None:  # noqa: ARG001
        captured.append(extra or {})

    logger = telemetry.get_logger()
    monkeypatch.setattr(logger, "info", fake_info)

    telemetry.emit_event("foo")

    assert captured == [{"custom_dimensions": {}, "custom_measurements": {}}]


def test_import_without_connection_string_does_not_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    if "teams_bot.telemetry" in sys.modules:
        del sys.modules["teams_bot.telemetry"]
    telemetry = importlib.import_module("teams_bot.telemetry")
    # First get_logger() call configures the singleton; should not raise even
    # though azure-monitor-opentelemetry may not be installed.
    logger = telemetry.get_logger()
    assert isinstance(logger, logging.Logger)
    assert logger.name == "teams_bot"


def test_get_logger_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    if "teams_bot.telemetry" in sys.modules:
        del sys.modules["teams_bot.telemetry"]
    telemetry = importlib.import_module("teams_bot.telemetry")
    a = telemetry.get_logger()
    b = telemetry.get_logger()
    assert a is b
