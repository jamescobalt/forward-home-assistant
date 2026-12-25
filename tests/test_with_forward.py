"""The integration and Forward's own Hub together, each the real one. Run with FORWARD_REPO naming Forward's repository."""

import asyncio
from collections.abc import Callable
import json
import os
from pathlib import Path
from typing import Any

from homeassistant.components.config import automation as editor
from homeassistant.components.conversation import async_converse
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.config import async_hass_config_yaml
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.forward.const import DOMAIN

from .conftest import Forward
from .test_speech import with_a_voice

MINE = """# My own.
- id: '1700000000000'
  alias: Porch at night
  triggers: []
  actions: []
"""
REPO = os.environ.get("FORWARD_REPO")
pytestmark = pytest.mark.skipif(not REPO, reason="FORWARD_REPO is not set")


class Hub:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process

    async def told(self) -> Any:
        async with asyncio.timeout(20):
            return json.loads(await self.process.stdout.readline())

    async def ask(self, name: str, given: Any = None) -> Any:
        self.process.stdin.write(json.dumps([name, given or {}]).encode() + b"\n")
        return await self.told()

    async def until(self, holds: Callable[[dict], bool]) -> dict:
        async with asyncio.timeout(15):
            while not holds(now := (await self.ask("snapshot"))["gave"]):  # noqa: ASYNC110
                await asyncio.sleep(0.1)
        return now


async def becomes(hass: HomeAssistant, entity_id: str, state: str) -> None:
    async with asyncio.timeout(10):
        while (  # noqa: ASYNC110
            at := hass.states.get(entity_id)
        ) is None or at.state != state:
            await asyncio.sleep(0.1)


