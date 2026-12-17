"""Step 3 - Daily scraper + delta uploader job entrypoint.

Re-scrapes support.optisigns.com, detects new/updated articles by content
SHA-256 against the Gemini File Search store, uploads only the delta, and
logs added / updated / skipped counts.

Usage:
    python main.py
    python main.py --limit 50
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

import scraper
import uploader

load_dotenv()

log = logging.getLogger("main")


def run_job(out_dir: Path, limit: int | None = None, summary_path: Path | None = None) -> int:
    started = datetime.now(timezone.utc)
    log.info("=== Daily OptiBot sync started (%s) ===", started.isoformat())

    manifest = scraper.scrape(out_dir, limit=limit)
    delete_missing = limit is None  # only prune deleted articles on a full scrape
    stats = uploader.sync(out_dir, delete_missing=delete_missing)

    finished = datetime.now(timezone.utc)
    duration_s = round((finished - started).total_seconds(), 2)

    summary = {
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_seconds": duration_s,
        "scraped_articles": len(manifest),
        "added": stats.added,
        "updated": stats.updated,
        "skipped": stats.skipped,
        "deleted": stats.deleted,
        "files_uploaded": stats.files_uploaded,
        "chunks_uploaded": stats.chunks_uploaded,
        "failed_count": len(stats.failed),
    }

    log.info(
        "=== Daily sync finished in %ss | added=%d updated=%d skipped=%d deleted=%d failed=%d ===",
        duration_s,
        stats.added,
        stats.updated,
        stats.skipped,
        stats.deleted,
        len(stats.failed),
    )

    if summary_path:
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        log.info("Wrote run summary to %s", summary_path)

    return 1 if stats.failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=os.getenv("ARTICLES_DIR", "articles"), help="directory for scraped Markdown")
    parser.add_argument("--limit", type=int, default=None, help="optional max articles (for quick tests)")
    parser.add_argument("--summary", default=os.getenv("SUMMARY_PATH", ""), help="optional path to write JSON summary")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("google_genai").setLevel(logging.WARNING)

    summary_path = Path(args.summary) if args.summary else None
    raise SystemExit(run_job(Path(args.out), limit=args.limit, summary_path=summary_path))


if __name__ == "__main__":
    main()
