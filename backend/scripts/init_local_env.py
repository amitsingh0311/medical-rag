"""Create a new local environment without exposing or overwriting credentials."""

import os
import secrets
from pathlib import Path


def initialize(root: Path) -> None:
    content = (root / ".env.example").read_text(encoding="utf-8")
    for key in ("POSTGRES_PASSWORD", "APP_DATABASE_PASSWORD", "AUTH_TOKEN_SECRET"):
        line = f"{key}=\n"
        if content.count(line) != 1:
            raise ValueError(f"Expected one empty {key} in the template")
        content = content.replace(line, f"{key}={secrets.token_hex(32)}\n")
    with open(
        root / ".env", "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)
    ) as file:
        file.write(content)


if __name__ == "__main__":
    try:
        initialize(Path(__file__).resolve().parents[2])
    except FileExistsError:
        raise SystemExit("Existing .env left unchanged.") from None
