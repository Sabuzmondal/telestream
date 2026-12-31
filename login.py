"""One-time setup helper: logs into Telegram, lets you pick your channel,
and saves TELEGRAM_USER_SESSION and TELEGRAM_CHANNEL_ID directly into .env.

Usage:
  .venv\\Scripts\\python.exe login.py
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import List, Tuple

from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.utils import get_peer_id

ENV_PATH = Path(__file__).resolve().parent / ".env"
ENV_EXAMPLE_PATH = Path(__file__).resolve().parent / ".env.example"


def set_env_value(text: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^{re.escape(key)}=.*$", re.MULTILINE)
    new_line = f"{key}={value}"
    if pattern.search(text):
        return pattern.sub(lambda _m: new_line, text, count=1)
    sep = "" if (not text or text.endswith("\n")) else "\n"
    return f"{text}{sep}{new_line}\n"


def save_to_env(api_id: int, api_hash: str, session_str: str, channel_id: int) -> None:
    if ENV_PATH.exists():
        content = ENV_PATH.read_text(encoding="utf-8")
    elif ENV_EXAMPLE_PATH.exists():
        content = ENV_EXAMPLE_PATH.read_text(encoding="utf-8")
    else:
        content = ""

    content = set_env_value(content, "TELEGRAM_API_ID", str(api_id))
    content = set_env_value(content, "TELEGRAM_API_HASH", api_hash)
    content = set_env_value(content, "TELEGRAM_USER_SESSION", session_str)
    content = set_env_value(content, "TELEGRAM_CHANNEL_ID", str(channel_id))
    ENV_PATH.write_text(content, encoding="utf-8")


async def main() -> None:
    load_dotenv(ENV_PATH)
    raw_id = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()

    if not raw_id:
        raw_id = input("Enter TELEGRAM_API_ID: ").strip()
    if not api_hash:
        api_hash = input("Enter TELEGRAM_API_HASH: ").strip()

    api_id = int(raw_id)

    print("\n--- Telegram Login ---")
    print("Tip: Enter your phone number WITH country code (for example: +919876543210)")
    print("The login code will arrive inside your Telegram app (not SMS).\n")

    async with TelegramClient(StringSession(), api_id, api_hash) as client:
        session_str = client.session.save()

        channels: List[Tuple[str, str, int]] = []
        async for dialog in client.iter_dialogs():
            if dialog.is_channel or dialog.is_group:
                peer_id = get_peer_id(dialog.entity)
                kind = "Channel" if dialog.is_channel else "Group"
                channels.append((kind, dialog.name or "Unnamed", peer_id))

        print("\n" + "=" * 60)
        print("LOGIN SUCCESSFUL!")
        print("=" * 60)

        if not channels:
            print("\nNo channels or groups found on your account yet.")
            print("Create a private channel in Telegram, upload a movie, then run this again.")
            save_to_env(api_id, api_hash, session_str, 0)
            print("(Saved your login session to .env already.)")
            return

        print("\nChoose the channel/group that has your movies:\n")
        for idx, (kind, name, peer_id) in enumerate(channels, start=1):
            print(f"  [{idx}] {name}  ({kind}, id={peer_id})")

        print()
        while True:
            choice = input(f"Type a number (1-{len(channels)}) and press Enter: ").strip()
            if choice.isdigit() and 1 <= int(choice) <= len(channels):
                selected_kind, selected_name, selected_id = channels[int(choice) - 1]
                break
            print(f"Please type a number between 1 and {len(channels)}.")

        save_to_env(api_id, api_hash, session_str, selected_id)

        print("\n" + "=" * 60)
        print(f"ALL SET! Saved '{selected_name}' ({selected_kind}) to .env.")
        print("Go back to chat and type:  ready")
        print("=" * 60 + "\n")


if __name__ == "__main__":
    asyncio.run(main())
