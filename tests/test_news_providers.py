"""Offline tests for news text sanitization, feed parsing and HTTP fetching."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from backend.core.market_time import IST
from backend.news.config import NewsSettings
from backend.news.providers import (
    BUILTIN_BY_ID,
    BUILTIN_PROVIDERS,
    DEFAULT_PROVIDER_IDS,
    FeedParseError,
    FeedProvider,
    NewsHTTPFetcher,
    ProviderFetchError,
    parse_feed,
    parse_retry_after,
    resolve_provider_ids,
)
from backend.news.text import (
    MAX_SUMMARY_LENGTH,
    clean_label,
    clean_summary,
    clean_title,
    normalize_url,
    parse_aware_timestamp,
    parse_published_at,
    title_dedupe_key,
    titles_near_duplicate,
    url_dedupe_key,
)

UTC = timezone.utc
RSS_PROVIDER = BUILTIN_BY_ID["et_markets"]
ATOM_PROVIDER = FeedProvider(
    provider_id="atom_test",
    name="Atom Test",
    source_name="Atom Source",
    url="https://example.com/atom.xml",
    attribution="Test",
    terms_url="https://example.com/terms",
    max_items=2,
)


def rss_document(items: str, channel_title: str = "Markets") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version=\"2.0\" xmlns:content=\"http://purl.org/rss/1.0/modules/content/\">"
        f"<channel><title>{channel_title}</title>{items}</channel></rss>"
    )


def rss_item(
    title: str = "Reliance Industries shares rise",
    link: str = "https://example.com/a",
    guid: str = "guid-1",
    pub_date: str = "Mon, 28 Dec 2026 10:30:00 +0530",
    description: str = "<p>Net <b>profit</b> rises.</p><script>alert(1)</script>",
) -> str:
    return (
        f"<item><title><![CDATA[{title}]]></title><link>{link}</link>"
        f"<guid>{guid}</guid><pubDate>{pub_date}</pubDate>"
        f"<description><![CDATA[{description}]]></description></item>"
    )


class ProviderConfigTests(unittest.TestCase):
    def test_builtin_providers_are_verified_https_feeds_with_attribution(self):
        self.assertEqual(
            [provider.provider_id for provider in BUILTIN_PROVIDERS],
            ["et_markets", "mint_markets", "cnbc_markets", "rbi_press"],
        )
        self.assertEqual(DEFAULT_PROVIDER_IDS, tuple(p.provider_id for p in BUILTIN_PROVIDERS))
        for provider in BUILTIN_PROVIDERS:
            parts = urlsplit(provider.url)
            self.assertEqual(parts.scheme, "https")
            self.assertTrue(parts.hostname)
            self.assertTrue(provider.attribution)
            self.assertTrue(provider.terms_url.startswith("https://"))
            self.assertIn("2026-12-28", provider.verification_note)
            self.assertGreaterEqual(provider.min_interval_seconds, 180)
            self.assertGreater(provider.max_items, 0)
            self.assertTrue(provider.default_enabled)

    def test_resolve_provider_ids_handles_defaults_none_duplicates_and_unknown(self):
        self.assertEqual(resolve_provider_ids(None), DEFAULT_PROVIDER_IDS)
        self.assertEqual(resolve_provider_ids("  "), DEFAULT_PROVIDER_IDS)
        self.assertEqual(resolve_provider_ids("none"), ())
        self.assertEqual(resolve_provider_ids("NONE"), ())
        self.assertEqual(
            resolve_provider_ids("et_markets, unknown, mint_markets, ET_MARKETS"),
            ("et_markets", "mint_markets"),
        )
        self.assertEqual(resolve_provider_ids("unknown_only"), ())

    def test_settings_from_env_defaults_clamps_and_ai_configuration(self):
        defaults = NewsSettings.from_env({})
        self.assertEqual(defaults.refresh_cooldown_seconds, 60)
        self.assertEqual(defaults.retention_days, 120)
        self.assertEqual(defaults.enabled_provider_ids, DEFAULT_PROVIDER_IDS)
        self.assertFalse(defaults.ai_enabled)
        self.assertEqual(defaults.dedupe_near_window_days, 14)
        self.assertEqual(defaults.ai_url, "http://127.0.0.1:11434/api/generate")

        configured = NewsSettings.from_env({
            "NIGHT_TRADER_NEWS_ROOT": "C:/tmp/news-root",
            "NIGHT_TRADER_NEWS_PROVIDERS": "rbi_press",
            "NIGHT_TRADER_NEWS_REFRESH_COOLDOWN_SECONDS": "999999",
            "NIGHT_TRADER_NEWS_RETENTION_DAYS": "0",
            "NIGHT_TRADER_NEWS_TIMEOUT_SECONDS": "not-a-number",
            "NIGHT_TRADER_NEWS_MAX_FEED_BYTES": "1",
            "NIGHT_TRADER_NEWS_AI_ENABLED": "true",
            "NIGHT_TRADER_NEWS_AI_MODEL": "  qwen-test  ",
            "NIGHT_TRADER_NEWS_AI_TIMEOUT_SECONDS": "500",
            "NIGHT_TRADER_NEWS_AI_MAX_ITEMS_PER_REFRESH": "999",
            "NIGHT_TRADER_NEWS_DEDUPE_NEAR_WINDOW_DAYS": "0",
        })
        self.assertEqual(configured.db_path.as_posix(), "C:/tmp/news-root/news.sqlite3")
        self.assertEqual(configured.enabled_provider_ids, ("rbi_press",))
        self.assertEqual(configured.refresh_cooldown_seconds, 86_400)
        self.assertEqual(configured.retention_days, 1)
        self.assertEqual(configured.timeout_seconds, 10.0)
        self.assertEqual(configured.max_feed_bytes, 10_000)
        self.assertTrue(configured.ai_enabled)
        self.assertEqual(configured.ai_model, "qwen-test")
        self.assertEqual(configured.ai_timeout_seconds, 120.0)
        self.assertEqual(configured.ai_max_items_per_refresh, 50)
        self.assertEqual(configured.dedupe_near_window_days, 1)

        disabled = NewsSettings.from_env({"NIGHT_TRADER_NEWS_PROVIDERS": "none"})
        self.assertEqual(disabled.enabled_provider_ids, ())


class TextSanitizationTests(unittest.TestCase):
    def test_clean_title_and_summary_strip_html_scripts_and_bound_length(self):
        self.assertEqual(
            clean_title("<b>Reliance</b><script>alert(1)</script> shares rise"),
            "Reliance shares rise",
        )
        self.assertEqual(clean_title("  <i>  </i> "), "")
        summary = clean_summary("<p>" + ("word " * 300) + "</p>")
        self.assertLessEqual(len(summary), MAX_SUMMARY_LENGTH)
        self.assertTrue(summary.startswith("word word"))
        self.assertNotIn("<", summary)
        self.assertEqual(len(clean_label("x" * 900, max_length=40)), 40)

    def test_normalize_url_rejects_unsafe_schemes_and_strips_tracking(self):
        self.assertEqual(
            normalize_url("HTTPS://Example.COM:443/path/?utm_source=x&a=1&fbclid=y#frag"),
            "https://example.com/path/?a=1",
        )
        self.assertEqual(
            normalize_url("https://example.com/news?gclid=abc&keep=1&utm_medium=mail"),
            "https://example.com/news?keep=1",
        )
        for unsafe in (
            "javascript:alert(1)",
            "data:text/html,hello",
            "file:///etc/passwd",
            "https://user:pass@example.com/a",
            "https:///missing-host",
            "not a url",
            "ftp://example.com/file",
            "",
            None,
        ):
            self.assertEqual(normalize_url(unsafe), "", unsafe)
        self.assertEqual(url_dedupe_key("http://www.Example.com/a/?b=2&a=1&utm_source=t"), "example.com/a?a=1&b=2")
        self.assertEqual(
            url_dedupe_key("https://example.com/a?a=1&b=2"),
            url_dedupe_key("http://www.example.com/a/?b=2&a=1&utm_medium=email"),
        )

    def test_title_dedupe_and_near_duplicates(self):
        self.assertEqual(
            title_dedupe_key("Reliance Industries shares rise 5% - Economic Times"),
            title_dedupe_key("Reliance Industries shares rise 5% | Mint"),
        )
        self.assertNotEqual(
            title_dedupe_key("Reliance shares rise"),
            title_dedupe_key("TCS shares fall"),
        )
        self.assertTrue(titles_near_duplicate(
            "Reliance Industries shares jump 5% after strong Q3 results",
            "Reliance Industries shares jump 5% after strong Q3 results",
        ))
        self.assertFalse(titles_near_duplicate(
            "Reliance Industries shares jump 5% after strong Q3 results",
            "TCS wins large order from global bank",
        ))
        self.assertFalse(titles_near_duplicate("TCS rises", "TCS rises"))

    def test_parse_published_at_formats_and_timezones(self):
        self.assertEqual(
            parse_published_at("Mon, 28 Dec 2026 10:30:00 +0530"),
            datetime(2026, 12, 28, 5, 0, tzinfo=UTC),
        )
        self.assertEqual(
            parse_published_at("2026-12-28T10:30:00", default_tz=IST),
            datetime(2026, 12, 28, 5, 0, tzinfo=UTC),
        )
        self.assertEqual(
            parse_published_at("2026-12-28T10:30:00Z"),
            datetime(2026, 12, 28, 10, 30, tzinfo=UTC),
        )
        self.assertEqual(
            parse_published_at("28 déc. 2026 10:30:00", default_tz=IST),
            datetime(2026, 12, 28, 5, 0, tzinfo=UTC),
        )
        self.assertEqual(
            parse_published_at("lundi 28 décembre 2026 10:30 +0530"),
            datetime(2026, 12, 28, 5, 0, tzinfo=UTC),
        )
        self.assertIsNone(parse_published_at("not a date"))
        self.assertIsNone(parse_published_at(""))
        self.assertIsNone(parse_published_at("2026-13-40"))

    def test_parse_aware_timestamp_requires_offset(self):
        self.assertEqual(
            parse_aware_timestamp("2026-12-28T15:30:00+05:30"),
            datetime(2026, 12, 28, 10, 0, tzinfo=UTC),
        )
        self.assertEqual(
            parse_aware_timestamp("2026-12-28T10:00:00Z"),
            datetime(2026, 12, 28, 10, 0, tzinfo=UTC),
        )
        with self.assertRaises(ValueError):
            parse_aware_timestamp("2026-12-28T10:00:00")
        with self.assertRaises(ValueError):
            parse_aware_timestamp("bad")
        with self.assertRaises(ValueError):
            parse_aware_timestamp("")


class FeedParsingTests(unittest.TestCase):
    def test_parse_rss_sanitizes_fields_and_skips_untitled_items(self):
        payload = rss_document(
            rss_item(title="Reliance Industries shares rise", guid="https://example.com/a?utm_source=rss")
            + rss_item(title="", link="https://example.com/blank", guid="blank")
            + rss_item(
                title="TCS wins large order",
                link="javascript:alert(1)",
                guid="guid-tcs",
                pub_date="bad-date",
                description="Short excerpt",
            )
        )
        parsed = parse_feed(payload, RSS_PROVIDER)
        self.assertEqual(parsed.rejected_count, 1)
        self.assertEqual(parsed.truncated_count, 0)
        self.assertEqual(parsed.channel_title, "Markets")
        self.assertEqual(len(parsed.items), 2)
        first = parsed.items[0]
        self.assertEqual(first.provider_id, "et_markets")
        self.assertEqual(first.title, "Reliance Industries shares rise")
        self.assertEqual(first.url, "https://example.com/a")
        self.assertEqual(first.external_id, "https://example.com/a")
        self.assertEqual(first.summary, "Net profit rises.")
        self.assertEqual(first.published_at, datetime(2026, 12, 28, 5, 0, tzinfo=UTC))
        self.assertEqual(first.source_meta.get("feed_title"), "Markets")
        second = parsed.items[1]
        self.assertEqual(second.url, "")
        self.assertEqual(second.external_id, "guid-tcs")
        self.assertIsNone(second.published_at)
        self.assertEqual(second.published_at_raw, "bad-date")

    def test_parse_atom_and_truncation(self):
        atom = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Test Feed</title>
  <entry><title>First entry</title>
    <link rel="self" href="https://example.com/self"/>
    <link rel="alternate" href="https://example.com/one"/>
    <id>tag:example.com,2026:1</id>
    <updated>2026-12-28T10:00:00Z</updated>
    <summary>First summary</summary>
  </entry>
  <entry><title>Second entry</title>
    <link href="https://example.com/two"/>
    <id>tag:example.com,2026:2</id>
    <published>2026-12-28T09:00:00+05:30</published>
    <content>Second summary</content>
  </entry>
  <entry><title>Third entry</title>
    <link href="https://example.com/three"/>
    <id>tag:example.com,2026:3</id>
  </entry>
</feed>"""
        parsed = parse_feed(atom, ATOM_PROVIDER)
        self.assertEqual(parsed.channel_title, "Atom Test Feed")
        self.assertEqual(len(parsed.items), 2)
        self.assertEqual(parsed.truncated_count, 1)
        self.assertEqual(parsed.items[0].url, "https://example.com/one")
        self.assertEqual(parsed.items[0].published_at, datetime(2026, 12, 28, 10, 0, tzinfo=UTC))
        self.assertEqual(parsed.items[1].url, "https://example.com/two")
        self.assertEqual(parsed.items[1].published_at, datetime(2026, 12, 28, 3, 30, tzinfo=UTC))

    def test_naive_rbi_pubdate_is_treated_as_ist(self):
        rbi = BUILTIN_BY_ID["rbi_press"]
        payload = rss_document(rss_item(pub_date="Dec 28, 2026 10:30:00"))
        parsed = parse_feed(payload, rbi)
        self.assertEqual(len(parsed.items), 1)
        self.assertEqual(parsed.items[0].published_at, datetime(2026, 12, 28, 5, 0, tzinfo=UTC))

    def test_parse_feed_rejects_doctype_entities_and_bad_xml(self):
        with self.assertRaises(FeedParseError):
            parse_feed(
                '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY y "z">]><rss><channel/></rss>',
                RSS_PROVIDER,
            )
        with self.assertRaises(FeedParseError):
            parse_feed("<rss><channel><item>", RSS_PROVIDER)
        with self.assertRaises(FeedParseError):
            parse_feed("", RSS_PROVIDER)

    def test_parse_retry_after_seconds_and_http_date(self):
        self.assertEqual(parse_retry_after("120"), 120)
        self.assertEqual(parse_retry_after("999999"), 86_400)
        self.assertIsNone(parse_retry_after(None))
        self.assertIsNone(parse_retry_after("nonsense"))
        now = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
        self.assertEqual(
            parse_retry_after("Mon, 28 Dec 2026 10:01:00 GMT", now=now),
            60,
        )
        self.assertEqual(
            parse_retry_after("Mon, 28 Dec 2026 09:00:00 GMT", now=now),
            0,
        )


