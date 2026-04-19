from __future__ import annotations

import tkinter as tk

from app.licensing.service import ActivationService
from gui.theme import apply_theme
from gui.utils.assets import set_windows_app_user_model_id
from gui.main_window import MainWindow
from gui.views.activation_view import ActivationDialog


def run() -> None:
    set_windows_app_user_model_id()
    root = tk.Tk()
    apply_theme(root)
    root.withdraw()

    activation_service = ActivationService()
    if not activation_service.is_activated():
        dialog = ActivationDialog(root, activation_service=activation_service)
        root.wait_window(dialog)
        if not dialog.activated:
            root.destroy()
            return

    root.deiconify()
    MainWindow(root)
    root.mainloop()


if __name__ == "__main__":
    run()
