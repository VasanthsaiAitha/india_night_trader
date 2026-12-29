"""Deterministic event classification and sentiment/materiality heuristics.

This module uses transparent keyword/taxonomy rules with no AI dependency.
Every label includes the matched evidence. Scores are heuristic rule
strengths, not validated probabilities and not trading signals.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Iterable

from backend.news import RULESET_VERSION

CATEGORIES: tuple[str, ...] = (
    "earnings", "capital_action", "orders_contracts", "mna_stake", "regulatory_legal",
    "management_board", "analyst_rating", "product_operations", "macro_policy",
    "market_commentary", "general",
)
CATEGORY_ORDER: dict[str, int] = {category: index for index, category in enumerate(CATEGORIES)}
SENTIMENTS: tuple[str, ...] = ("positive", "negative", "neutral", "mixed")
SCOPES: tuple[str, ...] = ("company", "sector", "market")

CATEGORY_LEXICON: dict[str, tuple[str, ...]] = {
    "earnings": (
        "results", "quarterly results", "financial results", "net profit", "net loss",
        "revenue", "ebitda", "pat", "earnings", "profit rises", "profit falls",
        "profit jumps", "profit drops", "profit surges", "profit declines", "margin",
        "margins", "topline", "bottom line", "quarter", "quarterly", "q1", "q2", "q3", "q4",
        "q1 results", "q2 results", "q3 results", "q4 results", "h1", "fy26", "fy27",
        "operating profit", "guidance", "beats estimates", "misses estimates",
    ),
    "capital_action": (
        "dividend", "buyback", "share buyback", "bonus issue", "stock split", "share split",
        "rights issue", "qip", "qualified institutional placement", "preferential allotment",
        "fund raise", "fundraise", "fundraising", "record date", "ex-date", "ex date",
        "capital raise", "rights", "interim dividend", "final dividend",
    ),
    "orders_contracts": (
        "order win", "wins order", "bags order", "secures order", "secures contract",
        "contract", "order worth", "orders worth", "new order", "purchase order", "tender",
        "awarded", "wins contract", "bags contract", "letter of award", "defence order",
        "railway order", "export order", "supply order", "work order", "order book",
    ),
    "mna_stake": (
        "acquisition", "acquires", "acquire", "merger", "merges", "amalgamation",
        "stake buy", "buys stake", "stake sale", "sells stake", "stake purchase",
        "takeover", "demerger", "scheme of arrangement", "open offer", "joint venture",
        "jv", "strategic partnership", "partnership", "tie-up", "tie up", "mou",
    ),
    "regulatory_legal": (
        "penalty", "fine", "fined", "sebi", "regulatory action", "probe", "investigation",
        "lawsuit", "court", "tribunal", "tax demand", "gst notice", "income tax", "raid",
        "search operation", "show cause", "compliance", "insolvency", "nclt", "default",
        "fraud", "scam", "case registered", "arrest", "ed summons", "antitrust", "cci",
        "trai", "irdai", "rbi imposes", "monetary penalty", "notice",
    ),
    "management_board": (
        "ceo", "managing director", "cfo", "chief executive", "appointment", "appointed",
        "resignation", "resigns", "steps down", "quits", "board approves", "board meeting",
        "agm", "auditor", "independent director", "chairman", "md and ceo", "leadership change",
        "board of directors",
    ),
    "analyst_rating": (
        "upgrade", "upgrades", "downgrade", "downgrades", "target price", "price target",
        "buy rating", "sell rating", "hold rating", "brokerage", "analysts", "rating",
        "outperform", "underperform", "overweight", "underweight", "initiates coverage",
        "reiterates", "top pick",
    ),
    "product_operations": (
        "launches", "launch", "unveils", "recall", "plant", "factory", "production",
        "capacity expansion", "expansion", "shutdown", "outage", "strike", "plant accident",
        "fire", "manufacturing", "facility", "new product", "commercial operation",
        "delivery", "deliveries", "capacity", "commissioning",
        "cyberattack", "cyberattacks", "cyber attack", "cybersecurity incident", "data breach", "ransomware",
    ),
    "macro_policy": (
        "rbi policy", "monetary policy", "repo rate", "reverse repo", "inflation", "cpi",
        "wpi", "gdp", "iip", "pmi", "budget", "union budget", "gst", "fiscal deficit",
        "current account deficit", "rupee", "dollar", "bond yield", "government securities",
        "tariff", "crude oil", "oil prices", "fii", "dii", "foreign investors",
        "trade deficit", "exports", "imports", "interest rate", "rate cut", "rate hike",
        "central bank", "auction of government", "dated securities", "liquidity",
        "government of india", "notified amount", "state government securities",
    ),
    "market_commentary": (
        "sensex", "nifty", "stock market", "market rally", "markets close", "market closes",
        "top gainers", "top losers", "stocks to watch", "stocks to buy", "multibagger",
        "technical analysis", "support level", "resistance level", "contra funds",
        "mutual fund", "ipo", "listing", "grey market", "wall street", "magseven",
        "dow jones", "nasdaq", "global markets", "asian markets", "stock in focus",
        "share price", "shares jump", "shares fall", "shares rise", "shares decline",
    ),
}

CATEGORY_MATERIALITY: dict[str, float] = {
    "earnings": 0.65,
    "capital_action": 0.55,
    "orders_contracts": 0.50,
    "mna_stake": 0.60,
    "regulatory_legal": 0.55,
    "management_board": 0.40,
    "analyst_rating": 0.30,
    "product_operations": 0.35,
    "macro_policy": 0.45,
    "market_commentary": 0.15,
    "general": 0.15,
}

POSITIVE_LEXICON = (
    ("record profit", 1.2), ("profit rises", 1.1), ("profit jumps", 1.2),
    ("profit surges", 1.2), ("profit rise", 1.1), ("profit growth", 1.1), ("profit up", 1.0),
    ("revenue up", 0.9), ("revenue growth", 0.9), ("beats estimates", 1.2),
    ("beats expectations", 1.2), ("beat estimates", 1.2), ("beat expectations", 1.2), ("above expectations", 1.2), ("above estimates", 1.2),
    ("strong results", 1.0), ("raises guidance", 1.1), ("upgrades guidance", 1.1),
    ("order win", 1.1), ("wins order", 1.1), ("bags order", 1.1),
    ("secures order", 1.1), ("secures contract", 1.1), ("contract win", 1.1),
    ("wins contract", 1.1), ("bags contract", 1.1), ("contract awarded", 1.1),
    ("capacity expansion", 0.8), ("securing order", 1.1), ("loss narrows", 1.0), ("losses narrow", 1.0),
    ("loss narrowed", 1.0), ("loss shrinks", 1.0), ("reduces losses", 1.0),
    ("target price raised", 0.8),
)

NEGATIVE_LEXICON = (
    ("profit falls", 1.1), ("profit drops", 1.0), ("profit plunges", 1.2),
    ("profit declines", 1.0), ("profit down", 1.0), ("net loss", 1.0),
    ("loss widens", 1.1), ("misses estimates", 1.2), ("misses expectations", 1.2), ("miss estimates", 1.2), ("miss expectations", 1.2),
    ("below expectations", 1.2), ("below estimates", 1.2), ("cuts guidance", 1.2),
    ("lowers guidance", 1.1), ("weak results", 1.0), ("weak guidance", 1.0), ("cuts target price", 0.8), ("declining margins", 1.0),
    ("margin contraction", 1.0), ("margins decline", 1.0), ("margins shrink", 1.0),
    ("penalty", 1.0), ("fined", 1.0), ("probe", 1.0), ("investigation", 0.9),
    ("lawsuit", 0.9), ("fraud", 1.3), ("scam", 1.3), ("default", 1.0),
    ("insolvency", 1.1), ("bankruptcy", 1.3), ("downgrade", 1.1),
    ("downgraded", 1.1), ("target price cut", 0.8), ("recall", 0.9),
    ("resignation", 0.6), ("resigns", 0.7), ("steps down", 0.7), ("quits", 0.7),
    ("layoff", 0.8), ("shutdown", 0.8), ("outage", 0.8), ("tax demand", 0.9),
    ("raid", 0.9), ("arrest", 0.8), ("revenue down", 0.9),
    ("contract cancelled", 1.2), ("contract canceled", 1.2), ("cancels contract", 1.2),
    ("order cancelled", 1.2), ("order canceled", 1.2), ("cancels order", 1.2),
    ("cyberattack", 1.0), ("cyberattacks", 1.0), ("cyber attack", 1.0),
    ("cybersecurity incident", 1.0), ("cyber security incident", 1.0),
    ("data breach", 1.2), ("ransomware", 1.2),
)

PRICE_CONTEXT = re.compile(r"\b(?:shares?|stocks?|share price|sensex|nifty)\b", re.I)
PRICE_MOVES = {
    "rise": re.compile(r"\b(?:rise[sn]?|rose|gain(?:s|ed)?|rall(?:y|ies|ied)|jumps?|surges?)\b", re.I),
    "fall": re.compile(r"\b(?:fall[s]?|fell|drop(?:s|ped)?|down|declin(?:e|es|ed)|slumps?)\b", re.I),
    "recovery": re.compile(r"\b(?:rebound(?:s|ed)?|recover(?:s|ed|y)?|recoups?)\b", re.I),
    "reversal": re.compile(r"\b(?:revers(?:e|es|ed|al)|(?:end|break)s? (?:a |its )?(?:\d+-year )?winning streak)\b", re.I),
}
UNCERTAIN = re.compile(r"\b(?:rumou?rs?|unconfirmed|reportedly|may|could|in talks|considering|speculation)\b", re.I)
HISTORICAL = re.compile(r"\b(?:previously|last year|prior year|years? ago|formerly|had)\b", re.I)
RISK_PATTERNS = {
    "cybersecurity": re.compile(r"cyber ?attack|cyber ?security incident|data breach|ransomware", re.I),
    "governance": re.compile(r"leadership uncertainty|governance concerns", re.I),
    "regulatory": re.compile(r"\b(?:fraud|investigation|probe|penalty|tax demand)\b", re.I),
    "management_departure": re.compile(r"\b(?:resigns|resignation|steps down|quits)\b", re.I),
}

MATERIALITY_KEYWORDS: tuple[tuple[str, float], ...] = (
    ("record", 0.06), ("crore", 0.08), ("billion", 0.08), ("million", 0.05),
    ("lakh", 0.04), ("percent", 0.05), ("penalty", 0.08), ("investigation", 0.08),
    ("probe", 0.08), ("buyback", 0.06), ("dividend", 0.05), ("approval", 0.06),
    ("approved", 0.06), ("guidance", 0.06), ("order worth", 0.08), ("contract", 0.05),
    ("acquisition", 0.06), ("merger", 0.06), ("resignation", 0.05), ("resigns", 0.05),
    ("downgrade", 0.06), ("upgrade", 0.06), ("default", 0.08), ("insolvency", 0.08),
    ("fraud", 0.10), ("recall", 0.07), ("shutdown", 0.06), ("rate cut", 0.06),
    ("rate hike", 0.06), ("repo rate", 0.06), ("budget", 0.06), ("quarterly results", 0.06),
)

SECTOR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "banking": ("banking sector", "bank stocks", "banks", "bank", "nbfc", "credit growth", "deposits", "loans", "lenders"),
    "it": ("it sector", "it stocks", "software", "technology sector", "tech stocks", "information technology", "it services"),
    "pharma": ("pharma", "pharmaceutical", "pharmaceuticals", "drug", "drugs", "healthcare sector", "hospitals"),
    "auto": ("auto", "automobile", "automakers", "vehicles", "vehicle", "cars", "car", "two-wheeler", "electric vehicle", "ev"),
    "fmcg": ("fmcg", "consumer goods", "consumer staples", "packaged goods"),
    "metals": ("metal", "metals", "steel", "aluminium", "aluminum", "mining", "iron ore", "copper", "zinc"),
    "energy": ("oil", "crude", "refinery", "refining", "petroleum", "natural gas", "lng", "power", "electricity", "renewable", "renewables", "solar"),
    "telecom": ("telecom", "telecom sector", "mobile subscribers", "arpu", "spectrum"),
    "realty": ("real estate", "realty", "property sector", "housing sector"),
    "cement": ("cement",),
    "defence": ("defence", "defense", "aerospace", "military"),
    "chemicals": ("chemical", "chemicals", "specialty chemicals"),
    "financials": ("financial services", "broking", "insurance", "asset management", "mutual fund"),
    "aviation": ("aviation", "airline", "airlines", "airport"),
}

NEGATORS = frozenset({"no", "not", "never", "without", "denies", "denied", "dismisses", "dismissed", "refutes", "refuted"})
_WORD_RE = re.compile(r"[A-Za-z0-9']+")
_PERCENT_RE = re.compile(r"\b\d+(?:\.\d+)?\s*%")


def _term_pattern(term: str) -> str:
    tokens: list[str] = []
    for part in term.strip().split():
        if part == "&":
            tokens.append(r"(?:&|and)")
        elif "&" in part:
            segments = [re.escape(piece) for piece in part.split("&")]
            tokens.append(r"(?:\s*&\s*|\s+and\s+)".join(segments))
        else:
            tokens.append(re.escape(part))
    return r"(?<![A-Za-z0-9])" + r"\s+".join(tokens) + r"(?![A-Za-z0-9])"


@lru_cache(maxsize=None)
def _compiled(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


@lru_cache(maxsize=1)
def _category_patterns() -> dict[str, list[tuple[str, re.Pattern[str]]]]:
    return {
        category: [(term, _compiled(_term_pattern(term))) for term in terms]
        for category, terms in CATEGORY_LEXICON.items()
    }


@lru_cache(maxsize=1)
def _sentiment_patterns() -> tuple[list[tuple[str, float, re.Pattern[str]]], list[tuple[str, float, re.Pattern[str]]]]:
    positive = [(term, weight, _compiled(_term_pattern(term))) for term, weight in POSITIVE_LEXICON]
    negative = [(term, weight, _compiled(_term_pattern(term))) for term, weight in NEGATIVE_LEXICON]
    return positive, negative


@lru_cache(maxsize=1)
def _materiality_patterns() -> list[tuple[str, float, re.Pattern[str]]]:
    return [(term, weight, _compiled(_term_pattern(term))) for term, weight in MATERIALITY_KEYWORDS]


@lru_cache(maxsize=1)
def _sector_patterns() -> dict[str, list[tuple[str, re.Pattern[str]]]]:
    return {
        sector: [(term, _compiled(_term_pattern(term))) for term in terms]
        for sector, terms in SECTOR_KEYWORDS.items()
    }


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _source_hits(patterns: Iterable[tuple[str, re.Pattern[str]]], title: str, summary: str) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for source_name, text, weight in (("title", title, 2), ("summary", summary, 1)):
        if not text:
            continue
        for term, pattern in patterns:
            found = pattern.search(text)
            if found:
                key = (term.lower(), source_name)
                if key in seen:
                    continue
                seen.add(key)
                hits.append({
                    "term": term,
                    "source": source_name,
                    "weight": weight,
                    "matched_text": found.group(0),
                })
    return hits


def _sentiment_hits(title: str, summary: str) -> tuple[list[dict[str, Any]], float, float]:
    positive_patterns, negative_patterns = _sentiment_patterns()
    hits: list[dict[str, Any]] = []
    positive_weight = 0.0
    negative_weight = 0.0
    seen: set[tuple[str, str, str]] = set()
    clauses = re.compile(r"[;.!?](?!\d)|\b(?:but|however|despite|although|while)\b", re.I)
    for polarity, patterns in (("positive", positive_patterns), ("negative", negative_patterns)):
        for source_name, text in (("title", title), ("summary", summary)):
            if not text:
                continue
            source_weight = 2.0 if source_name == "title" else 1.0
            source_patterns = patterns
            if polarity == "positive":
                source_patterns = [*patterns, (
                    "contract award", 1.1, _compiled(
                        r"\b(?:secures?|securing|receives?|received|bags?|bagged|wins?|won|awarded)"
                        r"[^.;]{0,55}\b(?:orders?|contracts?)\b"
                    )
                )]
            else:
                source_patterns = [*patterns, (
                    "contract cancellation", 1.2, _compiled(
                        r"\b(?:cancels?|cancelled|canceled|terminates?|terminated)"
                        r"[^.;]{0,55}\b(?:orders?|contracts?)\b"
                    )
                )]
            occupied = []
            for term, weight, pattern in source_patterns:
                for found in pattern.finditer(text):
                    key = (term.lower(), source_name, polarity)
                    if key in seen or any(found.start() < end and found.end() > start for start, end in occupied):
                        continue
                    preceding = clauses.split(text[:found.start()])[-1]
                    following = clauses.split(text[found.end():])[0]
                    clause = preceding + found.group(0) + following
                    prefix_tokens = [token.lower() for token in _WORD_RE.findall(preceding)][-3:]
                    negated = any(token in NEGATORS for token in prefix_tokens)
                    historical = bool(HISTORICAL.search(preceding))
                    uncertain = bool(UNCERTAIN.search(clause))
                    narrowed = term == "net loss" and bool(re.search(
                        r"\bnarrow(?:s|ed)?|shrank|shrinks|reduced?\b", clause, re.I
                    ))
                    applied = 0.0 if negated or historical or narrowed or uncertain else weight * source_weight
                    if applied:
                        seen.add(key)
                        occupied.append(found.span())
                    hits.append({
                        "term": term,
                        "polarity": polarity,
                        "source": source_name,
                        "weight": round(weight, 3),
                        "source_weight": source_weight,
                        "negated": negated,
                        "historical": historical,
                        "uncertain": uncertain,
                        "superseded_by_loss_reduction": narrowed,
                        "applied_weight": round(applied, 3),
                        "matched_text": found.group(0),
                    })
                    if negated:
                        continue
                    if polarity == "positive":
                        positive_weight += applied
                    else:
                        negative_weight += applied
    return hits, positive_weight, negative_weight


def _detect_sectors(title: str, summary: str) -> tuple[list[str], dict[str, list[str]]]:
    hits: dict[str, list[str]] = {}
    for sector, patterns in _sector_patterns().items():
        matched: list[str] = []
        for term, pattern in patterns:
            if (title and pattern.search(title)) or (summary and pattern.search(summary)):
                matched.append(term)
        if matched:
            hits[sector] = matched
    return sorted(hits), hits


def classify_event(
    title: str,
    summary: str = "",
    *,
    has_symbol_match: bool = False,
) -> dict[str, Any]:
    """Classify an event with deterministic, evidence-bearing heuristics."""
    clean_title = str(title or "")
    clean_summary = str(summary or "")

    # Category scoring: title hits count double, summary hits once.
    category_scores: dict[str, float] = {}
    category_hits: dict[str, list[dict[str, Any]]] = {}
    for category, patterns in _category_patterns().items():
        hits = _source_hits(patterns, clean_title, clean_summary)
        if hits:
            category_scores[category] = sum(float(hit["weight"]) for hit in hits)
            category_hits[category] = hits
    if category_scores:
        selected_category = sorted(
            category_scores,
            key=lambda name: (-category_scores[name], CATEGORY_ORDER.get(name, 99)),
        )[0]
        selected_score = category_scores[selected_category]
        second_score = max(
            (score for name, score in category_scores.items() if name != selected_category),
            default=0.0,
        )
    else:
        selected_category = "general"
        selected_score = 0.0
        second_score = 0.0

    # Normalize contract award wording while retaining source evidence.
    for source, text in (("title", clean_title), ("summary", clean_summary)):
        award = re.search(
            r"\b(?:secures?|securing|receives?|received|bags?|bagged|wins?|won|awarded)"
            r"[^.;]{0,55}\b(?:orders?|contracts?)\b", text, re.I
        )
        if award:
            category_scores["orders_contracts"] = category_scores.get("orders_contracts", 0) + 6
            category_hits.setdefault("orders_contracts", []).append(
                {"term": "contract award", "source": source, "weight": 6, "matched_text": award.group(0)}
            )
    if category_scores.get("orders_contracts", 0) > selected_score:
        second_score = selected_score
        selected_category = "orders_contracts"
        selected_score = category_scores[selected_category]

    # Business sentiment evidence is evaluated independently of price moves.
    sentiment_hits, positive_weight, negative_weight = _sentiment_hits(clean_title, clean_summary)
    total_weight = positive_weight + negative_weight
    if total_weight > 0:
        sentiment_score = (positive_weight - negative_weight) / (total_weight + 2.0)
    else:
        sentiment_score = 0.0
    sentiment_score = round(_clamp(sentiment_score, -1.0, 1.0), 4)
    mixed = (
        positive_weight >= 1.0
        and negative_weight >= 1.0
        and abs(positive_weight - negative_weight) / total_weight < 0.35
    )
    if mixed:
        sentiment_label = "mixed"
    elif sentiment_score > 0.05:
        sentiment_label = "positive"
    elif sentiment_score < -0.05:
        sentiment_label = "negative"
    else:
        sentiment_label = "neutral"

    # Materiality heuristic.
    base_materiality = CATEGORY_MATERIALITY[selected_category]
    materiality_hits: list[dict[str, Any]] = []
    materiality_boost = 0.0
    for term, weight, pattern in _materiality_patterns():
        if (clean_title and pattern.search(clean_title)) or (clean_summary and pattern.search(clean_summary)):
            materiality_hits.append({"term": term, "boost": weight})
            materiality_boost += weight
    if _PERCENT_RE.search(clean_title) or _PERCENT_RE.search(clean_summary):
        if not any(hit["term"] == "percent" for hit in materiality_hits):
            materiality_hits.append({"term": "numeric_percent", "boost": 0.05})
            materiality_boost += 0.05
    materiality_boost = min(0.25, materiality_boost)
    sentiment_boost = min(0.12, abs(sentiment_score) * 0.18)
    materiality = round(
        _clamp(base_materiality + materiality_boost + sentiment_boost, 0.02, 1.0), 4
    )

    effective_hits = [hit for hit in sentiment_hits if hit["applied_weight"]]
    price_evidence = [
        {"direction": direction, "source": source, "matched_text": found.group(0)}
        for source, text in (("title", clean_title), ("summary", clean_summary))
        if PRICE_CONTEXT.search(text) or (source == "summary" and PRICE_CONTEXT.search(clean_title))
        for direction, pattern in PRICE_MOVES.items()
        if (found := pattern.search(text))
    ]
    risk_evidence = [
        {"kind": kind, "term": hit["matched_text"], "source": hit["source"], "active": bool(hit["applied_weight"])}
        for hit in sentiment_hits
        for kind, pattern in RISK_PATTERNS.items()
        if hit["polarity"] == "negative" and pattern.search(hit["matched_text"])
    ]
    governance = RISK_PATTERNS["governance"].search(clean_summary)
    if governance:
        risk_evidence.append({"kind": "governance", "term": governance.group(0), "source": "summary", "active": False})
    uncertain = any(hit["uncertain"] for hit in sentiment_hits) or bool(UNCERTAIN.search(clean_title))
    if selected_category == "general":
        category_confidence = 0.30
    else:
        share = selected_score / (selected_score + second_score + 0.5)
        category_confidence = round(_clamp(0.45 + 0.45 * share, 0.0, 0.90), 4)
    if not effective_hits:
        sentiment_confidence = 0.40
    elif mixed:
        sentiment_confidence = 0.50
    else:
        sentiment_confidence = round(_clamp(0.45 + 0.12 * min(3, len(effective_hits)), 0.0, 0.90), 4)
    if uncertain:
        sentiment_confidence = min(sentiment_confidence, 0.40)
    heuristic_confidence = round(0.5 * category_confidence + 0.5 * sentiment_confidence, 4)

    sectors, sector_hits = _detect_sectors(clean_title, clean_summary)
    if has_symbol_match:
        scope = "company"
    elif sectors:
        scope = "sector"
    else:
        scope = "market"

    explanation = {
        "ruleset": RULESET_VERSION,
        "price_movement": price_evidence,
        "risks": risk_evidence,
        "uncertain": uncertain,
        "interpretation": (
            "Credible positive and negative business evidence coexist." if mixed
            else "Headline or evidence contains tentative language." if uncertain
            else "No directional business evidence matched." if not effective_hits
            else "Label follows the weighted business evidence."
        ),
        "category": {
            "selected": selected_category,
            "scores": {key: round(value, 3) for key, value in sorted(category_scores.items())},
            "hits": category_hits.get(selected_category, []),
            "tie_break_order": list(CATEGORIES),
        },
        "sentiment": {
            "label": sentiment_label,
            "score": sentiment_score,
            "positive_weight": round(positive_weight, 3),
            "negative_weight": round(negative_weight, 3),
            "hits": sentiment_hits,
            "negation_rule": "A sentiment term preceded within three tokens by no/not/never/without/denies/dismisses/refutes is neutralized.",
            "formula": "(positive_weight - negative_weight) / (positive_weight + negative_weight + 2.0), title hits weighted 2x summary hits",
        },
        "materiality": {
            "category_base": base_materiality,
            "keyword_hits": materiality_hits,
            "keyword_boost": round(materiality_boost, 4),
            "sentiment_boost": round(sentiment_boost, 4),
            "final": materiality,
            "formula": "clamp(category_base + min(0.25, keyword_boost) + min(0.12, abs(sentiment_score) * 0.18), 0.02, 1.0)",
        },
        "confidence": {
            "category_component": category_confidence,
            "sentiment_component": sentiment_confidence,
            "combined": heuristic_confidence,
            "note": "Heuristic rule strength for ranking/explanation only; not a validated or calibrated probability.",
        },
        "scope": {
            "selected": scope,
            "has_symbol_match": bool(has_symbol_match),
            "sector_hits": sector_hits,
        },
        "calibrated_probability": False,
        "disclaimer": "Deterministic keyword/taxonomy heuristic. Not investment advice, a validated probability or a trading signal.",
    }
    return {
        "ruleset": RULESET_VERSION,
        "category": selected_category,
        "sentiment": sentiment_label,
        "sentiment_score": sentiment_score,
        "materiality": materiality,
        "heuristic_confidence": heuristic_confidence,
        "scope": scope,
        "sectors": sectors,
        "calibrated_probability": False,
        "explanation": explanation,
    }
