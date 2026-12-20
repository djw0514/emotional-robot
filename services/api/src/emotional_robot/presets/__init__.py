"""Versioned, editable starter cards. Imported dictionaries never share mutable state."""

import json
from importlib.resources import files


def load_reigen_preset() -> dict:
    return json.loads(files(__package__).joinpath("reigen.json").read_text(encoding="utf-8"))


def load_isla_preset() -> dict:
    return json.loads(files(__package__).joinpath("isla.json").read_text(encoding="utf-8"))


def load_shiroha_preset() -> dict:
    return json.loads(files(__package__).joinpath("shiroha.json").read_text(encoding="utf-8"))


# Keys identify per-user installation receipts. Editing a card never changes its key.
DEFAULT_PRESET = "reigen"
PRESET_LOADERS = {
    "reigen": load_reigen_preset,
    "isla": load_isla_preset,
    "shiroha": load_shiroha_preset,
}
