"""App Insights custom-event emission (WI-06).

A thin wrapper around stdlib :mod:`logging` that — when
``APPLICATIONINSIGHTS_CONNECTION_STRING`` is set — opportunistically attaches
the ``azure-monitor-opentelemetry`` distro so structured ``custom_dimensions``
on the log record flow through to App Insights as custom events.

Design notes:

* Singleton logger named ``teams_bot``. First call to :func:`get_logger`
  configures it; subsequent calls reuse the same instance.
* The Azure Monitor distro is **optional**: missing SDK or missing connection
  string is logged once at WARNING and the module continues to work as
  stdlib-logging-only.
* :func:`emit_event` shapes the log record so the OpenTelemetry log handler
  picks up the dict as ``custom_dimensions`` / ``custom_measurements``
  (the App Insights field names the distro maps onto). Non-App-Insights
  consumers (local dev, tests) just see a structured INFO line.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Any

# --- Custom event names ------------------------------------------------------

EVT_CLARIFIER_ASKED = "clarifier.asked"
EVT_CLARIFIER_DROPOFF = "clarifier.dropoff"
EVT_SURFACE_LATENCY = "surface.latency"
EVT_SURFACE_THROTTLED = "surface.throttled"
EVT_SURFACE_ERROR = "surface.error"
EVT_VERIFY_STATE_FAILED = "card_state.verify_failed"


_LOGGER_NAME = "teams_bot"
_lock = threading.Lock()
_configured = False
_azure_monitor_warned = False


def _try_attach_azure_monitor(logger: logging.Logger) -> None:
    """Best-effort attach of the Azure Monitor OpenTelemetry distro.

    Failures (missing package, malformed connection string, runtime error)
    log a single WARNING and degrade silently to stdlib logging.
    """
    global _azure_monitor_warned

    conn = os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING")
    if not conn:
        return
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor

        configure_azure_monitor(connection_string=conn, logger_name=_LOGGER_NAME)
    except Exception as exc:  # noqa: BLE001 — telemetry must never break the app
        if not _azure_monitor_warned:
            logger.warning(
                "azure-monitor-opentelemetry unavailable (%s); "
                "telemetry will use stdlib logging only",
                exc,
            )
            _azure_monitor_warned = True


def get_logger() -> logging.Logger:
    """Return the singleton ``teams_bot`` logger, configuring on first call."""
    global _configured

    logger = logging.getLogger(_LOGGER_NAME)
    if _configured:
        return logger

    with _lock:
        if _configured:
            return logger
        _try_attach_azure_monitor(logger)
        _configured = True
    return logger


def emit_event(
    name: str,
    properties: dict[str, Any] | None = None,
    measurements: dict[str, Any] | None = None,
) -> None:
    """Emit an App Insights custom event via the configured logger.

    Properties land in ``custom_dimensions`` (string-typed in App Insights);
    measurements land in ``custom_measurements`` (numeric-typed). Either may
    be ``None``.
    """
    logger = get_logger()
    extra = {
        "custom_dimensions": dict(properties or {}),
        "custom_measurements": dict(measurements or {}),
    }
    logger.info(name, extra=extra)
