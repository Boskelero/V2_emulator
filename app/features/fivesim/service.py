from __future__ import annotations

import random
import time
from typing import Optional, Tuple

import requests

from .config import FiveSimConfig, load_fivesim_config
from .models import FiveSimNumber, FiveSimOrder, FiveSimPriceCandidate, FiveSimSMS


class FiveSimAPIError(RuntimeError):
    """Raised when 5sim returns an error or invalid response."""


class FiveSimPurchaseError(FiveSimAPIError):
    """Raised for safe, reasoned purchase failures in smart buy mode."""

    def __init__(self, reason: str, detail: str | None = None):
        self.reason = reason
        self.detail = detail
        message = reason if not detail else f"{reason}: {detail}"
        super().__init__(message)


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
        country = _normalize_key(country or self.config.default_country) or "any"
        product = _normalize_key(product or self.config.default_product) or "telegram"
        operator = _normalize_key(operator or self.config.default_operator) or "any"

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

    def get_price_candidates(
        self,
        *,
        product: Optional[str] = None,
        country: Optional[str] = None,
    ) -> list[FiveSimPriceCandidate]:
        target_product = _normalize_key(product or self.config.default_product) or "telegram"
        target_country = _normalize_key(country) if country else None
        params = {"product": target_product}
        if target_country and target_country != "any":
            params["country"] = target_country
        payload = self._request("GET", "/v1/guest/prices", params=params, requires_auth=False)
        return _collect_price_candidates(payload, target_product=target_product, target_country=target_country)

    def buy_cheapest_number_within_limit(
        self,
        *,
        product: Optional[str] = None,
        max_price: float | None = None,
        prefer_cheapest: bool | None = None,
        reuse: bool = False,
        logger=None,
    ) -> FiveSimNumber:
        if not self.config.api_key:
            raise FiveSimAPIError("Missing FIVESIM_API_KEY.")

        resolved_product = _normalize_key(product or self.config.default_product) or "telegram"
        resolved_max_price = float(max_price if max_price is not None else self.config.max_price_per_number)
        resolved_prefer_cheapest = self.config.prefer_cheapest if prefer_cheapest is None else bool(prefer_cheapest)

        if logger:
            logger.info("5sim max price: %s", resolved_max_price)

        try:
            candidates = self.get_price_candidates(product=resolved_product, country=None)
        except Exception as exc:
            if logger:
                logger.warning("no_price_data")
            raise FiveSimPurchaseError("no_price_data", _short_error(exc)) from exc

        if logger:
            logger.info("price candidates found: %s", len(candidates))

        if not candidates:
            if logger:
                logger.warning("no_price_data")
            raise FiveSimPurchaseError("no_price_data")

        filtered = [c for c in candidates if c.count > 0 and c.price <= resolved_max_price]
        if logger:
            logger.info("filtered candidates: %s", len(filtered))

        if not filtered:
            if logger:
                logger.warning("no_number_within_price_limit")
            raise FiveSimPurchaseError("no_number_within_price_limit")

        ordered = sorted(filtered, key=lambda item: (item.price, -item.count, item.country, item.operator))
        if resolved_prefer_cheapest:
            ordered = _prioritize_cheapest_candidates(ordered)

        first = ordered[0]
        if logger:
            logger.info(
                "selected cheapest: country=%s operator=%s price=%s",
                first.country,
                first.operator,
                first.price,
            )

        last_err: Exception | None = None
        for attempt, selected in enumerate(ordered, start=1):
            buy_operator = "any" if resolved_max_price is not None else selected.operator
            if logger:
                logger.info(
                    "buying number with maxPrice=%s country=%s operator=%s request_operator=%s attempt=%s/%s",
                    resolved_max_price,
                    selected.country,
                    selected.operator,
                    buy_operator,
                    attempt,
                    len(ordered),
                )
            try:
                number = self.get_number(
                    country=selected.country,
                    product=resolved_product,
                    operator=buy_operator,
                    reuse=reuse,
                    max_price=resolved_max_price,
                )
            except Exception as exc:
                last_err = exc
                continue

            if number.price is not None and number.price > resolved_max_price:
                if number.order_id:
                    try:
                        self.cancel_order(number.order_id)
                    except Exception:
                        pass
                last_err = FiveSimAPIError(
                    f"received price {number.price} above max_price_per_number {resolved_max_price}"
                )
                continue

            return number

        if logger:
            logger.warning("buy_failed_within_price_limit")
        raise FiveSimPurchaseError(
            "buy_failed_within_price_limit",
            _short_error(last_err) if last_err else None,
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
    def _request(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        *,
        requires_auth: bool = True,
    ):
        if requires_auth and not self.config.api_key:
            raise FiveSimAPIError("Missing FIVESIM_API_KEY.")

        url = f"{self.config.base_url}{path}"
        headers = {"Accept": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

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
def _prioritize_cheapest_candidates(candidates: list[FiveSimPriceCandidate]) -> list[FiveSimPriceCandidate]:
    if len(candidates) <= 1:
        return candidates
    ordered = list(candidates)
    cheapest_price = ordered[0].price
    tied_indexes = [idx for idx, item in enumerate(ordered) if abs(item.price - cheapest_price) < 1e-9]
    if len(tied_indexes) <= 1:
        return ordered
    top_pool = tied_indexes[:3]
    picked_index = random.choice(top_pool)
    if picked_index != 0:
        chosen = ordered.pop(picked_index)
        ordered.insert(0, chosen)
    return ordered


def _collect_price_candidates(
    payload,
    *,
    target_product: str,
    target_country: str | None,
) -> list[FiveSimPriceCandidate]:
    if not isinstance(payload, dict):
        return []

    out: list[FiveSimPriceCandidate] = []
    seen: set[tuple[str, str, str, float, int]] = set()

    def _append(country, product, operator, row) -> None:
        candidate = _candidate_from_price_row(country=country, product=product, operator=operator, row=row)
        if not candidate:
            return
        if candidate.product != target_product:
            return
        if target_country and target_country != "any" and candidate.country != target_country:
            return
        dedupe_key = (candidate.country, candidate.operator, candidate.product, candidate.price, candidate.count)
        if dedupe_key in seen:
            return
        seen.add(dedupe_key)
        out.append(candidate)

    # Shape A: country -> product -> operator -> {cost,count,rate}
    for country, by_product in payload.items():
        if not isinstance(by_product, dict):
            continue
        for product, by_operator in by_product.items():
            if not isinstance(by_operator, dict):
                continue
            for operator, row in by_operator.items():
                _append(country, product, operator, row)

    # Shape B: product -> country -> operator -> {cost,count,rate}
    by_country = payload.get(target_product)
    if isinstance(by_country, dict):
        for country, by_operator in by_country.items():
            if not isinstance(by_operator, dict):
                continue
            for operator, row in by_operator.items():
                _append(country, target_product, operator, row)

    return out


def _candidate_from_price_row(
    *,
    country,
    product,
    operator,
    row,
) -> FiveSimPriceCandidate | None:
    if not isinstance(row, dict):
        return None
    resolved_country = _normalize_key(country)
    resolved_product = _normalize_key(product)
    resolved_operator = _normalize_key(operator)
    price = _to_float(row.get("cost"))
    if price is None:
        price = _to_float(row.get("price"))
    count = _to_int(row.get("count"))
    if count is None:
        count = _to_int(row.get("qty"))
    rate = _to_float(row.get("rate"))
    if not resolved_country or not resolved_product or not resolved_operator:
        return None
    if price is None:
        return None
    return FiveSimPriceCandidate(
        country=resolved_country,
        operator=resolved_operator,
        product=resolved_product,
        price=price,
        count=count if count is not None else 0,
        rate=rate,
    )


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


def _to_int(val) -> Optional[int]:
    try:
        return int(val)
    except Exception:
        return None


def _normalize_key(value) -> str:
    if value is None:
        return ""
    return str(value).strip().lower()


def _short_error(exc: Exception | None) -> str:
    if exc is None:
        return "unknown error"
    text = str(exc)
    if "<" in text:
        text = text.split("<", 1)[0]
    if "\n" in text:
        text = text.splitlines()[0]
    return (text or "unknown error")[:200]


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
