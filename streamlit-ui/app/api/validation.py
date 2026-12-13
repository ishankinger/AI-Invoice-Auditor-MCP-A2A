"""HTTP client for reviewer revalidation through the agent API.

The API gateway runs revalidation through the orchestrator agent, which calls
the validation, reporting, and indexing agents over A2A.
"""

import os
import httpx

REVALIDATION_TIMEOUT_SECONDS = 900.0


class ValidationAPIError(RuntimeError):
    """Raised when the invoice validation API cannot complete a run."""


def revalidate_invoice(payload: dict) -> dict:
    """Submit the edited invoice for revalidation by the agent workflow."""
    base_url = os.getenv("AGENT_BASE_URL", "http://localhost:8000").rstrip("/")
    try:
        response = httpx.post(
            f"{base_url}/validate",
            json=payload,
            timeout=REVALIDATION_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise ValidationAPIError("The validation agent returned an invalid response.")
        return result
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text
        try:
            detail = exc.response.json().get("detail", detail)
        except ValueError:
            pass
        raise ValidationAPIError(f"Validation failed: {detail}") from exc
    except httpx.HTTPError as exc:
        raise ValidationAPIError("Could not connect to the invoice validation agent.") from exc
