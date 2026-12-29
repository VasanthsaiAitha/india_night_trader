"""Check module dependencies and legacy entry-point compatibility offline."""

import ast
import unittest
from graphlib import TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def backend_imports():
    modules = {
        ".".join(path.relative_to(ROOT).with_suffix("").parts): path
        for path in (ROOT / "backend").rglob("*.py")
    }
    graph = {}
    for module, path in modules.items():
        imports = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
                imports.update(f"{node.module}.{alias.name}" for alias in node.names)
        graph[module] = imports
    return graph


class ArchitectureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = backend_imports()

    def reachable_imports(self, package):
        pending = [module for module in self.graph if module.startswith(package + ".")]
        self.assertTrue(pending, package)
        seen = set()
        while pending:
            module = pending.pop()
            if module not in seen:
                seen.add(module)
                pending.extend(self.graph.get(module, ()))
        return seen

    def test_backend_import_graph_is_acyclic(self):
        modules = set(self.graph)
        graph = {module: imports & modules for module, imports in self.graph.items()}
        self.assertEqual(set(TopologicalSorter(graph).static_order()), modules)

    def test_strategies_remain_signal_only(self):
        blocked = ("backend.execution", "backend.brokers", "backend.api", "fastapi", "neo_api_client")
        reachable = self.reachable_imports("backend.strategies")
        self.assertFalse(sorted(name for name in reachable if name.startswith(blocked)))

    def test_paper_cannot_reach_live_execution_or_broker_writes(self):
        blocked = (
            "backend.execution.live", "backend.api", "backend.brokers.kotak.auth",
            "backend.brokers.kotak.client", "backend.brokers.kotak.session",
            "fastapi", "neo_api_client",
        )
        provider = "backend.market_data.live_feed"
        reachable = self.reachable_imports("backend.execution.paper")
        for module in reachable & self.graph.keys():
            forbidden = set(blocked)
            if module == provider:
                forbidden.remove("neo_api_client")
            violations = sorted(name for name in self.graph[module] if name.startswith(tuple(forbidden)))
            self.assertFalse(violations, module)

        source = ROOT / "backend/market_data/live_feed.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        sdk_writes = {"place_order", "modify_order", "cancel_order", "totp_login", "totp_validate"}
        attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
        self.assertFalse(attributes & sdk_writes)

    def test_news_package_is_isolated_from_trading_and_http_layers(self):
        blocked = (
            "backend.execution", "backend.brokers", "backend.strategies",
            "backend.risk", "backend.api", "backend.persistence.live_journal",
            "fastapi", "neo_api_client",
        )
        reachable = self.reachable_imports("backend.news")
        self.assertFalse(sorted(name for name in reachable if name.startswith(blocked)))

    def test_trading_packages_do_not_import_news(self):
        packages = (
            "backend.strategies", "backend.execution", "backend.brokers",
            "backend.risk", "backend.market_data", "backend.backtesting",
            "backend.research", "backend.analytics", "backend.accounting",
            "backend.reporting",
        )
        violations = []
        for module, imports in self.graph.items():
            if any(module.startswith(prefix) for prefix in packages):
                for name in imports:
                    if name == "backend.news" or name.startswith("backend.news."):
                        violations.append((module, name))
        self.assertEqual(violations, [])

    def test_legacy_paths_and_entry_points(self):
        import live_execution
        import night_trader
        import paper_strategy_bridge
        import report_api
        from backend.core.paths import ROOT as checkout
        from backend.execution.paper import strategy_bridge
        from backend.execution.paper.engine import PaperEngine
        from backend.main import app
        from backend.market_data.cache import DEFAULT_CACHE_PATH
        from backend.persistence.live_journal import Journal

        self.assertEqual(checkout, ROOT)
        self.assertIs(report_api.app, app)
        self.assertIs(night_trader.PaperEngine, PaperEngine)
        self.assertIs(paper_strategy_bridge, strategy_bridge)
        self.assertIs(live_execution.Journal, Journal)
        self.assertEqual(Journal().path, ROOT / "output/live-test/journal.sqlite3")
        self.assertEqual(DEFAULT_CACHE_PATH, ROOT / "output/market-data/historical_cache.sqlite3")
