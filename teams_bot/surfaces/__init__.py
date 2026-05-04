"""Per-surface agent enumeration modules.

Re-exports each ``list_<surface>_agents`` coroutine. Imports are wrapped in
try/except so partially-implemented surfaces during the parallel Phase 3
build-out do not break the package import.
"""
from __future__ import annotations

try:
    from .foundry import list_foundry_agents
except ImportError:
    list_foundry_agents = None  # type: ignore[assignment]

try:
    from .copilot_studio import list_copilot_studio_agents
except ImportError:
    list_copilot_studio_agents = None  # type: ignore[assignment]

try:
    from .fabric import list_fabric_agents
except ImportError:
    list_fabric_agents = None  # type: ignore[assignment]

try:
    from .teams import list_teams_agents
except ImportError:
    list_teams_agents = None  # type: ignore[assignment]

__all__ = [
    "list_foundry_agents",
    "list_copilot_studio_agents",
    "list_fabric_agents",
    "list_teams_agents",
]
