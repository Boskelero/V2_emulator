from __future__ import annotations

from app.features.session.controller import build_session
from app.features.session.pyrogram import build_pyrogram_session
from app.features.session.telethon import build_telethon_session
from app.features.session.tdata import build_tdata


class SessionMenu:
    def __init__(self, parent_menu):
        self.parent = parent_menu

    def show(self):
        while True:
            print("\n=== Session Tools ===")
            print("1) Build Pyrogram session")
            print("2) Build Telethon session")
            print("3) Build TData")
            print("q) Back")
            choice = input("Select: ").strip().lower()
            if choice == "1":
                self._pyrogram()
            elif choice == "2":
                self._telethon()
            elif choice == "3":
                self._tdata()
            elif choice in {"q", "quit", "back"}:
                return
            else:
                print("Invalid selection.")

    def _pyrogram(self):
        logger = self.parent.logger.getChild("session.pyrogram")
        build_pyrogram_session(logger=logger)

    def _telethon(self):
        logger = self.parent.logger.getChild("session.telethon")
        build_telethon_session(logger=logger)

    def _tdata(self):
        logger = self.parent.logger.getChild("session.tdata")
        build_tdata(logger=logger)

