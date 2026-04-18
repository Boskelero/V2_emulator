from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

import requests

from .config import FiveSimConfig, load_fivesim_config
from .models import FiveSimNumber, FiveSimOrder, FiveSimPriceCandidate, FiveSimSMS
from .storage import ACCOUNTS_ACTIVE_DIR, ACCOUNTS_FAILED_DIR, ACCOUNTS_SUCCESS_DIR, ORDERS_FILE


class FiveSimAPIError(RuntimeError):
    """Raised when 5sim returns an error or invalid response."""


class FiveSimPurchaseError(FiveSimAPIError):
    """Raised for safe, reasoned purchase failures in smart buy mode."""

    def __init__(self, reason: str, detail: str | None = None):
        self.reason = reason
        self.detail = detail
        message = reason if not detail else f"{reason}: {detail}"
        super().__init__(message)


OPERATOR_BUY_LOOKBACK_HOURS = 24
OPERATOR_BANNED_LOOKBACK_HOURS = 24
OPERATOR_BANNED_COOLDOWN_HOURS = 6
OPERATOR_BANNED_COOLDOWN_THRESHOLD = 2
OPERATOR_CONSECUTIVE_SOFT_LIMIT = 2
OPERATOR_CONSECUTIVE_HARD_LIMIT = 3
OPERATOR_BANNED_PENALTY = 120
OPERATOR_BUY_PENALTY = 4
OPERATOR_CONSECUTIVE_PENALTY = 35


@dataclass
class _OperatorHealth:
    operator: str
    recent_buys: int = 0
    recent_banned: int = 0
    consecutive_usage: int = 0
    last_banned_at: datetime | None = None
    cooldown_active: bool = False
    cooldown_remaining_minutes: int = 0
    penalty: int = 0
    reasons: list[str] = field(default_factory=list)


