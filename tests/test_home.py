"""What Forward is told of the home, and that it is told nothing else."""

from datetime import timedelta
from typing import Any

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.forward import home
from custom_components.forward.const import DOMAIN, READS_FROM, VERSION

from .conftest import Forward, fits


def a_thing(
    hass: HomeAssistant,
    entity_id: str,
    name: str,
    *,
    exposed: bool,
    area: str | None = None,
    **more: Any,
) -> None:
    domain, object_id = entity_id.split(".")
    entry = er.async_get(hass).async_get_or_create(
        domain, "test", object_id, suggested_object_id=object_id
    )
    assert entry.entity_id == entity_id
    if area:
        er.async_get(hass).async_update_entity(entity_id, area_id=area)
    async_expose_entity(hass, "conversation", entity_id, exposed)
    hass.states.async_set(entity_id, "on", {"friendly_name": name, **more})


@pytest.fixture
async def furnished(paired: Forward) -> Forward:
    hass = paired.hass
    study = ar.async_get(hass).async_create("Study")
    a_thing(hass, "light.desk", "Desk lamp", exposed=True, area=study.id)
    a_thing(hass, "lock.back", "Back door", exposed=False)
    hass.states.async_set("person.robin", "home", {"friendly_name": "Robin"})
    await hass.async_block_till_done()
    return paired


async def ask(socket: Any, kind: str, **more: Any) -> dict[str, Any]:
    await socket.send_json_auto_id({"type": kind, **more})
    return await socket.receive_json()


async def told(socket: Any) -> dict[str, Any]:
    """What was told, less since when each thing is as it is, which is held here."""
    said = fits("forward/home/subscribe event", (await socket.receive_json())["event"])
    for each in (*said["entities"], *([said["you"]] if "you" in said else [])):
        at = each.pop("at", None)
        assert at is None or dt_util.parse_datetime(at) <= dt_util.utcnow()
        assert at is not None or each.get("home", False) is None
    return said


async def test_hello_says_which_home_and_refuses_a_version_it_cannot_read(
    furnished: Forward,
) -> None:
    socket = await furnished.connect()
    answer = await ask(socket, "forward/hello", version=VERSION, reads_from=READS_FROM)
    assert (
        fits("forward/hello answer", answer["result"])["home"]["name"] == "The Rowans"
    )
    refused = await ask(socket, "forward/hello", version=9, reads_from=9)
    assert refused["error"]["code"] == "too_new"


async def test_only_what_is_exposed_is_ever_told(furnished: Forward) -> None:
    hass = furnished.hass
    socket = await furnished.connect()
    assert (await ask(socket, "forward/home/subscribe"))["success"]
    first = await told(socket)
    assert first["whole"] is True
    [desk] = first["entities"]
    [study] = first["areas"]
    assert desk == {
        "id": "light.desk",
        "name": "Desk lamp",
        "domain": "light",
        "state": "on",
        "area": study["id"],
    }
    assert first["people"] == [{"id": "person.robin", "name": "Robin"}]

    # A change to what is not exposed says nothing: the next thing told is the lamp's.
    hass.states.async_set("lock.back", "unlocked", {"friendly_name": "Back door"})
    hass.states.async_set("light.desk", "off", {"friendly_name": "Desk lamp"})
    assert await told(socket) == {"entities": [{**desk, "state": "off"}]}
    # Where someone is, is no change to who lives here, and is not told.
    hass.states.async_set("person.robin", "not_home", {"friendly_name": "Robin"})

    async_expose_entity(hass, "conversation", "lock.back", True)
    now = await told(socket)
    assert [each["name"] for each in now["entities"]] == ["Back door"]
    async_expose_entity(hass, "conversation", "light.desk", False)
    assert await told(socket) == {"entities": [], "gone": ["light.desk"]}
    ar.async_get(hass).async_update(study["id"], name="Library")
    assert (await told(socket))["areas"] == [{"id": study["id"], "name": "Library"}]


