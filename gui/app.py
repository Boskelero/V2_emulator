from __future__ import annotations

import tkinter as tk

from gui.utils.assets import set_windows_app_user_model_id
from gui.main_window import MainWindow


def run() -> None:
    set_windows_app_user_model_id()
    root = tk.Tk()
    MainWindow(root)
    root.mainloop()


if __name__ == "__main__":
    run()
