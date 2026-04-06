from __future__ import annotations

import time
from typing import Optional, Tuple

import requests

from .config import FiveSimConfig, load_fivesim_config
from .models import FiveSimNumber, FiveSimOrder, FiveSimSMS


class FiveSimAPIError(RuntimeError):
    """Raised when 5sim returns an error or invalid response."""


class FiveSimService:
    """Production-minded 5sim client with small, CLI-friendly surface."""

    def __init__(self, config: FiveSimConfig | None = None):
        self.config = config or load_fivesim_config()
        self.session = requests.Session()

    # Public API -----------------------------------------------------------
    def get_balance(self) -> Optional[float]:
        payload = self._request("GET", "/v1/user/profile")
        if not isinstance(payload, dict):
            return None
        return payload.get("balance")

    def get_number(
        self,
        *,
        country: Optional[str] = None,
        product: Optional[str] = None,
        operator: Optional[str] = None,
        reuse: bool = False,
        max_price: float | None = None,
    ) -> FiveSimNumber:
        """Buy an activation number."""
        country = country or self.config.default_country
        product = product or self.config.default_product
        operator = operator or self.config.default_operator or "any"

        params = {}
        if reuse:
            params["reuse"] = 1
        if max_price is not None:
            params["maxPrice"] = max_price

        data = self._request(
            "GET",
            f"/v1/user/buy/activation/{country}/{operator}/{product}",
            params=params,
        )
        if not isinstance(data, dict):
            raise FiveSimAPIError("Unexpected buy response.")
        if "message" in data and "no free phones" in str(data["message"]).lower():
            raise FiveSimAPIError("No numbers available right now.")
        if "phone" not in data:
            raise FiveSimAPIError(data.get("message") or "Unexpected buy response.")

        return FiveSimNumber(
            phone_number=data.get("phone"),
            order_id=str(data.get("id")),
            country=data.get("country"),
            product=data.get("product"),
            operator=data.get("operator"),
            price=_to_float(data.get("price")),
            status=data.get("status") or "PENDING",
        )

    def check_order(self, order_id: str) -> FiveSimOrder:
        data = self._request("GET", f"/v1/user/check/{order_id}")
        return _order_from_payload(data)

    def get_sms(self, order_id: str) -> Tuple[list[FiveSimSMS], Optional[str]]:
        """Return sms list and best-effort code parsed from text."""
        order = self.check_order(order_id)
        sms = order.sms or []
        code = _extract_code(sms)
        return sms, code

    def cancel_order(self, order_id: str) -> bool:
        data = self._request("GET", f"/v1/user/cancel/{order_id}")
        status = (data or {}).get("status") if isinstance(data, dict) else None
        return status in {"CANCELED", "CANCELLED", "CANCELED_BY_USER"}

    def finish_order(self, order_id: str) -> bool:
        data = self._request("GET", f"/v1/user/finish/{order_id}")
        status = (data or {}).get("status") if isinstance(data, dict) else None
        return status == "FINISHED"

    # Internal helpers -----------------------------------------------------
    def _request(self, method: str, path: str, params: dict | None = None) -> dict:
        if not self.config.api_key:
            raise FiveSimAPIError("Missing FIVESIM_API_KEY.")

        url = f"{self.config.base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Accept": "application/json",
        }

        last_err = None
        for attempt in range(1, self.config.max_retries + 1):
            try:
                resp = self.session.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    timeout=self.config.request_timeout,
                )
                if resp.status_code >= 400:
                    err = _extract_error(resp)
                    raise FiveSimAPIError(err)
                try:
                    return resp.json()
                except Exception:
                    text = resp.text.strip()
                    if text:
                        return {"message": text}
                    raise FiveSimAPIError("Invalid JSON from 5sim.")
            except (requests.RequestException, FiveSimAPIError) as exc:
                last_err = exc
                if attempt >= self.config.max_retries:
                    break
                # modest linear backoff
                time.sleep(1.0 * attempt)
        raise FiveSimAPIError(str(last_err) if last_err else "Unknown 5sim error")


# Helpers ----------------------------------------------------------------------
def _extract_error(resp) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            if "message" in data:
                return f"{resp.status_code}: {data['message']}"
            if "error" in data:
                return f"{resp.status_code}: {data['error']}"
    except Exception:
        pass
    text = resp.text.strip()
    if text:
        return f"{resp.status_code}: {text}"
    return f"{resp.status_code}: {resp.reason}"


def _to_float(val) -> Optional[float]:
    try:
        return float(val)
    except Exception:
        return None


def _order_from_payload(data) -> FiveSimOrder:
    if not isinstance(data, dict):
        raise FiveSimAPIError("Unexpected order response.")
    sms_raw = data.get("sms") or []
    sms_items = []
    for item in sms_raw:
        if not isinstance(item, dict):
            continue
        sms_items.append(
            FiveSimSMS(
                text=item.get("text") or "",
                code=item.get("code"),
                sender=item.get("sender"),
                created_at=item.get("created_at") or item.get("date"),
            )
        )
    return FiveSimOrder(
        order_id=str(data.get("id")),
        phone_number=data.get("phone") or "",
        country=data.get("country"),
        operator=data.get("operator"),
        product=data.get("product"),
        price=_to_float(data.get("price")),
        status=data.get("status") or "",
        sms=sms_items,
        created_at=data.get("created_at"),
        expires_at=data.get("expires"),
    )


def _extract_code(messages: list[FiveSimSMS]) -> Optional[str]:
    for msg in reversed(messages):
        text = msg.text or ""
        if msg.code:
            return str(msg.code)
        code = _find_digits(text)
        if code:
            return code
    return None


def _find_digits(text: str) -> Optional[str]:
    import re

    m = re.search(r"\b(\d{4,8})\b", text)
    return m.group(1) if m else None
