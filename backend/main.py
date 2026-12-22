import json
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import uvicorn

app = FastAPI(title="MyDive Backend")
clients: dict[str, WebSocket] = {}


async def send_to(target: str, payload: dict):
    ws = clients.get(target)
    if ws:
        await ws.send_text(json.dumps(payload))


@app.websocket("/ws/{role}")
async def websocket_endpoint(websocket: WebSocket, role: str):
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
                print(f"[>] Command received: {text}")

                if text.lower() == "clear":
                    await send_to("overlay", {"action": "clear"})
                    await send_to("pill", {"status": "Cleared"})
                else:
                    await send_to("overlay", {
                        "action": "draw",
                        "shapes": [
                            {"type": "box", "x": 220, "y": 180, "w": 260, "h": 90, "color": "#22c55e"},
                            {"type": "circle", "x": 350, "y": 225, "r": 24, "color": "#3b82f6"},
                            {"type": "label", "x": 220, "y": 142, "text": f"MyDive: {text}"}
                        ]
                    })
                    await send_to("pill", {"status": f"Ran: {text}"})

    except WebSocketDisconnect:
        clients.pop(role, None)
        print(f"[-] Disconnected: {role}")


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8765, reload=True)
