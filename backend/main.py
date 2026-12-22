import asyncio
import json
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import uvicorn

from agent import MODEL_NAME, plan_action
from browser import (
    click_page_element,
    ensure_chrome,
    open_url_in_chrome,
    scan_page,
    scroll_page,
    type_page_element,
)
from eyes import list_apps, scan_elements
from hands import click_element, launch_app, type_text

app = FastAPI(title="MyDive Backend")
clients: dict[str, WebSocket] = {}
last_elements: list[dict] = []
pending_action: dict | None = None
active_task: dict | None = None
agent_mode: str = "guide"
task_gen: int = 0
MAX_STEPS = 10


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
        if el.get("offscreen"):
            continue
        x, y, w, h = el["x"], el["y"], el["w"], el["h"]
        shapes.append({"type": "box", "x": x, "y": y, "w": w, "h": h, "color": "#22c55e"})
        label_y = y + h + 4 if y < 34 else y - 32
        label_text = f"[{el['id']}] {el['name']}" if show_names else f"[{el['id']}]"
        shapes.append({"type": "label", "x": x, "y": label_y, "text": label_text})
        if show_names:
            shapes.append({"type": "circle", "x": el["cx"], "y": el["cy"], "r": 6, "color": "#3b82f6"})
    return shapes


async def scan_all(
    app_filter: str | None = None,
    query: str | None = None,
    goal: str = "",
) -> tuple[list[dict], dict]:
    page_els, page_info = await scan_page(goal=goal or (query or ""))
    if app_filter and "chrome" not in app_filter.lower():
        page_els = []
    if query:
        q = query.lower()
        page_els = [e for e in page_els if q in e["name"].lower()]

    desktop_els = await asyncio.to_thread(
        scan_elements,
        app_filter=app_filter,
        query=query,
        max_results=12 if page_els else 40,
    )

    merged: list[dict] = []
    for el in page_els + desktop_els:
        el["id"] = len(merged) + 1
        merged.append(el)
    return merged, page_info


async def execute_action(spec: dict) -> tuple[bool, str]:
    action = spec["action"]

    if action == "open_url":
        ok, method = await open_url_in_chrome(spec["text"])
        print(f"[*] open_url -> {ok} ({method})")
        await send_to("overlay", {"action": "clear"})
        await update_pill(f"Opened {spec['text']}" if ok else method)
        return ok, f"open_url {spec['text']} -> {'OK' if ok else method}"

    if action == "launch_app":
        if spec["text"].strip().lower() in {"chrome", "google chrome", "browser"}:
            ok, method = await ensure_chrome()
        else:
            ok, method = await asyncio.to_thread(launch_app, spec["text"])
        print(f"[*] launch_app -> {ok} ({method})")
        await send_to("overlay", {"action": "clear"})
        await update_pill(f"Launched {spec['text']}" if ok else method)
        return ok, f"launch_app {spec['text']} -> {'OK' if ok else method}"

    if action == "scroll":
        direction = (spec.get("text") or "down").strip().lower()
        if direction not in {"up", "down"}:
            direction = "down"
        ok, method = await scroll_page(direction)
        print(f"[*] scroll {direction} -> {ok} ({method})")
        await send_to("overlay", {"action": "clear"})
        await update_pill(f"Scrolled {direction}" if ok else method)
        return ok, f"scroll {direction} -> {'OK' if ok else method}"

    match = spec["match"]
    is_cdp = match.get("source") == "cdp"
    verb = "Typing into" if action == "type" else "Clicking"

    if match.get("offscreen"):
        shapes = [{"type": "label", "x": 140, "y": 84, "text": f"{verb}: {match['name']}"}]
    else:
        shapes = [
            {"type": "circle", "x": match["cx"], "y": match["cy"], "r": 18, "color": "#ef4444"},
            {
                "type": "label",
                "x": match["x"],
                "y": max(4, match["y"] - 32),
                "text": f"{verb}: {match['name']}",
            },
        ]
    await send_to("overlay", {"action": "draw", "shapes": shapes})

    if action == "type":
        if is_cdp:
            ok, method = await type_page_element(match, spec["text"], press_enter=True)
        else:
            ok, method = await asyncio.to_thread(type_text, match, spec["text"])
        print(f"[*] Type [{match['id']}] {match['name']} -> {ok} ({method})")
        done_msg = f"Typed into {match['name']}" if ok else f"Type failed: {method}"
        summary = f"type '{spec['text']}' into {match['name']} -> {'OK' if ok else method}"
    else:
        if is_cdp:
            ok, method = await click_page_element(match)
        else:
            ok, method = await asyncio.to_thread(click_element, match)
        print(f"[*] Click [{match['id']}] {match['name']} -> {ok} ({method})")
        done_msg = f"Clicked {match['name']}" if ok else f"Click failed: {method}"
        summary = f"click '{match['name']}' -> {'OK' if ok else method}"

    await update_pill(done_msg)
    await asyncio.sleep(0.5)
    await send_to("overlay", {"action": "clear"})
    return ok, summary