async def test_forward_connects_follows_and_leaves(
    forward: Forward, tmp_path: Path
) -> None:
    hass: HomeAssistant = forward.hass
    # Its configuration is a folder of the test's own, set up as a new Home Assistant is.
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text(
        "automation: !include automations.yaml\n"
    )
    (tmp_path / "automations.yaml").write_text(MINE)
    editor.async_setup(hass)
    assert await async_setup_component(
        hass, "automation", await async_hass_config_yaml(hass)
    )
    study = ar.async_get(hass).async_create("Study")
    for name in ("desk", "back"):
        entry = er.async_get(hass).async_get_or_create(
            "light", "test", name, suggested_object_id=name
        )
        er.async_get(hass).async_update_entity(entry.entity_id, area_id=study.id)
        hass.states.async_set(entry.entity_id, "on", {"friendly_name": name})
        async_expose_entity(hass, "conversation", entry.entity_id, name == "desk")
    flows = hass.config_entries.flow
    # Begun first: the harness's own server takes no address added once it has started, as Home Assistant itself does.
    flow = await flows.async_init(DOMAIN, context={"source": SOURCE_USER})
    server = (await forward.web()).server
    address = f"http://127.0.0.1:{server.port}"

    process = await asyncio.create_subprocess_exec(
        "node",
        "--import",
        "tsx",
        "packages/hub/home-assistant/with-the-integration.ts",
        cwd=Path(REPO),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    hub = Hub(process)
    try:
        assert await hub.told() == "ready"
        looked = await hub.ask("lookAtHome", {"address": address})
        assert looked["gave"]["state"] == "ready"
        shown = await flows.async_configure(flow["flow_id"], {})
        code = shown["description_placeholders"]["code"]
        wrong = await hub.ask("connectHome", {"address": address, "code": "2222-2222"})
        assert "not the code" in wrong["refused"]

        # Home Assistant's window takes its last step by itself, as its frontend does, a moment after the code is taken.
        async def window() -> None:
            while hass.config_entries.flow.async_progress():
                await asyncio.sleep(0.5)
                try:
                    now = await flows.async_configure(flow["flow_id"])
                except Exception:  # noqa: BLE001 - it is gone once it is done
                    return
                if now["type"] == "create_entry":
                    return

        taking = asyncio.create_task(window())
        assert "gave" in await hub.ask(
            "connectHome", {"address": address, "code": code}
        )
        now = await hub.until(lambda now: now["state"] == "connected")
        await taking
        assert now["home"]["name"] == "The Rowans"
        assert now["exposed"] == 1
        assert [each["name"] for each in now["rooms"]] == ["Study"]

        async_expose_entity(hass, "conversation", "light.back", True)
        await hub.until(lambda now: now["exposed"] == 2)

        # Today's Tasks are a list there, ticked in the one and finished in the other.
        area = await hub.ask("createArea", {"name": "Garden"})
        await hub.ask(
            "captureTask",
            {
                "title": "Water the plants",
                "belongsTo": {"kind": "area", "id": area["gave"]["id"]},
                "status": "today",
            },
        )
        await hub.ask("setHomeShown", {"what": "today", "on": True})
        await becomes(hass, "todo.forward_today", "1")
        tick = {
            "entity_id": "todo.forward_today",
            "item": "Water the plants",
            "status": "completed",
        }
        await hass.services.async_call("todo", "update_item", tick, blocking=True)
        await becomes(hass, "todo.forward_today", "0")
        assert hass.states.get("sensor.forward_tasks_left").state == "0"
        with pytest.raises(ServiceValidationError, match="no Routine called Party"):
            await hass.services.async_call(
                "forward", "start_routine", {"name": "Party"}, blocking=True
            )

        # The Coach writes an automation through Home Assistant's own editor, once the User said yes, and Undo takes it out.
        async def coach(**given: Any) -> None:
            line = json.dumps(["home_automation", given])
            assert "gave" in await hub.ask("sayToCoach", {"text": line})

        stored = tmp_path / "automations.yaml"
        await coach(
            do="add",
            name="Desk at sunset",
            starts=[{"sun": "sets"}],
            then=[{"do": "off", "things": ["light.desk"]}, {"tell": "It's dark."}],
        )
        assert "Desk at sunset" not in stored.read_text()
        assert "is saved in Home Assistant" in (await hub.ask("yes"))["gave"]
        assert hass.states.get("automation.desk_at_sunset").state == "on"
        assert "Porch at night" in stored.read_text()
        listed = (await hub.ask("homeAutomations"))["gave"]["automations"]
        assert [(each["name"], each["made"]) for each in listed] == [
            ("Desk at sunset", True),
            ("Porch at night", False),
        ]
        assert "taken out" in (await hub.ask("undo"))["gave"]
        assert "Desk at sunset" not in stored.read_text()
        assert "Porch at night" in stored.read_text()
        await hass.async_block_till_done()
        assert hass.states.get("automation.desk_at_sunset") is None

        # A Routine says something on a voice device there.
        hall = er.async_get(hass).async_get_or_create(
            "assist_satellite", "test", "hall", suggested_object_id="hall"
        )
        hass.states.async_set(
            hall.entity_id, "idle", {"friendly_name": "Hall voice device"}
        )
        async_expose_entity(hass, "conversation", "assist_satellite.hall", True)
        announced = async_mock_service(hass, "assist_satellite", "announce")
        await hub.until(lambda now: now["exposed"] == 3)
        step = {
            "name": "home-say",
            "home": "",
            "words": "Dinner is ready.",
            "speaker": "assist_satellite.hall",
        }
        routine = await hub.ask(
            "addRoutine",
            {
                "name": "Dinner",
                "areaId": area["gave"]["id"],
                "steps": [{"kind": "action", "action": step}],
            },
        )
        hass.config.components.add("tts")
        with with_a_voice():
            await hub.ask("startRoutine", {"routineId": routine["gave"]["id"]})
            async with asyncio.timeout(10):
                while not announced:  # noqa: ASYNC110
                    await asyncio.sleep(0.05)
        assert "Dinner is ready." in announced[0].data["media_id"]

        # What is said on that voice device is answered by the Hub, and starts something there.
        said = await async_converse(
            hass,
            "Start a Focus Session",
            None,
            Context(),
            "en",
            "conversation.forward_coach",
            satellite_id="assist_satellite.hall",
        )
        assert said.response.speech["plain"]["speech"] == "Started a Focus Session."

        assert "gave" in await hub.ask("disconnectHome")
        await hass.async_block_till_done()
        assert hass.config_entries.async_entries(DOMAIN) == []
        users = await hass.auth.async_get_users()
        assert not [user for user in users if user.name == "Forward"]
        assert (await hub.ask("snapshot"))["gave"]["state"] == "not-connected"

        # Added again, and then removed there: Forward says so.
        flow = await flows.async_init(DOMAIN, context={"source": SOURCE_USER})
        shown = await flows.async_configure(flow["flow_id"], {})
        code = shown["description_placeholders"]["code"]
        taking = asyncio.create_task(window())
        await hub.ask("connectHome", {"address": address, "code": code})
        await hub.until(lambda now: now["state"] == "connected")
        await taking
        [entry] = hass.config_entries.async_entries(DOMAIN)
        await hass.config_entries.async_remove(entry.entry_id)
        ended = await hub.until(lambda now: now["state"] == "needs-attention")
        assert "removed from Home Assistant" in ended["detail"]
    finally:
        process.stdin.close()
        async with asyncio.timeout(20):
            await process.wait()
