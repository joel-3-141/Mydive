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
            "enum": ["click", "type", "highlight", "open_url", "launch_app", "none"],
        },
        "element_id": {"type": "integer"},
        "text": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["action", "element_id", "text", "reason"],
}

SYSTEM_PROMPT = """You are MyDive, a fast local Linux desktop assistant.
Choose the single best action for the user request.
Return ONLY a raw JSON object with keys: action, element_id, text, reason.

Actions:
- "open_url": user wants to open a website, web app, or web search (put full https:// URL in "text", element_id 0). NEVER use launch_app for websites like YouTube, GitHub, Gmail, Google, or Reddit.
- "launch_app": user explicitly wants to open a local Ubuntu desktop app (put one of: vscode, chrome, firefox, terminal, files, settings, calculator, text editor in "text", element_id 0).
- "click": user wants to click, toggle, or open a visible UI element from the list (set element_id, text "").
- "type": user wants to type text into a visible text/entry UI element (set element_id, put text to type in "text").
- "highlight": user only wants to find or point out a visible UI element (set element_id, text "").
- "none": nothing matches (element_id 0, text "").

Examples:
- "open youtube" -> {"action": "open_url", "element_id": 0, "text": "https://www.youtube.com", "reason": "Open YouTube"}
- "search robotics on youtube" -> {"action": "open_url", "element_id": 0, "text": "https://www.youtube.com/results?search_query=robotics", "reason": "Search YouTube"}
- "open calculator" -> {"action": "launch_app", "element_id": 0, "text": "calculator", "reason": "Launch Calculator"}

Keep "reason" under 8 words."""


def _parse_json(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


async def plan_action(instruction: str, elements: list[dict]) -> dict:
    compact_tree = (
        "\n".join(
            f"[{el['id']}] app={el['app']} | role={el['role']} | name={el['name']}"
            for el in elements
        )
        if elements
        else "(no visible UI elements)"
    )

    payload = {
        "model": MODEL_NAME,
        "stream": False,
        "think": False,
        "keep_alive": "15m",
        "format": RESPONSE_SCHEMA,
        "options": {"temperature": 0, "num_predict": 140, "num_ctx": 2048},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"User request: {instruction}\n\nVisible UI elements:\n{compact_tree}",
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