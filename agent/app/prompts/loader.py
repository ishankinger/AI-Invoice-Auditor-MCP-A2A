"""Load prompt strings stored as JSON in this directory."""
import json
from pathlib import Path


PROMPT_DIR = Path(__file__).resolve().parent


def load_prompt(filename: str, key: str = "prompt") -> str:
    path = PROMPT_DIR / filename
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        prompt = data[key]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise RuntimeError(f"Unable to load prompt '{path}'") from exc
    if not isinstance(prompt, str) or not prompt.strip():
        raise RuntimeError(f"Prompt '{path}' must contain a non-empty string at '{key}'")
    return prompt
