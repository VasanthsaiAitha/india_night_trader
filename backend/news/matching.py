"""Deterministic NSE symbol matching with ambiguity guards.

Matching rules, strongest first:
1. Exchange-qualified ticker (``NSE: RELIANCE``, ``$RELIANCE``, ``RELIANCE.NS``).
2. Case-insensitive company name / alias phrase (``Reliance Industries``,
   ``Vodafone Idea``, ``Larsen & Toubro``, ``Yes Bank``).
3. Uppercase standalone ticker token (``TCS``, ``ITC``, ``IDEA``).

Lowercase or title-case standalone short/ambiguous words (``itc``, ``Idea``,
``LT`` in mixed case, ``yes``) are never assigned to a company. They are
returned as unassigned guarded mentions with a reason so the dashboard can
explain why no symbol matched.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable

from backend.news.text import clean_label

MATCH_RULESET = "news-match-v2"


@dataclass(frozen=True)
class SymbolProfile:
    symbol: str
    company_name: str
    aliases: tuple[str, ...] = ()
    ticker_aliases: tuple[str, ...] = ()
    ambiguous: bool = False


DEFAULT_UNIVERSE: tuple[SymbolProfile, ...] = (
    SymbolProfile("RELIANCE", "Reliance Industries", ("Reliance Industries", "Reliance Industries Ltd", "Reliance Jio", "Reliance Retail"), ("RIL",)),
    SymbolProfile("HDFCBANK", "HDFC Bank", ("HDFC Bank", "HDFC Bank Ltd")),
    SymbolProfile("ICICIBANK", "ICICI Bank", ("ICICI Bank", "ICICI Bank Ltd")),
    SymbolProfile("INFY", "Infosys", ("Infosys", "Infosys Ltd", "Infosys Limited")),
    SymbolProfile("TCS", "Tata Consultancy Services", ("Tata Consultancy Services", "Tata Consultancy", "TCS Ltd")),
    SymbolProfile("SBIN", "State Bank of India", ("State Bank of India", "SBI Bank"), ("SBI",)),
    SymbolProfile("BHARTIARTL", "Bharti Airtel", ("Bharti Airtel", "Bharti Airtel Ltd", "Airtel")),
    SymbolProfile("IDEA", "Vodafone Idea", ("Vodafone Idea", "Vodafone Idea Ltd"), ambiguous=True),
    SymbolProfile("ITC", "ITC Limited", ("ITC Limited", "ITC Ltd"), ambiguous=True),
    SymbolProfile("LT", "Larsen & Toubro", ("Larsen & Toubro", "Larsen and Toubro", "Larsen Toubro", "L&T"), ambiguous=True),
    SymbolProfile("AXISBANK", "Axis Bank", ("Axis Bank", "Axis Bank Ltd")),
    SymbolProfile("KOTAKBANK", "Kotak Mahindra Bank", ("Kotak Mahindra Bank", "Kotak Bank")),
    SymbolProfile("HINDUNILVR", "Hindustan Unilever", ("Hindustan Unilever", "Hindustan Unilever Ltd", "HUL")),
    SymbolProfile("SUNPHARMA", "Sun Pharmaceutical Industries", ("Sun Pharmaceutical", "Sun Pharma", "Sun Pharmaceutical Industries")),
    SymbolProfile("MARUTI", "Maruti Suzuki", ("Maruti Suzuki", "Maruti Suzuki India")),
    SymbolProfile("TATAMOTORS", "Tata Motors", ("Tata Motors", "Tata Motors Ltd")),
    SymbolProfile("TATASTEEL", "Tata Steel", ("Tata Steel", "Tata Steel Ltd")),
    SymbolProfile("TATAPOWER", "Tata Power", ("Tata Power", "Tata Power Company")),
    SymbolProfile("TATACONSUM", "Tata Consumer Products", ("Tata Consumer Products", "Tata Consumer")),
    SymbolProfile("TITAN", "Titan Company", ("Titan Company", "Titan Company Ltd")),
    SymbolProfile("ASIANPAINT", "Asian Paints", ("Asian Paints", "Asian Paints Ltd")),
    SymbolProfile("BAJFINANCE", "Bajaj Finance", ("Bajaj Finance", "Bajaj Finance Ltd")),
    SymbolProfile("BAJAJFINSV", "Bajaj Finserv", ("Bajaj Finserv", "Bajaj Finserv Ltd")),
    SymbolProfile("HDFCLIFE", "HDFC Life Insurance", ("HDFC Life", "HDFC Life Insurance")),
    SymbolProfile("ICICIPRULI", "ICICI Prudential Life Insurance", ("ICICI Prudential Life", "ICICI Prudential Life Insurance")),
    SymbolProfile("ICICIGI", "ICICI Lombard General Insurance", ("ICICI Lombard", "ICICI Lombard General Insurance")),
    SymbolProfile("WIPRO", "Wipro", ("Wipro", "Wipro Ltd", "Wipro Limited")),
    SymbolProfile("HCLTECH", "HCL Technologies", ("HCL Technologies", "HCL Tech", "HCLTech")),
    SymbolProfile("TECHM", "Tech Mahindra", ("Tech Mahindra", "Tech Mahindra Ltd")),
    SymbolProfile("LTIM", "LTIMindtree", ("LTIMindtree", "LTI Mindtree")),
    SymbolProfile("ADANIENT", "Adani Enterprises", ("Adani Enterprises", "Adani Enterprises Ltd")),
    SymbolProfile("ADANIPORTS", "Adani Ports and Special Economic Zone", ("Adani Ports", "Adani Ports and SEZ")),
    SymbolProfile("ADANIGREEN", "Adani Green Energy", ("Adani Green", "Adani Green Energy")),
    SymbolProfile("ADANIPOWER", "Adani Power", ("Adani Power", "Adani Power Ltd")),
    SymbolProfile("ONGC", "Oil and Natural Gas Corporation", ("Oil and Natural Gas Corporation", "Oil & Natural Gas Corporation")),
    SymbolProfile("NTPC", "NTPC", ("NTPC", "NTPC Ltd", "NTPC Limited")),
    SymbolProfile("POWERGRID", "Power Grid Corporation of India", ("Power Grid Corporation", "Power Grid")),
    SymbolProfile("COALINDIA", "Coal India", ("Coal India", "Coal India Ltd")),
    SymbolProfile("IOC", "Indian Oil Corporation", ("Indian Oil Corporation", "Indian Oil")),
    SymbolProfile("BPCL", "Bharat Petroleum Corporation", ("Bharat Petroleum", "Bharat Petroleum Corporation")),
    SymbolProfile("HPCL", "Hindustan Petroleum Corporation", ("Hindustan Petroleum", "Hindustan Petroleum Corporation")),
    SymbolProfile("GAIL", "GAIL India", ("GAIL India", "GAIL (India)")),
    SymbolProfile("DLF", "DLF", ("DLF Ltd", "DLF Limited")),
    SymbolProfile("ULTRACEMCO", "UltraTech Cement", ("UltraTech Cement", "UltraTech Cement Ltd")),
    SymbolProfile("GRASIM", "Grasim Industries", ("Grasim Industries", "Grasim")),
    SymbolProfile("AMBUJACEM", "Ambuja Cements", ("Ambuja Cements", "Ambuja Cement")),
    SymbolProfile("ACC", "ACC Limited", ("ACC Limited", "ACC Ltd")),
    SymbolProfile("JSWSTEEL", "JSW Steel", ("JSW Steel", "JSW Steel Ltd")),
    SymbolProfile("HINDALCO", "Hindalco Industries", ("Hindalco Industries", "Hindalco")),
    SymbolProfile("VEDL", "Vedanta", ("Vedanta Ltd", "Vedanta Limited")),
    SymbolProfile("NESTLEIND", "Nestle India", ("Nestle India", "Nestl\u00e9 India")),
    SymbolProfile("BRITANNIA", "Britannia Industries", ("Britannia Industries", "Britannia")),
    SymbolProfile("DABUR", "Dabur India", ("Dabur India", "Dabur")),
    SymbolProfile("MARICO", "Marico", ("Marico Ltd", "Marico Limited")),
    SymbolProfile("COLPAL", "Colgate-Palmolive India", ("Colgate-Palmolive", "Colgate Palmolive India")),
    SymbolProfile("DIVISLAB", "Divi's Laboratories", ("Divi's Laboratories", "Divis Laboratories")),
    SymbolProfile("DRREDDY", "Dr. Reddy's Laboratories", ("Dr. Reddy's Laboratories", "Dr Reddy's Laboratories", "Dr Reddy's")),
    SymbolProfile("CIPLA", "Cipla", ("Cipla Ltd", "Cipla Limited")),
    SymbolProfile("APOLLOHOSP", "Apollo Hospitals", ("Apollo Hospitals", "Apollo Hospitals Enterprise")),
    SymbolProfile("MAXHEALTH", "Max Healthcare", ("Max Healthcare", "Max Healthcare Institute")),
    SymbolProfile("TORNTPHARM", "Torrent Pharmaceuticals", ("Torrent Pharmaceuticals", "Torrent Pharma")),
    SymbolProfile("LUPIN", "Lupin", ("Lupin Ltd", "Lupin Limited")),
    SymbolProfile("AUROPHARMA", "Aurobindo Pharma", ("Aurobindo Pharma", "Aurobindo Pharma Ltd")),
    SymbolProfile("ZYDUSLIFE", "Zydus Lifesciences", ("Zydus Lifesciences", "Zydus Life")),
    SymbolProfile("BIOCON", "Biocon", ("Biocon Ltd", "Biocon Limited")),
    SymbolProfile("PIDILITIND", "Pidilite Industries", ("Pidilite Industries", "Pidilite")),
    SymbolProfile("HAVELLS", "Havells India", ("Havells India", "Havells")),
    SymbolProfile("SIEMENS", "Siemens India", ("Siemens India", "Siemens Ltd")),
    SymbolProfile("ABB", "ABB India", ("ABB India", "ABB Ltd")),
    SymbolProfile("BEL", "Bharat Electronics", ("Bharat Electronics", "Bharat Electronics Ltd")),
    SymbolProfile("HAL", "Hindustan Aeronautics", ("Hindustan Aeronautics", "Hindustan Aeronautics Ltd")),
    SymbolProfile("BHEL", "Bharat Heavy Electricals", ("Bharat Heavy Electricals", "BHEL")),
    SymbolProfile("IRCTC", "Indian Railway Catering and Tourism Corporation", ("Indian Railway Catering", "IRCTC")),
    SymbolProfile("INDIGO", "InterGlobe Aviation", ("InterGlobe Aviation", "IndiGo")),
    SymbolProfile("DMART", "Avenue Supermarts", ("Avenue Supermarts", "DMart")),
    SymbolProfile("ZOMATO", "Eternal (Zomato)", ("Zomato", "Eternal Ltd")),
    SymbolProfile("PAYTM", "One97 Communications", ("One97 Communications", "Paytm")),
    SymbolProfile("NYKAA", "FSN E-Commerce Ventures", ("FSN E-Commerce", "Nykaa")),
    SymbolProfile("POLICYBZR", "PB Fintech", ("PB Fintech", "Policybazaar")),
    SymbolProfile("YESBANK", "Yes Bank", ("Yes Bank", "Yes Bank Ltd"), ("YES",), ambiguous=True),
    SymbolProfile("M&M", "Mahindra & Mahindra", ("Mahindra & Mahindra", "Mahindra and Mahindra")),
)

# Ambiguous short tokens receive reduced confidence and review flags when only
# an uppercase standalone token is available. ITC uppercase is distinctive
# enough to accept without review, while LT/IDEA/YES stay flagged.
AMBIGUOUS_TICKER_POLICY: dict[str, dict[str, Any]] = {
    "ITC": {"confidence": 0.80, "review_required": False},
    "LT": {"confidence": 0.68, "review_required": True},
    "IDEA": {"confidence": 0.66, "review_required": True},
    "YES": {"confidence": 0.64, "review_required": True},
}
GUARDED_TOKENS: tuple[str, ...] = ("ITC", "LT", "IDEA", "YES")
TICKER_CONFIDENCE = 0.86
ALIAS_CONFIDENCE = 0.92
EXCHANGE_CONFIDENCE = 0.95
TICKER_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9&\-]{1,15})(?![A-Za-z0-9])")
EXCHANGE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?P<exchange>(?i:NSE|BSE))\s*[:\-]\s*"
    r"(?P<ticker>[A-Z][A-Z0-9&\-]{1,15})(?![A-Za-z0-9])"
)
CASHTAG_RE = re.compile(r"(?<![A-Za-z0-9])\$(?P<ticker>[A-Z][A-Z0-9&\-]{1,15})(?![A-Za-z0-9])")
SUFFIX_RE = re.compile(
    r"(?<![A-Za-z0-9])(?P<ticker>[A-Z][A-Z0-9&\-]{1,15})\.(?i:NS|BO)(?![A-Za-z0-9])"
)
_ALL_TOKEN_PATTERNS: dict[str, re.Pattern[str]] = {}


def _phrase_pattern(phrase: str) -> str:
    tokens: list[str] = []
    for part in phrase.strip().split():
        if part == "&":
            tokens.append(r"(?:&|and)")
            continue
        if "&" in part:
            segments = [re.escape(piece) for piece in part.split("&")]
            tokens.append(r"(?:\s*&\s*|\s+and\s+)".join(segments))
        else:
            tokens.append(re.escape(part))
    return r"(?<![A-Za-z0-9])" + r"\s+".join(tokens) + r"(?![A-Za-z0-9])"


def _normalize_for_matching(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(text or ""))
    return re.sub(r"\s+", " ", normalized).strip()


class SymbolMatcher:
    """Precompiled deterministic matcher for a symbol universe."""

    def __init__(self, universe: Iterable[SymbolProfile] = DEFAULT_UNIVERSE) -> None:
        self.universe = tuple(universe)
        self._ticker_to_symbol: dict[str, str] = {}
        self._ambiguous_symbols: set[str] = set()
        self._alias_patterns: list[tuple[SymbolProfile, str, re.Pattern[str]]] = []
        for profile in self.universe:
            tickers = [profile.symbol, *profile.ticker_aliases]
            for ticker in tickers:
                normalized = str(ticker).strip().upper()
                if normalized:
                    self._ticker_to_symbol.setdefault(normalized, profile.symbol)
            if profile.ambiguous:
                self._ambiguous_symbols.add(profile.symbol)
            aliases = list(profile.aliases)
            if profile.company_name and profile.company_name not in aliases:
                aliases.insert(0, profile.company_name)
            seen_aliases: set[str] = set()
            for alias in aliases:
                cleaned = clean_label(alias, max_length=120)
                if not cleaned or cleaned.lower() in seen_aliases:
                    continue
                # Short plain-word aliases cause false positives; punctuation
                # aliases such as "L&T" are distinctive enough to keep.
                if len(cleaned) < 4 and cleaned.replace(" ", "").isalnum():
                    continue
                seen_aliases.add(cleaned.lower())
                pattern = re.compile(_phrase_pattern(cleaned), re.IGNORECASE)
                self._alias_patterns.append((profile, cleaned, pattern))
        self._guarded_patterns = {
            token: re.compile(r"(?<![A-Za-z0-9])" + re.escape(token) + r"(?![A-Za-z0-9])", re.IGNORECASE)
            for token in GUARDED_TOKENS
            if self._ticker_to_symbol.get(token)
        }

    @staticmethod
    def _context(text: str, start: int, title_length: int) -> str:
        return "title" if start <= title_length else "summary"

    def match(self, title: str, summary: str = "") -> dict[str, Any]:
        clean_title = _normalize_for_matching(title)
        clean_summary = _normalize_for_matching(summary)
        clean_summary = re.split(r"\b(?:disclosure|disclaimer)\s*:", clean_summary, maxsplit=1, flags=re.I)[0]
        combined = (clean_title + " \n " + clean_summary).strip()
        candidates: dict[str, dict[str, Any]] = {}

        def consider(symbol: str, match: dict[str, Any], position: int) -> None:
            existing = candidates.get(symbol)
            if existing is None or (
                match["confidence"], -position
            ) > (
                existing["confidence"], -existing["_position"]
            ):
                candidates[symbol] = {**match, "_position": position}

        # Rule 1: exchange-qualified ticker, cashtag or exchange suffix.
        for regex, rule_name in (
            (EXCHANGE_RE, "exchange_qualified_ticker"),
            (CASHTAG_RE, "cashtag_ticker"),
            (SUFFIX_RE, "exchange_suffix_ticker"),
        ):
            for found in regex.finditer(combined):
                ticker = found.group("ticker").strip().upper()
                symbol = self._ticker_to_symbol.get(ticker)
                if not symbol:
                    continue
                context = self._context(combined, found.start(), len(clean_title))
                explanation = {
                    "rule": rule_name,
                    "ticker": ticker,
                    "context": context,
                    "ambiguous_symbol": symbol in self._ambiguous_symbols,
                    "notes": ["Exchange-qualified or cashtag ticker context is strong."],
                }
                if found.groupdict().get("exchange"):
                    explanation["exchange"] = found.group("exchange").upper()
                consider(symbol, {
                    "symbol": symbol,
                    "confidence": EXCHANGE_CONFIDENCE,
                    "match_type": rule_name,
                    "matched_text": clean_label(found.group(0), max_length=80),
                    "review_required": False,
                    "explanation": explanation,
                }, found.start())

        # Rule 2: company name / alias phrase (case-insensitive).
        for profile, alias, pattern in self._alias_patterns:
            for found in pattern.finditer(combined):
                tail = combined[found.end():]
                if alias.casefold() == "vedanta" and re.match(r"\s+alumini?um\b", tail, re.I):
                    continue
                context = self._context(combined, found.start(), len(clean_title))
                explanation = {
                    "rule": "company_phrase",
                    "matched_alias": alias,
                    "context": context,
                    "ambiguous_symbol": profile.symbol in self._ambiguous_symbols,
                    "notes": ["Case-insensitive company phrase matched."],
                }
                consider(profile.symbol, {
                    "symbol": profile.symbol,
                    "confidence": ALIAS_CONFIDENCE,
                    "match_type": "company_phrase",
                    "matched_text": clean_label(found.group(0), max_length=120),
                    "review_required": False,
                    "explanation": explanation,
                }, found.start())

        # Brand mentions require local equity context and exclude named affiliates.
        if "RELIANCE" in self._ticker_to_symbol:
            for found in re.finditer(
                r"(?<!\w)Reliance(?=\s+(?:shares?|stocks?|equities|results|earnings|reports|posts|rises|falls)\b)",
                combined,
            ):
                consider("RELIANCE", {
                    "symbol": "RELIANCE",
                    "confidence": 0.82,
                    "match_type": "contextual_brand",
                    "matched_text": found.group(0),
                    "review_required": False,
                    "explanation": {"rule": "brand_with_equity_context", "context": self._context(
                        combined, found.start(), len(clean_title)
                    )},
                }, found.start())

        # Rule 3: standalone uppercase ticker token only.
        for found in TICKER_RE.finditer(combined):
            ticker = found.group(1)
            symbol = self._ticker_to_symbol.get(ticker)
            if not symbol:
                continue
            if ticker == "RELIANCE" and re.match(
                r"\s+(?:jio|retail|power|infrastructure|capital|communications|industries)\b",
                combined[found.end():], re.I
            ):
                continue
            policy = AMBIGUOUS_TICKER_POLICY.get(ticker)
            is_ambiguous = bool(policy) or symbol in self._ambiguous_symbols
            if policy:
                confidence = policy["confidence"]
                review_required = bool(policy["review_required"])
            elif is_ambiguous:
                confidence = 0.68
                review_required = True
            else:
                confidence = TICKER_CONFIDENCE
                review_required = False
            context = self._context(combined, found.start(), len(clean_title))
            notes = ["Uppercase standalone ticker token matched."]
            if is_ambiguous:
                notes.append(
                    "Short or ambiguous ticker accepted only because it appears as an uppercase token; "
                    "confirm with exchange prefix or full company name."
                )
            explanation = {
                "rule": "uppercase_ticker_token",
                "ticker": ticker,
                "context": context,
                "ambiguous_symbol": is_ambiguous,
                "notes": notes,
            }
            consider(symbol, {
                "symbol": symbol,
                "confidence": confidence,
                "match_type": "uppercase_ticker_token",
                "matched_text": ticker,
                "review_required": review_required,
                "explanation": explanation,
            }, found.start())

        matches = sorted(
            candidates.values(),
            key=lambda item: (-item["confidence"], item["_position"], item["symbol"]),
        )
        matched_symbols = {item["symbol"] for item in matches}
        guarded_mentions: list[dict[str, Any]] = []
        for token, pattern in self._guarded_patterns.items():
            target_symbol = self._ticker_to_symbol.get(token)
            if target_symbol in matched_symbols:
                continue
            for found in pattern.finditer(combined):
                token_text = found.group(0)
                if token_text == token:
                    # An uppercase token would already have matched in rule 3.
                    continue
                context = self._context(combined, found.start(), len(clean_title))
                guarded_mentions.append({
                    "symbol": target_symbol,
                    "ticker": token,
                    "matched_text": clean_label(token_text, max_length=40),
                    "confidence": 0.0,
                    "assigned": False,
                    "review_required": True,
                    "reason": "ambiguous_short_ticker_weak_context",
                    "explanation": {
                        "rule": "ambiguity_guard",
                        "context": context,
                        "required_context": "uppercase ticker token, exchange-qualified ticker or full company name",
                        "notes": [
                            "Lowercase or title-case short/ambiguous word was not assigned to a listed company."
                        ],
                    },
                })
                break

        output_matches = []
        has_primary = False
        for item in sorted(matches, key=lambda match: (match["_position"], -match["confidence"])):
            clean_item = {key: value for key, value in item.items() if key != "_position"}
            position = item["_position"]
            before = combined[:position]
            after = combined[position + len(item["matched_text"]):]
            if item["review_required"]:
                relationship = "uncertain"
            elif item["explanation"].get("matched_alias") in {"Reliance Jio", "Reliance Retail"}:
                relationship = "parent_company"
            elif re.match(r"(?:['’]s)?\s+(?:subsidiary|digital arm|unit)\b", after, re.I):
                relationship = "parent_company"
            elif re.search(r"\b(?:subsidiary|unit|arm)\s+$", before, re.I):
                relationship = "subsidiary"
            elif re.search(r"\b(?:order|contract|loan|stake|partnership|acquir\w*)\b[^.;]{0,70}\b(?:from|with|in|to)\s+$", before, re.I):
                relationship = "counterparty"
            elif re.search(r"\b(?:sector|industry|benchmark|index)\b", clean_title, re.I) and position > len(clean_title):
                relationship = "sector_exposure"
            elif position >= len(clean_title) or has_primary:
                relationship = "secondary_subject"
            else:
                relationship = "primary_subject"
                has_primary = True
            clean_item["confidence"] = round(float(clean_item["confidence"]), 4)
            clean_item["explanation"]["relationship"] = relationship
            output_matches.append(clean_item)
        output_matches.sort(key=lambda item: (
            item["explanation"]["relationship"] != "primary_subject", -item["confidence"]
        ))
        return {
            "matches": output_matches,
            "guarded_mentions": guarded_mentions,
            "ruleset": MATCH_RULESET,
            "method": "deterministic_symbol_matcher",
            "universe_size": len(self.universe),
            "calibrated_probability": False,
            "note": "Match confidence is a deterministic rule strength, not a probability.",
        }


@lru_cache(maxsize=4)
def _default_matcher() -> SymbolMatcher:
    return SymbolMatcher(DEFAULT_UNIVERSE)


def match_symbols(title: str, summary: str = "", *, universe: Iterable[SymbolProfile] | None = None) -> dict[str, Any]:
    if universe is None:
        return _default_matcher().match(title, summary)
    return SymbolMatcher(universe).match(title, summary)


def known_symbols(universe: Iterable[SymbolProfile] | None = None) -> tuple[str, ...]:
    items = tuple(universe) if universe is not None else DEFAULT_UNIVERSE
    return tuple(profile.symbol for profile in items)


def is_known_symbol(symbol: str, universe: Iterable[SymbolProfile] | None = None) -> bool:
    wanted = str(symbol or "").strip().upper()
    return wanted in set(known_symbols(universe))
