import shutil
import subprocess


def click_element(el: dict) -> tuple[bool, str]:
    """Tier 2A: Native AT-SPI2 action click (instant, no cursor hijack).
    Tier 2B: Fallback to ydotool at element center (cx, cy).
    """
    node = el.get("_node")

    # 1. Try native AT-SPI2 Action interface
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

    # 2. Fallback: ydotool physical click if installed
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