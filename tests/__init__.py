"""The integration's tests."""

import importlib.util
import sys
from unittest.mock import MagicMock


def _stand_in(*packages: str) -> None:
    """Stand in for what Home Assistant's own assistant understands sentences with, where it is not installed.

    Only its import is needed: no test here has that assistant understand anything.
    """
    for name in packages:
        if (
            name not in sys.modules
            and importlib.util.find_spec(name.split(".")[0]) is None
        ):
            sys.modules[name] = MagicMock(name=name)


_stand_in(
    *(
        f"hassil.{each}"
        for each in (
            "expression",
            "intents",
            "recognize",
            "string_matcher",
            "util",
            "parse_expression",
            "parser",
        )
    ),
    "hassil",
    "home_assistant_intents",
    "gazetteer_matcher",
)
