from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
import random
import logging
from time import sleep

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from typing import List
from sqlalchemy.orm import Session
from database.database import SessionLocal
from database.db_operations import (
    ProductBatch, get_product_urls_with_images, get_recent_scrape_urls, save_product_batch, save_product_data,
)
from scraping.measurement import ScrapeProfile, measure, profile_batch
from scraping.product_parser import ProductPageParseError, parse_saved_product
from scraping.request_policy import ScrapeRequestError, ScrapeStopped
from scraping.scraper import fetch_product_data, open_product_browser
from utilities.common import get_url_partial_params, get_product_urls, get_product_urls_by_product_type

router = APIRouter()
RECENT_SCRAPE_WINDOW = timedelta(hours=1)
SCRAPE_BATCH_SIZE = 10
MAX_HTML_BYTES = 8 * 1024 * 1024


@router.get("/programmatic_scraping")
async def programmatic_scraping():
    session = SessionLocal()
    try:
        product_urls = get_product_urls(session)
        if not product_urls:
            raise HTTPException(status_code=404, detail="No product URLs found.")
        return await scrape_bulk_products(product_urls)
    finally:
        session.close()


@router.get("/programmatic_scraping_singles")
async def scrape_singles():
    """
    Scrapes only Singles products.
    """
    session = SessionLocal()
    try:
        product_urls = get_product_urls_by_product_type(session, "Singles")
        if not product_urls:
            raise HTTPException(status_code=404, detail="No Singles products found.")
        return await scrape_bulk_products(product_urls)
    finally:
        session.close()


@router.get("/programmatic_scraping_sealed")
async def scrape_sealed():
    """
    Scrapes only Sealed products.
    """
    session = SessionLocal()
    try:
        product_urls = get_product_urls_by_product_type(session, "Sealed")
        if not product_urls:
            raise HTTPException(status_code=404, detail="No Sealed products found.")
        return await scrape_bulk_products(product_urls)
    finally:
        session.close()


def scrape_http_error(exc: ScrapeRequestError) -> HTTPException:
    retry_after = exc.retry_after if isinstance(exc, ScrapeStopped) else None
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
    return HTTPException(status_code=exc.status_code, detail=str(exc), headers=headers)


def save_html_capture(html: bytes, observed_at: datetime, product_url: str | None) -> dict[str, str]:
    try:
        data = parse_saved_product(html, product_url)
    except ProductPageParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    with SessionLocal() as session:
        save_product_batch(session, {data["id_url"]: (observed_at, data)}, skip_existing=True)
    return {"message": f"Salvataggio di {data['title']} avvenuto con successo!", "product_url": data["id_url"]}


@router.post("/scrape_html", openapi_extra={"requestBody": {
    "required": True, "content": {"text/html": {"schema": {"type": "string"}}},
}})
async def scrape_html(request: Request, observed_at: datetime, product_url: str | None = None) -> dict[str, str]:
    if observed_at.tzinfo is None or observed_at > datetime.now(timezone.utc):
        raise HTTPException(status_code=422, detail="Indica la data di acquisizione con fuso orario, non futura.")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "text/html":
        raise HTTPException(status_code=415, detail="Invia il file HTML con Content-Type: text/html.")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_HTML_BYTES:
            raise HTTPException(status_code=413, detail="Il file HTML supera 8 MiB.")
        content.extend(chunk)
    observed_utc = observed_at.astimezone(timezone.utc).replace(tzinfo=None)
    return await run_in_threadpool(save_html_capture, bytes(content), observed_utc, product_url)


@router.post("/scrape")
def scrape_product(product_url: str) -> dict[str, str]:
    session = SessionLocal()
    try:
        partial_params = get_url_partial_params(product_url)
        with SessionLocal() as lookup_session:
            urls_with_images = get_product_urls_with_images(lookup_session, [product_url])
        product_data = fetch_product_data(partial_params, download_image=product_url not in urls_with_images)
        save_product_data(session, product_data)

        return {"message": f"Salvataggio di {product_data['title']} avvenuto con successo!"}

    except HTTPException as e:
        raise e

    except ScrapeRequestError as exc:
        raise scrape_http_error(exc) from exc

    except ProductPageParseError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    except Exception as e:
        logging.error(e)
        raise HTTPException(status_code=500, detail="An unexpected error occurred")

    finally:
        session.close()


