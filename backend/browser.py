import asyncio
import json
import os
import shutil
import subprocess
import httpx
import websockets

CDP_HTTP = "http://127.0.0.1:9222"
PROFILE_DIR = os.path.expanduser("~/.mydive/chrome-profile")

SCAN_JS_FN = r"""(goal) => {
  const stopWords = new Set([
    'open', 'the', 'and', 'show', 'me', 'website', 'site', 'page', 'find',
    'get', 'for', 'on', 'in', 'to', 'of', 'is', 'a', 'an', 'my', 'please',
    'then', 'click', 'go', 'check', 'tell', 'what', 'chrome', 'browser'
  ]);
  const tokens = (goal || '')
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((w) => w.length >= 2 && !stopWords.has(w));

  const scoreText = (str) => {
    if (!str || tokens.length === 0) return 0;
    const low = str.toLowerCase();
    let s = 0;
    for (const t of tokens) {
      if (low.includes(t)) s += 1;
    }
    return s;
  };

  const chromeTop = Math.max(0, window.outerHeight - window.innerHeight);
  const isRendered = (el, minSize = 8) => {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width >= minSize && r.height >= minSize;
  };
  const inViewport = (r) =>
    r.bottom > 0 && r.top < window.innerHeight && r.right > 0 && r.left < window.innerWidth;

  const genericLabels = new Set([
    'buy', 'learn more', 'shop', 'shop now', 'explore', 'view', 'details', 'select', 'continue', 'compare'
  ]);

  const getLabel = (el) => {
    const raw = (
      el.getAttribute('aria-label') ||
      el.getAttribute('title') ||
      el.getAttribute('placeholder') ||
      el.innerText ||
      el.value ||
      ''
    ).replace(/\s+/g, ' ').trim();
    return raw.slice(0, 65);
  };

  const getHrefHint = (el) => {
    if (el.tagName.toLowerCase() !== 'a') return '';
    try {
      const u = new URL(el.href, location.href);
      const path = u.pathname.replace(/\/$/, '');
      if (!path || path === '/') return '';
      return path.slice(-42);
    } catch {
      return '';
    }
  };

  const mainRoot = document.querySelector('ytd-page-manager, main, [role="main"], #primary');
  const selector = 'input, textarea, [role="combobox"], [role="tab"], yt-chip-cloud-chip-renderer, button, [role="button"], a[href]';
  const nodes = document.querySelectorAll(selector);

  const seen = new Set();
  const buckets = { matched: [], inputs: [], nav: [], main: [], other: [] };
  let nextId = 1;

  for (const el of nodes) {
    if (!isRendered(el, 8)) continue;
    const r = el.getBoundingClientRect();
    const visibleNow = inViewport(r);
    const tag = el.tagName.toLowerCase();
    const roleAttr = (el.getAttribute('role') || '').toLowerCase();
    const isInput = tag === 'input' || tag === 'textarea' || roleAttr === 'combobox';
    const label = getLabel(el);
    if (!label && !isInput) continue;

    const hrefHint = getHrefHint(el);
    const matchScore = scoreText(label) + scoreText(hrefHint);

    // Keep all visible-in-viewport elements + any off-screen element matching the goal
    if (!visibleNow && matchScore === 0) continue;

    let finalLabel = label || `${tag} field`;
    if (hrefHint && (genericLabels.has(finalLabel.toLowerCase()) || scoreText(hrefHint) > 0)) {
      finalLabel = `${finalLabel} (${hrefHint})`;
    }
    if (!visibleNow) {
      finalLabel = `${finalLabel} [offscreen]`;
    }
    finalLabel = finalLabel.slice(0, 85);

    const role = isInput ? 'entry' : (roleAttr || (tag === 'a' ? 'link' : 'button'));
    const key = `${role}:${finalLabel.toLowerCase()}`;
    if (seen.has(key)) continue;
    seen.add(key);

    const mid = String(nextId++);
    el.setAttribute('data-mydive-id', mid);
    const item = {
      cdp_id: mid,
      role,
      name: finalLabel,
      score: matchScore,
      offscreen: !visibleNow,
      x: Math.round(window.screenX + r.left),
      y: Math.round(window.screenY + chromeTop + r.top),
      w: Math.round(r.width),
      h: Math.round(r.height),
      cx: Math.round(window.screenX + r.left + r.width / 2),
      cy: Math.round(window.screenY + chromeTop + r.top + r.height / 2),
    };

    if (matchScore > 0) {
      buckets.matched.push(item);
    } else if (isInput) {
      buckets.inputs.push(item);
    } else if (el.closest('nav, header, [role="navigation"]')) {
      buckets.nav.push(item);
    } else if (mainRoot && mainRoot.contains(el)) {
      buckets.main.push(item);
    } else {
      buckets.other.push(item);
    }
  }

  buckets.matched.sort((a, b) => b.score - a.score || (a.offscreen ? 1 : 0) - (b.offscreen ? 1 : 0));

  // Collect both goal/price-matched snippets (whole page) and current viewport text
  const matchedSnippets = [];
  const viewportSnippets = [];
  const seenText = new Set();
  const priceRe = /(\$|₹|€|£|rs\.?\s*\d|inr\s*\d|from\s+[\$₹€£]|starting\s+at)/i;
  const textRoot = mainRoot || document.body;

  if (textRoot) {
    const walker = document.createTreeWalker(textRoot, NodeFilter.SHOW_TEXT);
    let node;
    let mLen = 0;
    let vLen = 0;
    while ((node = walker.nextNode()) && (mLen < 1200 || vLen < 900)) {
      const parent = node.parentElement;
      if (!parent) continue;
      const ptag = parent.tagName;
      if (ptag === 'SCRIPT' || ptag === 'STYLE' || ptag === 'NOSCRIPT') continue;
      if (!isRendered(parent, 1)) continue;
      const t = (node.nodeValue || '').replace(/\s+/g, ' ').trim();
      if (t.length < 2 || seenText.has(t)) continue;
      seenText.add(t);

      const relevant = scoreText(t) > 0 || priceRe.test(t);
      if (relevant && mLen < 1200) {
        matchedSnippets.push(t.slice(0, 140));
        mLen += t.length + 3;
      } else if (vLen < 900 && inViewport(parent.getBoundingClientRect())) {
        viewportSnippets.push(t.slice(0, 120));
        vLen += t.length + 3;
      }
    }
  }

  const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
  const scrollPct = maxScroll > 0 ? Math.round((window.scrollY / maxScroll) * 100) : 100;
  const atBottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 40;

  const combinedText = [
    matchedSnippets.length ? `Matched/Price text: ${matchedSnippets.join(' | ')}` : '',
    viewportSnippets.length ? `Viewport text: ${viewportSnippets.join(' | ')}` : '',
  ].filter(Boolean).join('\n');

  return {
    title: document.title || '',
    url: location.href || '',
    page_text: combinedText,
    scroll_pct: scrollPct,
    at_bottom: atBottom,
    elements: [
      ...buckets.matched.slice(0, 22),
      ...buckets.inputs.slice(0, 5),
      ...buckets.nav.slice(0, 14),
      ...buckets.main.slice(0, 18),
      ...buckets.other.slice(0, 6),
    ],
  };
}"""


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
        "--start-maximized",
        "--window-size=1440,900",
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


