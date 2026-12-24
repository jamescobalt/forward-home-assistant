"""What the rest of the integration shares."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

DOMAIN: Final = "forward"

# The account Forward acts as, by the name people see in Home Assistant.
ACCOUNT_NAME: Final = "Forward"

# What a config entry holds: the account's id, never its sign-in.
CONF_USER_ID: Final = "user_id"

# Only what is exposed to Assist is ever told or changed.
ASSISTANT: Final = "conversation"

DESCRIPTION: Final = json.loads(
    (Path(__file__).parent / "messages.json").read_text(encoding="utf-8")
)
VERSION: Final[int] = DESCRIPTION["version"]
READS_FROM: Final[int] = DESCRIPTION["reads_from"]


def cannot_talk(version: int, reads_from: int) -> str | None:
    """Say why the two sides cannot read each other, if they cannot.

    `too_old` is about Forward, `too_new` about this integration being the older.
    """
    if version < READS_FROM:
        return "too_old"
    if reads_from > VERSION:
        return "too_new"
    return None