@dataclass
class _ScoredCandidate:
    candidate: FiveSimPriceCandidate
    penalty: int
    blocked: bool
    reasons: list[str]
    sort_key: tuple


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

    def get_countries(self):
        """Return guest countries payload as provided by 5sim."""
        return self._request("GET", "/v1/guest/countries", requires_auth=False)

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
        country: Optional[str] = None,
        product: Optional[str] = None,
        operator: Optional[str] = None,
        max_price: float | None = None,
        prefer_cheapest: bool | None = None,
        reuse: bool = False,
        logger=None,
    ) -> FiveSimNumber:
        if not self.config.api_key:
            raise FiveSimAPIError("Missing FIVESIM_API_KEY.")

        resolved_country = _normalize_key(country or self.config.default_country) or "any"
        resolved_product = _normalize_key(product or self.config.default_product) or "telegram"
        resolved_operator = _normalize_key(operator or self.config.default_operator) or "any"
        resolved_max_price = float(max_price if max_price is not None else self.config.max_price_per_number)
        resolved_prefer_cheapest = self.config.prefer_cheapest if prefer_cheapest is None else bool(prefer_cheapest)

        if logger:
            logger.info(
                "5sim smart buy resolved country=%s operator=%s product=%s max_price=%s prefer_cheapest=%s",
                resolved_country,
                resolved_operator,
                resolved_product,
                resolved_max_price,
                resolved_prefer_cheapest,
            )

        try:
            all_candidates = self.get_price_candidates(product=resolved_product, country=None)
        except Exception as exc:
            if logger:
                logger.warning("no_price_data")
            raise FiveSimPurchaseError("no_price_data", _short_error(exc)) from exc

        if logger:
            logger.info("5sim candidates before country filter: %s", len(all_candidates))

        if not all_candidates:
            if logger:
                logger.warning("no_price_data")
            raise FiveSimPurchaseError("no_price_data")

        country_candidates = list(all_candidates)
        if resolved_country != "any":
            try:
                country_candidates = self.get_price_candidates(product=resolved_product, country=resolved_country)
            except Exception as exc:
                # Use local filter fallback if country-scoped guest-prices request fails.
                country_candidates = [c for c in all_candidates if c.country == resolved_country]
                if logger:
                    logger.warning(
                        "country_scoped_price_data_failed country=%s detail=%s fallback=local_filter",
                        resolved_country,
                        _short_error(exc),
                    )
        if logger:
            logger.info(
                "5sim candidates after country filter: %s (country=%s)",
                len(country_candidates),
                resolved_country,
            )
        if not country_candidates:
            if logger:
                logger.warning("no_price_data")
            raise FiveSimPurchaseError("no_price_data", f"country={resolved_country}")

        operator_candidates = [
            c
            for c in country_candidates
            if resolved_operator == "any" or c.operator == resolved_operator
        ]
        if logger:
            logger.info(
                "5sim candidates after operator filter: %s (operator=%s)",
                len(operator_candidates),
                resolved_operator,
            )
        if not operator_candidates:
            if logger:
                logger.warning("no_price_data")
            raise FiveSimPurchaseError(
                "no_price_data",
                f"country={resolved_country} operator={resolved_operator}",
            )

        filtered = [c for c in operator_candidates if c.count > 0 and c.price <= resolved_max_price]
        if logger:
            logger.info("5sim candidates after max price filter: %s", len(filtered))

        if not filtered:
            if logger:
                logger.warning("no_number_within_price_limit")
            raise FiveSimPurchaseError("no_number_within_price_limit")

        if logger:
            logger.info("5sim candidates before operator reliability penalties: %s", len(filtered))

        if resolved_operator == "any":
            health_map = _build_operator_health_map(
                candidates=filtered,
                target_country=resolved_country,
                target_product=resolved_product,
            )
            if logger:
                _log_operator_score_summary(logger=logger, candidates=filtered, health_map=health_map)
            ordered_scores, allowed_count, fallback_used = _rank_candidates_with_operator_health(
                candidates=filtered,
                health_map=health_map,
                prefer_cheapest=resolved_prefer_cheapest,
            )
            if logger:
                logger.info("5sim candidates after operator reliability penalties: %s", allowed_count)
                if fallback_used:
                    logger.warning(
                        "operator_reliability_filter_exhausted fallback_to_penalized_candidates=%s",
                        len(ordered_scores),
                    )
        else:
            if logger:
                logger.info("5sim operator override is set; skipping reliability penalties")
            ordered_scores = _rank_candidates_without_operator_health(
                candidates=filtered,
                prefer_cheapest=resolved_prefer_cheapest,
            )
            if logger:
                logger.info("5sim candidates after operator reliability penalties: %s", len(ordered_scores))

        if not ordered_scores:
            if logger:
                logger.warning("buy_failed_within_price_limit")
            raise FiveSimPurchaseError("buy_failed_within_price_limit", "no_ranked_candidates")

        first_score = ordered_scores[0]
        first = first_score.candidate
        if logger:
            logger.info(
                "5sim top ranked candidate: country=%s operator=%s price=%s penalty=%s reasons=%s",
                first.country,
                first.operator,
                first.price,
                first_score.penalty,
                "|".join(first_score.reasons) if first_score.reasons else "none",
            )

        last_err: Exception | None = None
        for attempt, scored in enumerate(ordered_scores, start=1):
            selected = scored.candidate
            buy_country = resolved_country if resolved_country != "any" else selected.country
            buy_operator = resolved_operator if resolved_operator != "any" else selected.operator
            if logger:
                logger.info(
                    "buying number with maxPrice=%s selected_country=%s selected_operator=%s request_country=%s request_operator=%s score_penalty=%s score_reasons=%s attempt=%s/%s",
                    resolved_max_price,
                    selected.country,
                    selected.operator,
                    buy_country,
                    buy_operator,
                    scored.penalty,
                    "|".join(scored.reasons) if scored.reasons else "none",
                    attempt,
                    len(ordered_scores),
                )
            try:
                number = self.get_number(
                    country=buy_country,
                    product=resolved_product,
                    operator=buy_operator,
                    reuse=reuse,
                    max_price=resolved_max_price,
                )
            except Exception as exc:
                last_err = exc
                continue

            purchased_country = _normalize_key(number.country)
            if logger:
                logger.info(
                    "5sim purchased number: country=%s operator=%s price=%s order_id=%s",
                    number.country,
                    number.operator,
                    number.price,
                    number.order_id,
                )

            if resolved_country != "any" and purchased_country != resolved_country:
                cancel_ok = False
                cancel_error = None
                if number.order_id:
                    try:
                        cancel_ok = self.cancel_order(number.order_id)
                    except Exception as exc:
                        cancel_error = _short_error(exc)
                if logger:
                    logger.error(
                        "country_mismatch expected=%s actual=%s order_id=%s cancel_ok=%s cancel_error=%s",
                        resolved_country,
                        purchased_country or "unknown",
                        number.order_id or "none",
                        cancel_ok,
                        cancel_error or "none",
                    )
                detail = (
                    f"expected_country={resolved_country} "
                    f"actual_country={purchased_country or 'unknown'} "
                    f"order_id={number.order_id or 'none'} "
                    f"cancel_ok={cancel_ok}"
                )
                if cancel_error:
                    detail = f"{detail} cancel_error={cancel_error}"
                raise FiveSimPurchaseError("country_mismatch", detail)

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

            if logger:
                logger.info(
                    "5sim final selected candidate: country=%s operator=%s price=%s penalty=%s reasons=%s",
                    selected.country,
                    selected.operator,
                    selected.price,
                    scored.penalty,
                    "|".join(scored.reasons) if scored.reasons else "none",
                )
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
def _rank_candidates_without_operator_health(
    *,
    candidates: list[FiveSimPriceCandidate],
    prefer_cheapest: bool,
) -> list[_ScoredCandidate]:
    scored: list[_ScoredCandidate] = []
    for candidate in candidates:
        scored.append(
            _ScoredCandidate(
                candidate=candidate,
                penalty=0,
                blocked=False,
                reasons=[],
                sort_key=_candidate_sort_key(
                    candidate=candidate,
                    penalty=0,
                    prefer_cheapest=prefer_cheapest,
                ),
            )
        )
    return sorted(scored, key=lambda item: item.sort_key)


