"""Read Xiaomi's overseas real-time API tariff from its public pricing docs."""
from __future__ import annotations

import re

import httpx

from ._pricing_tables import html_tables, plain, price_columns, usd_price

XIAOMI_PRICING_URL = "https://mimo.mi.com/docs/en-US/price/pay-as-you-go.md"
# The site's documentation index, which links every doc's Markdown by title.
XIAOMI_DOCS_INDEX_URL = "https://mimo.mi.com/llms.txt"


def fetch_xiaomi_official(timeout: int = 30) -> dict[str, dict]:
    models = _fetch_and_parse(XIAOMI_PRICING_URL, timeout)
    if models:
        return models
    # The docs moved once already (from /static/docs/price/, 2026-12). A moved path
    # is not always a 404: the docs app answers unknown paths under /docs/ with its
    # HTML shell and a 200, which parses to nothing. Either way, ask the index
    # where the document lives now.
    indexed = _pricing_url_from_index(timeout)
    if not indexed or indexed == XIAOMI_PRICING_URL:
        return {}
    print(f"  NOTE: Xiaomi pricing moved to {indexed}; update XIAOMI_PRICING_URL")
    return _fetch_and_parse(indexed, timeout)


def _fetch_and_parse(url: str, timeout: int) -> dict[str, dict]:
    try:
        response = httpx.get(url, timeout=timeout, follow_redirects=True)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        print(f"  WARNING: Could not fetch Xiaomi pricing from {url}: {exc}")
        return {}
    return _parse_pricing(response.text, url)


def _pricing_url_from_index(timeout: int) -> str | None:
    try:
        response = httpx.get(XIAOMI_DOCS_INDEX_URL, timeout=timeout, follow_redirects=True)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        print(f"  WARNING: Could not fetch the Xiaomi docs index: {exc}")
        return None
    return _find_pricing_link(response.text)


def _find_pricing_link(index: str) -> str | None:
    """The pay-as-you-go Markdown link in llms.txt, preferring the English doc.

    The index lists it as ``- [Pay-As-You-Go API](https://mimo.mi.com/docs/en-US/price/pay-as-you-go.md)``.
    Only an https link on a mi.com host counts: the index is fetched text, and
    the URL it names is fetched next.
    """
    links = re.findall(r"\]\((https://(?:[a-z0-9-]+\.)*mi\.com/[^)\s]*/pay-as-you-go\.md)\)", index, re.I)
    english = [link for link in links if "/en" in link.lower()]
    return (english or links or [None])[0]


def _parse_pricing(document: str, source_url: str = XIAOMI_PRICING_URL) -> dict[str, dict]:
    results = {}
    if not re.search(r"Overseas\s*[:：]\s*(?:dollar|USD|\$)\s*/\s*(?:1\s*)?M\s*tokens", document, re.I):
        return results
    # This is a published cache-write tariff, not a guess from the input price.
    free_write = bool(re.search(r"Cache Write\s*:\s*(?:Limited-time )?Free\b", document, re.I))
    for table in html_tables(document):
        if not table:
            continue
        headers = [plain(cell).lower() for cell in table[0]]
        model_column = next((i for i, label in enumerate(headers)
                             if label in ("model", "model name")), None)
        inference_column = next((i for i, label in enumerate(headers)
                                 if label == "inference type"), None)
        fields = price_columns(headers)
        if model_column is None or inference_column is None or not {"input", "output"} <= fields.keys():
            continue
        for row in table[1:]:
            if len(row) != len(headers) or plain(row[inference_column]).lower() != "real-time api":
                continue
            match = re.search(r"\bmimo-[a-z0-9][a-z0-9.-]*\b", row[model_column], re.I)
            if not match:
                continue
            prices = {field: usd_price(row[index]) for field, index in fields.items()}
            # An explicit dollar sign distinguishes overseas rates from RMB.
            if prices["input"] is None or prices["output"] is None:
                continue
            if free_write and "cache_write" not in fields:
                prices["cache_write"] = 0
            results[match.group().lower()] = {
                "provider": "xiaomi", "currency": "USD", "source": source_url,
                **{field: float(value) for field, value in prices.items() if value is not None},
            }
    return results
