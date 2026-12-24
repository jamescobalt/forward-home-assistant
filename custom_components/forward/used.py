"""What people at home changed themselves, for the controls Forward begins with."""

from __future__ import annotations

from datetime import datetime
from itertools import batched
import json
import logging
from typing import Any

from homeassistant.components.recorder import DOMAIN as RECORDER
from homeassistant.components.recorder.db_schema import (
    StateAttributes,
    States,
    StatesMeta,
)
from homeassistant.components.recorder.util import session_scope
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .doing import ACTIONS
from .exposure import exposed

_LOGGER = logging.getLogger(__name__)

# The most uses given, the latest.
MOST_USES = 4000
NOT_KNOWN = {"unavailable", "unknown", None}
# What says when it last ran, whatever its state.
RUNS = {"scene", "script", "button", "input_button"}
# Nothing a person switches: a list, and an alarm, which Forward never offers.
LEFT_OUT = {"todo", "alarm_control_panel"}
# On its way to what it was asked to be, which it says later in a mark of its own.
MOVING = {"opening", "closing", "locking", "unlocking"}
# Changed this soon after an automation or Forward changed it, it is still their doing.
STILL_THEIRS = 120


def _target(attributes: str | None) -> float | None:
    try:
        said = json.loads(attributes or "{}").get("temperature")
    except ValueError:
        return None
    return float(said) if isinstance(said, (int, float)) else None


def _read(
    hass: HomeAssistant, wanted: list[str], since: datetime, forward: bytes | None
) -> list[dict[str, Any]]:
    """Read every change nobody's automation made and Forward did not ask for."""
    with session_scope(hass=hass, read_only=True) as session:
        ids = dict(
            session.execute(
                select(StatesMeta.metadata_id, StatesMeta.entity_id).where(
                    StatesMeta.entity_id.in_(wanted)
                )
            ).all()
        )
        automations = select(StatesMeta.metadata_id).where(
            StatesMeta.entity_id.startswith("automation.", autoescape=True)
        )
        after = since.timestamp()
        # What an automation does carries the automation's own mark, one begun by the clock too.
        made = {
            mark
            for (mark,) in session.execute(
                select(States.context_id_bin).where(
                    States.metadata_id.in_(automations), States.last_updated_ts >= after
                )
            )
        }
        found = session.execute(
            select(
                States.metadata_id,
                States.state,
                States.last_updated_ts,
                States.context_id_bin,
                States.context_parent_id_bin,
                States.context_user_id_bin,
                States.attributes_id,
            )
            .where(States.metadata_id.in_(ids), States.last_updated_ts >= after)
            .order_by(States.last_updated_ts)
        )
        # Only a thermostat's are read: the rest may be long, and say nothing wanted here.
        rows = [row for row in found if row.state not in NOT_KNOWN]
        theirs = {
            row.attributes_id
            for row in rows
            if ids[row.metadata_id].startswith("climate.")
        }
        targets: dict[int, float | None] = {}
        for some in batched(theirs, 500, strict=False):
            for attributes_id, said in session.execute(
                select(
                    StateAttributes.attributes_id, StateAttributes.shared_attrs
                ).where(StateAttributes.attributes_id.in_(some))
            ):
                targets[attributes_id] = _target(said)
    return _uses(rows, ids, targets, made, forward)


def _uses(
    rows: list[Any],
    ids: dict[int, str],
    targets: dict[int, float | None],
    made: set[bytes | None],
    forward: bytes | None,
) -> list[dict[str, Any]]:
    """Tell what a person did from what was done for them. Each thing's rows are those it answered in."""
    before: dict[int, tuple[str, float | None]] = {}
    moved_by_hand: dict[int, bool] = {}
    last_theirs: dict[int, float] = {}
    uses: list[dict[str, Any]] = []
    ran = {
        row.context_id_bin
        for row in rows
        if ids[row.metadata_id].split(".")[0] in ("scene", "script")
    }
    for row in rows:
        thing = row.metadata_id
        domain = ids[thing].split(".")[0]
        target = targets.get(row.attributes_id) if domain == "climate" else None
        was = before.get(thing)
        before[thing] = (row.state, target)
        # Seen for the first time, or as it was: a thing back after it did not answer among them.
        if was is None or was == (row.state, target):
            continue
        by_hand = not (
            row.context_parent_id_bin
            or row.context_id_bin in made
            or (forward and row.context_user_id_bin == forward)
            # What a scene or a script changed is that scene or script being used.
            or (domain not in ("scene", "script") and row.context_id_bin in ran)
        )
        if was[0] in MOVING:
            by_hand = moved_by_hand.get(thing, by_hand)
        elif row.last_updated_ts - last_theirs.get(thing, 0) < STILL_THEIRS:
            by_hand = False
        if not by_hand:
            last_theirs[thing] = row.last_updated_ts
        if row.state in MOVING:
            moved_by_hand[thing] = by_hand
            continue
        if not by_hand or (domain == "script" and row.state != "on"):
            continue
        uses.append(
            {
                "id": ids[thing],
                "at": dt_util.utc_from_timestamp(row.last_updated_ts).isoformat(),
                "state": "run" if domain in RUNS else row.state,
                # Its mode changed with the target left as it was is not the target being set.
                **({"target": target} if target not in (None, was[1]) else {}),
            }
        )
    return uses[-MOST_USES:]


async def used(
    hass: HomeAssistant, since: datetime, forward_user: str
) -> list[dict[str, Any]] | None:
    """Every exposed thing somebody changed since then, by hand, by voice or at a wall switch.

    Nothing where Home Assistant stores no history, or stores it in a way this does not know.
    """
    if RECORDER not in hass.config.components:
        return None
    wanted = [
        state.entity_id
        for state in hass.states.async_all(tuple(ACTIONS.keys() - LEFT_OUT))
        if exposed(hass, state.entity_id)
    ]
    if not wanted:
        return []
    recorder = get_instance(hass)
    await recorder.async_block_till_done()
    try:
        return await recorder.async_add_executor_job(
            _read, hass, wanted, since, bytes.fromhex(forward_user)
        )
    except (SQLAlchemyError, HomeAssistantError, ValueError) as error:
        _LOGGER.warning("Forward could not read what was used at home: %s", error)
        return None