def _rank_candidates_with_operator_health(
    *,
    candidates: list[FiveSimPriceCandidate],
    health_map: dict[str, _OperatorHealth],
    prefer_cheapest: bool,
) -> tuple[list[_ScoredCandidate], int, bool]:
    operator_count = len({c.operator for c in candidates})
    all_scored: list[_ScoredCandidate] = []
    allowed: list[_ScoredCandidate] = []

    for candidate in candidates:
        health = health_map.get(candidate.operator, _OperatorHealth(operator=candidate.operator))
        reasons = list(health.reasons)
        blocked = False
        if operator_count > 1:
            if health.cooldown_active:
                blocked = True
                reasons.append("skip_recent_banned_cooldown")
            elif health.consecutive_usage >= OPERATOR_CONSECUTIVE_HARD_LIMIT:
                blocked = True
                reasons.append("skip_consecutive_usage_guard")

        scored = _ScoredCandidate(
            candidate=candidate,
            penalty=health.penalty,
            blocked=blocked,
            reasons=reasons,
            sort_key=_candidate_sort_key(
                candidate=candidate,
                penalty=health.penalty,
                prefer_cheapest=prefer_cheapest,
            ),
        )
        all_scored.append(scored)
        if not blocked:
            allowed.append(scored)

    if allowed:
        return sorted(allowed, key=lambda item: item.sort_key), len(allowed), False

    fallback = sorted(all_scored, key=lambda item: item.sort_key)
    for item in fallback:
        item.reasons = [*item.reasons, "fallback_only_valid_option"]
    return fallback, 0, True


def _candidate_sort_key(
    *,
    candidate: FiveSimPriceCandidate,
    penalty: int,
    prefer_cheapest: bool,
) -> tuple:
    rate_score = candidate.rate if candidate.rate is not None else 0.0
    normalized_price = round(candidate.price, 6)
    if prefer_cheapest:
        return (
            penalty,
            normalized_price,
            -candidate.count,
            -rate_score,
            candidate.operator,
            candidate.country,
        )
    return (
        penalty,
        -candidate.count,
        normalized_price,
        -rate_score,
        candidate.operator,
        candidate.country,
    )


