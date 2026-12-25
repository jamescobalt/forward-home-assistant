"""The home as Forward is told it: what is exposed to Assist, and nothing else."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.homeassistant.exposed_entities import (
    async_listen_entity_updates,
)
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    EVENT_STATE_CHANGED,
    STATE_HOME,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import ASSISTANT
from .exposure import exposed

WHERE_PEOPLE_ARE = {"device_tracker", "person", "zone"}


@callback
def told(hass: HomeAssistant, state: State) -> dict[str, Any] | None:
    """One entity as Forward is told it, or nothing when it is not exposed."""
    # Where people are is never told of anyone but the User, and theirs only as `you`.
    if state.domain in WHERE_PEOPLE_ARE:
        return None
    if not exposed(hass, state.entity_id):
        return None
    entry = er.async_get(hass).async_get(state.entity_id)
    area = entry.area_id if entry else None
    device = (
        dr.async_get(hass).async_get(entry.device_id)
        if entry and entry.device_id
        else None
    )
    if area is None and device:
        area = device.area_id
    kind = state.attributes.get(ATTR_DEVICE_CLASS)
    press = pressed(state)
    return {
        "id": state.entity_id,
        "name": state.name,
        "domain": state.domain,
        "state": state.state,
        "at": state.last_changed.isoformat(),
        **({"kind": str(kind)} if kind else {}),
        **({"area": area} if area else {}),
        **(
            {
                "device": {
                    "id": device.id,
                    "name": device.name_by_user or device.name or state.name,
                }
            }
            if device
            else {}
        ),
        **({"press": press} if press else {}),
        **({"climate": thermostat(state)} if state.domain == "climate" else {}),
    }


def thermostat(state: State) -> dict[str, Any]:
    """What a thermostat reads and is set to, and what it can be set to."""
    said = state.attributes
    return {
        name: said[attribute]
        for name, attribute in (
            ("now", "current_temperature"),
            ("target", "temperature"),
            ("low", "target_temp_low"),
            ("high", "target_temp_high"),
            ("least", "min_temp"),
            ("most", "max_temp"),
            ("step", "target_temp_step"),
            ("modes", "hvac_modes"),
        )
        if said.get(attribute) is not None
    }


def pressed(state: State) -> str | None:
    """Which press a remote, button or doorbell last had, as "double"."""
    if not state.entity_id.startswith("event."):
        return None
    press = state.attributes.get("event_type")
    return str(press) if press else None


@callback
def entities(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """Every exposed entity, by its id."""
    return {
        each["id"]: each
        for state in hass.states.async_all()
        if (each := told(hass, state)) is not None
    }


@callback
def areas(hass: HomeAssistant) -> list[dict[str, str]]:
    """The home's areas, which are Forward's rooms."""
    return [
        {"id": area.id, "name": area.name}
        for area in ar.async_get(hass).async_list_areas()
    ]


@callback
def people(hass: HomeAssistant) -> list[dict[str, str]]:
    """Who lives here, by name alone, so the User can say which is them."""
    return [
        {"id": state.entity_id, "name": state.name}
        for state in hass.states.async_all("person")
    ]


@callback
def said_at_home(hass: HomeAssistant) -> list[str]:
    """Every state of a person that is at home: home itself, and each room no zone is named as."""
    zones = {each.name.casefold() for each in hass.states.async_all("zone")}
    rooms = {
        said
        for area in ar.async_get(hass).async_list_areas()
        for said in (area.name, area.id)
        if said.casefold() not in zones
    }
    return [STATE_HOME, *sorted(rooms - {STATE_HOME})]


@callback
def at_home(hass: HomeAssistant, said: str) -> bool | None:
    """Whether what a person's state says is at home, or nothing where it does not say."""
    if said in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return None
    if said == STATE_HOME:
        return True
    # A person's state is also the name of a zone they are in, and a zone may be
    # called what a room is: that is somewhere else.
    folded = said.casefold()
    if folded in {each.name.casefold() for each in hass.states.async_all("zone")}:
        return False
    return any(
        folded in (area.name.casefold(), area.id.casefold())
        for area in ar.async_get(hass).async_list_areas()
    )


@callback
def you(hass: HomeAssistant, person: str) -> dict[str, Any]:
    """The User's own presence: home or not, and the room where a tracker of theirs gives one.

    Home Assistant has no one way to say a room. Trackers that know it say it as
    their state or as an attribute, by an area's name or id, so each is looked at.
    """
    state = hass.states.get(person)
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return {"home": None}
    rooms = {
        words.casefold(): area.id
        for area in ar.async_get(hass).async_list_areas()
        for words in (area.name, area.id)
    }
    trackers = [
        each
        for entity_id in state.attributes.get("device_trackers") or ()
        if (each := hass.states.get(entity_id)) is not None
    ]
    room = next(
        (
            rooms[said.casefold()]
            for each in (state, *trackers)
            for said in (
                each.state,
                *(each.attributes.get(name) for name in ("area_id", "area", "room")),
            )
            if isinstance(said, str) and said.casefold() in rooms
        ),
        None,
    )
    home = at_home(hass, state.state)
    return {
        "home": home,
        "at": state.last_changed.isoformat(),
        **({"area": room} if home and room else {}),
    }


@callback
def follow(
    hass: HomeAssistant,
    tell: Callable[[dict[str, Any]], None],
    person: str | None = None,
) -> Callable[[], None]:
    """Tell the whole home, then each change to it. Gives what stops it."""
    known = entities(hass)
    known_areas = areas(hass)
    known_people = people(hass)
    known_you = you(hass, person) if person else None
    tell(
        {
            "whole": True,
            "entities": list(known.values()),
            "areas": known_areas,
            "people": known_people,
            **({"you": known_you} if known_you else {}),
        }
    )

    @callback
    def state_changed(event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        new = event.data["new_state"]
        if person and (
            entity_id == person
            or (
                (theirs := hass.states.get(person))
                and entity_id in (theirs.attributes.get("device_trackers") or ())
            )
        ):
            where_you_are()
        if entity_id.startswith("person."):
            look_again()
            return
        now = told(hass, new) if new is not None else None
        if now == known.get(entity_id):
            return
        if now is None:
            del known[entity_id]
            tell({"entities": [], "gone": [entity_id]})
            return
        known[entity_id] = now
        tell({"entities": [now]})

    @callback
    def where_you_are() -> None:
        nonlocal known_you
        now = you(hass, person) if person else None
        # From one place away to another is still away, since they went out.
        if now and any(
            now.get(each) != (known_you or {}).get(each) for each in ("home", "area")
        ):
            known_you = now
            tell({"entities": [], "you": now})

    @callback
    def look_again(_event: Event[Any] | None = None) -> None:
        """What is exposed, called or where it is may have changed anywhere: say what differs."""
        nonlocal known_areas, known_people
        now, now_areas, now_people = entities(hass), areas(hass), people(hass)
        changed = [each for key, each in now.items() if known.get(key) != each]
        gone = [key for key in known if key not in now]
        said: dict[str, Any] = {"entities": changed}
        if gone:
            said["gone"] = gone
        if now_areas != known_areas:
            said["areas"] = known_areas = now_areas
        if now_people != known_people:
            said["people"] = known_people = now_people
        known.clear()
        known.update(now)
        if len(said) > 1 or changed:
            tell(said)

    stops = [
        hass.bus.async_listen(EVENT_STATE_CHANGED, state_changed),
        async_listen_entity_updates(hass, ASSISTANT, look_again),
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, look_again),
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, look_again),
        hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, look_again),
    ]

    @callback
    def stop() -> None:
        for each in stops:
            each()

    return stop
