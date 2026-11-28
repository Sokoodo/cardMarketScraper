from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil
import re
from time import monotonic, sleep
from typing import TypeVar

from scraping.measurement import measure


T = TypeVar("T")
TRANSIENT_HTTP_STATUSES = {408, 500, 502, 503, 504}
RETRY_DELAY_SECONDS = 5
DEFAULT_RATE_LIMIT_SECONDS = 60
CHALLENGE_SELECTOR = "#challenge-form, #cf-challenge-running, form#captcha-form"
CHALLENGE_TITLES = {"just a moment...", "attention required! | cloudflare", "captcha"}
_pause_until = 0.0


class ScrapeRequestError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 502, retryable: bool = False) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class ScrapeStopped(ScrapeRequestError):
    def __init__(self, message: str, *, status_code: int, reason: str, retry_after: int | None = None) -> None:
        super().__init__(message, status_code=status_code)
        self.reason = reason
        self.retry_after = retry_after


def stop_for_challenge(ray_id: str = "") -> ScrapeStopped:
    reference = f" Ray ID per l’assistenza: {ray_id}." if re.fullmatch(r"[a-zA-Z0-9-]{1,64}", ray_id) else ""
    return ScrapeStopped(
        "Cardmarket richiede una verifica CAPTCHA. Per importare le offerte, apri il prodotto nel browser, "
        f"completa la verifica e invia la pagina salvata a POST /api/scraping/scrape_html.{reference}",
        status_code=503, reason="captcha",
    )


def run_with_retry(operation: Callable[[], T]) -> T:
    check_cooldown()
    try:
        return operation()
    except ScrapeRequestError as exc:
        if not exc.retryable:
            raise
    with measure("retry_wait"):
        sleep(RETRY_DELAY_SECONDS)
    check_cooldown()
    return operation()


def check_cooldown() -> None:
    remaining = ceil(_pause_until - monotonic())
    if remaining > 0:
        raise ScrapeStopped(
            "Cardmarket ha richiesto una pausa.", status_code=429, reason="cooldown", retry_after=remaining
        )


def check_http_response(
    status: int, headers: Mapping[str, str], *, product_page: bool, challenge: bool = False
) -> None:
    global _pause_until

    headers = {key.lower(): str(value) for key, value in headers.items()}
    retry_after = parse_retry_after(headers.get("retry-after"))

    if status == 429 or (status >= 400 and retry_after is not None):
        delay = retry_after if retry_after is not None else DEFAULT_RATE_LIMIT_SECONDS
        _pause_until = max(_pause_until, monotonic() + max(delay, RETRY_DELAY_SECONDS))
        raise ScrapeStopped(
            "Cardmarket ha richiesto una pausa.",
            status_code=429 if status == 429 else 503,
            reason="rate_limit" if status == 429 else "retry_after",
            retry_after=ceil(_pause_until - monotonic()),
        )

    if challenge or headers.get("cf-mitigated", "").strip().lower() == "challenge":
        raise stop_for_challenge(headers.get("cf-ray", ""))
    if status == 403 and product_page:
        raise ScrapeStopped("Cardmarket ha negato l’accesso.", status_code=502, reason="access_denied")
    if status >= 400:
        raise ScrapeRequestError(f"Cardmarket ha risposto con HTTP {status}.", retryable=status in TRANSIENT_HTTP_STATUSES)


def parse_retry_after(value: str | None) -> int | None:
    if value is None:
        return None
    value = value.strip()
    try:
        if value.isascii() and value.isdecimal():
            return int(value)
        retry_at = parsedate_to_datetime(value)
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max(0, ceil((retry_at - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, OverflowError):
        return None
