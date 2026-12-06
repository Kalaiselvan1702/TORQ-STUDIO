"""Durable SQLite persistence and versioned artifact storage for TORQ STUDIO."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from torq_studio.persistence.artifact_store import (
        ArtifactEnvelope,
        ArtifactStore,
        compute_content_hash,
    )
    from torq_studio.persistence.factory_store import (
        MIGRATIONS,
        SCHEMA_VERSION,
        ConcurrencyConflictError,
        FactoryStore,
    )

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "ArtifactEnvelope": ("torq_studio.persistence.artifact_store", "ArtifactEnvelope"),
    "ArtifactStore": ("torq_studio.persistence.artifact_store", "ArtifactStore"),
    "compute_content_hash": ("torq_studio.persistence.artifact_store", "compute_content_hash"),
    "MIGRATIONS": ("torq_studio.persistence.factory_store", "MIGRATIONS"),
    "SCHEMA_VERSION": ("torq_studio.persistence.factory_store", "SCHEMA_VERSION"),
    "ConcurrencyConflictError": (
        "torq_studio.persistence.factory_store",
        "ConcurrencyConflictError",
    ),
    "FactoryStore": ("torq_studio.persistence.factory_store", "FactoryStore"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = import_module(target[0])
    value = getattr(mod, target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted([*globals(), *__all__])


__all__ = [
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "ArtifactEnvelope",
    "ArtifactStore",
    "ConcurrencyConflictError",
    "FactoryStore",
    "compute_content_hash",
]
