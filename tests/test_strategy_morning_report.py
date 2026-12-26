"""Offline tests for the 15-section strategy research morning report."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from backend.reporting.strategy_morning import (
    DISCLAIMER,
    REPORT_TITLE,
    SCHEMA_VERSION,
    SECTION_DEFINITIONS,
    build_morning_report,
    render_csv,
    render_html,
    render_json,
    write_morning_report,
)
from tests.test_strategy_research_journal import sample_report


class MorningReportBuilderTests(unittest.TestCase):
    def test_complete_report_has_exactly_fifteen_ordered_sections(self):
        payload = build_morning_report(
            sample_report(),
            session_id="sess-morning-1",
            generated_at="2026-12-16T01:30:00+00:00",
        )
        self.assertEqual(payload["schema_version"], SCHEMA_VERSION)
        self.assertEqual(payload["report_title"], REPORT_TITLE)
        self.assertEqual(payload["session_id"], "sess-morning-1")
        self.assertEqual(payload["generated_at"], "2026-12-16T01:30:00+00:00")
        self.assertTrue(payload["paper_only"])
        self.assertFalse(payload["live_auto_enabled"])
        self.assertEqual(payload["real_orders_submitted"], 0)
        self.assertEqual(payload["investment_recommendations"], [])
        self.assertTrue(payload["no_investment_recommendations"])
        self.assertIn("no investment advice", payload["disclaimer"].lower())
        self.assertIn("no investment recommendations", payload["disclaimer"].lower())
        self.assertEqual(payload["classification"], "synthetic_paper")
        self.assertEqual(payload["completion_status"], "complete")
        self.assertTrue(payload["is_complete"])
        self.assertFalse(payload["is_incomplete"])
        self.assertIsNone(payload["incomplete_reason"])
        self.assertEqual(payload["data_label"], "synthetic")
        self.assertEqual(payload["evaluation_mode"], "independent")
        self.assertEqual(payload["signal_mode"], "historical")
        self.assertEqual(payload["session_date"], "2026-12-15")
        self.assertEqual(payload["signal_date"], "2026-12-14")
        self.assertEqual(payload["strategies"], ["opening_range", "vwap"])
        self.assertEqual(payload["section_count"], 15)
        self.assertEqual(len(payload["sections"]), 15)

        sections = payload["sections"]
        self.assertEqual(
            [(s["order"], s["id"], s["title"]) for s in sections],
            [(i, sid, title) for i, (sid, title) in enumerate(SECTION_DEFINITIONS, 1)],
        )
        for section in sections:
            self.assertIsInstance(section["summary"], str)
            self.assertTrue(section["summary"])
            self.assertIn("data", section)
            self.assertIn(section["status"], ("available", "empty", "incomplete",
                                              "insufficient_evidence"))
        by_id = {s["id"]: s for s in sections}

        # 1 metadata + provenance
        metadata = by_id["report_metadata"]["data"]
        self.assertEqual(metadata["session_id"], "sess-morning-1")
        self.assertEqual(metadata["classification"], "synthetic_paper")
        self.assertFalse(metadata["is_incomplete"])
        self.assertTrue(metadata["no_investment_recommendations"])
        self.assertEqual(metadata["disclaimer"], DISCLAIMER)
        self.assertTrue(metadata["provenance"]["paper_only"])
        self.assertFalse(metadata["provenance"]["live_auto_enabled"])
        self.assertEqual(metadata["provenance"]["real_orders_submitted"], 0)
        self.assertTrue(metadata["provenance"]["simulated_fills_only"])
        self.assertEqual(metadata["provenance"]["evaluation_mode"], "independent")
        self.assertEqual(metadata["provenance"]["signal_mode"], "historical")
        self.assertEqual(metadata["provenance"]["config_hash"], "config-hash-1")
        self.assertEqual(metadata["provenance"]["order_entry_points_used"], [])
        self.assertFalse(metadata["provenance"]["holdout_touched"])

        # 2 summary/outcome
        summary = by_id["executive_summary"]["data"]
        self.assertEqual(summary["outcome_status"], "complete")
        self.assertEqual(summary["completion_status"], "complete")
        self.assertFalse(summary["is_incomplete"])
        self.assertEqual(summary["portfolio_count"], 2)
        self.assertEqual(summary["closed_trades"], 1)
        self.assertEqual(summary["open_positions"], 0)
        self.assertEqual(summary["comparison_status"], "partial_insufficient_evidence")
        self.assertEqual(summary["evidence_levels"]["opening_range"], "sufficient")
        self.assertEqual(summary["evidence_levels"]["vwap"], "none")

        # 3 configuration
        config_section = by_id["session_configuration"]["data"]
        self.assertEqual(config_section["evaluation_mode"], "independent")
        self.assertEqual(config_section["signal_mode"], "historical")
        self.assertEqual(set(config_section["portfolio_settings"]),
                         {"opening_range", "vwap"})
        self.assertEqual(
            config_section["portfolio_settings"]["opening_range"]["starting_capital_inr"],
            100000.0,
        )

        # 4 market data health is explicit and never fabricated
        market = by_id["market_data_health"]
        self.assertEqual(market["status"], "available")
        self.assertEqual(market["data"]["counts"]["symbols"], 2)
        self.assertEqual(market["data"]["counts"]["with_bars"], 1)
        self.assertEqual(market["data"]["counts"]["with_errors"], 1)
        self.assertFalse(market["data"]["cache_written"])
        self.assertFalse(market["data"]["holdout_touched"])
        self.assertIn("no candles are fabricated", market["data"]["note"])
        stale = next(row for row in market["data"]["symbols"]
                     if row["symbol"] == "STALE-EQ")
        self.assertEqual(stale["error"], "Stale quote")
        self.assertEqual(stale["bar_count"], 0)

        # 5 selection scan
        scan = by_id["selection_scan"]["data"]
        self.assertEqual(scan["selected_symbols"], ["TEST-EQ"])
        self.assertIsNone(scan["scan_error"])
        self.assertEqual(scan["scan"]["as_of"], "2026-12-14")

        # 6 portfolio configuration
        portfolio_config = by_id["portfolio_configuration"]["data"]
        self.assertTrue(portfolio_config["independent"])
        self.assertEqual(set(portfolio_config["portfolios"]),
                         {"opening_range", "vwap"})
        self.assertIn("never combined", by_id["portfolio_configuration"]["summary"])

        # 7 metrics + formulas/unavailable metrics
        metrics = by_id["performance_metrics"]["data"]
        self.assertEqual(set(metrics["metrics_by_portfolio"]),
                         {"opening_range", "vwap"})
        opening = metrics["metrics_by_portfolio"]["opening_range"]
        self.assertEqual(opening["total_trades"], 1)
        self.assertEqual(opening["net_pnl_inr"], 48.9)
        self.assertEqual(opening["fees_inr"], 1.1)
        self.assertEqual(opening["gross_pnl_inr"], 50.0)
        self.assertEqual(opening["max_drawdown_inr"], 0.0)
        self.assertEqual(opening["evidence_level"], "sufficient")
        vwap = metrics["metrics_by_portfolio"]["vwap"]
        self.assertEqual(vwap["total_trades"], 0)
        self.assertEqual(vwap["net_pnl_inr"], 0.0)
        self.assertIsNone(vwap["win_rate"])
        self.assertIsNone(vwap["profit_factor"])
        self.assertTrue(vwap["insufficient_evidence"])
        self.assertIn("win_rate", vwap["unavailable_metrics"])
        self.assertEqual(vwap["unavailable_metrics"]["profit_factor"],
                         "No closed trades.")
        self.assertIn("win_rate", metrics["unavailable_metrics"]["vwap"])
        self.assertEqual(metrics["portfolios_with_insufficient_evidence"], ["vwap"])
        for key in ("fees_inr", "net_pnl_inr", "win_rate", "profit_factor",
                    "max_drawdown"):
            self.assertIn(key, metrics["formulas"])
        self.assertIn("once", metrics["formulas"]["fees_inr"].lower())
        self.assertIn("slippage", metrics["formulas"]["net_pnl_inr"].lower())

        # 8 comparison with insufficient-evidence withholding
        comparison_section = by_id["strategy_comparison"]
        self.assertEqual(comparison_section["status"], "insufficient_evidence")
        comparison = comparison_section["data"]
        self.assertEqual(comparison["comparison_status"],
                         "partial_insufficient_evidence")
        self.assertEqual(comparison["insufficient_portfolios"], ["vwap"])
        self.assertEqual(comparison["ranking"], [])
        self.assertTrue(comparison["ranking_withheld"])
        self.assertFalse(comparison["auto_promoted"])
        self.assertEqual(comparison["promotion"], "research_only_not_promoted")

        # 9-12 positions, trades, fills, signals
        self.assertEqual(by_id["open_positions"]["status"], "empty")
        self.assertEqual(by_id["open_positions"]["data"]["open_positions_count"], 0)
        self.assertIn("fabricated price", by_id["open_positions"]["data"]["note"])
        closed = by_id["closed_trades"]["data"]
        self.assertEqual(closed["total_closed_trades"], 1)
        trade = closed["closed_trades"][0]
        self.assertEqual(trade["portfolio"], "opening_range")
        self.assertEqual(trade["strategy"], "opening_range")
        self.assertEqual(trade["symbol"], "TEST-EQ")
        self.assertEqual(trade["entry_price_inr"], 100.0)
        self.assertEqual(trade["exit_price_inr"], 105.0)
        self.assertEqual(trade["gross_pnl_inr"], 50.0)
        self.assertEqual(trade["fees_inr"], 1.1)
        self.assertEqual(trade["net_pnl_inr"], 48.9)
        self.assertEqual(trade["exit_reason"], "target")
        fills = by_id["simulated_fills"]["data"]
        self.assertEqual(fills["total_fills"], 1)
        self.assertEqual(fills["real_orders_submitted"], 0)
        self.assertEqual(fills["fills"][0]["portfolio"], "opening_range")
        self.assertEqual(fills["fills"][0]["price_inr"], 100.0)
        self.assertEqual(fills["fills"][0]["fee_inr"], 0.5)
        signals = by_id["observed_signals"]["data"]
        self.assertEqual(signals["total_signals"], 1)
        self.assertTrue(signals["research_only"])
        self.assertEqual(signals["signals"][0]["strategy"], "opening_range")
        self.assertEqual(signals["signals"][0]["entry_inr"], 100.0)
        self.assertEqual(signals["signals"][0]["stop_inr"], 95.0)
        self.assertEqual(signals["signals"][0]["target_inr"], 110.0)

        # 13 rejections
        rejections = by_id["rejection_analysis"]["data"]
        self.assertEqual(rejections["total"], 5)
        self.assertEqual(rejections["by_category"], {
            "execution": 2, "scan": 1, "signal": 1, "signal_failure": 1,
        })
        self.assertEqual(
            sum(item["count"] for item in rejections["top_reasons"]), 5,
        )

        # 14 equity curves and drawdown
        equity = by_id["equity_and_drawdown"]["data"]["portfolios"]
        self.assertEqual([row["portfolio"] for row in equity],
                         ["opening_range", "vwap"])
        opening_curve = equity[0]
        self.assertEqual(opening_curve["observations"], 2)
        self.assertEqual(opening_curve["ending_equity_inr"], 100048.9)
        self.assertEqual(opening_curve["max_drawdown_inr"], 0.0)
        self.assertFalse(opening_curve["insufficient_evidence"])
        self.assertTrue(equity[1]["insufficient_evidence"])

        # 15 estimated charges and disclosures
        charges = payload["estimated_charges"]
        self.assertEqual(charges["model"], "modeled_estimate")
        self.assertFalse(charges["contract_note_reconciled"])
        self.assertIn("not subtracted a second time", charges["note"])
        self.assertIn("never pooled", charges["note"])
        self.assertEqual(
            charges["by_portfolio"]["opening_range"]
            ["estimated_fees_on_closed_round_trips_inr"], 1.1)
        self.assertEqual(
            charges["by_portfolio"]["opening_range"]["estimated_all_fees_paid_inr"], 1.1)
        self.assertEqual(
            charges["by_portfolio"]["vwap"]["estimated_fees_on_closed_round_trips_inr"],
            0.0,
        )
        accounting = by_id["accounting_and_disclosures"]["data"]
        self.assertEqual(accounting["estimated_charges"], charges)
        self.assertTrue(accounting["accounting"]["decimal_accounting"])
        self.assertEqual(accounting["accounting"]["internal_unit"], "paise")
        self.assertEqual(accounting["investment_recommendations"], [])
        self.assertTrue(accounting["no_investment_recommendations"])
        joined = " ".join(accounting["disclosures"]).lower()
        self.assertIn("no real broker orders", joined)
        self.assertIn("never pooled", joined)
        self.assertIn("not deducted twice", joined)
        self.assertIn("no investment recommendations", joined)
        self.assertNotIn("recommend buying", joined)
        self.assertEqual(payload["disclosures"], accounting["disclosures"])
        self.assertEqual(payload["portfolios"]["opening_range"]["metrics"],
                         metrics["metrics_by_portfolio"]["opening_range"])

    def test_incomplete_session_banner_and_reason_are_explicit(self):
        report = sample_report()
        report["state"]["session_outcome"] = {
            "status": "incomplete",
            "detail": "Open PAPER position(s) remained at the configured close.",
        }
        payload = build_morning_report(
            report, session_id="sess-incomplete",
            generated_at="2026-12-16T01:30:00+00:00",
        )
        self.assertEqual(payload["completion_status"], "incomplete")
        self.assertTrue(payload["is_incomplete"])
        self.assertFalse(payload["is_complete"])
        self.assertIn("Open PAPER position(s) remained", payload["incomplete_reason"])
        sections = {s["id"]: s for s in payload["sections"]}
        self.assertEqual(sections["executive_summary"]["status"], "incomplete")
        self.assertTrue(sections["executive_summary"]["data"]["is_incomplete"])
        self.assertIn("incomplete", sections["executive_summary"]["summary"])
        self.assertIn(
            "Session completion status is incomplete",
            " ".join(payload["disclosures"]),
        )
        html_text = render_html(payload)
        self.assertIn('class="incomplete-banner"', html_text)
        self.assertIn("INCOMPLETE SESSION (incomplete)", html_text)
        self.assertIn("Open PAPER position(s) remained", html_text)
        csv_rows = list(csv.reader(io.StringIO(render_csv(payload))))
        self.assertEqual(len(csv_rows), 16)
        self.assertTrue(all(row[7] == "true" for row in csv_rows[1:]))

    def test_running_or_unknown_session_is_marked_incomplete_with_fallback_reason(self):
        report = sample_report()
        report["state"]["session_outcome"] = {"status": "running", "detail": ""}
        payload = build_morning_report(report, session_id="sess-running")
        self.assertEqual(payload["completion_status"], "running")
        self.assertTrue(payload["is_incomplete"])
        self.assertIn("still running", payload["incomplete_reason"])
        bogus = build_morning_report(
            report, session_id="sess-bogus", completion_status="not-a-real-status",
        )
        self.assertEqual(bogus["completion_status"], "incomplete")
        self.assertTrue(bogus["is_incomplete"])
        self.assertTrue(bogus["incomplete_reason"])

    def test_empty_report_explicitly_marks_unavailable_data_without_fabricating(self):
        payload = build_morning_report(
            {
                "data_label": "synthetic",
                "state": {"session_outcome": {"status": "complete", "detail": "done"}},
                "config": {},
            },
            session_id="sess-empty",
            generated_at="2026-12-16T01:30:00+00:00",
        )
        self.assertEqual(payload["section_count"], 15)
        sections = {s["id"]: s for s in payload["sections"]}
        self.assertEqual(sections["market_data_health"]["status"], "empty")
        self.assertEqual(sections["market_data_health"]["data"]["counts"]["symbols"], 0)
        self.assertEqual(sections["market_data_health"]["data"]["status"], "unavailable")
        self.assertEqual(sections["selection_scan"]["status"], "empty")
        self.assertEqual(sections["open_positions"]["status"], "empty")
        self.assertEqual(sections["closed_trades"]["status"], "empty")
        self.assertEqual(sections["simulated_fills"]["status"], "empty")
        self.assertEqual(sections["observed_signals"]["status"], "empty")
        self.assertEqual(sections["rejection_analysis"]["status"], "empty")
        self.assertEqual(sections["equity_and_drawdown"]["status"], "empty")
        self.assertEqual(
            sections["strategy_comparison"]["data"]["comparison_status"],
            "insufficient_evidence",
        )
        self.assertEqual(sections["strategy_comparison"]["data"]["ranking"], [])
        metrics = sections["performance_metrics"]["data"]["metrics_by_portfolio"]["shared"]
        self.assertEqual(metrics["total_trades"], 0)
        self.assertIsNone(metrics["win_rate"])
        self.assertIsNone(metrics["return_pct"])
        self.assertTrue(metrics["insufficient_evidence"])
        self.assertIn("win_rate", metrics["unavailable_metrics"])
        html_text = render_html(payload)
        self.assertNotIn('class="incomplete-banner"', html_text)
        self.assertIn("<td>shared</td><td>0.0</td><td>0.0</td>", html_text)
        self.assertIn("No investment recommendations.", html_text)

    def test_expected_synthetic_or_external_live_classification_in_morning_report(self):
        external = sample_report()
        external["data_label"] = "external"
        external["strategy"]["signal_mode"] = "live"
        external["strategy"]["data_source"] = "live_read_only"
        live_payload = build_morning_report(external, session_id="sess-live")
        self.assertEqual(live_payload["classification"], "live_paper")
        self.assertEqual(live_payload["provenance"]["signal_mode"], "live")
        self.assertEqual(live_payload["provenance"]["report_source"], "external")
        self.assertTrue(live_payload["provenance"]["paper_only"])
        replay = build_morning_report(
            {"data_label": "historical",
             "state": {"session_outcome": {"status": "complete"}}},
            session_id="sess-replay",
        )
        self.assertEqual(replay["classification"], "historical_replay")

    def test_persisted_equity_history_is_preferred_over_bundle_curve(self):
        report = sample_report()
        bundle = report["strategy"]["portfolios"]["opening_range"]
        bundle["equity_curve"] = [
            {"at": "2026-12-15T04:30:00+00:00", "value": 10_000_000},
            {"at": "2026-12-15T04:30:00+00:00", "value": 9_999_000},
            {"at": "2026-12-15T05:30:00+00:00", "value": 10_004_890},
        ]
        payload = build_morning_report(
            report,
            session_id="sess-persisted-equity",
            equity_history={
                "opening_range": [
                    {"at": "2026-12-15T04:30:00+00:00", "equity_paise": 9_999_000},
                    {"at": "2026-12-15T05:30:00+00:00", "equity_paise": 10_004_890},
                ],
            },
        )
        by_id = {section["id"]: section for section in payload["sections"]}
        rows = {
            row["portfolio"]: row
            for row in by_id["equity_and_drawdown"]["data"]["portfolios"]
        }
        self.assertEqual(rows["opening_range"]["observations"], 2)
        self.assertEqual(
            [(p["at"], p["value_paise"]) for p in rows["opening_range"]["points"]],
            [
                ("2026-12-15T04:30:00+00:00", 9_999_000),
                ("2026-12-15T05:30:00+00:00", 10_004_890),
            ],
        )
        # Portfolios without persisted points retain their bundle curve.
        vwap_curve = report["strategy"]["portfolios"]["vwap"]["equity_curve"]
        self.assertEqual(rows["vwap"]["observations"], len(vwap_curve))


class MorningReportRendererTests(unittest.TestCase):
    def make_payload(self, session_id="sess-render-1") -> dict:
        return build_morning_report(
            sample_report(),
            session_id=session_id,
            generated_at="2026-12-16T01:30:00+00:00",
        )

    def test_json_rendering_round_trips_without_nan(self):
        payload = self.make_payload()
        text = render_json(payload)
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)
        self.assertEqual(json.loads(text), payload)

    def test_csv_rendering_contains_fifteen_section_rows(self):
        payload = self.make_payload()
        reader = csv.reader(io.StringIO(render_csv(payload)))
        rows = list(reader)
        self.assertEqual(rows[0], [
            "order", "section_id", "section_title", "status", "session_id",
            "classification", "completion_status", "is_incomplete", "data_json",
        ])
        self.assertEqual(len(rows), 16)
        for index, row in enumerate(rows[1:], 1):
            self.assertEqual(int(row[0]), index)
            sid, title = SECTION_DEFINITIONS[index - 1]
            self.assertEqual(row[1], sid)
            self.assertEqual(row[2], title)
            self.assertEqual(row[3], payload["sections"][index - 1]["status"])
            self.assertEqual(row[4], "sess-render-1")
            self.assertEqual(row[5], "synthetic_paper")
            self.assertEqual(row[6], "complete")
            self.assertEqual(row[7], "false")
            parsed = json.loads(row[8])
            self.assertEqual(parsed, payload["sections"][index - 1]["data"])

    def test_csv_text_metadata_is_literal_in_spreadsheets(self):
        payload = {"session_id": "=1+1", "sections": [{"id": "summary", "data": {}}]}
        rows = list(csv.DictReader(io.StringIO(render_csv(payload))))
        self.assertEqual(rows[0]["session_id"], "'=1+1")
        self.assertEqual(rows[0]["section_id"], "summary")

    def test_html_rendering_has_fifteen_sections_charges_disclosures_and_escaping(self):
        payload = self.make_payload(session_id='sess-<script>alert("x")</script>')
        html_text = render_html(payload)
        self.assertIn(f"<title>{REPORT_TITLE}", html_text)
        self.assertIn("PAPER only:</strong> yes", html_text)
        self.assertIn("Real orders:</strong> 0", html_text)
        self.assertIn("LIVE_AUTO:</strong> disabled", html_text)
        self.assertEqual(html_text.count('class="report-section"'), 15)
        for order, (sid, _title) in enumerate(SECTION_DEFINITIONS, 1):
            self.assertIn(f'id="section-{sid}"', html_text)
            self.assertIn(f'data-section="{sid}" data-order="{order}"', html_text)
        self.assertIn("opening_range", html_text)
        self.assertIn("vwap", html_text)
        self.assertIn("Estimated charges (modeled, not contract-note verified)", html_text)
        self.assertIn("No investment recommendations.", html_text)
        self.assertIn("15 sections", html_text)
        self.assertNotIn('<script>alert("x")</script>', html_text)
        self.assertIn("&lt;script&gt;", html_text)
        # Embedded section JSON quotes are escaped, so no raw injection occurs.
        self.assertNotIn("<script>", html_text.lower())


class MorningReportWriteTests(unittest.TestCase):
    def test_write_morning_report_creates_all_formats_and_never_overwrites(self):
        payload = build_morning_report(
            sample_report(),
            session_id="sess-export-1",
            generated_at="2026-12-16T01:30:00+00:00",
        )
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "reports"
            first = write_morning_report(payload, base)
            first_dir = Path(first["directory"])
            self.assertTrue(first_dir.is_dir())
            self.assertEqual(first_dir.parent.name, "sess-export-1")
            self.assertTrue(first_dir.resolve().is_relative_to(base.resolve()))
            self.assertEqual(first["session_id"], "sess-export-1")
            self.assertEqual(first["sections"], 15)
            self.assertEqual(first["formats"], "json,csv,html")
            json_path = Path(first["json_path"])
            csv_path = Path(first["csv_path"])
            html_path = Path(first["html_path"])
            self.assertTrue(json_path.is_file())
            self.assertTrue(csv_path.is_file())
            self.assertTrue(html_path.is_file())
            json_text = json_path.read_text(encoding="utf-8")
            csv_text = csv_path.read_text(encoding="utf-8")
            html_text = html_path.read_text(encoding="utf-8")
            self.assertEqual(json_text, render_json(payload))
            self.assertEqual(csv_text, render_csv(payload))
            self.assertNotIn(b"\r\r\n", csv_path.read_bytes())
            self.assertEqual(html_text, render_html(payload))
            self.assertEqual(
                first["report_sha256"],
                hashlib.sha256(json_text.encode("utf-8")).hexdigest(),
            )
            self.assertTrue(first["export_id"].startswith("exp-"))
            before = (json_text, csv_text, html_text, json_path.stat().st_mtime_ns)

            # Writing the same report again must allocate a new directory and
            # leave every previous file byte-for-byte unchanged.
            second = write_morning_report(payload, base)
            second_dir = Path(second["directory"])
            self.assertNotEqual(second_dir, first_dir)
            self.assertEqual(second_dir.parent, first_dir.parent)
            self.assertTrue(second_dir.name.startswith(first_dir.name + "-2"))
            self.assertTrue(second_dir.is_dir())
            self.assertNotEqual(second["export_id"], first["export_id"])
            self.assertEqual(json_path.read_text(encoding="utf-8"), before[0])
            self.assertEqual(csv_path.read_text(encoding="utf-8"), before[1])
            self.assertEqual(html_path.read_text(encoding="utf-8"), before[2])
            self.assertEqual(json_path.stat().st_mtime_ns, before[3])

            # Different sessions go to separate folders and explicit export ids
            # are honoured.
            other_payload = build_morning_report(
                sample_report(), session_id="sess-export-2",
                generated_at="2026-12-16T01:30:00+00:00",
            )
            third = write_morning_report(other_payload, base, export_id="export-fixed")
            self.assertEqual(third["export_id"], "export-fixed")
            self.assertEqual(Path(third["directory"]).parent.name, "sess-export-2")
            self.assertNotEqual(Path(third["directory"]).parent, first_dir.parent)

    def test_session_id_path_traversal_is_sanitized(self):
        payload = build_morning_report(
            sample_report(),
            session_id="../../outside/evil",
            generated_at="2026-12-16T01:30:00+00:00",
        )
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "reports"
            written = write_morning_report(payload, base)
            directory = Path(written["directory"]).resolve()
            self.assertTrue(directory.is_relative_to(base.resolve()))
            self.assertEqual(directory.parent.name, ".._.._outside_evil")
            self.assertEqual(payload["session_id"], "../../outside/evil")


if __name__ == "__main__":
    unittest.main()
