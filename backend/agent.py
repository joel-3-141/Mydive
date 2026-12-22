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
            "enum": ["click", "type", "highlight", "open_url", "launch_app", "wait", "done", "none"],
        },
        "element_id": {"type": "integer"},
        "text": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["action", "element_id", "text", "reason"],
}

SYSTEM_PROMPT = """You are MyDive, a multi-step local Linux desktop and browser assistant.
You receive a user goal, completed steps, the current Chrome page (if open), and a numbered list of visible UI elements.
Choose ONLY the next single action. Return ONLY raw JSON with keys: action, element_id, text, reason.

Actions:
- "open_url": navigate Chrome directly to any website or search URL (full https:// URL in "text", element_id 0). This automatically opens Chrome if it is not running—NEVER call launch_app before open_url.
- "launch_app": launch a local Ubuntu app ONLY from this exact list: vscode, chrome, firefox, terminal, files, settings, calculator, text editor (element_id 0).
- "click": click a visible UI element from the list (MUST use a real element_id > 0 from the list, text "").
- "type": type text into a visible entry/input element (MUST use a real element_id > 0 from the list, put text in "text"; automatically presses Enter).
- "highlight": locate/point out an element when the user only asks to find or show it.
- "wait": wait 2 seconds for a page to finish loading (element_id 0, text "").
- "done": the user's FULL goal is already achieved (for example, the requested video URL /watch?v= is already open).
- "none": impossible or no matching element exists (element_id 0, text "").

Multi-step rules:
- Check "Completed steps" and "Current browser page" first. NEVER repeat an action that already succeeded.
- For "play most famous / popular video of <creator> on youtube":
  1. First use open_url to go directly to their search or channel (e.g. "https://www.youtube.com/results?search_query=mkbhd" or "https://www.youtube.com/@mkbhd/videos").
  2. On the channel Videos page, click the "Popular" tab/button if you haven't yet.
  3. Once videos are sorted by Popular, click the first video title link.
  4. Once the browser URL contains "/watch?v=", immediately return "done".
- Keep "reason" under 8 words."""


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
    page_info: tuple[str, str] = ("", ""),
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
    page_title, page_url = page_info
    page_block = f"{page_title} ({page_url})" if page_url else "(Chrome CDP not open yet)"

    payload = {
        "model": MODEL_NAME,
        "stream": False,
        "think": False,
        "keep_alive": "15m",
        "format": RESPONSE_SCHEMA,
        "options": {"temperature": 0, "num_predict": 160, "num_ctx": 4096},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"User goal: {instruction}\n\n"
                    f"Current browser page: {page_block}\n\n"
                    f"Completed steps:\n{history_block}\n\n"
                    f"Visible UI elements:\n{compact_tree}"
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