import asyncio
import json
import os
import shutil
import subprocess
import httpx
import websockets

CDP_HTTP = "http://127.0.0.1:9222"
PROFILE_DIR = os.path.expanduser("~/.mydive/chrome-profile")

SCAN_JS = r"""(() => {
  const seen = new Set();
  const buckets = { inputs: [], main: [], other: [] };
  const chromeTop = Math.max(0, window.outerHeight - window.innerHeight);

  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width >= 10 && r.height >= 10 && r.bottom > 0 && r.top < window.innerHeight && r.right > 0 && r.left < window.innerWidth;
  };

  const getLabel = (el) => {
    const raw = (
      el.getAttribute('aria-label') ||
      el.getAttribute('title') ||
      el.getAttribute('placeholder') ||
      el.innerText ||
      el.value ||
      ''
    ).replace(/\s+/g, ' ').trim();
    return raw.slice(0, 70);
  };

  const mainRoot = document.querySelector('ytd-page-manager, main, [role="main"], #primary');
  const selector = 'input, textarea, [role="combobox"], [role="tab"], yt-chip-cloud-chip-renderer, button, [role="button"], a[href]';
  const nodes = document.querySelectorAll(selector);

  let nextId = 1;
  for (const el of nodes) {
    if (!isVisible(el)) continue;
    const tag = el.tagName.toLowerCase();
    const roleAttr = (el.getAttribute('role') || '').toLowerCase();
    const isInput = tag === 'input' || tag === 'textarea' || roleAttr === 'combobox';
    const label = getLabel(el);
    if (!label && !isInput) continue;

    const finalLabel = label || `${tag} field`;
    const role = isInput ? 'entry' : (roleAttr || (tag === 'a' ? 'link' : 'button'));
    const key = `${role}:${finalLabel.toLowerCase()}`;
    if (seen.has(key)) continue;
    seen.add(key);

    const mid = String(nextId++);
    el.setAttribute('data-mydive-id', mid);
    const r = el.getBoundingClientRect();
    const item = {
      cdp_id: mid,
      role,
      name: finalLabel,
      x: Math.round(window.screenX + r.left),
      y: Math.round(window.screenY + chromeTop + r.top),
      w: Math.round(r.width),
      h: Math.round(r.height),
      cx: Math.round(window.screenX + r.left + r.width / 2),
      cy: Math.round(window.screenY + chromeTop + r.top + r.height / 2),
    };

    if (isInput) {
      buckets.inputs.push(item);
    } else if (mainRoot && mainRoot.contains(el)) {
      buckets.main.push(item);
    } else {
      buckets.other.push(item);
    }
  }

  return {
    title: document.title || '',
    url: location.href || '',
    elements: [
      ...buckets.inputs.slice(0, 6),
      ...buckets.main.slice(0, 38),
      ...buckets.other.slice(0, 10),
    ],
  };
})()"""


def _find_chrome_bin() -> str | None:
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


async def _get_active_page_ws() -> tuple[str | None, str, str]:
    try:
        async with httpx.AsyncClient(timeout=0.8) as client:
            resp = await client.get(f"{CDP_HTTP}/json/list")
            if resp.status_code != 200:
                return None, "", ""
            targets = resp.json()
    except Exception:
        return None, "", ""

    for t in targets:
        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
            url = t.get("url", "")
            if not url.startswith(("devtools://", "chrome-extension://")):
                return t["webSocketDebuggerUrl"], t.get("title", ""), url
    return None, "", ""


async def _cdp_call(ws_url: str, method: str, params: dict | None = None) -> dict:
    async with websockets.connect(ws_url, max_size=4_000_000) as ws:
        req = {"id": 1, "method": method, "params": params or {}}
        await ws.send(json.dumps(req))
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=8.0)
            data = json.loads(raw)
            if data.get("id") == 1:
                return data


