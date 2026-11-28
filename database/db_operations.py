from datetime import datetime, timezone

from fastapi import HTTPException

from database.models.models import Product, ScrapeData
from sqlalchemy import func, insert, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
ProductBatch = dict[str, tuple[datetime, dict[str, object]]]


def get_recent_scrape_urls(session: Session, product_urls: list[str], since: datetime) -> set[str]:
    statement = select(ScrapeData.product_id_url).where(
        ScrapeData.product_id_url.in_(product_urls), ScrapeData.scrape_date >= since
    ).distinct()
    return set(session.scalars(statement))


def get_product_urls_with_images(session: Session, product_urls: list[str]) -> set[str]:
    if not product_urls:
        return set()

    statement = select(Product.id_url).where(Product.id_url.in_(product_urls), func.length(Product.image) > 0)
    return set(session.scalars(statement))


def save_product_data(session: Session, product_data: dict) -> None:
    scrape_date = datetime.now(timezone.utc).replace(tzinfo=None)
    save_product_batch(session, {product_data["id_url"]: (scrape_date, product_data)})


def save_product_batch(session: Session, batch: ProductBatch, *, skip_existing: bool = False) -> None:
    if not batch:
        return

    # Overlapping transactions acquire conflicting product rows in the same order.
    products = [
        {
            "id_url": url,
            "product_name": data["product_name"],
            "title": data["title"],
            "subtitle": data["subtitle"],
            "image": data["image"],
            "product_type": data["product_type"],
            "set_name": data["set_name"],
            "card_number": data["card_number"],
            "language": data["language"],
            "condition": data["condition"],
            "tcg_name": data["tcg_name"],
            "pokemon_species": data["pokemon_species"],
            "in_my_collection": False,
        }
        for url, (_, data) in sorted(batch.items())
    ]
    history = [
        {
            "product_id_url": url,
            "scrape_date": scrape_date,
            "total_availability": data["total_availability"],
            "detailed_availability": data["detailed_availability"],
            "min_price": data["min_price"],
            "max_price": data["max_price"],
            "avg_price": data["avg_price"],
        }
        for url, (scrape_date, data) in batch.items()
    ]

    product_table = Product.__table__
    product_insert = pg_insert(product_table).values(products)
    products_upsert = product_insert.on_conflict_do_update(
        index_elements=[product_table.c.id_url],
        set_={"image": product_insert.excluded.image},
        where=(func.coalesce(func.length(product_table.c.image), 0) == 0)
        & (func.length(product_insert.excluded.image) > 0),
    )

    try:
        session.execute(products_upsert)
        if skip_existing:
            # The upsert holds the product row lock until commit, including on conflict.
            keys = [(row["product_id_url"], row["scrape_date"]) for row in history]
            columns = (ScrapeData.product_id_url, ScrapeData.scrape_date)
            existing = set(session.execute(select(*columns).where(tuple_(*columns).in_(keys))))
            history = [row for row in history if (row["product_id_url"], row["scrape_date"]) not in existing]
        if history:
            session.execute(insert(ScrapeData.__table__).values(history))
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Saving a batch of %s scrapes failed (%s)", len(batch), type(exc).__name__)
        raise HTTPException(status_code=500, detail="An error occurred while saving data to the database") from exc

    logger.info("Saved %s scrape records", len(history))
