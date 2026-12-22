import shutil
import subprocess

SAFE_APPS: dict[str, list[str]] = {
    "vscode": ["code"],
    "vs code": ["code"],
    "code": ["code"],
    "chrome": ["google-chrome", "--force-renderer-accessibility"],
    "google chrome": ["google-chrome", "--force-renderer-accessibility"],
    "browser": ["google-chrome", "--force-renderer-accessibility"],
    "firefox": ["firefox"],
    "terminal": ["gnome-terminal"],
    "files": ["nautilus"],
    "file manager": ["nautilus"],
    "nautilus": ["nautilus"],
    "settings": ["gnome-control-center"],
    "calculator": ["gnome-calculator"],
    "text editor": ["gedit"],
}


def open_url(url: str) -> tuple[bool, str]:
    clean = url.strip()
    if not clean.startswith(("http://", "https://")):
        clean = f"https://{clean}"
    try:
        subprocess.Popen(
            ["xdg-open", clean],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True, f"xdg-open {clean}"
    except Exception as e:
        return False, f"open_url error: {e}"


def launch_app(app_name: str) -> tuple[bool, str]:
    key = app_name.strip().lower()
    cmd = SAFE_APPS.get(key)
    if not cmd:
        return False, f"App '{app_name}' not in SAFE_APPS list"
    if not shutil.which(cmd[0]):
        return False, f"Binary '{cmd[0]}' is not installed"
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True, f"launched {cmd[0]}"
    except Exception as e:
        return False, f"launch error: {e}"


def click_element(el: dict) -> tuple[bool, str]:
    node = el.get("_node")

    if node is not None:
        try:
            action = node.get_action_iface()
            if action and action.get_n_actions() > 0:
                preferred = {"click", "press", "activate", "jump", "toggle"}
                for idx in range(action.get_n_actions()):
                    name = (action.get_action_name(idx) or "").lower()
                    if name in preferred:
                        if action.do_action(idx):
                            return True, f"AT-SPI2 {name}"
                if action.do_action(0):
                    return True, "AT-SPI2 action[0]"
        except Exception:
            pass

    if shutil.which("ydotool"):
        try:
            cx, cy = int(el["cx"]), int(el["cy"])
            subprocess.run(
                ["ydotool", "mousemove", "--absolute", "-x", str(cx), "-y", str(cy)],
                check=True,
                timeout=2,
            )
            subprocess.run(["ydotool", "click", "0xC0"], check=True, timeout=2)
            return True, f"ydotool ({cx},{cy})"
        except Exception as e:
            return False, f"ydotool error: {e}"

    return False, "No AT-SPI2 action & ydotool not installed"


def type_text(el: dict, text: str) -> tuple[bool, str]:
    node = el.get("_node")

    if node is not None:
        try:
            comp = node.get_component_iface()
            if comp:
                comp.grab_focus()
        except Exception:
            pass

        try:
            editable = node.get_editable_text_iface()
            if editable:
                if editable.set_text_contents(text):
                    return True, "AT-SPI2 set_text"
                if editable.insert_text(0, text, len(text)):
                    return True, "AT-SPI2 insert_text"
        except Exception:
            pass

    if shutil.which("ydotool"):
        try:
            click_element(el)
            subprocess.run(["ydotool", "type", text], check=True, timeout=3)
            return True, "ydotool type"
        except Exception as e:
            return False, f"ydotool type error: {e}"

    return False, "Field not AT-SPI2 editable & ydotool not installed"