async def run_task_loop(my_gen: int):
    global last_elements, pending_action, active_task

    while active_task is not None and my_gen == task_gen:
        step = active_task["step"]
        if step > MAX_STEPS:
            active_task = None
            await send_to("overlay", {"action": "clear"})
            await update_pill(f"Stopped after {MAX_STEPS} steps")
            return

        await update_pill(f"Step {step}: Thinking...")
        elements, page_info = await scan_all(goal=active_task["instruction"])
        if my_gen != task_gen:
            return
        last_elements = elements

        preview = page_info.get("text", "").replace("\n", " // ")[:160]
        print(
            f"[scan step {step}] {len(elements)} els | url={page_info.get('url')!r} "
            f"| scroll={page_info.get('scroll_pct')}% | text={preview!r}"
        )

        plan = await plan_action(
            active_task["instruction"],
            elements,
            active_task["history"],
            page_info,
        )
        if my_gen != task_gen or active_task is None:
            return

        action = plan.get("action", "none")
        try:
            target_id = int(plan.get("element_id", 0))
        except (TypeError, ValueError):
            target_id = 0
        value = str(plan.get("text", "")).strip()
        reason = plan.get("reason", "")
        print(f"[AI step {step}] {action} id={target_id} text={value!r} | {reason}")

        if action == "done":
            active_task = None
            if reason:
                await send_to(
                    "overlay",
                    {
                        "action": "draw",
                        "shapes": [
                            {"type": "label", "x": 140, "y": 84, "text": f"MyDive: {reason}"},
                        ],
                    },
                )
            else:
                await send_to("overlay", {"action": "clear"})
            await update_pill(reason or "Done!")
            return

        if action == "none":
            active_task = None
            await send_to("overlay", {"action": "clear"})
            await update_pill(reason or "No match found")
            return

        if action == "wait":
            active_task["history"].append("wait 2s -> OK")
            active_task["step"] += 1
            await update_pill(f"Step {step}: Waiting for page...")
            await asyncio.sleep(2.5)
            continue

        spec: dict | None = None
        if action == "scroll":
            spec = {"action": "scroll", "text": value or "down"}
        elif action in {"open_url", "launch_app"} and value:
            spec = {"action": action, "text": value}
        else:
            match = next((e for e in elements if e["id"] == target_id), None)
            if not match:
                active_task = None
                await send_to("overlay", {"action": "clear"})
                await update_pill(reason or "Target element not visible")
                return

            if action == "highlight":
                x, y, w, h = match["x"], match["y"], match["w"], match["h"]
                label_y = y + h + 4 if y < 34 else y - 32
                await send_to(
                    "overlay",
                    {
                        "action": "draw",
                        "shapes": [
                            {"type": "box", "x": x, "y": y, "w": w, "h": h, "color": "#3b82f6"},
                            {"type": "circle", "x": match["cx"], "y": match["cy"], "r": 12, "color": "#3b82f6"},
                            {"type": "label", "x": x, "y": label_y, "text": f"{match['name']} ({reason})"},
                        ],
                    },
                )
                active_task = None
                await update_pill(f"{match['name']} ({reason})")
                return

            spec = {"action": action, "match": match, "text": value}

        if active_task["auto_act"]:
            url_now = page_info.get("url", "")
            sig = (action, spec["match"]["name"] if "match" in spec else spec.get("text", ""), url_now)
            if action == "click" and sig == active_task.get("last_sig"):
                print(f"[!] Blocked duplicate click on {sig[1]!r}")
                active_task["history"].append(
                    f"BLOCKED duplicate click on {sig[1]!r} — choose a DIFFERENT link, Search, or return done"
                )
                active_task["step"] += 1
                continue
            active_task["last_sig"] = sig

            _, summary = await execute_action(spec)
            if my_gen != task_gen or active_task is None:
                return
            active_task["history"].append(summary)
            active_task["step"] += 1
            if action in {"open_url", "launch_app"}:
                settle = 3.5
            elif action == "scroll":
                settle = 0.8
            else:
                settle = 2.0
            await asyncio.sleep(settle)
            continue

        pending_action = spec
        if action in {"open_url", "launch_app", "scroll"}:
            if action == "open_url":
                tag = f"[{step}] Open {value}?"
            elif action == "launch_app":
                tag = f"[{step}] Launch {value}?"
            else:
                tag = f"[{step}] Scroll {spec['text']}?"
            await send_to("overlay", {"action": "clear"})
            await update_pill(tag)
        else:
            match = spec["match"]
            tag = (
                f"[{step}] Type '{value}' in {match['name']}?"
                if action == "type"
                else f"[{step}] Click {match['name']}?"
            )
            if match.get("offscreen"):
                shapes = [{"type": "label", "x": 140, "y": 84, "text": tag}]
            else:
                x, y, w, h = match["x"], match["y"], match["w"], match["h"]
                label_y = y + h + 4 if y < 34 else y - 32
                shapes = [
                    {"type": "box", "x": x, "y": y, "w": w, "h": h, "color": "#f59e0b"},
                    {"type": "circle", "x": match["cx"], "y": match["cy"], "r": 12, "color": "#f59e0b"},
                    {"type": "label", "x": x, "y": label_y, "text": tag},
                ]
            await send_to("overlay", {"action": "draw", "shapes": shapes})
            await update_pill(tag)
        return


