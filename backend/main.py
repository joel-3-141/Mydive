import asyncio
import json
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import uvicorn

from agent import MODEL_NAME, plan_action
from eyes import list_apps, scan_elements
from hands import click_element, launch_app, open_url, type_text

app = FastAPI(title="MyDive Backend")
clients: dict[str, WebSocket] = {}
last_elements: list[dict] = []
pending_action: dict | None = None
agent_mode: str = "guide"  # "guide" (confirm first) or "act" (instant)


async def send_to(target: str, payload: dict):
    ws = clients.get(target)
    if ws:
        await ws.send_text(json.dumps(payload))


async def update_pill(status: str):
    await send_to(
        "pill",
        {
            "status": status,
            "pending": pending_action is not None,
            "mode": agent_mode,
        },
    )


def elements_to_shapes(elements: list[dict], show_names: bool = True) -> list[dict]:
    shapes = []
    for el in elements:
        x, y, w, h = el["x"], el["y"], el["w"], el["h"]
        shapes.append({"type": "box", "x": x, "y": y, "w": w, "h": h, "color": "#22c55e"})
        label_y = y + h + 4 if y < 34 else y - 32
        label_text = f"[{el['id']}] {el['name']}" if show_names else f"[{el['id']}]"
        shapes.append({"type": "label", "x": x, "y": label_y, "text": label_text})
        if show_names:
            shapes.append({"type": "circle", "x": el["cx"], "y": el["cy"], "r": 6, "color": "#3b82f6"})
    return shapes


async def execute_action(spec: dict):
    action = spec["action"]

    if action == "open_url":
        ok, method = await asyncio.to_thread(open_url, spec["text"])
        print(f"[*] open_url -> {ok} ({method})")
        await send_to("overlay", {"action": "clear"})
        await update_pill(f"Opened {spec['text']}" if ok else method)
        return

    if action == "launch_app":
        ok, method = await asyncio.to_thread(launch_app, spec["text"])
        print(f"[*] launch_app -> {ok} ({method})")
        await send_to("overlay", {"action": "clear"})
        await update_pill(f"Launched {spec['text']}" if ok else method)
        return

    match = spec["match"]
    verb = "Typing into" if action == "type" else "Clicking"
    await send_to(
        "overlay",
        {
            "action": "draw",
            "shapes": [
                {"type": "circle", "x": match["cx"], "y": match["cy"], "r": 18, "color": "#ef4444"},
                {
                    "type": "label",
                    "x": match["x"],
                    "y": max(4, match["y"] - 32),
                    "text": f"{verb}: {match['name']}",
                },
            ],
        },
    )

    if action == "type":
        ok, method = await asyncio.to_thread(type_text, match, spec["text"])
        print(f"[*] Type [{match['id']}] {match['name']} -> {ok} ({method})")
        done_msg = f"Typed into {match['name']}" if ok else f"Type failed: {method}"
    else:
        ok, method = await asyncio.to_thread(click_element, match)
        print(f"[*] Click [{match['id']}] {match['name']} -> {ok} ({method})")
        done_msg = f"Clicked {match['name']}" if ok else f"Click failed: {method}"

    await update_pill(done_msg)
    await asyncio.sleep(0.6)
    await send_to("overlay", {"action": "clear"})


