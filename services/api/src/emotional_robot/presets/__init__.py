"""Versioned, editable starter cards. Imported dictionaries never share mutable state."""

import json
from importlib.resources import files


def load_reigen_preset() -> dict:
    return json.loads(files(__package__).joinpath("reigen.json").read_text(encoding="utf-8"))


def load_isla_preset() -> dict:
    return json.loads(files(__package__).joinpath("isla.json").read_text(encoding="utf-8"))
