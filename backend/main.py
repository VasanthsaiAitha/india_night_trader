"""Composition root for the local India Night Trader API."""

import asyncio
import logging
from contextlib import suppress
import os
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from backend.api.dashboard import DashboardKotak
from backend.api.dashboard import DashboardPaper
from backend.news.config import NewsSettings
from backend.news.service import NewsService
from backend.persistence.live_journal import Journal
from backend.persistence.news_journal import NewsJournal
from backend.persistence.research_journal import ResearchJournal
from backend.execution.paper.session import PaperSession
from backend.api.configuration import LIVE_POLICY
from backend.api.configuration import live_journal
from backend.api.configuration import CONTROL_ROOT
from backend.api.routes import news
from backend.api.routes import paper
from backend.api.routes import live
from backend.api.routes import market_data
from backend.api.routes import research
from backend.api.routes import dynamic_selection
from backend.api.routes import market_sector_intelligence
from backend.api.routes import strategy_research
from backend.api.routes.research import _opening_range_inr
from backend.market_data.providers.tejhq_provider import TejhqProvider


async def monitor_orders(service):
    while True:
        await asyncio.sleep(20)
        try:
            await asyncio.to_thread(service.monitor)
        except Exception:
            logging.getLogger(__name__).error("Broker monitoring unavailable. Check open orders directly in Kotak.")


async def monitor_news_scheduler(service):
    """Single lightweight poll loop for the persistent news scheduler.

    The persisted SQLite lease prevents duplicate task execution if another
    worker is active. When the scheduler is disabled (the default), each poll
    only reads persisted state and does not write or contact providers.
    """
    logger = logging.getLogger(__name__)
    try:
        while True:
            try:
                tick = asyncio.create_task(asyncio.to_thread(service.scheduler.tick))
                try:
                    await asyncio.shield(tick)
                except asyncio.CancelledError:
                    # Cancelling the await does not stop a running thread.
                    with suppress(Exception):
                        await tick
                    raise
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("News scheduler tick failed.")
            await asyncio.sleep(max(5, service.settings.scheduler_poll_seconds))
    finally:
        with suppress(Exception):
            await asyncio.to_thread(service.scheduler.release_worker_lease)


@asynccontextmanager
async def lifespan(app):
    app.state.market_data_pilot_path = os.environ.get("NIGHT_TRADER_MARKET_DATA_PILOT_DB")
    app.state.tejhq_provider = TejhqProvider()
    values = [os.environ.get(f"NIGHT_TRADER_SESSION_{name}") for name in ("CONFIG", "FEED", "OUTPUT")]
    if any(values) and not all(values):
        raise ValueError("Set all three NIGHT_TRADER_SESSION paths to enable paper controls.")
    app.state.paper_session = PaperSession(*(Path(value).resolve() for value in values)) if all(values) else None
    app.state.dashboard_kotak = DashboardKotak(live_journal(), LIVE_POLICY)
    research_root = os.environ.get("NIGHT_TRADER_RESEARCH_ROOT")
    app.state.research_journal = (
        ResearchJournal(Path(research_root) / "research.sqlite3")
        if research_root else ResearchJournal()
    )
    news_root = os.environ.get("NIGHT_TRADER_NEWS_ROOT")
    news_journal = (
        NewsJournal(Path(news_root) / "news.sqlite3")
        if news_root else NewsJournal()
    )
    app.state.news_journal = news_journal
    app.state.news_service = NewsService(news_journal, NewsSettings.from_env())
    app.state.dashboard_paper = DashboardPaper(
        CONTROL_ROOT, Journal(CONTROL_ROOT / "settings.sqlite3"),
        app.state.dashboard_kotak.paper_quotes,
        research_journal=app.state.research_journal,
    )
    monitor = asyncio.create_task(monitor_orders(app.state.dashboard_kotak))
    news_scheduler = asyncio.create_task(monitor_news_scheduler(app.state.news_service))
    try:
        yield
    finally:
        monitor.cancel()
        news_scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await monitor
        with suppress(asyncio.CancelledError):
            await news_scheduler
        if app.state.paper_session is not None:
            await asyncio.to_thread(app.state.paper_session.close)
        if app.state.dashboard_paper.controller is not None:
            await asyncio.to_thread(app.state.dashboard_paper.controller.close)
        await asyncio.to_thread(app.state.dashboard_kotak.close)


app = FastAPI(title="India Night Trader Paper API", lifespan=lifespan)

app.include_router(paper.router)
app.include_router(live.router)
app.include_router(research.router)
app.include_router(dynamic_selection.router)
app.include_router(market_sector_intelligence.router)
app.include_router(strategy_research.router)
app.include_router(news.router)
app.include_router(market_data.router)
