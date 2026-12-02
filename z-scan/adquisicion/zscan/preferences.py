"""Remember verified device selections per Windows user, never camera handles."""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4


def preferences_path() -> Path:
    """Local state is separate from measurement folders and OneDrive copies."""
    directory = os.environ.get("ZSCAN_STATE_DIR")
    return (Path(directory) if directory else Path.home() / ".igor_zscan") / "devices.json"


def load_preferences(path: Path | None = None) -> dict[str, str]:
    try:
        data = json.loads((path or preferences_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    result = {key: value.strip() for key, value in data.items()
              if key in {"backend", "camera_serial", "stage_serial", "stage_backend", "save_png"}
              and isinstance(value, str)}
    if result.get("backend") not in {"Simulation", "Hardware"}:
        result.pop("backend", None)
    if result.get("stage_backend") not in {"TDC001 / APT", "KDC101 / XA"}:
        result.pop("stage_backend", None)
    if result.get("save_png", "false").lower() not in {"true", "false"}:
        result.pop("save_png", None)
    # Preserve old KDC101 preferences when migrating files with no driver field.
    if "stage_backend" not in result and result.get("stage_serial", "").startswith("27"):
        result["stage_backend"] = "KDC101 / XA"
    return result


def save_preferences(data: dict[str, str], path: Path | None = None) -> None:
    destination = path or preferences_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".devices_{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