async def ensure_chrome(initial_url: str | None = None) -> tuple[bool, str]:
    ws_url, _, _ = await _get_active_page_ws()
    if ws_url:
        return True, "Chrome CDP already running"

    chrome_bin = _find_chrome_bin()
    if not chrome_bin:
        return False, "google-chrome binary not found"

    os.makedirs(PROFILE_DIR, exist_ok=True)
    cmd = [
        chrome_bin,
        "--remote-debugging-port=9222",
        "--remote-allow-origins=*",
        f"--user-data-dir={PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if initial_url:
        cmd.append(initial_url)

    subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

    for _ in range(20):
        await asyncio.sleep(0.3)
        ws_url, _, _ = await _get_active_page_ws()
        if ws_url:
            return True, "Launched MyDive Chrome (CDP)"
    return False, "Chrome started but CDP port 9222 did not respond"


async def open_url_in_chrome(url: str) -> tuple[bool, str]:
    clean = url.strip()
    if not clean.startswith(("http://", "https://")):
        clean = f"https://{clean}"

    ws_url, _, _ = await _get_active_page_ws()
    if not ws_url:
        ok, msg = await ensure_chrome(clean)
        return ok, f"CDP launch -> {clean}" if ok else msg

    try:
        await _cdp_call(ws_url, "Page.navigate", {"url": clean})
        return True, f"CDP navigate -> {clean}"
    except Exception as e:
        return False, f"CDP navigate error: {e}"


async def scan_page() -> tuple[list[dict], str, str]:
    ws_url, title, url = await _get_active_page_ws()
    if not ws_url:
        return [], "", ""

    try:
        res = await _cdp_call(
            ws_url,
            "Runtime.evaluate",
            {"expression": SCAN_JS, "returnByValue": True},
        )
        val = res.get("result", {}).get("result", {}).get("value")
        if not isinstance(val, dict):
            return [], title, url

        elements = []
        for item in val.get("elements", []):
            item["app"] = "Chrome"
            item["source"] = "cdp"
            elements.append(item)
        return elements, val.get("title", title), val.get("url", url)
    except Exception as e:
        print(f"[!] CDP scan error: {e}")
        return [], title, url


async def click_page_element(el: dict) -> tuple[bool, str]:
    ws_url, _, _ = await _get_active_page_ws()
    if not ws_url:
        return False, "No active Chrome CDP tab"

    cdp_id = el.get("cdp_id")
    js = f"""(() => {{
      const el = document.querySelector('[data-mydive-id="{cdp_id}"]');
      if (!el) return false;
      el.scrollIntoView({{ block: 'center', inline: 'center' }});
      el.click();
      return true;
    }})()"""
    try:
        res = await _cdp_call(ws_url, "Runtime.evaluate", {"expression": js, "returnByValue": True})
        ok = bool(res.get("result", {}).get("result", {}).get("value"))
        return ok, "CDP click" if ok else "Element disappeared from page"
    except Exception as e:
        return False, f"CDP click error: {e}"


async def type_page_element(el: dict, text: str, press_enter: bool = True) -> tuple[bool, str]:
    ws_url, _, _ = await _get_active_page_ws()
    if not ws_url:
        return False, "No active Chrome CDP tab"

    cdp_id = el.get("cdp_id")
    focus_js = f"""(() => {{
      const el = document.querySelector('[data-mydive-id="{cdp_id}"]');
      if (!el) return false;
      el.scrollIntoView({{ block: 'center', inline: 'center' }});
      el.focus();
      el.click();
      if ('value' in el) {{
        el.value = '';
        el.dispatchEvent(new Event('input', {{ bubbles: true }}));
      }}
      return true;
    }})()"""
    try:
        async with websockets.connect(ws_url, max_size=4_000_000) as ws:
            async def send(cmd_id: int, method: str, params: dict):
                await ws.send(json.dumps({"id": cmd_id, "method": method, "params": params}))
                while True:
                    data = json.loads(await asyncio.wait_for(ws.recv(), timeout=8.0))
                    if data.get("id") == cmd_id:
                        return data

            r1 = await send(1, "Runtime.evaluate", {"expression": focus_js, "returnByValue": True})
            if not r1.get("result", {}).get("result", {}).get("value"):
                return False, "Input element disappeared"

            await send(2, "Input.insertText", {"text": text})
            if press_enter:
                await send(
                    3,
                    "Input.dispatchKeyEvent",
                    {
                        "type": "keyDown",
                        "key": "Enter",
                        "code": "Enter",
                        "windowsVirtualKeyCode": 13,
                        "nativeVirtualKeyCode": 13,
                    },
                )
                await send(
                    4,
                    "Input.dispatchKeyEvent",
                    {
                        "type": "keyUp",
                        "key": "Enter",
                        "code": "Enter",
                        "windowsVirtualKeyCode": 13,
                        "nativeVirtualKeyCode": 13,
                    },
                )
        return True, "CDP type + Enter" if press_enter else "CDP type"
    except Exception as e:
        return False, f"CDP type error: {e}"