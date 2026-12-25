"""What happened at home while Forward was not listening, as far back as Home Assistant stores it."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.recorder import DOMAIN as RECORDER
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.recorder import get_instance

from .exposure import exposed
from .home import WHERE_PEOPLE_ARE, at_home, pressed

# The most changes given of one thing, the latest: a sensor may change every second.
MOST_CHANGES = 5000


def _changes(states: list[State]) -> list[State]:
    """Leave out what changed nothing but a detail."""
    kept: list[State] = []
    for state in states:
        if not kept or kept[-1].state != state.state:
            kept.append(state)
    return kept


async def past(
    hass: HomeAssistant, asked: list[str], since: datetime, person: str | None
) -> dict[str, Any] | None:
    """Every change of what is asked since then, each thing's state at the start first.

    Only what is exposed, and of people only the one Forward said is the User, as
    home or not. Nothing where Home Assistant keeps no history.
    """
    if RECORDER not in hass.config.components:
        return None
    things = [
        each
        for each in asked
        if each.split(".")[0] not in WHERE_PEOPLE_ARE and exposed(hass, each)
    ]
    wanted = [*things, *([person] if person else [])]
    recorder = get_instance(hass)
    # What changed in the last seconds is still on its way to being stored.
    await recorder.async_block_till_done()
    found: dict[str, list[Any]] = (
        await recorder.async_add_executor_job(
            lambda: get_significant_states(
                hass, since, None, wanted, significant_changes_only=False
            )
        )
        if wanted
        else {}
    )

    def at(state: State) -> str:
        return max(state.last_changed, since).isoformat()

    you: list[dict[str, Any]] = []
    for state in _changes(found.get(person, [])) if person else []:
        home = at_home(hass, state.state)
        if not you or you[-1]["home"] != home:
            you.append({"at": at(state), "home": home})
    changed = {each: _changes(found.get(each, [])) for each in things}
    cut = [each for each, states in changed.items() if len(states) > MOST_CHANGES]
    return {
        "entities": {
            each: [
                {
                    "at": at(state),
                    "state": state.state,
                    **({"press": press} if (press := pressed(state)) else {}),
                }
                for state in states[-MOST_CHANGES:]
            ]
            for each, states in changed.items()
        },
        **({"you": you} if person else {}),
        **({"cut": cut} if cut else {}),
    }
