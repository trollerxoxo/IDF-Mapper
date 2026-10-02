"""Material mapping — stub for v1."""

from __future__ import annotations

from pathlib import Path


class MaterialMapper:
    """Placeholder: construction/material remapping is out of scope for v1."""

    def apply(self, template_path: str | Path, source_path: str | Path) -> None:
        raise NotImplementedError(
            "MaterialMapper is a stub in v1 — footprint mapping only."
        )
