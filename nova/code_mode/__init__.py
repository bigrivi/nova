"""Code Mode: run model-written JavaScript against a host tool bridge."""

import importlib.util

from nova.code_mode.catalog import CatalogEntry, ToolCatalog
from nova.code_mode.runtime import CodeModeLimits, execute_js
from nova.code_mode.service import CodeModeService


def is_available() -> bool:
    """Whether the QuickJS runtime is installed and Code Mode can run."""
    return importlib.util.find_spec("quickjs_rs") is not None


__all__ = [
    "CatalogEntry",
    "CodeModeLimits",
    "CodeModeService",
    "ToolCatalog",
    "execute_js",
    "is_available",
]
