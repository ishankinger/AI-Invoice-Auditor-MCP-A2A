from pathlib import Path
import os
from typing import Any

import yaml

MODULE_PATH = Path(__file__).resolve()
DEFAULT_RULES_PATH = next(
    (
        parent / "config" / "rules.yaml"
        for parent in MODULE_PATH.parents
        if (parent / "config" / "rules.yaml").is_file()
    ),
    Path("/config/rules.yaml"),
)


class RuleLoadError(RuntimeError):
    """Raised when the rules configuration cannot be loaded."""



def load_rules(path: str | Path | None = None) -> dict[str, Any]:
    """Load invoice validation rules from the YAML rules configuration file."""

    rules_path = Path(path or os.getenv("RULES_FILE") or DEFAULT_RULES_PATH)

    if not rules_path.is_file():
        raise RuleLoadError(f"Rules configuration file not found: {rules_path}")


    with rules_path.open("r", encoding="utf-8") as file:
        rules = yaml.safe_load(file) or {}

    if not isinstance(rules, dict):
        raise RuleLoadError(f"Rules configuration must be a YAML mapping: {rules_path}")

    return rules
