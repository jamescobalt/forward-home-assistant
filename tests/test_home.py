"""What Forward is told of the home, and that it is told nothing else."""

from typing import Any

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.forward.const import DOMAIN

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
    return fits("forward/home/subscribe event", (await socket.receive_json())["event"])


async def test_hello_says_which_home_and_refuses_a_version_it_cannot_read(
    furnished: Forward,
) -> None:
    socket = await furnished.connect()
    answer = await ask(socket, "forward/hello", version=1, reads_from=1)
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
        ("forward/hello", {"version": 1, "reads_from": 1}),
        ("forward/home/subscribe", {}),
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