class FetcherTests(unittest.TestCase):
    def test_conditional_fetch_parses_and_preserves_validators(self):
        body = rss_document(rss_item()).encode("utf-8")
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["if_none_match"] = request.headers.get("if-none-match")
            seen["if_modified_since"] = request.headers.get("if-modified-since")
            seen["user_agent"] = request.headers.get("user-agent")
            seen["host"] = request.url.host
            return httpx.Response(
                200,
                content=body,
                headers={
                    "Content-Type": "application/rss+xml; charset=utf-8",
                    "ETag": '"abc"',
                    "Last-Modified": "Mon, 28 Dec 2026 05:00:00 GMT",
                },
            )

        fetcher = NewsHTTPFetcher(transport=httpx.MockTransport(handler))
        result = fetcher.fetch(
            RSS_PROVIDER,
            etag='"old"',
            last_modified="Sun, 27 Dec 2026 05:00:00 GMT",
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.etag, '"abc"')
        self.assertEqual(result.last_modified, "Mon, 28 Dec 2026 05:00:00 GMT")
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.content_bytes, len(body))
        self.assertEqual(seen["host"], "economictimes.indiatimes.com")
        self.assertEqual(seen["if_none_match"], '"old"')
        self.assertEqual(seen["if_modified_since"], "Sun, 27 Dec 2026 05:00:00 GMT")
        self.assertIn("IndiaNightTraderNews", seen["user_agent"])

    def test_not_modified_keeps_existing_validators(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(304, headers={"ETag": '"new"'})

        fetcher = NewsHTTPFetcher(transport=httpx.MockTransport(handler))
        result = fetcher.fetch(
            RSS_PROVIDER,
            etag='"abc"',
            last_modified="Mon, 28 Dec 2026 05:00:00 GMT",
        )
        self.assertTrue(result.not_modified)
        self.assertEqual(result.status_code, 304)
        self.assertEqual(result.etag, '"new"')
        self.assertEqual(result.last_modified, "Mon, 28 Dec 2026 05:00:00 GMT")
        self.assertEqual(result.items, [])

    def test_redirects_html_and_http_errors_are_sanitized(self):
        cases = [
            (httpx.Response(302, headers={"Location": "https://elsewhere.example/"}), "redirect_blocked", 302),
            (httpx.Response(200, content=b"<html></html>", headers={"Content-Type": "text/html; charset=utf-8"}), "unexpected_content_type", 200),
            (httpx.Response(403, content=b"forbidden"), "http_error", 403),
            (httpx.Response(429, headers={"Retry-After": "120"}), "rate_limited", 429),
            (httpx.Response(503, headers={"Retry-After": "15"}), "rate_limited", 503),
        ]
        for response, expected_code, expected_status in cases:
            with self.subTest(code=expected_code, status=expected_status):
                fetcher = NewsHTTPFetcher(
                    transport=httpx.MockTransport(lambda request, resp=response: resp)
                )
                with self.assertRaises(ProviderFetchError) as caught:
                    fetcher.fetch(RSS_PROVIDER)
                self.assertEqual(caught.exception.code, expected_code)
                self.assertEqual(caught.exception.status_code, expected_status)
                if expected_status in (429, 503):
                    self.assertEqual(caught.exception.retry_after_seconds, 120 if expected_status == 429 else 15)

    def test_payload_limit_parse_errors_timeout_and_network_errors(self):
        oversized = rss_document(rss_item(description="x" * 5000)).encode("utf-8")
        too_big = NewsHTTPFetcher(
            max_bytes=1024,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, content=oversized, headers={"Content-Type": "application/rss+xml"}
                )
            ),
        )
        with self.assertRaises(ProviderFetchError) as caught:
            too_big.fetch(RSS_PROVIDER)
        self.assertEqual(caught.exception.code, "payload_too_large")

        invalid_xml = NewsHTTPFetcher(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, content=b"<rss><broken>", headers={"Content-Type": "application/xml"}
                )
            )
        )
        with self.assertRaises(ProviderFetchError) as caught:
            invalid_xml.fetch(RSS_PROVIDER)
        self.assertEqual(caught.exception.code, "parse_error")

        def timeout(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        with self.assertRaises(ProviderFetchError) as caught:
            NewsHTTPFetcher(transport=httpx.MockTransport(timeout)).fetch(RSS_PROVIDER)
        self.assertEqual(caught.exception.code, "timeout")

        def network(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("offline", request=request)

        with self.assertRaises(ProviderFetchError) as caught:
            NewsHTTPFetcher(transport=httpx.MockTransport(network)).fetch(RSS_PROVIDER)
        self.assertEqual(caught.exception.code, "network_error")

    def test_conditional_fetch_does_not_forward_unexpected_redirects(self):
        requested = []

        def handler(request: httpx.Request) -> httpx.Response:
            requested.append(str(request.url))
            if len(requested) == 1:
                return httpx.Response(301, headers={"Location": "https://evil.example/feed"})
            return httpx.Response(200, content=rss_document(rss_item()).encode("utf-8"))

        fetcher = NewsHTTPFetcher(transport=httpx.MockTransport(handler))
        with self.assertRaises(ProviderFetchError):
            fetcher.fetch(RSS_PROVIDER)
        self.assertEqual(len(requested), 1)


if __name__ == "__main__":
    unittest.main()
