"""Conservative event identity for separately attributed contract announcements."""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from typing import Any, Mapping

from backend.news.text import parse_stored_utc, title_tokens

STRUCTURED_CATEGORIES = frozenset({"orders_contracts", "earnings", "regulatory_legal"})
_AMOUNT = re.compile(r"(?<![\w.])(\d[\d,]{0,15}(?:\.\d{1,6})?)\s*[-– ]?\s*(crores?|cr\b|lakhs?|millions?|billions?)", re.I)
_ACTOR = re.compile(r"^\s*([A-Z][\w&.'-]+)\s+([A-Z][\w&.'-]+)\b")
_CHANGE = re.compile(r"\b(?:cancel\w*|terminate\w*|amend\w*|revis\w*|correct\w*|withdraw\w*|clarif\w*|rumou?r\w*|unconfirmed)\b", re.I)
_COMMON = frozenset("order orders contract contracts company crore crores ministry receives received secures securing wins won worth including completed months executed procurement".split())


def contract_signature(event: Mapping[str, Any]) -> tuple[str, Decimal, frozenset[str]] | None:
    if event["category"] != "orders_contracts" or _CHANGE.search(event["title"]):
        return None
    title, summary = event["title"], event["summary"] or ""
    front = re.split(r"(?<=[.!?])\s+", summary, maxsplit=1)[0]
    amounts = set()
    for found in _AMOUNT.finditer(f"{title} {front}"):
        value = Decimal(found[1].replace(",", ""))
        unit = found[2].lower()
        scale = {"l": Decimal("0.01"), "m": Decimal("0.1"), "b": Decimal("100")}.get(unit[0], Decimal(1))
        amounts.add((value * scale).quantize(Decimal(1)))
    if len(amounts) != 1:
        return None
    actor = event.get("primary_symbol") or next((
        match["symbol"] for match in event.get("matches", [])
        if match["explanation"].get("relationship") == "primary_subject"
    ), None)
    if not actor:
        mention = _ACTOR.match(title) or _ACTOR.match(front)
        if not mention:
            return None
        actor = " ".join(mention.groups()).upper()
    text = re.sub(r"counter\s+measures", "countermeasures", f"{title} {front}", flags=re.I)
    terms = frozenset(
        token for token in title_tokens(text) - _COMMON - title_tokens(actor)
        if token.isalpha()
    )
    return actor, amounts.pop(), terms


def same_contract(
    event: Mapping[str, Any],
    signature: tuple[str, Decimal, frozenset[str]],
    candidate: Mapping[str, Any],
) -> bool:
    if event["provider_id"] == candidate["provider_id"]:
        return False
    if abs(parse_stored_utc(event["published_at"]) - parse_stored_utc(candidate["published_at"])) > timedelta(hours=36):
        return False
    other = contract_signature(candidate)
    if other is None or signature[:2] != other[:2]:
        return False
    shared = signature[2] & other[2]
    return len(shared) >= 2 and len(shared) / min(len(signature[2]), len(other[2])) >= 0.5
