import asyncio
import json
import re
import time
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import uvicorn

from agent import MODEL_NAME, plan_action
from browser import (
    click_page_element,
    draft_email_in_chrome,
    ensure_chrome,
    go_back_in_chrome,
    open_url_in_chrome,
    scan_page,
    scroll_page,
    type_page_element,
    wait_for_settle,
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

# Always require explicit confirmation before irreversible actions, even in Act mode
SENSITIVE_RE = re.compile(
    r"\b(send|delete|remove|trash|pay|pay now|purchase|place order|checkout|buy now|confirm order|submit payment|unsubscribe)\b",
    re.IGNORECASE,
)


def is_sensitive_click(spec: dict) -> bool:
    if spec.get("action") != "click":
        return False
    name = spec.get("match", {}).get("name", "")
    return bool(SENSITIVE_RE.search(name))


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
        max_results=10 if page_els else 40,
    )

    merged: list[dict] = []
    for el in page_els + desktop_els:
        el["id"] = len(merged) + 1
        merged.append(el)
    return merged, page_info


async def settle_after(spec: dict, prev_url: str):
    action = spec["action"]
    if action in {"open_url", "draft_email", "go_back"}:
        ms = await wait_for_settle(timeout=3.5, min_wait=0.25, prev_url=prev_url)
        print(f"    [settle] {ms}ms")
    elif action == "scroll":
        await asyncio.sleep(0.2)
    elif action == "launch_app":
        if spec.get("text", "").strip().lower() in {"chrome", "google chrome", "browser"}:
            await wait_for_settle(timeout=2.5, min_wait=0.2, prev_url=prev_url)
        else:
            await asyncio.sleep(1.2)
    elif spec.get("match", {}).get("source") == "cdp":
        ms = await wait_for_settle(timeout=2.5, min_wait=0.2, prev_url=prev_url)
        print(f"    [settle] {ms}ms")
    else:
        await asyncio.sleep(0.45)


async def execute_action(spec: dict) -> tuple[bool, str]:
    action = spec["action"]
    t0 = time.perf_counter()

    if action == "draft_email":
        ok, method = await draft_email_in_chrome(
            to=spec.get("to", ""),
            subject=spec.get("subject", ""),
            body=spec.get("body", ""),
        )
        ms = round((time.perf_counter() - t0) * 1000)
        print(f"[*] draft_email -> {ok} ({method}) [{ms}ms]")
        await send_to("overlay", {"action": "clear"})
        await update_pill(method if ok else f"Draft failed: {method}")
        return ok, f"draft_email subject={spec.get('subject', '')!r} -> {'OK' if ok else method}"

    if action == "open_url":
        ok, method = await open_url_in_chrome(spec["text"])
        ms = round((time.perf_counter() - t0) * 1000)
        print(f"[*] open_url -> {ok} ({method}) [{ms}ms]")
        await send_to("overlay", {"action": "clear"})
        await update_pill(f"Opened {spec['text']}" if ok else method)
        return ok, f"open_url {spec['text']} -> {'OK' if ok else method}"

    if action == "go_back":
        ok, method = await go_back_in_chrome()
        print(f"[*] go_back -> {ok} ({method})")
        await send_to("overlay", {"action": "clear"})
        await update_pill("Went back" if ok else method)
        return ok, f"go_back -> {'OK' if ok else method}"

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
        ms = round((time.perf_counter() - t0) * 1000)
        print(f"[*] Type [{match['id']}] {match['name']} -> {ok} ({method}) [{ms}ms]")
        done_msg = f"Typed into {match['name']}" if ok else f"Type failed: {method}"
        summary = f"type '{spec['text']}' into {match['name']} -> {'OK' if ok else method}"
    else:
        if is_cdp:
            ok, method = await click_page_element(match)
        else:
            ok, method = await asyncio.to_thread(click_element, match)
        ms = round((time.perf_counter() - t0) * 1000)
        print(f"[*] Click [{match['id']}] {match['name']} -> {ok} ({method}) [{ms}ms]")
        done_msg = f"Clicked {match['name']}" if ok else f"Click failed: {method}"
        summary = f"click '{match['name']}' -> {'OK' if ok else method}"

    await update_pill(done_msg)
    await asyncio.sleep(0.2)
    await send_to("overlay", {"action": "clear"})
    return ok, summary


