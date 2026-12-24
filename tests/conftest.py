"""A Home Assistant with the integration in it, and a stand-in for Forward that pairs and connects as the Hub does."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import json
from pathlib import Path
from typing import Any

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from jsonschema import Draft202012Validator
import pytest

from custom_components.forward.const import DOMAIN, READS_FROM, VERSION

DESCRIPTION = json.loads(
    (
        Path(__file__).parents[1] / "custom_components" / "forward" / "messages.json"
    ).read_text()
)


def fits(name: str, message: Any) -> Any:
    """Hold one message to the description both sides share."""
    Draft202012Validator(
        {"$defs": DESCRIPTION["$defs"], **DESCRIPTION["messages"][name]}
    ).validate(message)
    return message


@pytest.fixture(autouse=True)
def _custom(request: pytest.FixtureRequest) -> None:
    """Load the integration from this repository, once the recorder is there for a test that has one."""
    if "recorder_mock" in request.fixturenames:
        request.getfixturevalue("recorder_mock")
    request.getfixturevalue("enable_custom_integrations")


@pytest.fixture
def expected_lingering_timers() -> bool:
    """aiohttp leaves its heartbeat's timer when a connection is closed from this side."""
    return True


@pytest.fixture
async def ready(hass: HomeAssistant) -> HomeAssistant:
    """A Home Assistant that answers over HTTP and its WebSocket."""
    hass.config.location_name = "The Rowans"
    for each in ("homeassistant", "http", "auth", "websocket_api"):
        assert await async_setup_component(hass, each, {})
    return hass


class Forward:
    """Speaks what the Hub speaks."""

    def __init__(self, hass: HomeAssistant, web: Any, sockets: Any) -> None:
        self.hass = hass
        self.web = web
        self.sockets = sockets
        self.sign_in = ""
        self.window_open = True

    async def show_code(self) -> tuple[str, str]:
        """Add the integration as the User does, up to the code. Gives the code and the flow."""
        flow = await self.hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert flow["type"] is FlowResultType.FORM
        shown = await self.hass.config_entries.flow.async_configure(flow["flow_id"], {})
        assert shown["type"] is FlowResultType.SHOW_PROGRESS
        return shown["description_placeholders"]["code"], flow["flow_id"]

    async def pair(self, code: str, **changed: Any) -> tuple[int, dict[str, Any]]:
        asked = fits(
            "POST /api/forward/pair request",
            {"code": code, "version": VERSION, "reads_from": READS_FROM, **changed},
        )
        client = await self.web()
        answered = await client.post("/api/forward/pair", json=asked)
        body = await answered.json()
        fits(
            "POST /api/forward/pair answer" if answered.status == 200 else "refusal",
            body,
        )
        if answered.status == 200:
            self.sign_in = body["sign_in"]
            await self.hass.async_block_till_done(wait_background_tasks=True)
            if self.window_open:
                # The window takes the last step, as Home Assistant's own page does.
                for flow in self.hass.config_entries.flow.async_progress():
                    await self.hass.config_entries.flow.async_configure(flow["flow_id"])
        return answered.status, body

    async def access(self) -> str | None:
        """Trade the sign-in for an access token, or nothing once it has ended."""
        client = await self.web()
        answered = await client.post(
            "/auth/token",
            data={"grant_type": "refresh_token", "refresh_token": self.sign_in},
        )
        return (
            (await answered.json())["access_token"] if answered.status == 200 else None
        )

    async def connect(self) -> Any:
        token = await self.access()
        assert token
        return await self.sockets(self.hass, token)


@pytest.fixture
def forward(
    ready: HomeAssistant,
    hass_client_no_auth: Callable[[], Awaitable[Any]],
    hass_ws_client: Callable[..., Awaitable[Any]],
) -> Forward:
    """Stand in for Forward."""
    return Forward(ready, hass_client_no_auth, hass_ws_client)


@pytest.fixture
async def paired(forward: Forward) -> Forward:
    """Forward, paired."""
    code, _ = await forward.show_code()
    status, _ = await forward.pair(code)
    assert status == 200
    return forward
