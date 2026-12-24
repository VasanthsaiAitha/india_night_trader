#!/usr/bin/env python3
"""Debug why REL-EQ is not making it into the shortlist even with min_shortlist=1."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tests.test_market_ranking import FakeCache, make_candles
from backend.market_data.ranking import MarketRanker, DEFAULT_CONFIG
from backend.market_data.cache import Candle
from backend.core.money import paise


def main():
    base = date(2026, 12, 18)
    
    # Create instruments and cache same as test
    instruments = {
        "1": {"symbol": "REL-EQ", "token": "1", "name": "RELIANCE"},
        "2": {"symbol": "TCS-EQ", "token": "2", "name": "TCS"},
        "3": {"symbol": "INFY-EQ", "token": "3", "name": "INFOSYS"},
    }
    
    candles_by_symbol = {
        "REL-EQ": make_candles(base, 40),
        "TCS-EQ": make_candles(base, 40),
        "INFY-EQ": make_candles(base, 40),
    }
    
    cache = FakeCache(candles_by_symbol)
    
    # Test 1: With DEFAULT_CONFIG (max_price_inr=25.0) - this is what causes the rejection
    print("TEST 1: DEFAULT_CONFIG with min_shortlist=1, max_shortlist=2")
    print("-" * 80)
    ranker = MarketRanker(cache, instruments, as_of=base, 
                          config=dict(DEFAULT_CONFIG, min_shortlist=1, max_shortlist=2))
    
    result = ranker.rank()
    
    print("=" * 80)
    print("RESULT SUMMARY")
    print("=" * 80)
    print(f"Universe size: {result.universe_size}")
    print(f"Screened count: {result.screened_count}")
    print(f"Shortlist size: {len(result.shortlist)}")
    print(f"Rejected count: {len(result.rejected)}")
    print()
    
    print("=" * 80)
    print("SHORTLIST")
    print("=" * 80)
    if result.shortlist:
        for s in result.shortlist:
            print(f"  {s.symbol} (token={s.token}) - Score: {s.score:.4f}, Rank: {s.rank}")
            print(f"    Price: {s.price_paise/100.0 if s.price_paise else 'N/A'} INR")
            print(f"    Avg Volume: {s.average_volume}")
            print(f"    ATR%: {s.atr_pct}")
            print(f"    Completeness: {s.coverage.get('completeness_window')}")
            if s.rejection_reason:
                print(f"    REJECTION: {s.rejection_reason}")
    else:
        print("  (empty)")
    print()
    
    print("=" * 80)
    print("REJECTED")
    print("=" * 80)
    if result.rejected:
        for s in result.rejected:
            print(f"  {s.symbol} (token={s.token}) - Score: {s.score:.4f}, Rank: {s.rank}")
            print(f"    Price: {s.price_paise/100.0 if s.price_paise else 'N/A'} INR")
            print(f"    Avg Volume: {s.average_volume}")
            print(f"    ATR%: {s.atr_pct}")
            print(f"    Completeness: {s.coverage.get('completeness_window')}")
            print(f"    REJECTION REASON: {s.rejection_reason}")
    else:
        print("  (empty)")
    print()
    
    print("=" * 80)
    print("REJECTION REASONS FOR ALL SYMBOLS")
    print("=" * 80)
    for s in result.shortlist + result.rejected:
        print(f"\n{s.symbol}:")
        print(f"  screened_out: {s.screened_out}")
        print(f"  rejection_reason: {s.rejection_reason}")
        print(f"  score: {s.score:.4f}")
        print(f"  rank: {s.rank}")
        print(f"  price_paise: {s.price_paise} ({s.price_paise/100.0 if s.price_paise else 'N/A'} INR)")
        print(f"  average_volume: {s.average_volume}")
        print(f"  relative_volume: {s.relative_volume}")
        print(f"  atr_pct: {s.atr_pct}")
        print(f"  completeness_window: {s.coverage.get('completeness_window')}")
    
    # Test 2: With max_price_inr=100.0 (like the working test)
    print("\n\n" + "=" * 80)
    print("TEST 2: With max_price_inr=100.0 (like test_shortlist_bounded)")
    print("=" * 80)
    ranker2 = MarketRanker(cache, instruments, as_of=base, 
                           config=dict(DEFAULT_CONFIG, min_shortlist=1, max_shortlist=2, max_price_inr=100.0))
    result2 = ranker2.rank()
    print(f"Shortlist: {[s.symbol for s in result2.shortlist]}")
    print(f"Rejected: {[s.symbol for s in result2.rejected]}")
    print("\nAll stocks:")
    for s in result2.shortlist + result2.rejected:
        print(f"  {s.symbol}: screened_out={s.screened_out}, rejection={s.rejection_reason}, score={s.score:.4f}")
    
    # Test 3: Exact same config as test_shortlist_bounded
    print("\n\n" + "=" * 80)
    print("TEST 3: Exact same config as test_shortlist_bounded")
    print("=" * 80)
    ranker3 = MarketRanker(cache, instruments, as_of=base, 
                           config=dict(DEFAULT_CONFIG, max_shortlist=2, min_shortlist=1, 
                                       max_price_inr=100.0, min_completeness=0.0))
    result3 = ranker3.rank()
    print(f"Shortlist: {[s.symbol for s in result3.shortlist]}")
    print(f"Rejected: {[s.symbol for s in result3.rejected]}")
    print("\nAll stocks:")
    for s in result3.shortlist + result3.rejected:
        print(f"  {s.symbol}: screened_out={s.screened_out}, rejection={s.rejection_reason}, score={s.score:.4f}")


if __name__ == "__main__":
    main()
