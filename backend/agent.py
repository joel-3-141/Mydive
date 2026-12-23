import json
import os
import re
import httpx

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/chat")
MODEL_NAME = os.getenv("MYDIVE_MODEL", "gemma4:latest")

_ollama_client = httpx.AsyncClient(timeout=90.0)

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "click",
                "type",
                "scroll",
                "go_back",
                "draft_email",
                "highlight",
                "open_url",
                "launch_app",
                "wait",
                "done",
                "none",
            ],
        },
        "element_id": {"type": "integer"},
        "text": {"type": "string"},
        "to": {"type": "string"},
        "subject": {"type": "string"},
        "body": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["action", "element_id", "text", "to", "subject", "body", "reason"],
}

SYSTEM_PROMPT = """You are MyDive, a fast local Linux desktop and browser assistant.
You receive a user goal, completed steps, current Chrome page + scroll position, page text, and numbered UI elements.
Choose ONLY the next single action. Return ONLY raw JSON with keys: action, element_id, text, reason (plus to, subject, body ONLY when action is "draft_email").

Actions:
- "draft_email": draft, write, compose, or revise/edit an email in Gmail in ONE step (element_id 0, text ""). Put recipient email/name in "to" (or "" if not given), clear subject in "subject", and complete well-formatted email body in "body". Works both to open a new draft AND to update an already-open Gmail draft.
- "open_url": navigate Chrome directly to any website or search URL (full https:// URL in "text", element_id 0). Auto-launches Chrome if closed. NEVER call launch_app before open_url.
- "launch_app": launch a local Ubuntu app ONLY from: vscode, chrome, firefox, terminal, files, settings, calculator, text editor (element_id 0).
- "click": click a UI element from the list (element_id > 0; off-screen elements auto-scroll, text "").
- "type": type text into a visible entry/input element (element_id > 0, put text in "text"; presses Enter).
- "scroll": scroll current webpage ("text" is "down" or "up", element_id 0). NEVER scroll down if AT BOTTOM.
- "go_back": go back to previous browser page (element_id 0, text "").
- "highlight": locate/point out an element when the user only asks to find or show it.
- "wait": wait briefly for loading (element_id 0, text "").
- "done": the user's FULL goal is completed. Put the exact answer/price/finding in "reason" (under 25 words).
- "none": impossible or no matching element exists (element_id 0, text "").

Decision rules:
- Check "Page text" FIRST. If the requested price or fact is already there, immediately return "done".
- When reporting product prices, ALWAYS report the full/outright price (e.g. ₹99,900 or $1,199), NEVER monthly EMI unless the user asked for EMI.
- For email drafting or editing requests (e.g. "draft an email...", "make it shorter"), ALWAYS use "draft_email" in one step instead of clicking Compose/To/Body one by one.
- PREFER clicking a matching product, "Buy (...)", or "Search" link over blind scrolling.
- NEVER repeat the same click on the same URL, and NEVER scroll down more than twice in a row without clicking a link or using open_url."""


def _parse_json(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


async def plan_action(
    instruction: str,
    elements: list[dict],
    history: list[str] | None = None,
    page_info: dict | None = None,
) -> dict:
    compact_tree = (
        "\n".join(
            f"[{el['id']}] app={el['app']} | role={el['role']} | name={el['name']}"
            for el in elements[:32]
        )
        if elements
        else "(no visible UI elements)"
    )

    history_block = "\n".join(f"- {h}" for h in history) if history else "(none yet)"
    info = page_info or {}
    page_url = info.get("url", "")
    page_title = info.get("title", "")
    page_text = info.get("text", "")
    scroll_pct = info.get("scroll_pct", 0)
    at_bottom = info.get("at_bottom", False)

    if page_url:
        bottom_note = " (AT BOTTOM — do NOT scroll down)" if at_bottom else ""
        page_block = f"{page_title} ({page_url}) | Scroll: {scroll_pct}%{bottom_note}"
    else:
        page_block = "(Chrome CDP not open yet)"

    text_block = page_text[:1000] if page_text else "(none)"

    payload = {
        "model": MODEL_NAME,
        "stream": False,
        "think": False,
        "keep_alive": "15m",
        "format": RESPONSE_SCHEMA,
        "options": {"temperature": 0, "num_predict": 260, "num_ctx": 2048},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"User goal: {instruction}\n\n"
                    f"Current browser page: {page_block}\n\n"
                    f"Page text:\n{text_block}\n\n"
                    f"Completed steps:\n{history_block}\n\n"
                    f"UI elements:\n{compact_tree}"
                ),
            },
        ],
    }

    try:
        resp = await _ollama_client.post(OLLAMA_URL, json=payload)
        if resp.status_code == 404:
            return {
                "action": "none",
                "element_id": 0,
                "text": "",
                "reason": f"Model '{MODEL_NAME}' not pulled in Ollama",
            }
        resp.raise_for_status()
        content = resp.json()["message"]["content"]
        return _parse_json(content)
    except httpx.ConnectError:
        return {
            "action": "none",
            "element_id": 0,
            "text": "",
            "reason": "Ollama not running (run: ollama serve)",
        }
    except Exception as e:
        return {"action": "none", "element_id": 0, "text": "", "reason": f"Ollama error: {e}"}