async def test_another_administrator_is_not_answered(
    furnished: Forward, hass_ws_client: Any
) -> None:
    socket = await hass_ws_client(furnished.hass)
    for kind, more in (
        ("forward/hello", {"version": VERSION, "reads_from": READS_FROM}),
        ("forward/home/subscribe", {}),
        ("forward/do", {"entities": ["light.desk"], "action": "turn_on"}),
        ("forward/leave", {}),
    ):
        assert (await ask(socket, kind, **more))["error"]["code"] == "unauthorized"
    assert furnished.hass.config_entries.async_entries(DOMAIN)


async def test_disconnecting_takes_the_integration_and_its_account_out(
    furnished: Forward,
) -> None:
    socket = await furnished.connect()
    await socket.send_json_auto_id({"type": "forward/leave"})
    await socket.receive()
    assert socket.closed
    await socket.close()
    await furnished.hass.async_block_till_done()
    assert furnished.hass.config_entries.async_entries(DOMAIN) == []
    assert "Forward" not in [
        user.name for user in await furnished.hass.auth.async_get_users()
    ]
    assert await furnished.access() is None


async def test_only_the_users_own_presence_is_told(furnished: Forward) -> None:
    hass = furnished.hass
    study = ar.async_get(hass).async_get_area_by_name("Study")
    assert study
    hass.states.async_set("person.ash", "home", {"friendly_name": "Ash"})
    hass.states.async_set(
        "person.robin",
        "home",
        {"friendly_name": "Robin", "device_trackers": ["device_tracker.watch"]},
    )
    socket = await furnished.connect()
    assert (await ask(socket, "forward/home/subscribe", person="person.robin"))[
        "success"
    ]
    assert (await told(socket))["you"] == {"home": True}
    # Someone else leaving says nothing: the next thing told is the User's own.
    hass.states.async_set("person.ash", "not_home", {"friendly_name": "Ash"})
    hass.states.async_set("device_tracker.watch", "home", {"area": "study"})
    assert await told(socket) == {
        "entities": [],
        "you": {"home": True, "area": study.id},
    }
    hass.states.async_set("person.robin", "not_home", {"friendly_name": "Robin"})
    assert await told(socket) == {"entities": [], "you": {"home": False}}
    # A zone called what a room is, is somewhere else.
    hass.states.async_set("zone.work", "0", {"friendly_name": "Study"})
    hass.states.async_set("person.robin", "Study", {"friendly_name": "Robin"})
    hass.states.async_set("light.desk", "off", {"friendly_name": "Desk lamp"})
    # Nor is anyone told of by being exposed to Assist.
    async_expose_entity(hass, "conversation", "person.ash", True)
    [lamp] = (await told(socket))["entities"]
    assert lamp["id"] == "light.desk"
    fresh = await furnished.connect()
    assert (await ask(fresh, "forward/home/subscribe"))["success"]
    assert [each["id"] for each in (await told(fresh))["entities"]] == ["light.desk"]


async def test_a_thing_is_done_as_forward_and_only_with_what_is_exposed(
    furnished: Forward,
) -> None:
    hass = furnished.hass
    lights = async_mock_service(hass, "light", "turn_on")
    locks = async_mock_service(hass, "lock", "unlock")
    socket = await furnished.connect()

    async def do(entities: list[str], action: str, **how: Any) -> dict[str, Any]:
        await socket.send_json_auto_id(
            {"type": "forward/do", "entities": entities, "action": action, "how": how}
        )
        return await socket.receive_json()

    assert (await do(["light.desk"], "turn_on", brightness_pct=40))["success"]
    [call] = lights
    assert call.data == {"entity_id": ["light.desk"], "brightness_pct": 40}
    user = await hass.auth.async_get_user(call.context.user_id)
    assert user and user.name == "Forward"

    # Not exposed, and not there at all, are answered alike, and one among several stops them all.
    for entities, action in (
        (["lock.back"], "unlock"),
        (["lock.none"], "unlock"),
        (["light.desk", "light.none"], "turn_on"),
    ):
        assert (await do(entities, action))["error"]["code"] == "not_there"
    assert locks == []
    async_expose_entity(hass, "conversation", "lock.back", True)
    assert (await do(["lock.back"], "unlock"))["success"]
    assert len(locks) == 1

    # A line on one of their lists is the one thing done that is words.
    lists = async_mock_service(hass, "todo", "add_item")
    a_thing(hass, "todo.shopping", "Shopping list", exposed=True)
    assert (await do(["todo.shopping"], "add_item", item="Milk"))["success"]
    assert lists[0].data == {"entity_id": ["todo.shopping"], "item": "Milk"}

    # One that is not answering is refused, where Home Assistant would pass over it and say all was done.
    hass.states.async_set("lock.back", "unavailable", {"friendly_name": "Back door"})
    assert (await do(["lock.back"], "unlock"))["error"]["code"] == "unavailable"
    assert len(locks) == 1
    hass.states.async_set("lock.back", "locked", {"friendly_name": "Back door"})

    # Nothing that is not on the list, and nothing said about how that is not either.
    for entities, action, how in (
        (["light.desk"], "reload", {}),
        (["light.desk"], "turn_on", {"flash": "long"}),
        (["light.desk", "lock.back"], "turn_on", {}),
    ):
        refused = await do(entities, action, **how)
        assert refused["error"]["code"] == "cannot_do"
    assert len(lights) == 1

    async_mock_service(
        hass, "light", "turn_on", raise_exception=HomeAssistantError("Bulb not found")
    )
    failed = await do(["light.desk"], "turn_on")
    assert failed["error"] == {"code": "failed", "message": "Bulb not found"}


