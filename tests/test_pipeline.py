"""Unit tests for scraper, chunker, and delta uploader logic."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import chunker
import scraper
import uploader


class TestScraper(unittest.TestCase):
    def test_clean_and_convert_preserves_structure_and_strips_noise(self):
        html = """
        <nav>Top navigation</nav>
        <script>alert('x')</script>
        <h2>Setup Guide</h2>
        <p>See <a href="#step-2">Step 2</a> for details.</p>
        <pre><code class="language-bash">echo "hello"</code></pre>
        <table><tr><td><b>TIP</b></td></tr><tr><td>Use a fast connection.</td></tr></table>
        <iframe src="//www.youtube.com/embed/abc123"></iframe>
        <footer>Copyright</footer>
        """
        md = scraper.html_to_markdown(html)

        self.assertNotIn("Top navigation", md)
        self.assertNotIn("alert", md)
        self.assertNotIn("Copyright", md)
        self.assertIn("## Setup Guide", md)
        self.assertIn("[Step 2](#step-2)", md)
        self.assertIn("```bash\necho \"hello\"\n```", md)
        self.assertIn("> **TIP**", md)
        self.assertIn("[Embedded video](https://www.youtube.com/embed/abc123)", md)

    def test_slug_and_document_header(self):
        article = {
            "id": 12345,
            "title": "How to Use YouTube",
            "html_url": "https://support.optisigns.com/hc/en-us/articles/12345-How-to-Use-YouTube",
            "updated_at": "2026-12-01T00:00:00Z",
            "body": "<p>Body text</p>",
        }
        self.assertEqual(scraper.slug_for(article), "12345-how-to-use-youtube")
        doc = scraper.build_document(article)
        self.assertTrue(doc.startswith("# How to Use YouTube\n\nArticle URL: https://support.optisigns.com/"))
        self.assertIn("Last updated: 2026-12-01T00:00:00Z", doc)


class TestChunker(unittest.TestCase):
    def test_splits_on_headings_and_preserves_code_fences(self):
        long_para = " ".join(["word"] * 180)
        doc = (
            "# Sample Article\n\n"
            "Article URL: https://support.optisigns.com/hc/en-us/articles/1-sample\n"
            "Last updated: 2026-12-01T00:00:00Z\n\n"
            f"## First Section\n\n{long_para}\n\n"
            "![Diagram alt](https://example.com/img.png)\n\n"
            "## Second Section\n\n"
            "```bash\n# not a heading\necho ok\n```\n\n"
            f"{long_para}\n"
        )
        chunks = chunker.chunk_markdown(doc, max_words=200)
        self.assertGreaterEqual(len(chunks), 2)
        for ch in chunks:
            self.assertIn("# Sample Article", ch.text)
            self.assertIn("Article URL: https://support.optisigns.com/hc/en-us/articles/1-sample", ch.text)
        joined = "\n".join(c.text for c in chunks)
        self.assertIn("[Image: Diagram alt]", joined)
        self.assertNotIn("https://example.com/img.png", joined)
        self.assertIn("# not a heading", joined)


class TestDeltaSync(unittest.TestCase):
    def _make_remote_doc(self, name: str, aid: str, sha: str, n_chunks: int):
        return SimpleNamespace(
            name=name,
            custom_metadata=[
                SimpleNamespace(key="article_id", string_value=aid, numeric_value=None),
                SimpleNamespace(key="sha256", string_value=sha, numeric_value=None),
                SimpleNamespace(key="n_chunks", string_value=None, numeric_value=n_chunks),
            ],
        )

    def test_sync_detects_added_updated_skipped_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            docs = {
                "1": "# Unchanged\n\nArticle URL: https://ex/1\n\nSame content.\n",
                "2": "# Updated\n\nArticle URL: https://ex/2\n\nNew content.\n",
                "3": "# Added\n\nArticle URL: https://ex/3\n\nBrand new.\n",
            }
            manifest = []
            for aid, text in docs.items():
                fname = f"{aid}-slug.md"
                (d / fname).write_text(text, encoding="utf-8")
                manifest.append({
                    "id": int(aid),
                    "slug": f"{aid}-slug",
                    "file": fname,
                    "url": f"https://ex/{aid}",
                    "updated_at": "2026-12-01T00:00:00Z",
                    "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                })
            (d / "_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            store = SimpleNamespace(name="fileSearchStores/test", display_name="optibot-kb")
            remote_docs = [
                self._make_remote_doc("doc/1-0", "1", manifest[0]["sha256"], 1),
                self._make_remote_doc("doc/2-old", "2", "old-hash", 1),
                self._make_remote_doc("doc/99-stale", "99", "stale-hash", 1),
            ]

            client = MagicMock()
            client.file_search_stores.list.return_value = [store]
            client.file_search_stores.documents.list.return_value = remote_docs
            client.file_search_stores.upload_to_file_search_store.return_value = SimpleNamespace(done=True, error=None)

            stats = uploader.sync(d, client=client, delete_missing=True)

            self.assertEqual(stats.skipped, 1)
            self.assertEqual(stats.updated, 1)
            self.assertEqual(stats.added, 1)
            self.assertEqual(stats.deleted, 1)
            self.assertEqual(stats.files_uploaded, 2)
            self.assertEqual(stats.chunks_uploaded, 2)
            self.assertEqual(stats.failed, [])

            deleted_names = {
                call.kwargs["name"]
                for call in client.file_search_stores.documents.delete.call_args_list
            }
            self.assertEqual(deleted_names, {"doc/2-old", "doc/99-stale"})


if __name__ == "__main__":
    unittest.main()
