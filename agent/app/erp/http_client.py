import os
from typing import Any
from urllib.parse import quote

import httpx

DEFAULT_BASE_URL = "http://localhost:8001"
DEFAULT_TIMEOUT_SECONDS = 10.0

DEFAULT_PO_PATH = "/po/{po_number}"
DEFAULT_VENDOR_PATH = "/vendor/{vendor_id}"
DEFAULT_SKU_PATH = "/sku/{item_code}"

# Mock ERP responses may wrap the record inside one of these keys.
WRAPPER_KEYS = ("data", "record", "result")


class ERPInterfaceError(RuntimeError):
    pass


class MockERPHttpClient:
    """Reads ERP master data from the mock ERP REST service.

    Endpoints (relative to ERP_BASE_URL, default http://localhost:8001):
        GET /po/{po_id}
        GET /vendor/{vendor_id}
        GET /sku/{item_code}

    A 404 response means "record does not exist" and yields None, which lets
    the business reference checks report a missing PO/vendor/SKU instead of a
    technical failure.
    """

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float | None = None,
    ):
        self.base_url = (
            base_url
            or os.getenv("ERP_BASE_URL", DEFAULT_BASE_URL)
        ).rstrip("/")

        if timeout is None:
            try:
                timeout = float(
                    os.getenv(
                        "ERP_TIMEOUT_SECONDS",
                        str(DEFAULT_TIMEOUT_SECONDS),
                    )
                )
            except ValueError:
                timeout = DEFAULT_TIMEOUT_SECONDS

        self.timeout = timeout

        self.po_path = os.getenv("ERP_PO_PATH", DEFAULT_PO_PATH)
        self.vendor_path = os.getenv("ERP_VENDOR_PATH", DEFAULT_VENDOR_PATH)
        self.sku_path = os.getenv("ERP_SKU_PATH", DEFAULT_SKU_PATH)

        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout,
            headers={"Accept": "application/json"},
        )

    def _build_path(self, template: str, placeholder: str, identifier: Any) -> str:
        value = quote(str(identifier).strip(), safe="")
        path = template.replace("{" + placeholder + "}", value)

        if not path.startswith("/"):
            path = "/" + path

        return path

    def _get(
        self,
        template: str,
        placeholder: str,
        identifier: Any,
        resource: str,
    ) -> dict[str, Any] | None:
        if identifier is None or not str(identifier).strip():
            return None

        path = self._build_path(template, placeholder, identifier)

        try:
            response = self._client.get(path)
        except httpx.HTTPError as exc:
            raise ERPInterfaceError(
                f"ERP request for {resource} '{identifier}' failed: {exc}"
            ) from exc

        if response.status_code == 404:
            return None

        if response.status_code >= 400:
            raise ERPInterfaceError(
                f"ERP returned HTTP {response.status_code} for {resource} "
                f"'{identifier}' at {self.base_url}{path}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ERPInterfaceError(
                f"ERP returned a non-JSON body for {resource} '{identifier}'"
            ) from exc

        return self._unwrap(payload, resource, identifier)

    def _unwrap(
        self,
        payload: Any,
        resource: str,
        identifier: Any,
    ) -> dict[str, Any] | None:
        if payload is None:
            return None

        if isinstance(payload, list):
            payload = payload[0] if payload else None

            if payload is None:
                return None

        if not isinstance(payload, dict):
            raise ERPInterfaceError(
                f"ERP returned an unexpected payload for {resource} "
                f"'{identifier}'"
            )

        for key in WRAPPER_KEYS:
            nested = payload.get(key)

            if isinstance(nested, dict):
                return nested

            if isinstance(nested, list) and nested:
                if isinstance(nested[0], dict):
                    return nested[0]

        return payload

    def get_purchase_order(self, po_number: Any) -> dict[str, Any] | None:
        return self._get(self.po_path, "po_number", po_number, "purchase order")

    def get_vendor(self, vendor_id: Any) -> dict[str, Any] | None:
        return self._get(self.vendor_path, "vendor_id", vendor_id, "vendor")

    def get_sku(self, item_code: Any) -> dict[str, Any] | None:
        return self._get(self.sku_path, "item_code", item_code, "SKU")

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "MockERPHttpClient":
        return self

    def __exit__(self, *_exc_info) -> None:
        self.close()
