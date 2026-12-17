"""Step 2 - Programmatically load the Gemini File Search store (vector store).

Every article is chunked locally (see chunker.py) and each chunk is uploaded as
its own document via the Gemini File Search API, so we know exactly how many
chunks were embedded. Each document carries metadata (article_id, sha256, url)
which makes the store its own source of truth for delta sync - no local state
file is needed (handy for a stateless daily container).

Usage:
    python uploader.py                 # sync ./articles into the store
    python uploader.py --dir articles
"""
from __future__ import annotations

import argparse
import io
import json
import logging
import os
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import errors

from chunker import chunk_markdown

load_dotenv()

STORE_DISPLAY_NAME = os.getenv("FILE_SEARCH_STORE_NAME", "optibot-kb")
MAX_TOKENS_PER_CHUNK = 512    # server-side max; our chunks (<=250 words) normally fit in one
WORKERS = int(os.getenv("UPLOAD_WORKERS", "16"))

log = logging.getLogger("uploader")


def get_client() -> genai.Client:
    key = os.getenv("GEMINI_API_KEY") or os.getenv("API_KEY")
    if not key:
        raise SystemExit("GEMINI_API_KEY (or API_KEY) is not set")
    return genai.Client(api_key=key)


def get_or_create_store(client: genai.Client, display_name: str = STORE_DISPLAY_NAME):
    for store in client.file_search_stores.list(config={"page_size": 20}):
        if store.display_name == display_name:
            log.info("Using existing store %s (%s)", display_name, store.name)
            return store
    store = client.file_search_stores.create(config={"display_name": display_name})
    log.info("Created store %s (%s)", display_name, store.name)
    return store


def _meta(doc, key: str) -> str | None:
    for m in doc.custom_metadata or []:
        if m.key == key:
            return m.string_value
    return None


def remote_index(client: genai.Client, store_name: str) -> dict[str, dict]:
    """article_id -> {"sha256", "n_chunks", "docs": [document names]} for what's in the store."""
    index: dict[str, dict] = defaultdict(lambda: {"sha256": None, "n_chunks": None, "docs": []})
    for doc in client.file_search_stores.documents.list(parent=store_name, config={"page_size": 20}):
        aid = _meta(doc, "article_id")
        if not aid:
            continue
        index[aid]["sha256"] = _meta(doc, "sha256")
        index[aid]["n_chunks"] = next(
            (int(m.numeric_value) for m in doc.custom_metadata if m.key == "n_chunks"), None)
        index[aid]["docs"].append(doc.name)
    return dict(index)


def _retry(fn, *args, attempts: int = 6, **kwargs):
    for i in range(attempts):
        try:
            return fn(*args, **kwargs)
        except errors.APIError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504) or i == attempts - 1:
                raise
            wait = min(60, 2 ** i * 2)
            log.warning("API %s, retrying in %ss", exc.code, wait)
            time.sleep(wait)


def upload_chunk(client: genai.Client, store_name: str, entry: dict, chunk, n_chunks: int) -> None:
    def _do():
        op = client.file_search_stores.upload_to_file_search_store(
            file_search_store_name=store_name,
            file=io.BytesIO(chunk.text.encode("utf-8")),
            config={
                "mime_type": "text/plain",
                "display_name": f"{entry['slug'][:80]}#{chunk.index}",
                "chunking_config": {"white_space_config": {
                    "max_tokens_per_chunk": MAX_TOKENS_PER_CHUNK, "max_overlap_tokens": 0}},
                "custom_metadata": [
                    {"key": "article_id", "string_value": str(entry["id"])},
                    {"key": "sha256", "string_value": entry["sha256"]},
                    {"key": "url", "string_value": entry["url"]},
                    {"key": "chunk", "numeric_value": chunk.index},
                    {"key": "n_chunks", "numeric_value": n_chunks},
                ],
            },
        )
        while not op.done:
            time.sleep(2)
            op = client.operations.get(op)
        if op.error:
            raise RuntimeError(f"Indexing failed for {entry['slug']}#{chunk.index}: {op.error}")
    _retry(_do)


def delete_docs(client: genai.Client, names: list[str]) -> None:
    def _one(name):
        _retry(client.file_search_stores.documents.delete, name=name, config={"force": True})
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        list(pool.map(_one, names))


@dataclass
class SyncStats:
    added: int = 0
    updated: int = 0
    skipped: int = 0
    deleted: int = 0
    files_uploaded: int = 0
    chunks_uploaded: int = 0
    failed: list = field(default_factory=list)


def sync(articles_dir: Path, client: genai.Client | None = None, delete_missing: bool = True) -> SyncStats:
    """Upload only new/changed articles (by content sha256); remove stale chunks."""
    client = client or get_client()
    manifest = json.loads((articles_dir / "_manifest.json").read_text(encoding="utf-8"))
    store = get_or_create_store(client)
    remote = remote_index(client, store.name)
    log.info("Store currently holds %d articles", len(remote))

    stats = SyncStats()
    jobs = []  # (entry, chunks, old_doc_names)
    for entry in manifest:
        aid = str(entry["id"])
        existing = remote.get(aid)
        # Unchanged = same content hash AND all chunks present (heals interrupted runs).
        if (existing and existing["sha256"] == entry["sha256"]
                and existing["n_chunks"] == len(existing["docs"])):
            stats.skipped += 1
            continue
        chunks = chunk_markdown((articles_dir / entry["file"]).read_text(encoding="utf-8"))
        jobs.append((entry, chunks, existing["docs"] if existing else []))
        if existing:
            stats.updated += 1
        else:
            stats.added += 1

    total_chunks = sum(len(c) for _, c, _ in jobs)
    log.info("Delta: %d added, %d updated, %d skipped -> uploading %d chunks",
             stats.added, stats.updated, stats.skipped, total_chunks)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {}
        for entry, chunks, _ in jobs:
            for ch in chunks:
                futures[pool.submit(upload_chunk, client, store.name, entry, ch, len(chunks))] = entry
        done = 0
        for fut in as_completed(futures):
            done += 1
            try:
                fut.result()
                stats.chunks_uploaded += 1
            except Exception as exc:  # keep going, report at the end
                stats.failed.append(str(exc))
                log.error("%s", exc)
            if done % 50 == 0 or done == total_chunks:
                log.info("Uploaded %d/%d chunks", done, total_chunks)

    # Remove previous versions of updated articles only after the new ones are in.
    for entry, _, old_docs in jobs:
        if old_docs:
            delete_docs(client, old_docs)
    if delete_missing:
        live = {str(e["id"]) for e in manifest}
        for aid, info in remote.items():
            if aid not in live:
                delete_docs(client, info["docs"])
                stats.deleted += 1

    stats.files_uploaded = len(jobs)
    log.info("Embedded %d files / %d chunks into %s", stats.files_uploaded, stats.chunks_uploaded, store.name)
    log.info("added=%d updated=%d skipped=%d deleted=%d failed=%d",
             stats.added, stats.updated, stats.skipped, stats.deleted, len(stats.failed))
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", default="articles", help="directory produced by scraper.py")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stats = sync(Path(args.dir))
    raise SystemExit(1 if stats.failed else 0)


if __name__ == "__main__":
    main()