async def scan_page(goal: str = "") -> tuple[list[dict], dict]:
    empty_info = {"title": "", "url": "", "text": "", "scroll_pct": 0, "at_bottom": False}
    ws_url, title, url = await _get_active_page_ws()
    if not ws_url:
        return [], empty_info

    expr = f"({SCAN_JS_FN})({json.dumps(goal)})"
    try:
        res = await _cdp_call(
            ws_url,
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True},
        )
        val = res.get("result", {}).get("result", {}).get("value")
        if not isinstance(val, dict):
            return [], {**empty_info, "title": title, "url": url}

        elements = []
        for item in val.get("elements", []):
            item["app"] = "Chrome"
            item["source"] = "cdp"
            elements.append(item)

        info = {
            "title": val.get("title", title),
            "url": val.get("url", url),
            "text": val.get("page_text", ""),
            "scroll_pct": val.get("scroll_pct", 0),
            "at_bottom": bool(val.get("at_bottom", False)),
        }
        return elements, info
    except Exception as e:
        print(f"[!] CDP scan error: {e}")
        return [], {**empty_info, "title": title, "url": url}


async def scroll_page(direction: str = "down") -> tuple[bool, str]:
    ws_url, _, _ = await _get_active_page_ws()
    if not ws_url:
        return False, "No active Chrome CDP tab"

    factor = -0.85 if direction.lower() == "up" else 0.85
    js = f"""(() => {{
      const before = window.scrollY;
      window.scrollBy({{ top: Math.round(window.innerHeight * {factor}), behavior: 'instant' }});
      return Math.abs(window.scrollY - before) > 5;
    }})()"""
    try:
        res = await _cdp_call(ws_url, "Runtime.evaluate", {"expression": js, "returnByValue": True})
        moved = bool(res.get("result", {}).get("result", {}).get("value"))
        if not moved:
            return False, f"Already at {'top' if direction == 'up' else 'bottom'} of page"
        return True, f"CDP scroll {direction}"
    except Exception as e:
        return False, f"CDP scroll error: {e}"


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
