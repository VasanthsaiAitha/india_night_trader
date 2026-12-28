"""Offline tests for guarded NSE symbol matching."""

from __future__ import annotations

import unittest

from backend.news.matching import (
    DEFAULT_UNIVERSE,
    SymbolMatcher,
    SymbolProfile,
    is_known_symbol,
    known_symbols,
    match_symbols,
)


def symbols_for(title: str, summary: str = "") -> list[tuple[str, str, float, bool]]:
    result = match_symbols(title, summary)
    return [
        (
            item["symbol"],
            item["match_type"],
            item["confidence"],
            item["review_required"],
        )
        for item in result["matches"]
    ]


class MatchingTests(unittest.TestCase):
    def test_default_universe_covers_watchlist_and_broad_nse_names(self):
        symbols = set(known_symbols())
        self.assertGreaterEqual(len(DEFAULT_UNIVERSE), 75)
        required = {
            "RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "SBIN", "BHARTIARTL",
            "ITC", "LT", "AXISBANK", "KOTAKBANK", "HINDUNILVR", "SUNPHARMA", "MARUTI",
        }
        self.assertTrue(required.issubset(symbols), sorted(required - symbols))
        self.assertTrue(is_known_symbol("reliance"))
        self.assertFalse(is_known_symbol("NOTREAL"))
        self.assertFalse(is_known_symbol(""))
        self.assertEqual(len(symbols), len(DEFAULT_UNIVERSE))

    def test_exchange_qualified_cashtag_and_suffix_are_high_confidence(self):
        cases = [
            ("NSE: RELIANCE shares rise", "RELIANCE", "exchange_qualified_ticker"),
            ("BSE-TCS Q3 update", "TCS", "exchange_qualified_ticker"),
            ("$TCS wins large order", "TCS", "cashtag_ticker"),
            ("INFY.NS falls after weak results", "INFY", "exchange_suffix_ticker"),
            ("SBIN.BO rises", "SBIN", "exchange_suffix_ticker"),
        ]
        for title, symbol, match_type in cases:
            with self.subTest(title=title):
                matches = symbols_for(title)
                self.assertTrue(matches, title)
                self.assertEqual(matches[0][0], symbol)
                self.assertEqual(matches[0][1], match_type)
                self.assertEqual(matches[0][2], 0.95)
                self.assertFalse(matches[0][3])
        # Exchange qualification removes ambiguity from a short ticker.
        qualified = match_symbols("NSE: ITC shares rise")
        self.assertEqual(qualified["matches"][0]["symbol"], "ITC")
        self.assertEqual(qualified["matches"][0]["confidence"], 0.95)
        self.assertFalse(qualified["matches"][0]["review_required"])
        self.assertEqual(qualified["guarded_mentions"], [])

    def test_company_and_alias_phrases_match_case_insensitively(self):
        cases = [
            ("Reliance Industries shares jump 5%", ["RELIANCE"], False),
            ("reliance jio launches new plan", ["RELIANCE"], False),
            ("TCS wins large order from global bank", ["TCS"], False),
            ("Tata Consultancy Services announces dividend", ["TCS"], False),
            ("HDFC Bank reports higher profit", ["HDFCBANK"], False),
            ("Infosys and Wipro shares fall after weak guidance", ["INFY", "WIPRO"], False),
            ("Tata Steel and Tata Motors plan expansion", ["TATASTEEL", "TATAMOTORS"], False),
            ("Larsen and Toubro wins a large order", ["LT"], True),
            ("L&T wins a large order from Indian Railways", ["LT"], True),
            ("Vodafone Idea shares fall after weak results", ["IDEA"], True),
            ("Yes Bank shares rise after fundraising", ["YESBANK"], True),
            ("Mahindra & Mahindra reports sales", ["M&M"], False),
        ]
        for title, expected, is_ambiguous in cases:
            with self.subTest(title=title):
                result = match_symbols(title)
                self.assertEqual([item["symbol"] for item in result["matches"]], expected)
                for item in result["matches"]:
                    self.assertIn(
                        item["match_type"], ("company_phrase", "uppercase_ticker_token")
                    )
                    self.assertFalse(item["review_required"])
                    self.assertEqual(
                        item["explanation"]["ambiguous_symbol"], is_ambiguous
                    )
                    if item["match_type"] == "company_phrase":
                        self.assertEqual(item["confidence"], 0.92)
                        self.assertEqual(item["explanation"]["rule"], "company_phrase")
                    else:
                        self.assertEqual(item["match_type"], "uppercase_ticker_token")
                        self.assertEqual(item["confidence"], 0.86)
                self.assertEqual(result["guarded_mentions"], [])

    def test_uppercase_standalone_tickers_with_ambiguity_policy(self):
        cases = [
            ("RELIANCE Q3 results beat estimates", "RELIANCE", 0.86, False, False),
            ("RIL Q3 results beat estimates", "RELIANCE", 0.86, False, False),
            ("TCS wins large order", "TCS", 0.86, False, False),
            ("ITC shares rise on dividend news", "ITC", 0.80, False, True),
            ("LT wins a large order from Indian Railways", "LT", 0.68, True, True),
            ("IDEA shares fall after weak results", "IDEA", 0.66, True, True),
            ("YES shares rise after fundraising", "YESBANK", 0.64, True, True),
        ]
        for title, expected_symbol, confidence, review, ambiguous in cases:
            with self.subTest(title=title):
                result = match_symbols(title)
                self.assertEqual(len(result["matches"]), 1, result)
                item = result["matches"][0]
                self.assertEqual(item["symbol"], expected_symbol)
                self.assertEqual(item["match_type"], "uppercase_ticker_token")
                self.assertEqual(item["confidence"], confidence)
                self.assertEqual(item["review_required"], review)
                self.assertEqual(item["explanation"]["rule"], "uppercase_ticker_token")
                self.assertEqual(item["explanation"]["ticker"], title.split()[0])
                self.assertEqual(item["explanation"]["ambiguous_symbol"], ambiguous)
                self.assertTrue(item["explanation"]["notes"])
                self.assertEqual(result["guarded_mentions"], [])

    def test_lowercase_and_titlecase_ambiguous_tokens_are_not_assigned(self):
        cases = [
            ("The itc committee met today", "ITC"),
            ("A study of itc Ltd distribution", "ITC"),  # phrase wins; guarded skipped
            ("The Idea of a new factory", "IDEA"),
            ("Idea Cellular shares fall", "IDEA"),
            ("Lt is a common abbreviation", "LT"),
            ("The answer is yes for the proposal", "YES"),
        ]
        for title, token in cases:
            with self.subTest(title=title):
                result = match_symbols(title)
                if "itc Ltd" in title:
                    self.assertEqual([item["symbol"] for item in result["matches"]], ["ITC"])
                    self.assertEqual(result["guarded_mentions"], [])
                    continue
                self.assertEqual(result["matches"], [])
                self.assertTrue(result["guarded_mentions"])
                guarded = result["guarded_mentions"][0]
                self.assertEqual(guarded["ticker"], token)
                self.assertFalse(guarded["assigned"])
                self.assertEqual(guarded["confidence"], 0.0)
                self.assertTrue(guarded["review_required"])
                self.assertEqual(guarded["reason"], "ambiguous_short_ticker_weak_context")
                self.assertEqual(guarded["explanation"]["rule"], "ambiguity_guard")
                self.assertIn("required_context", guarded["explanation"])

    def test_guarded_mentions_are_suppressed_when_symbol_already_matched(self):
        result = match_symbols("ITC Ltd announces dividend; ITC shares rise")
        self.assertEqual([item["symbol"] for item in result["matches"]], ["ITC"])
        self.assertEqual(result["guarded_mentions"], [])
        result = match_symbols("Larsen & Toubro order; L&T wins contract")
        self.assertEqual([item["symbol"] for item in result["matches"]], ["LT"])
        self.assertEqual(result["guarded_mentions"], [])

    def test_summary_matching_and_context_metadata(self):
        result = match_symbols(
            "Markets close higher",
            "TCS wins a large order and Reliance Industries gains; $INFY rises.",
        )
        matches = {item["symbol"]: item for item in result["matches"]}
        self.assertEqual(set(matches), {"RELIANCE", "TCS", "INFY"})
        self.assertEqual(matches["TCS"]["explanation"]["context"], "summary")
        self.assertEqual(matches["RELIANCE"]["explanation"]["context"], "summary")
        self.assertEqual(matches["INFY"]["match_type"], "cashtag_ticker")
        self.assertEqual(matches["INFY"]["explanation"]["context"], "summary")

    def test_substrings_and_generic_words_do_not_match(self):
        for title in (
            "TCSX and ITCX are fictitious tickers",
            "The tcsx committee and itc committee met",
            "Tata group companies reported mixed results",
            "Reliance on fossil fuels is declining",
            "HDFC announced a merger update without bank context",
            "NIFTY 50 rises 1% as banks rally",
        ):
            with self.subTest(title=title):
                result = match_symbols(title)
                self.assertEqual(result["matches"], [], title)

    def test_custom_universe_and_result_disclosures(self):
        universe = (
            SymbolProfile("ACME", "Acme Industries", ("Acme Industries",), ("ACMX",)),
            SymbolProfile("SHORT", "Short Corp", ("Short Corp",), ambiguous=True),
        )
        result = match_symbols("Acme Industries and ACMX shares rise", universe=universe)
        self.assertEqual({item["symbol"] for item in result["matches"]}, {"ACME"})
        self.assertEqual(result["universe_size"], 2)
        self.assertEqual(result["ruleset"], "news-match-v1")
        self.assertEqual(result["method"], "deterministic_symbol_matcher")
        self.assertFalse(result["calibrated_probability"])
        self.assertIn("not a probability", result["note"])
        custom_known = SymbolMatcher(universe)
        possible = custom_known.match("SHORT shares rise")
        self.assertEqual(possible["matches"][0]["symbol"], "SHORT")
        self.assertTrue(possible["matches"][0]["review_required"])
        self.assertTrue(is_known_symbol("ACME", universe))
        self.assertFalse(is_known_symbol("RELIANCE", universe))
        self.assertEqual(known_symbols(universe), ("ACME", "SHORT"))


if __name__ == "__main__":
    unittest.main()