async def test_what_happened_while_forward_was_away_is_given_of_what_is_exposed(
    recorder_mock: Any, furnished: Forward, freezer: Any
) -> None:
    hass = furnished.hass
    a_thing(hass, "event.remote", "Remote", exposed=True)
    await async_wait_recording_done(hass)
    begun = dt_util.utcnow()

    def later(minutes: int) -> None:
        freezer.move_to(begun + timedelta(minutes=minutes))

    later(1)
    since = dt_util.utcnow().isoformat()
    later(2)
    hass.states.async_set("light.desk", "off", {"friendly_name": "Desk lamp"})
    hass.states.async_set("lock.back", "unlocked", {"friendly_name": "Back door"})
    hass.states.async_set("person.robin", "not_home", {"friendly_name": "Robin"})
    later(3)
    # Another detail of it is no change of what it is.
    hass.states.async_set("light.desk", "off", {"friendly_name": "Desk", "x": 1})
    hass.states.async_set("event.remote", "2027-03-01T12:00:00", {"event_type": "two"})
    hass.states.async_set("person.robin", "Study", {"friendly_name": "Robin"})
    socket = await furnished.connect()

    async def past(entities: list[str], **more: Any) -> dict[str, Any]:
        answer = await ask(
            socket, "forward/home/history", entities=entities, since=since, **more
        )
        return fits("forward/home/history answer", answer["result"])

    asked = ["light.desk", "lock.back", "event.remote", "person.robin"]
    said = await past(asked, person="person.robin")
    assert set(said["entities"]) == {"light.desk", "event.remote"}
    lamp = said["entities"]["light.desk"]
    assert [each["state"] for each in lamp] == ["on", "off"]
    assert dt_util.parse_datetime(lamp[1]["at"]) == begun + timedelta(minutes=2)
    assert said["entities"]["event.remote"][-1]["press"] == "two"
    assert [each["home"] for each in said["you"]] == [True, False, True]
    # Without a person, nobody's coming and going is given.
    assert "you" not in await past(asked)


async def test_with_no_history_stored_that_is_said(furnished: Forward) -> None:
    socket = await furnished.connect()
    answer = await ask(
        socket,
        "forward/home/history",
        entities=["light.desk"],
        since="2027-03-01T12:00:00+00:00",
    )
    assert answer["error"]["code"] == "no_history"


async def test_a_thing_says_which_device_it_is_part_of(
    furnished: Forward, hass: HomeAssistant
) -> None:
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    lock = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "lock")}, name="Yale 1"
    )
    dr.async_get(hass).async_update_device(lock.id, name_by_user="Back door lock")
    a_thing(hass, "sensor.lock_battery", "Battery", exposed=True)
    er.async_get(hass).async_update_entity("sensor.lock_battery", device_id=lock.id)
    of = home.entities(hass)
    said = {"id": lock.id, "name": "Back door lock"}
    assert of["sensor.lock_battery"]["device"] == said
    assert "device" not in of["light.desk"]
