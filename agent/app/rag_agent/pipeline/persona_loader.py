"""Load the RAG assistant persona from the shared config directory."""
from pathlib import Path
import os
from typing import Any

import yaml


MODULE_PATH = Path(__file__).resolve()

DEFAULT_PERSONAS_PATH = next(
    (
        parent / "config" / "personas.yaml"
        for parent in MODULE_PATH.parents
        if (parent / "config" / "personas.yaml").is_file()
    ),
    Path("/config/personas.yaml"),
)


class PersonaLoadError(RuntimeError):
    """Raised when the RAG persona configuration cannot be loaded."""


def load_rag_persona(path: str | Path | None = None) -> str:
    """Return the configured RAG persona instructions."""
    personas_path = Path(
        path or os.getenv("PERSONAS_FILE") or DEFAULT_PERSONAS_PATH
    )
    try:
        with personas_path.open("r", encoding="utf-8") as file:
            config: Any = yaml.safe_load(file)
    except (OSError, yaml.YAMLError) as exc:
        raise PersonaLoadError(
            f"Unable to load persona configuration: {personas_path}"
        ) from exc

    persona = (config or {}).get("rag_assistant") if isinstance(config, dict) else None
    if not isinstance(persona, dict):
        raise PersonaLoadError(
            f"Persona configuration must contain a 'rag_assistant' mapping: {personas_path}"
        )

    role = persona.get("role")
    instructions = persona.get("instructions")
    if not isinstance(role, str) or not role.strip():
        raise PersonaLoadError("The rag_assistant persona needs a non-empty role")
    if not isinstance(instructions, str) or not instructions.strip():
        raise PersonaLoadError(
            "The rag_assistant persona needs non-empty instructions"
        )

    return f"Role: {role.strip()}\n\nPersona instructions:\n{instructions.strip()}"