async def confirm_pending(my_gen: int):
    global pending_action, active_task
    spec = pending_action
    pending_action = None
    if spec is None:
        await update_pill("Ready")
        return

    await update_pill("Executing...")
    _, summary = await execute_action(spec)
    if my_gen != task_gen:
        return

    if active_task is not None:
        active_task["history"].append(summary)
        active_task["step"] += 1
        settle = 3.5 if spec["action"] in {"open_url", "launch_app"} else 1.8
        await asyncio.sleep(settle)
        if my_gen == task_gen:
            await run_task_loop(my_gen)


@app.websocket("/ws/{role}")
async def websocket_endpoint(websocket: WebSocket, role: str):
    global last_elements, pending_action, active_task, agent_mode, task_gen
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
                task_gen += 1
                pending_action = None
                active_task = None
                print("[!] Emergency STOP triggered")
                await send_to("overlay", {"action": "clear"})
                await update_pill("Stopped")

            elif event == "confirm":
                if pending_action is not None:
                    asyncio.create_task(confirm_pending(task_gen))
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
                    task_gen += 1
                    pending_action = None
                    active_task = None
                    await send_to("overlay", {"action": "clear"})
                    await update_pill("Cleared")

                elif lower in {"go", "y", "yes"} and pending_action is not None:
                    asyncio.create_task(confirm_pending(task_gen))

                elif lower == "apps":
                    apps = await asyncio.to_thread(list_apps)
                    print("[i] Visible apps:", apps)
                    await update_pill(f"Apps: {', '.join(apps[:4])}")

                elif lower.startswith("scan"):
                    task_gen += 1
                    pending_action = None
                    active_task = None
                    app_filter = text[4:].strip() or None
                    elements, page_info = await scan_all(app_filter=app_filter)
                    last_elements = elements
                    print(f"[scan] {len(elements)} elements (page={page_info.get('url')!r})")
                    for el in elements[:30]:
                        print(f"  [{el['id']}] ({el['app']} / {el['role']}) {el['name']} @ ({el['cx']},{el['cy']})")
                    await send_to(
                        "overlay",
                        {"action": "draw", "shapes": elements_to_shapes(elements[:25], show_names=False)},
                    )
                    await update_pill(f"Found {len(elements)} elements")

                elif lower.startswith("find "):
                    task_gen += 1
                    pending_action = None
                    active_task = None
                    query = text[5:].strip()
                    elements, _ = await scan_all(query=query)
                    last_elements = elements
                    for el in elements[:15]:
                        print(f"  [{el['id']}] ({el['app']} / {el['role']}) {el['name']} @ ({el['cx']},{el['cy']})")
                    if elements:
                        await send_to(
                            "overlay",
                            {"action": "draw", "shapes": elements_to_shapes(elements[:10], show_names=True)},
                        )
                        await update_pill(f"Matched {len(elements)} for '{query}'")
                    else:
                        await send_to("overlay", {"action": "clear"})
                        await update_pill(f"No UI element matching '{query}'")

                elif lower.startswith("click "):
                    task_gen += 1
                    pending_action = None
                    active_task = None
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
                    task_gen += 1
                    pending_action = None
                    auto_act = (agent_mode == "act") or lower.startswith("do ")
                    instruction = text[3:].strip() if lower.startswith("do ") else text
                    active_task = {
                        "instruction": instruction,
                        "history": [],
                        "step": 1,
                        "auto_act": auto_act,
                    }
                    asyncio.create_task(run_task_loop(task_gen))

    except WebSocketDisconnect:
        clients.pop(role, None)
        print(f"[-] Disconnected: {role}")


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8765, reload=False)