async def pause_for_confirmation(step: int, spec: dict, safety_lock: bool = False):
    global pending_action
    pending_action = spec
    action = spec["action"]
    prefix = "⚠️ Safety Lock: " if safety_lock else f"[{step}] "
    color = "#ef4444" if safety_lock else "#f59e0b"

    if action in {"open_url", "launch_app", "scroll", "go_back", "draft_email"}:
        if action == "open_url":
            tag = f"{prefix}Open {spec['text']}?"
        elif action == "launch_app":
            tag = f"{prefix}Launch {spec['text']}?"
        elif action == "go_back":
            tag = f"{prefix}Go back?"
        elif action == "draft_email":
            subj = spec.get("subject") or "Email draft"
            tag = f"{prefix}Draft '{subj}'?"
        else:
            tag = f"{prefix}Scroll {spec['text']}?"
        await send_to("overlay", {"action": "clear"})
        await update_pill(tag)
        return

    match = spec["match"]
    tag = (
        f"{prefix}Type '{spec['text']}' in {match['name']}?"
        if action == "type"
        else f"{prefix}Click '{match['name']}'?"
    )
    if match.get("offscreen"):
        shapes = [{"type": "label", "x": 140, "y": 84, "text": tag}]
    else:
        x, y, w, h = match["x"], match["y"], match["w"], match["h"]
        label_y = y + h + 4 if y < 34 else y - 32
        shapes = [
            {"type": "box", "x": x, "y": y, "w": w, "h": h, "color": color},
            {"type": "circle", "x": match["cx"], "y": match["cy"], "r": 12, "color": color},
            {"type": "label", "x": x, "y": label_y, "text": tag},
        ]
    await send_to("overlay", {"action": "draw", "shapes": shapes})
    await update_pill(tag)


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
        t_scan = time.perf_counter()
        elements, page_info = await scan_all(goal=active_task["instruction"])
        scan_ms = round((time.perf_counter() - t_scan) * 1000)
        if my_gen != task_gen:
            return
        last_elements = elements

        t_llm = time.perf_counter()
        plan = await plan_action(
            active_task["instruction"],
            elements,
            active_task["history"],
            page_info,
        )
        llm_ms = round((time.perf_counter() - t_llm) * 1000)
        if my_gen != task_gen or active_task is None:
            return

        action = plan.get("action", "none")
        try:
            target_id = int(plan.get("element_id", 0))
        except (TypeError, ValueError):
            target_id = 0
        value = str(plan.get("text", "")).strip()
        reason = plan.get("reason", "")
        print(
            f"[step {step} | scan={scan_ms}ms llm={llm_ms}ms | els={len(elements)} url={page_info.get('url')!r}]\n"
            f"  [AI] {action} id={target_id} text={value!r} | {reason}"
        )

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
            active_task["history"].append("wait -> OK")
            active_task["step"] += 1
            await update_pill(f"Step {step}: Waiting for page...")
            await wait_for_settle(timeout=2.5, min_wait=0.5, prev_url=page_info.get("url", ""))
            continue

        spec: dict | None = None
        if action == "draft_email":
            to_v = str(plan.get("to", "")).strip()
            sub_v = str(plan.get("subject", "")).strip()
            body_v = str(plan.get("body", "")).strip()
            if not (to_v or sub_v or body_v) and value:
                m_to = re.search(r"^to:\s*(.+)$", value, re.I | re.M)
                m_sub = re.search(r"^subject:\s*(.+)$", value, re.I | re.M)
                m_body = re.search(r"^body:\s*(.+)$", value, re.I | re.S | re.M)
                to_v = m_to.group(1).strip() if m_to else ""
                sub_v = m_sub.group(1).strip() if m_sub else ""
                body_v = m_body.group(1).strip() if m_body else value
            spec = {"action": "draft_email", "to": to_v, "subject": sub_v, "body": body_v}
        elif action == "scroll":
            spec = {"action": "scroll", "text": value or "down"}
        elif action == "go_back":
            spec = {"action": "go_back", "text": ""}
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

        # Sensitive-action Safety Lock overrides Act mode
        if is_sensitive_click(spec):
            print(f"[!] Safety Lock paused before sensitive click: {spec['match']['name']!r}")
            await pause_for_confirmation(step, spec, safety_lock=True)
            return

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

            ok, summary = await execute_action(spec)
            if my_gen != task_gen or active_task is None:
                return
            active_task["history"].append(summary)
            active_task["step"] += 1

            # One-shot finish for email drafting unless user explicitly asked to send it
            if action == "draft_email" and ok and not re.search(r"\bsend\b", active_task["instruction"], re.I):
                await settle_after(spec, url_now)
                active_task = None
                banner = "Draft ready in Gmail — ask for edits or say 'click send'"
                await send_to(
                    "overlay",
                    {"action": "draw", "shapes": [{"type": "label", "x": 140, "y": 84, "text": f"MyDive: {banner}"}]},
                )
                await update_pill(banner)
                return

            await settle_after(spec, url_now)
            continue

        await pause_for_confirmation(step, spec, safety_lock=False)
        return


async def confirm_pending(my_gen: int):
    global pending_action, active_task
    spec = pending_action
    pending_action = None
    if spec is None:
        await update_pill("Ready")
        return

    _, page_info = await scan_page()
    prev_url = page_info.get("url", "")
    await update_pill("Executing...")
    ok, summary = await execute_action(spec)
    if my_gen != task_gen:
        return

    if active_task is not None:
        active_task["history"].append(summary)
        active_task["step"] += 1
        await settle_after(spec, prev_url)
        if spec["action"] == "draft_email" and ok and not re.search(r"\bsend\b", active_task["instruction"], re.I):
            active_task = None
            await update_pill("Draft ready in Gmail")
            return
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
