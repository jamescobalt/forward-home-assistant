"""What Forward asks over the WebSocket it opened, as the account named Forward alone."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from . import doing, home, pairing
from .const import CONF_USER_ID, DOMAIN, READS_FROM, VERSION, cannot_talk

# The most things one command may name.
MOST_AT_ONCE = 50


@callback
def register(hass: HomeAssistant) -> None:
    """Answer Forward's commands."""
    for command in (hello, subscribe, do, leave):
        websocket_api.async_register_command(hass, command)


def _entry(hass: HomeAssistant) -> ConfigEntry | None:
    return next(iter(hass.config_entries.async_loaded_entries(DOMAIN)), None)


def forward_only(command: Callable[..., None]) -> Callable[..., None]:
    """Answer only the account this integration made, whoever else is an administrator."""

    @wraps(command)
    def checked(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        entry = _entry(hass)
        if entry is None or connection.user.id != entry.data[CONF_USER_ID]:
            connection.send_error(
                msg["id"], websocket_api.ERR_UNAUTHORIZED, "Only Forward may ask this."
            )
            return
        command(hass, connection, msg)

    return checked


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/hello",
        vol.Required("version"): int,
        vol.Required("reads_from"): int,
    }
)
@forward_only
@websocket_api.async_response
async def hello(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Say which home this is, once both sides can read each other."""
    if why := cannot_talk(msg["version"], msg["reads_from"]):
        connection.send_error(
            msg["id"], why, "Forward and its integration differ too much."
        )
        return
    connection.send_result(
        msg["id"],
        {
            "version": VERSION,
            "reads_from": READS_FROM,
            "home": await pairing.home(hass),
            **pairing.outside(hass),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/home/subscribe",
        vol.Optional("person"): cv.entity_domain("person"),
    }
)
@forward_only
@callback
def subscribe(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Tell the home as it is, then as it changes."""
    connection.send_result(msg["id"])
    connection.subscriptions[msg["id"]] = home.follow(
        hass,
        lambda said: connection.send_event(msg["id"], said),
        msg.get("person"),
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/do",
        vol.Required("entities"): vol.All(
            [cv.entity_id], vol.Length(min=1, max=MOST_AT_ONCE)
        ),
        vol.Required("action"): str,
        vol.Optional("how", default=dict): {str: vol.Any(str, int, float)},
    }
)
@forward_only
@websocket_api.async_response
async def do(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Have the home do one thing, as the account named Forward."""
    try:
        await doing.do(
            hass, connection.context(msg), msg["entities"], msg["action"], msg["how"]
        )
    except doing.Refused as refused:
        connection.send_error(msg["id"], refused.code, refused.words)
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "forward/leave"})
@forward_only
@callback
def leave(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Take the integration out, and its account with it."""
    # The account's going closes this connection, which is what tells Forward it is done.
    if entry := _entry(hass):
        hass.async_create_task(hass.config_entries.async_remove(entry.entry_id))
