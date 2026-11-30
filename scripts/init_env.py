#!/usr/bin/env python3
"""Create a private .env with new secrets; never overwrite existing settings."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import secrets


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Создать .env с уникальными секретами")
    parser.add_argument("--path", type=Path, default=root / ".env", help="Путь нового файла")
    args = parser.parse_args()
    destination = args.path.absolute()
    content = (root / ".env.example").read_text(encoding="utf-8")
    for key in ("POSTGRES_PASSWORD", "SECRET_KEY"):
        content, count = re.subn(
            rf"^{key}=.*$", f"{key}={secrets.token_urlsafe(48)}", content, flags=re.MULTILINE
        )
        if count != 1:
            parser.error(f"В .env.example должна быть ровно одна строка {key}")
    try:
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        parser.error(f"Файл уже существует и оставлен без изменений: {destination}")
    except OSError as exc:
        parser.error(f"Не удалось создать файл: {exc}")
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
    print(f"Создан {destination}. Уникальные секреты сохранены; значения не выводятся.")
    print("На Windows дополнительно ограничьте доступ к файлу средствами NTFS.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
