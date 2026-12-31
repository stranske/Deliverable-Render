"""Offline capability probe for locked-down delivery environments."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["build_probe"]

if TYPE_CHECKING:
    from deliverable_render.probe.build_probe import build_probe as build_probe


def __getattr__(name: str) -> object:
    if name == "build_probe":
        from deliverable_render.probe.build_probe import build_probe

        return build_probe
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
