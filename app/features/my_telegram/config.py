from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MyTelegramConfig:
    platform: str = "android"
    default_app_title_prefix: str = "TelegramApp"
    default_short_name_prefix: str = "tgapp"


def load_my_telegram_config() -> MyTelegramConfig:
    return MyTelegramConfig()