@app.websocket("/ws/{role}")
async def websocket_endpoint(websocket: WebSocket, role: str):
    global last_elements, pending_action, agent_mode
    await websocket.accept()
    clients[role] = websocket
    print(f"[+] Connected: {role} (model={MODEL_NAME})")
    if role == "pill":
        await update_pill("Ready")

    try:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            event = msg.get("event")

            if event == "stop":
                pending_action = None
                print("[!] Emergency STOP triggered")
                await send_to("overlay", {"action": "clear"})
                await update_pill("Stopped")

            elif event == "confirm":
                if pending_action is not None:
                    spec = pending_action
                    pending_action = None
                    await update_pill("Executing...")
                    await execute_action(spec)
                else:
                    await update_pill("Ready")

            elif event == "set_mode":
                requested = msg.get("mode", "guide")
                agent_mode = "act" if requested == "act" else "guide"
                print(f"[*] Mode switched to: {agent_mode}")
                await update_pill(f"Mode: {agent_mode.capitalize()}")

            elif event == "command":
                text = msg.get("text", "").strip()
                lower = text.lower()
                print(f"[>] Command received: {text}")

                if lower == "clear":
                    pending_action = None
                    await send_to("overlay", {"action": "clear"})
                    await update_pill("Cleared")

                elif lower in {"go", "y", "yes"} and pending_action is not None:
                    spec = pending_action
                    pending_action = None
                    await update_pill("Executing...")
                    await execute_action(spec)

                elif lower == "apps":
                    apps = await asyncio.to_thread(list_apps)
                    print("[i] Visible apps:", apps)
                    await update_pill(f"Apps: {', '.join(apps[:4])}")

                elif lower.startswith("scan"):
                    pending_action = None
                    app_filter = text[4:].strip() or None
                    elements = await asyncio.to_thread(
                        scan_elements, app_filter=app_filter, max_results=30
                    )
                    last_elements = elements
                    for el in elements:
                        print(f"  [{el['id']}] ({el['app']} / {el['role']}) {el['name']} @ ({el['cx']},{el['cy']})")
                    await send_to(
                        "overlay",
                        {"action": "draw", "shapes": elements_to_shapes(elements, show_names=False)},
                    )
                    await update_pill(f"Found {len(elements)} elements")

                elif lower.startswith("find "):
                    pending_action = None
                    query = text[5:].strip()
                    elements = await asyncio.to_thread(scan_elements, query=query, max_results=10)
                    last_elements = elements
                    for el in elements:
                        print(f"  [{el['id']}] ({el['app']} / {el['role']}) {el['name']} @ ({el['cx']},{el['cy']})")
                    if elements:
                        await send_to(
                            "overlay",
                            {"action": "draw", "shapes": elements_to_shapes(elements, show_names=True)},
                        )
                        await update_pill(f"Matched {len(elements)} for '{query}'")
                    else:
                        await send_to("overlay", {"action": "clear"})
                        await update_pill(f"No UI element matching '{query}'")

                elif lower.startswith("click "):
                    pending_action = None
                    try:
                        target_id = int(text.split()[1])
                        match = next((e for e in last_elements if e["id"] == target_id), None)
                    except (ValueError, IndexError):
                        match = None

                    if not match:
                        await update_pill(f"No element [{text[6:].strip()}] — run scan first")
                    else:
                        await execute_action({"action": "click", "match": match})

                else:
                    pending_action = None
                    auto_act = (agent_mode == "act") or lower.startswith("do ")
                    instruction = text[3:].strip() if lower.startswith("do ") else text

                    await update_pill("Thinking locally...")
                    elements = await asyncio.to_thread(scan_elements, max_results=40)
                    last_elements = elements

                    plan = await plan_action(instruction, elements)
                    action = plan.get("action", "none")
                    try:
                        target_id = int(plan.get("element_id", 0))
                    except (TypeError, ValueError):
                        target_id = 0
                    value = str(plan.get("text", "")).strip()
                    reason = plan.get("reason", "")
                    print(f"[AI] {action} id={target_id} text={value!r} | {reason}")

                    if action in {"open_url", "launch_app"} and value:
                        spec = {"action": action, "text": value}
                        if auto_act:
                            await execute_action(spec)
                        else:
                            pending_action = spec
                            verb = "Open" if action == "open_url" else "Launch"
                            await send_to("overlay", {"action": "clear"})
                            await update_pill(f"{verb} {value}?")
                        continue

                    match = next((e for e in elements if e["id"] == target_id), None)
                    if action == "none" or not match:
                        await send_to("overlay", {"action": "clear"})
                        await update_pill(reason or "No match found")
                    elif action in {"click", "type"} and auto_act:
                        await execute_action({"action": action, "match": match, "text": value})
                    else:
                        x, y, w, h = match["x"], match["y"], match["w"], match["h"]
                        label_y = y + h + 4 if y < 34 else y - 32
                        if action in {"click", "type"}:
                            pending_action = {"action": action, "match": match, "text": value}
                            tag = (
                                f"Type '{value}' in {match['name']}?"
                                if action == "type"
                                else f"Click {match['name']}?"
                            )
                            color = "#f59e0b"
                        else:
                            tag = f"{match['name']} ({reason})"
                            color = "#3b82f6"

                        await send_to(
                            "overlay",
                            {
                                "action": "draw",
                                "shapes": [
                                    {"type": "box", "x": x, "y": y, "w": w, "h": h, "color": color},
                                    {"type": "circle", "x": match["cx"], "y": match["cy"], "r": 12, "color": color},
                                    {"type": "label", "x": x, "y": label_y, "text": tag},
                                ],
                            },
                        )
                        await update_pill(tag)

    except WebSocketDisconnect:
        clients.pop(role, None)
        print(f"[-] Disconnected: {role}")


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8765, reload=False)