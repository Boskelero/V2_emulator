from __future__ import annotations

import math
import sys
import tkinter as tk
from pathlib import Path


def gui_assets_path(*parts: str) -> Path:
    base = Path(__file__).resolve().parents[1] / "assets"
    return base.joinpath(*parts)


def _first_existing(paths: list[Path]) -> Path | None:
    for path in paths:
        if path.exists() and path.is_file():
            return path
    return None


def resolve_icon_path() -> Path | None:
    icons_dir = gui_assets_path("icons")
    direct = _first_existing(
        [
            icons_dir / "app_icon.ico",
            icons_dir / "app_icon.ico.ico",
        ]
    )
    if direct:
        return direct
    wildcard = sorted(icons_dir.glob("app_icon.ico*")) if icons_dir.exists() else []
    return _first_existing(list(wildcard))


def resolve_logo_path() -> Path | None:
    images_dir = gui_assets_path("images")
    icons_dir = gui_assets_path("icons")
    direct = _first_existing(
        [
            images_dir / "app_logo.png",
            images_dir / "app_logo.png.png",
            icons_dir / "app_logo.png",
            icons_dir / "app_logo.png.png",
        ]
    )
    if direct:
        return direct
    candidates: list[Path] = []
    if images_dir.exists():
        candidates.extend(sorted(images_dir.glob("app_logo.png*")))
    if icons_dir.exists():
        candidates.extend(sorted(icons_dir.glob("app_logo.png*")))
    return _first_existing(candidates)


def set_windows_app_user_model_id(app_id: str = "V2Emulator.AutomationGUI") -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        return True
    except Exception:
        return False


def apply_window_icon(
    root: tk.Tk,
    *,
    icon_path: Path | None = None,
    icon_photo: tk.PhotoImage | None = None,
) -> bool:
    applied = False
    path = icon_path or resolve_icon_path()
    if path is not None:
        try:
            root.iconbitmap(str(path))
            applied = True
        except Exception:
            pass
    if icon_photo is not None:
        try:
            root.iconphoto(True, icon_photo)
            applied = True
        except Exception:
            pass
    return applied


def load_app_logo(master: tk.Misc, *, max_size: int = 44, logo_path: Path | None = None) -> tk.PhotoImage | None:
    path = logo_path or resolve_logo_path()
    if path is None:
        return None
    try:
        image = tk.PhotoImage(master=master, file=str(path))
    except Exception:
        return None

    width = max(1, int(image.width()))
    height = max(1, int(image.height()))
    scale = max(width / max_size, height / max_size)
    if scale > 1:
        factor = max(1, int(math.ceil(scale)))
        image = image.subsample(factor, factor)
    return image
