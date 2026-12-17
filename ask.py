"""Ask OptiBot a question against the Gemini File Search store.

    python ask.py "How do I add a YouTube video?"
"""
from __future__ import annotations

import os
import sys

from google.genai import types

from uploader import get_client, get_or_create_store

SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")


def ask(question: str) -> types.GenerateContentResponse:
    client = get_client()
    store = get_or_create_store(client)
    return client.models.generate_content(
        model=MODEL,
        contents=question,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(file_search=types.FileSearch(file_search_store_names=[store.name]))],
        ),
    )


def main() -> None:
    question = " ".join(sys.argv[1:]) or "How do I add a YouTube video?"
    resp = ask(question)
    print(f"Q: {question}\n")
    print(resp.text)

    gm = resp.candidates[0].grounding_metadata if resp.candidates else None
    sources = []
    for gc in (gm.grounding_chunks or []) if gm else []:
        rc = gc.retrieved_context
        if not rc:
            continue
        url = next((m.string_value for m in (rc.custom_metadata or []) if m.key == "url"), None)
        if url and url not in sources:
            sources.append(url)
    if sources:
        print("\nRetrieved sources (File Search grounding):")
        for u in sources:
            print(f"  - {u}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