def _build_operator_health_map(
    *,
    candidates: list[FiveSimPriceCandidate],
    target_country: str,
    target_product: str,
) -> dict[str, _OperatorHealth]:
    now = datetime.now(timezone.utc)
    operators = sorted({_normalize_key(item.operator) for item in candidates if item.operator})
    if not operators:
        return {}

    recent_buy_cutoff = now - timedelta(hours=OPERATOR_BUY_LOOKBACK_HOURS)
    buy_events = _load_buy_history_events(target_country=target_country, target_product=target_product)
    recent_buy_counts = Counter(op for ts, op in buy_events if ts >= recent_buy_cutoff)
    leading_operator, consecutive_usage = _leading_operator_run(buy_events)

    banned_events = _load_recent_banned_events(
        target_country=target_country,
        target_product=target_product,
        now=now,
    )
    recent_banned_counts = Counter(op for _, op in banned_events)
    last_banned_at: dict[str, datetime] = {}
    for ts, op in banned_events:
        previous = last_banned_at.get(op)
        if previous is None or ts > previous:
            last_banned_at[op] = ts

    cooldown_cutoff = now - timedelta(hours=OPERATOR_BANNED_COOLDOWN_HOURS)
    cooldown_window = timedelta(hours=OPERATOR_BANNED_COOLDOWN_HOURS)
    out: dict[str, _OperatorHealth] = {}
    for operator in operators:
        health = _OperatorHealth(
            operator=operator,
            recent_buys=int(recent_buy_counts.get(operator, 0)),
            recent_banned=int(recent_banned_counts.get(operator, 0)),
            consecutive_usage=consecutive_usage if leading_operator == operator else 0,
            last_banned_at=last_banned_at.get(operator),
        )

        if health.recent_banned > 0:
            banned_penalty = health.recent_banned * OPERATOR_BANNED_PENALTY
            health.penalty += banned_penalty
            health.reasons.append(f"recent_banned={health.recent_banned}(+{banned_penalty})")

        if health.recent_buys > 0:
            buy_penalty = min(health.recent_buys, 10) * OPERATOR_BUY_PENALTY
            health.penalty += buy_penalty
            health.reasons.append(f"recent_buys={health.recent_buys}(+{buy_penalty})")

        if health.consecutive_usage >= OPERATOR_CONSECUTIVE_SOFT_LIMIT:
            consecutive_penalty = (
                (health.consecutive_usage - OPERATOR_CONSECUTIVE_SOFT_LIMIT + 1)
                * OPERATOR_CONSECUTIVE_PENALTY
            )
            health.penalty += consecutive_penalty
            health.reasons.append(
                f"consecutive_usage={health.consecutive_usage}(+{consecutive_penalty})"
            )

        if (
            health.recent_banned >= OPERATOR_BANNED_COOLDOWN_THRESHOLD
            and health.last_banned_at
            and health.last_banned_at >= cooldown_cutoff
        ):
            health.cooldown_active = True
            remaining = int(
                (health.last_banned_at + cooldown_window - now).total_seconds() // 60
            )
            health.cooldown_remaining_minutes = max(1, remaining)
            health.reasons.append(f"banned_cooldown_active={health.cooldown_remaining_minutes}m")

        if not health.reasons:
            health.reasons.append("no_recent_penalties")

        out[operator] = health
    return out


