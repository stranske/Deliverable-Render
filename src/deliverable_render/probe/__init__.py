"""Offline capability probe for locked-down delivery environments."""

from __future__ import annotations

import sys
from types import ModuleType

__all__ = ["build_probe"]


def build_probe(include_pyodide_stage: bool = True) -> str:
    """Build the probe HTML, loading the implementation on first use."""
    from .build_probe import build_probe as build

    return build(include_pyodide_stage=include_pyodide_stage)


class _ProbePackage(ModuleType):
    def __setattr__(self, name: str, value: object) -> None:
        if (
            name == "build_probe"
            and isinstance(value, ModuleType)
            and value is sys.modules.get(f"{__name__}.build_probe")
        ):
            # Importlib registers the child in sys.modules before binding it here. Keeping the
            # function means ``import ...build_probe as x`` yields it; use import_module for
            # the module itself.
            return
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _ProbePackage
