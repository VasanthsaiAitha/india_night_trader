"""Generate a local research report from completed INR 200 ORB PAPER reports."""
import argparse
import json
from pathlib import Path

from backend.core.file_io import atomic_write
from backend.news.quality import QualityService
from backend.news.shadow import evaluate
from backend.persistence.news_journal import NewsJournal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--news-db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--materiality", type=float, default=.65)
    parser.add_argument("--observe-only", action="store_true")
    parser.add_argument("--reviewer", help="Export a blind review queue instead of a comparison")
    parser.add_argument("reports", nargs="*", type=Path)
    args = parser.parse_args()
    if args.output.resolve() in {p.resolve() for p in [args.news_db, *args.reports]}:
        parser.error("Choose a separate output file")
    journal = NewsJournal(args.news_db)
    if args.reviewer:
        result = QualityService(journal).queue(labeler=args.reviewer, limit=100, include_duplicates=True)
        atomic_write(args.output, json.dumps(result, indent=2, allow_nan=False))
        return
    if not args.reports:
        parser.error("Supply at least one completed PAPER report")
    result = evaluate([json.loads(p.read_bytes()) for p in args.reports], journal,
                      hours=args.hours, materiality=args.materiality, skip_negative=not args.observe_only)
    if args.news_db.is_file():
        result["quality"] = QualityService(journal).evaluation()
    atomic_write(args.output, json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