def _log_operator_score_summary(
    *,
    logger,
    candidates: list[FiveSimPriceCandidate],
    health_map: dict[str, _OperatorHealth],
) -> None:
    by_operator: dict[str, dict[str, float | int | None]] = defaultdict(
        lambda: {"candidate_count": 0, "min_price": None, "max_count": 0}
    )
    for candidate in candidates:
        block = by_operator[candidate.operator]
        block["candidate_count"] = int(block["candidate_count"] or 0) + 1
        current_min = block["min_price"]
        if current_min is None or candidate.price < float(current_min):
            block["min_price"] = candidate.price
        if candidate.count > int(block["max_count"] or 0):
            block["max_count"] = candidate.count

    operator_count = len(by_operator)
    for operator in sorted(by_operator):
        summary = by_operator[operator]
        health = health_map.get(operator, _OperatorHealth(operator=operator))
        skip_reason = None
        if operator_count > 1 and health.cooldown_active:
            skip_reason = "recent_banned_cooldown"
        elif operator_count > 1 and health.consecutive_usage >= OPERATOR_CONSECUTIVE_HARD_LIMIT:
            skip_reason = "consecutive_usage_guard"
        action = "normal"
        if skip_reason:
            action = "skipped"
        elif health.penalty > 0:
            action = "penalized"

        reasons = list(health.reasons)
        if skip_reason:
            reasons.append(f"skip={skip_reason}")
        logger.info(
            "5sim operator score operator=%s candidates=%s min_price=%s max_count=%s penalty=%s recent_buys=%s recent_banned=%s consecutive_usage=%s cooldown_active=%s action=%s reasons=%s",
            operator,
            int(summary["candidate_count"] or 0),
            summary["min_price"],
            int(summary["max_count"] or 0),
            health.penalty,
            health.recent_buys,
            health.recent_banned,
            health.consecutive_usage,
            health.cooldown_active,
            action,
            "|".join(reasons) if reasons else "none",
        )


def _load_buy_history_events(
    *,
    target_country: str,
    target_product: str,
) -> list[tuple[datetime, str]]:
    payload = _read_json_object(ORDERS_FILE)
    if not isinstance(payload, dict):
        return []
    out: list[tuple[datetime, str]] = []
    for row in payload.values():
        if not isinstance(row, dict):
            continue
        if not _record_matches_scope(row, target_country=target_country, target_product=target_product):
            continue
        operator = _normalize_key(row.get("operator"))
        if not operator:
            continue
        ts = _record_timestamp(row)
        if not ts:
            continue
        out.append((ts, operator))
    out.sort(key=lambda item: item[0], reverse=True)
    return out


def _load_recent_banned_events(
    *,
    target_country: str,
    target_product: str,
    now: datetime,
) -> list[tuple[datetime, str]]:
    cutoff = now - timedelta(hours=OPERATOR_BANNED_LOOKBACK_HOURS)
    out: list[tuple[datetime, str]] = []
    for base in (ACCOUNTS_FAILED_DIR, ACCOUNTS_ACTIVE_DIR, ACCOUNTS_SUCCESS_DIR):
        if not base.exists():
            continue
        for path in base.glob("*.json"):
            row = _read_json_object(path)
            if not row:
                continue
            if not _record_matches_scope(row, target_country=target_country, target_product=target_product):
                continue
            operator = _normalize_key(row.get("operator"))
            if not operator:
                continue
            failure = row.get("failure") if isinstance(row.get("failure"), dict) else {}
            failure_step = _normalize_key(failure.get("step") or failure.get("reason"))
            if failure_step not in {"banned_number", "email_prompt"}:
                continue
            ts = _record_timestamp(row)
            if not ts or ts < cutoff:
                continue
            out.append((ts, operator))
    out.sort(key=lambda item: item[0], reverse=True)
    return out


def _leading_operator_run(events: list[tuple[datetime, str]]) -> tuple[str | None, int]:
    if not events:
        return None, 0
    leading_operator = events[0][1]
    run = 0
    for _, operator in events:
        if operator != leading_operator:
            break
        run += 1
    return leading_operator, run


def _record_matches_scope(
    row: dict,
    *,
    target_country: str,
    target_product: str,
) -> bool:
    country = _normalize_key(row.get("country"))
    if target_country != "any" and country != target_country:
        return False
    product = _normalize_key(row.get("product") or row.get("service"))
    if not product or product != target_product:
        return False
    return True


def _record_timestamp(row: dict) -> datetime | None:
    nested = row.get("timestamps") if isinstance(row.get("timestamps"), dict) else {}
    for raw in (
        row.get("last_updated_at"),
        row.get("updated_at"),
        row.get("created_at"),
        nested.get("updated_at"),
        nested.get("created_at"),
    ):
        ts = _parse_iso_datetime(raw)
        if ts:
            return ts
    return None


def _parse_iso_datetime(value) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _read_json_object(path) -> dict:
    if not path or not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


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
