import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

SKIP_APPS = {
    "frontend",
    "mydive",
    "gsd-keyboard",
    "gsd-media-keys",
    "gsd-color",
    "gsd-power",
    "gsd-wacom",
    "gsd-xsettings",
    "ibus-extension-gtk3",
    "ibus-x11",
    "evolution-alarm-notify",
    "update-notifier",
    "xdg-desktop-portal-gtk",
    "xdg-desktop-portal-gnome",
    "gjs",
}

INTERACTIVE_ROLES = {
    "push button",
    "toggle button",
    "page tab",
    "menu item",
    "menu",
    "link",
    "entry",
    "text",
    "password text",
    "combo box",
    "check box",
    "radio button",
    "icon",
    "list item",
    "tree item",
    "heading",
}


def list_apps() -> list[str]:
    desktop = Atspi.get_desktop(0)
    apps = []
    for i in range(desktop.get_child_count()):
        try:
            app = desktop.get_child_at_index(i)
            name = (app.get_name() or "").strip()
            if name and name.lower() not in SKIP_APPS:
                apps.append(name)
        except Exception:
            continue
    return apps


def _get_rect(node) -> tuple[int, int, int, int] | None:
    try:
        comp = node.get_component_iface()
        if not comp:
            return None
        ext = comp.get_extents(Atspi.CoordType.SCREEN)
        if ext.width < 8 or ext.height < 8:
            return None
        if ext.x < 0 or ext.y < 0 or (ext.width > 1200 and ext.height > 650):
            return None
        return int(ext.x), int(ext.y), int(ext.width), int(ext.height)
    except Exception:
        return None


def _is_showing(node) -> bool:
    try:
        states = node.get_state_set()
        return states.contains(Atspi.StateType.SHOWING) and states.contains(
            Atspi.StateType.VISIBLE
        )
    except Exception:
        return False


def scan_elements(
    app_filter: str | None = None,
    query: str | None = None,
    max_results: int = 55,
    max_per_app: int = 25,
    max_depth: int = 24,
    max_nodes_per_app: int = 2500,
) -> list[dict]:
    desktop = Atspi.get_desktop(0)
    results: list[dict] = []
    seen_rects: set[tuple[int, int, int, int]] = set()
    q = query.lower().strip() if query else None
    af = app_filter.lower().strip() if app_filter else None
    per_app_cap = max_results if (af or q) else max_per_app

    def walk(node, app_name: str, depth: int, stats: list[int]):
        # stats = [app_matches, nodes_visited]
        if (
            len(results) >= max_results
            or stats[0] >= per_app_cap
            or stats[1] >= max_nodes_per_app
            or depth > max_depth
        ):
            return
        stats[1] += 1
        if not _is_showing(node):
            return

        try:
            role = (node.get_role_name() or "").lower()
            name = (node.get_name() or "").strip()
        except Exception:
            return

        if q:
            is_candidate = bool(name) and (q in name.lower())
        else:
            is_candidate = (role in INTERACTIVE_ROLES) and bool(name)

        if is_candidate:
            rect = _get_rect(node)
            if rect and rect not in seen_rects:
                seen_rects.add(rect)
                x, y, w, h = rect
                results.append(
                    {
                        "id": len(results) + 1,
                        "app": app_name,
                        "role": role,
                        "name": name[:60],
                        "x": x,
                        "y": y,
                        "w": w,
                        "h": h,
                        "cx": x + w // 2,
                        "cy": y + h // 2,
                        "_node": node,
                    }
                )
                stats[0] += 1

        try:
            count = min(node.get_child_count(), 120)
        except Exception:
            return

        for idx in range(count):
            if (
                len(results) >= max_results
                or stats[0] >= per_app_cap
                or stats[1] >= max_nodes_per_app
            ):
                break
            try:
                child = node.get_child_at_index(idx)
                if child:
                    walk(child, app_name, depth + 1, stats)
            except Exception:
                continue

    for i in range(desktop.get_child_count()):
        if len(results) >= max_results:
            break
        try:
            app = desktop.get_child_at_index(i)
            app_name = (app.get_name() or "").strip()
            if not app_name or app_name.lower() in SKIP_APPS:
                continue
            if af and af not in app_name.lower():
                continue

            stats = [0, 0]
            for w_idx in range(app.get_child_count()):
                if stats[0] >= per_app_cap or stats[1] >= max_nodes_per_app:
                    break
                win = app.get_child_at_index(w_idx)
                if win:
                    walk(win, app_name, 0, stats)
        except Exception:
            continue

    return results