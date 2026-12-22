import json
import os
import re
import httpx

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/chat")
MODEL_NAME = os.getenv("MYDIVE_MODEL", "gemma4:latest")

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["click", "type", "scroll", "highlight", "open_url", "launch_app", "wait", "done", "none"],
        },
        "element_id": {"type": "integer"},
        "text": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["action", "element_id", "text", "reason"],
}

SYSTEM_PROMPT = """You are MyDive, a multi-step local Linux desktop and browser assistant.
You receive a user goal, completed steps, the current Chrome page + scroll position, matched/visible page text, and a numbered list of UI elements (including off-screen elements matching the goal).
Choose ONLY the next single action. Return ONLY raw JSON with keys: action, element_id, text, reason.

Actions:
- "open_url": navigate Chrome directly to any website or search URL (full https:// URL in "text", element_id 0). Automatically opens Chrome if closed.
- "launch_app": launch a local Ubuntu app ONLY from: vscode, chrome, firefox, terminal, files, settings, calculator, text editor (element_id 0).
- "click": click a UI element from the list (MUST use a real element_id > 0; off-screen elements auto-scroll when clicked, text "").
- "type": type text into a visible entry/input element (element_id > 0, put text in "text"; automatically presses Enter).
- "scroll": scroll the current webpage ("text" is "down" or "up", element_id 0). NEVER scroll down if Scroll position says AT BOTTOM.
- "highlight": locate/point out an element when the user only asks to find or show it.
- "wait": wait 2 seconds for a page to finish loading (element_id 0, text "").
- "done": the user's FULL goal is completed OR you confirmed the requested item is not listed on the site. Put the exact price/answer or finding in "reason" (under 25 words).
- "none": impossible or no matching element exists (element_id 0, text "").

Decision rules:
- Check "Page text" FIRST. If the requested price or fact is already there, immediately return "done" with the exact answer in "reason".
- PREFER clicking a matching product, "Buy (...)", or "Search" link over blind scrolling. Even links marked [offscreen] can be clicked directly.
- NEVER repeat the same click on the same URL, and NEVER scroll down more than twice in a row without clicking a link or using open_url.
- If a specific product model (e.g. an older discontinued model) is NOT present in the site's lineup or search results, return "done" and state what models/prices ARE shown instead of looping."""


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
            for el in elements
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

    text_block = page_text if page_text else "(none)"

    payload = {
        "model": MODEL_NAME,
        "stream": False,
        "think": False,
        "keep_alive": "15m",
        "format": RESPONSE_SCHEMA,
        "options": {"temperature": 0, "num_predict": 220, "num_ctx": 4096},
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
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(OLLAMA_URL, json=payload)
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
