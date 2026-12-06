"""TORQ STUDIO Factory Workbench Web API & UI Layer (Phase 9)."""

from torq_studio.ui.router import create_studio_router, mount_studio_workbench
from torq_studio.ui.service_adapter import StudioWorkbenchService

__all__ = [
    "StudioWorkbenchService",
    "create_studio_router",
    "mount_studio_workbench",
]
