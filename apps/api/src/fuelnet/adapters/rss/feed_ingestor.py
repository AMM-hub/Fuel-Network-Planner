"""RSS ingestion adapter with strict URL canonicalization and text sanitization (AD-008)."""
from __future__ import annotations

import hashlib
import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WS_RE = re.compile(r"\s+")
_TRACKING_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "ref")


@dataclass(frozen=True)
class RawFeedItem:
    canonical_url: str
    title: str
    raw_text: str
    raw_excerpt: str
    published_at: datetime | None
    content_hash: str


def canonicalize_url(raw_url: str) -> str:
    """Deterministically canonicalize an http(s) URL (strips tracking params & fragments)."""
    parsed = urlparse(raw_url.strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid or disallowed URL scheme: '{raw_url}'")
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    kept_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith(_TRACKING_PREFIXES)
    ]
    kept_query.sort()
    query = urlencode(kept_query)
    return urlunparse((scheme, netloc, path, "", query, ""))


def clean_article_text(raw: str, max_chars: int = 8000) -> str:
    """Strip HTML/scripts and collapse whitespace from untrusted RSS descriptions."""
    no_scripts = _SCRIPT_STYLE_RE.sub(" ", raw or "")
    unescaped = html.unescape(no_scripts)
    no_tags = _TAG_RE.sub(" ", unescaped)
    normalized = _WS_RE.sub(" ", no_tags).strip()
    return normalized[:max_chars]


def _parse_pubdate(raw_date: str | None) -> datetime | None:
    if not raw_date:
        return None
    try:
        dt = parsedate_to_datetime(raw_date.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        try:
            dt = datetime.fromisoformat(raw_date.strip().replace("Z", "+00:00"))
            return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None


def parse_rss_xml(xml_bytes: bytes) -> list[RawFeedItem]:
    """Safely parse RSS 2.0 XML bytes into sanitized RawFeedItem objects."""
    root = ET.fromstring(xml_bytes)
    items: list[RawFeedItem] = []
    for node in root.findall(".//item"):
        link_el = node.find("link")
        title_el = node.find("title")
        desc_el = node.find("description")
        pub_el = node.find("pubDate")
        if link_el is None or not (link_el.text or "").strip():
            continue
        try:
            canon = canonicalize_url(link_el.text or "")
        except ValueError:
            continue
        title = clean_article_text(title_el.text if title_el is not None else "", max_chars=300)
        body = clean_article_text(desc_el.text if desc_el is not None else "", max_chars=8000)
        if not title or not body:
            continue
        full_text = f"{title}. {body}" if body and not body.startswith(title) else body
        excerpt = body[:360]
        c_hash = hashlib.sha256(f"{canon}\n{full_text}".encode("utf-8")).hexdigest()
        items.append(
            RawFeedItem(
                canonical_url=canon,
                title=title,
                raw_text=full_text,
                raw_excerpt=excerpt,
                published_at=_parse_pubdate(pub_el.text if pub_el is not None else None),
                content_hash=c_hash,
            )
        )
    return items


def load_feed_bytes(feed_url_or_path: str, timeout_seconds: float = 15.0) -> bytes:
    """Load RSS XML from a local seed file path or an http(s) URL."""
    if feed_url_or_path.startswith("http://") or feed_url_or_path.startswith("https://"):
        with httpx.Client(timeout=timeout_seconds, follow_redirects=True) as client:
            resp = client.get(feed_url_or_path, headers={"User-Agent": "FuelNetworkPlanner/0.3 (LandWatch)"})
            resp.raise_for_status()
            return resp.content
    return Path(feed_url_or_path).read_bytes()


def persist_ingested_articles(
    session: Session,
    source_name: str,
    feed_url: str,
    items: list[RawFeedItem],
    terms_reference: str = "Synthetic demo feed / public announcement RSS",
) -> tuple[str, list[dict]]:
    """Upsert news_source and persist raw ingested_articles allowlist BEFORE summarization."""
    src_row = session.execute(
        text("SELECT id::text AS id FROM fnp.news_sources WHERE feed_url = :url LIMIT 1"),
        {"url": feed_url},
    ).mappings().first()
    if src_row is None:
        src_id = session.execute(
            text(
                """
                INSERT INTO fnp.news_sources (source_name, feed_url, active, terms_reference, last_fetched_at)
                VALUES (:name, :url, TRUE, :terms, NOW())
                RETURNING id::text AS id
                """
            ),
            {"name": source_name, "url": feed_url, "terms": terms_reference},
        ).scalar_one()
    else:
        src_id = src_row["id"]
        session.execute(
            text("UPDATE fnp.news_sources SET last_fetched_at = NOW() WHERE id = CAST(:id AS uuid)"),
            {"id": src_id},
        )

    persisted: list[dict] = []
    for item in items:
        row = session.execute(
            text(
                """
                INSERT INTO fnp.ingested_articles (
                    news_source_id, canonical_url, title, raw_excerpt, raw_text, published_at, content_hash
                )
                VALUES (
                    CAST(:src_id AS uuid), :url, :title, :excerpt, :raw_text, :pub, :chash
                )
                ON CONFLICT (canonical_url) DO UPDATE SET
                    title = EXCLUDED.title,
                    raw_excerpt = EXCLUDED.raw_excerpt,
                    raw_text = EXCLUDED.raw_text,
                    content_hash = EXCLUDED.content_hash,
                    fetched_at = NOW()
                RETURNING id::text AS id, canonical_url, title, raw_excerpt, raw_text, published_at
                """
            ),
            {
                "src_id": src_id,
                "url": item.canonical_url,
                "title": item.title,
                "excerpt": item.raw_excerpt,
                "raw_text": item.raw_text,
                "pub": item.published_at,
                "chash": item.content_hash,
            },
        ).mappings().one()
        persisted.append(dict(row))
    session.commit()
    return src_id, persisted
