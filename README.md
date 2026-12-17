# OptiBot Mini-Clone

Scrapes `support.optisigns.com` → clean Markdown → Gemini File Search store, and runs as a daily delta-sync job.

## Setup
```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.sample .env             # set GEMINI_API_KEY
```

## Run Locally
```bash
python scraper.py                             # 1. Scrape articles -> articles/<id>-<slug>.md
python uploader.py                            # 2. Upload delta into Gemini File Search store
python main.py                                # 3. Full pipeline (re-scrape + delta sync)
python ask.py "How do I add a YouTube video?" # Query OptiBot with verbatim system prompt
python chat_ui.py                             # Optional local Playground UI (http://localhost:8000)
python -m unittest discover -s tests -v       # Run unit tests
```

## Docker
```bash
docker build -t kb-sync .
docker run --rm -e API_KEY=your-gemini-api-key kb-sync main.py
```
`main.py` runs once, logs `added` / `updated` / `skipped` counts, and exits `0`.

## Chunking & Delta Strategy
- **Scraper (`scraper.py`)**: Fetches published articles via the Zendesk Help Center API (no nav/ads/footer). Strips scripts/styles/empty anchors, converts TIP/NOTE tables to blockquotes and iframes to links, and preserves headings, relative links, images, and fenced code blocks. Prepends `# Title` and `Article URL:` to every file.
- **Chunker (`chunker.py`)**: Splits each article on H2/H3 headings (ignoring `#` inside code blocks), merges small sections up to **250 words** (~400 tokens, below Gemini's 512-token limit), replaces images with alt text, and prefixes every chunk with the title + `Article URL:` so citations work from any chunk.
- **Delta Uploader (`uploader.py`)**: Uploads each chunk via the Gemini File Search API with `article_id`, `sha256`, `url`, and `n_chunks` metadata. On subsequent runs, the store itself is the source of truth (stateless container): unchanged hash → **skipped**, new article → **added**, changed hash → **updated** (old chunks deleted after new ones succeed).
- **Initial full embed**: `399 files / 1896 chunks` into `optibot-kb` (`failed=0`).

## Daily Job Logs
- Scheduled daily at `02:00 UTC` via [`.github/workflows/daily-sync.yml`](.github/workflows/daily-sync.yml) (builds and runs the `Dockerfile` and uploads `last_run.log` + `last_run.json` as artifacts).
- **Job logs link**: `https://github.com/NND24/cryptic-project/actions/runs/49962200197`

## Sanity Check Screenshot
![OptiBot answering "How do I add a YouTube video?"](docs/screenshot.png)