@router.post("/scrape_bulk")
async def scrape_bulk_products(product_urls: List[str]) -> dict[str, object]:
    with profile_batch(len(product_urls)) as profile:
        return await run_in_threadpool(run_scrape_bulk, product_urls, profile)


def run_scrape_bulk(product_urls: list[str], profile: ScrapeProfile) -> dict[str, object]:
    if not product_urls:
        return {"results": []}

    unique_urls = list(dict.fromkeys(product_urls))
    profile.skipped_duplicates = len(product_urls) - len(unique_urls)
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - RECENT_SCRAPE_WINDOW
    with measure("db_lookup"), SessionLocal() as lookup_session:
        recent_urls = get_recent_scrape_urls(lookup_session, unique_urls, cutoff)
        pending_urls = [url for url in unique_urls if url not in recent_urls]
        urls_with_images = get_product_urls_with_images(lookup_session, pending_urls)
    profile.skipped_recent = len(recent_urls)

    results_by_url = {
        url: {"product_url": url, "status": "success", "message": "Rilevazione recente già presente."}
        for url in recent_urls
    }
    batch: ProductBatch = {}
    batch_stop = None
    driver = None
    with SessionLocal() as session, ExitStack() as browser_scope:
        try:
            for index, product_url in enumerate(pending_urls):
                profile.attempted_urls += 1
                try:
                    partial_params = get_url_partial_params(product_url)
                    if driver is None:
                        driver = browser_scope.enter_context(open_product_browser())
                    product_data = fetch_product_data(
                        partial_params, download_image=product_url not in urls_with_images, driver=driver
                    )
                except HTTPException as exc:
                    results_by_url[product_url] = {"product_url": product_url, "status": "error", "message": str(exc.detail)}
                except ScrapeRequestError as exc:
                    results_by_url[product_url] = {"product_url": product_url, "status": "error", "message": str(exc)}
                    if isinstance(exc, ScrapeStopped):
                        for remaining_url in pending_urls[index + 1:]:
                            results_by_url[remaining_url] = {
                                "product_url": remaining_url, "status": "error", "message": "Lotto interrotto prima di questo URL.",
                            }
                        batch_stop = {"reason": exc.reason, "message": str(exc), "retry_after_seconds": exc.retry_after}
                        profile.stop_reason = exc.reason
                        break
                except ProductPageParseError as exc:
                    results_by_url[product_url] = {"product_url": product_url, "status": "error", "message": str(exc)}
                except Exception:
                    results_by_url[product_url] = {
                        "product_url": product_url, "status": "error", "message": "An unexpected error occurred",
                    }
                else:
                    scrape_date = datetime.now(timezone.utc).replace(tzinfo=None)
                    batch[product_url] = scrape_date, product_data
                    if len(batch) >= SCRAPE_BATCH_SIZE:
                        results_by_url.update(flush_product_batch(session, batch))
                with measure("rate_limit_wait"):
                    sleep(random.uniform(2, 4))
        finally:
            results_by_url.update(flush_product_batch(session, batch))
            profile.saved_urls = sum(result["status"] == "success" for result in results_by_url.values()) - len(recent_urls)

    response: dict[str, object] = {"results": [results_by_url[url] for url in product_urls]}
    if batch_stop is not None:
        response["batch_stop"] = batch_stop
    return response


def flush_product_batch(session: Session, batch: ProductBatch) -> dict[str, dict[str, str]]:
    if not batch:
        return {}

    records = batch.copy()
    batch.clear()
    try:
        with measure("db_write"):
            save_product_batch(session, records)
    except HTTPException as exc:
        return {url: {"product_url": url, "status": "error", "message": str(exc.detail)} for url in records}

    return {
        url: {
            "product_url": url, "status": "success",
            "message": f"Salvataggio di {data['title']} avvenuto con successo!",
        }
        for url, (_, data) in records.items()
    }
