"""Offline capability probe for locked-down delivery environments."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

__all__ = ["build_probe"]

if TYPE_CHECKING:
    from deliverable_render.probe.build_probe import build_probe as build_probe


def _build_probe_lazy(include_pyodide_stage: bool = True) -> str:
    """Lazy wrapper so the ``build_probe`` submodule does not replace this export."""
    from importlib import import_module

    impl_module = import_module(".build_probe", package=__name__)
    result = cast(
        str,
        impl_module.build_probe(include_pyodide_stage=include_pyodide_stage),
    )
    globals()["build_probe"] = _build_probe_lazy
    return result


build_probe = _build_probe_lazy
