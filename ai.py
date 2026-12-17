"""Optional: plain-English rationale from Claude. Needs ANTHROPIC_API_KEY. The score is NOT changed by this."""
import os
import json


def commentary(row: dict, result: dict, market: dict):
    if not os.getenv("ANTHROPIC_API_KEY"):
        return None
    import anthropic
    payload = {
        "ipo": {k: (None if v != v else v) if isinstance(v, float) else (str(v) if v is not None else None)
                for k, v in row.items() if k not in ("key",)},
        "score": result, "market": market,
    }
    client = anthropic.Anthropic()
    msg = client.messages.create(
        model="claude-sonnet-5-5",
        max_tokens=700,
        system=("You are an equity analyst's assistant for Indian IPOs. Using ONLY the data given, write 4-6 concise "
                "bullets covering: GMP/listing-gain outlook, subscription quality, company/sector/market context, "
                "key risks, and who the IPO may suit (listing gain vs long term). Say clearly where data is "
                "missing instead of guessing. Do not invent financials. End with one line: this is not investment advice."),
        messages=[{"role": "user", "content": json.dumps(payload, default=str)}],
    )
    return "".join(b.text for b in msg.content if b.type == "text")
