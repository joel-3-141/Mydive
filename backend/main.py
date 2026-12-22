import asyncio
import json
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import uvicorn

from eyes import list_apps, scan_elements
from hands import click_element

app = FastAPI(title="MyDive Backend")
clients: dict[str, WebSocket] = {}
last_elements: list[dict] = []


async def send_to(target: str, payload: dict):
    ws = clients.get(target)
    if ws:
        await ws.send_text(json.dumps(payload))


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


@app.websocket("/ws/{role}")
async def websocket_endpoint(websocket: WebSocket, role: str):
    global last_elements
    await websocket.accept()
    clients[role] = websocket
    print(f"[+] Connected: {role}")

    try:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            event = msg.get("event")

            if event == "stop":
                print("[!] Emergency STOP triggered")
                await send_to("overlay", {"action": "clear"})
                await send_to("pill", {"status": "Stopped"})

            elif event == "command":
                text = msg.get("text", "").strip()
                lower = text.lower()
                print(f"[>] Command received: {text}")

                if lower == "clear":
                    await send_to("overlay", {"action": "clear"})
                    await send_to("pill", {"status": "Cleared"})

                elif lower == "apps":
                    apps = await asyncio.to_thread(list_apps)
                    print("[i] Visible apps:", apps)
                    await send_to("pill", {"status": f"Apps: {', '.join(apps[:4])}"})

                elif lower.startswith("scan"):
                    app_filter = text[4:].strip() or None
                    elements = await asyncio.to_thread(
                        scan_elements, app_filter=app_filter, max_results=25
                    )
                    last_elements = elements
                    for el in elements:
                        print(f"  [{el['id']}] ({el['app']} / {el['role']}) {el['name']} @ ({el['cx']},{el['cy']})")
                    await send_to(
                        "overlay",
                        {"action": "draw", "shapes": elements_to_shapes(elements, show_names=False)},
                    )
                    await send_to("pill", {"status": f"Found {len(elements)} elements"})

                elif lower.startswith("click "):
                    try:
                        target_id = int(text.split()[1])
                        match = next((e for e in last_elements if e["id"] == target_id), None)
                    except (ValueError, IndexError):
                        match = None

                    if not match:
                        await send_to("pill", {"status": f"No element [{text[6:].strip()}] — run scan/find first"})
                    else:
                        await send_to(
                            "overlay",
                            {
                                "action": "draw",
                                "shapes": [
                                    {"type": "circle", "x": match["cx"], "y": match["cy"], "r": 18, "color": "#ef4444"},
                                    {"type": "label", "x": match["x"], "y": max(4, match["y"] - 32), "text": f"Clicking: {match['name']}"},
                                ],
                            },
                        )
                        ok, method = await asyncio.to_thread(click_element, match)
                        print(f"[*] Click [{target_id}] {match['name']} -> {ok} ({method})")
                        await send_to(
                            "pill",
                            {"status": f"Clicked {match['name']}" if ok else f"Click failed: {method}"},
                        )
                        await asyncio.sleep(0.6)
                        await send_to("overlay", {"action": "clear"})

                else:
                    query = text[5:].strip() if lower.startswith("find ") else text
                    elements = await asyncio.to_thread(
                        scan_elements, query=query, max_results=10
                    )
                    last_elements = elements
                    for el in elements:
                        print(f"  [{el['id']}] ({el['app']} / {el['role']}) {el['name']} @ ({el['cx']},{el['cy']})")
                    if elements:
                        await send_to(
                            "overlay",
                            {"action": "draw", "shapes": elements_to_shapes(elements, show_names=True)},
                        )
                        await send_to("pill", {"status": f"Matched {len(elements)} for '{query}'"})
                    else:
                        await send_to("overlay", {"action": "clear"})
                        await send_to("pill", {"status": f"No UI element matching '{query}'"})

    except WebSocketDisconnect:
        clients.pop(role, None)
        print(f"[-] Disconnected: {role}")


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8765, reload=False)