"""Neex Online — десктопная обёртка над онлайн-версией.

Это не локальная копия сервера: приложение открывает общий сайт Neex
в нативном окне, поэтому аккаунты, чат, подарки и плейлисты общие
для всех пользователей.
"""

import webview

APP_URL = "https://neex-production.up.railway.app/"


def main() -> None:
    webview.create_window(
        "Neex",
        APP_URL,
        width=1280,
        height=860,
        min_size=(900, 600),
        resizable=True,
        confirm_close=True,
        background_color="#050505",
    )
    webview.start()


if __name__ == "__main__":
    main()
