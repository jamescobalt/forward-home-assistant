"""What Forward asks over the WebSocket it opened, as the account named Forward alone."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util
import voluptuous as vol

from . import doing, home, lists, moments, pairing, past, speech, still, used
from .const import CONF_USER_ID, DOMAIN, READS_FROM, VERSION, cannot_talk
from .sensor import UNDER_WAY
from .shown import Turn

# The most things one command may name.
MOST_AT_ONCE = 50
# The most things whose past may be asked for at once.
MOST_ASKED = 500


@callback
def register(hass: HomeAssistant) -> None:
    """Answer Forward's commands."""
    for command in (
        hello,
        subscribe,
        history,
        home_used,
        do,
        say,
        camera_still,
        list_read,
        list_add,
        list_change,
        moment_start,
        moment_back,
        shown,
        asks,
        answer,
        leave,
    ):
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
            "now": dt_util.utcnow().isoformat(),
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
        vol.Required("type"): "forward/home/history",
        vol.Required("entities"): vol.All([cv.entity_id], vol.Length(max=MOST_ASKED)),
        vol.Required("since"): cv.datetime,
        vol.Optional("person"): cv.entity_domain("person"),
    }
)
@forward_only
@websocket_api.async_response
async def history(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Say what a few things did while Forward was not listening."""
    said = await past.past(
        hass,
        msg["entities"],
        dt_util.as_utc(msg["since"]),
        msg.get("person"),
    )
    if said is None:
        connection.send_error(msg["id"], "no_history", "")
        return
    connection.send_result(msg["id"], said)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/home/used",
        vol.Required("since"): cv.datetime,
    }
)
@forward_only
@websocket_api.async_response
async def home_used(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Say what people at home changed themselves."""
    uses = await used.used(hass, dt_util.as_utc(msg["since"]), connection.user.id)
    if uses is None:
        connection.send_error(msg["id"], "no_history", "")
        return
    connection.send_result(msg["id"], {"uses": uses})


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


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/say",
        vol.Required("speaker"): cv.entity_id,
        vol.Required("words"): vol.All(str, vol.Length(min=1, max=speech.LONGEST)),
    }
)
@forward_only
@websocket_api.async_response
async def say(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Say words on a speaker or a voice device, in Home Assistant's own voice."""
    try:
        await speech.say(hass, connection.context(msg), msg["speaker"], msg["words"])
    except doing.Refused as refused:
        connection.send_error(msg["id"], refused.code, refused.words)
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/list",
        vol.Required("list"): cv.entity_id,
    }
)
@forward_only
@websocket_api.async_response
async def list_read(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Give the items of a to-do list."""
    try:
        answer = await lists.read(hass, connection.context(msg), msg["list"])
    except doing.Refused as refused:
        connection.send_error(msg["id"], refused.code, refused.words)
        return
    connection.send_result(msg["id"], answer)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/list/add",
        vol.Required("list"): cv.entity_id,
        vol.Required("title"): vol.All(str, vol.Length(min=1, max=255)),
    }
)
@forward_only
@websocket_api.async_response
async def list_add(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Add an item to a to-do list."""
    try:
        answer = await lists.add(
            hass, connection.context(msg), msg["list"], msg["title"]
        )
    except doing.Refused as refused:
        connection.send_error(msg["id"], refused.code, refused.words)
        return
    connection.send_result(msg["id"], answer)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/list/change",
        vol.Required("list"): cv.entity_id,
        vol.Required("item"): str,
        vol.Optional("title"): vol.All(str, vol.Length(min=1, max=255)),
        vol.Optional("done"): bool,
    }
)
@forward_only
@websocket_api.async_response
async def list_change(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Rename an item, tick it off, or untick it."""
    try:
        answer = await lists.change(
            hass,
            connection.context(msg),
            msg["list"],
            msg["item"],
            msg.get("title"),
            msg.get("done"),
        )
    except doing.Refused as refused:
        connection.send_error(msg["id"], refused.code, refused.words)
        return
    connection.send_result(msg["id"], answer)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/still",
        vol.Required("camera"): cv.entity_id,
    }
)
@forward_only
@websocket_api.async_response
async def camera_still(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Give what a camera sees now."""
    try:
        picture = await still.still(hass, msg["camera"])
    except doing.Refused as refused:
        connection.send_error(msg["id"], refused.code, refused.words)
        return
    connection.send_result(msg["id"], picture)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/moment/start",
        vol.Required("moment"): str,
        vol.Required("entity"): cv.entity_id,
        vol.Required("action"): str,
        vol.Optional("how", default=dict): {str: vol.Any(str, int, float)},
    }
)
@forward_only
@websocket_api.async_response
async def moment_start(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Do one thing as a moment of Forward's starts, and say what it changed."""
    try:
        kept, problem = await moments.start(
            hass,
            connection.context(msg),
            msg["moment"],
            msg["entity"],
            msg["action"],
            msg["how"],
        )
    except doing.Refused as refused:
        connection.send_error(msg["id"], refused.code, refused.words)
        return
    connection.send_result(
        msg["id"], {"kept": kept, **({"problem": problem} if problem else {})}
    )


AS_IT_WAS = {vol.Required("state"): str, vol.Required("how"): dict}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/moment/back",
        vol.Required("moment"): str,
        vol.Required("kept"): vol.All(
            [
                {
                    vol.Required("id"): cv.entity_id,
                    vol.Required("before"): AS_IT_WAS,
                    vol.Required("left"): AS_IT_WAS,
                }
            ],
            vol.Length(max=MOST_ASKED),
        ),
    }
)
@forward_only
@websocket_api.async_response
async def moment_back(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Put back what a moment changed and nobody has changed since."""
    try:
        back, waiting = await moments.back(
            hass, connection.context(msg), msg["moment"], msg["kept"]
        )
    except doing.Refused as refused:
        connection.send_error(msg["id"], refused.code, refused.words)
        return
    connection.send_result(msg["id"], {"back": back, "waiting": waiting})


LINE = {vol.Required("id"): str, vol.Required("title"): str, vol.Required("done"): bool}
PARTS = {
    vol.Optional("under"): {
        vol.Required("now"): vol.In(UNDER_WAY),
        vol.Required("all"): [vol.In(UNDER_WAY)],
        vol.Optional("since"): str,
        vol.Required("context"): str,
    },
    vol.Optional("today"): {
        vol.Required("list"): [LINE],
        vol.Optional("doing"): str,
        vol.Required("left"): int,
    },
    vol.Optional("habits"): {vol.Required("list"): [LINE]},
    vol.Optional("coming"): {
        vol.Optional("event"): {
            vol.Required("title"): str,
            vol.Required("start"): str,
            vol.Required("end"): str,
        },
        vol.Optional("firm"): {vol.Required("title"): str, vol.Required("day"): str},
        **{
            vol.Optional(name): str
            for name in ("event_starts", "wake", "wind_down", "bedtime")
        },
    },
}


@websocket_api.websocket_command(
    {vol.Required("type"): "forward/shown", vol.Required("parts"): PARTS}
)
@forward_only
@callback
def shown(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Show what the User chose to have shown here, as it is now."""
    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "")
        return
    entry.runtime_data.show(msg["parts"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "forward/asks/subscribe"})
@forward_only
@callback
def asks(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Tell Forward what is asked of it here."""
    entry = _entry(hass)
    if entry is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "")
        return
    connection.subscriptions[msg["id"]] = entry.runtime_data.follow(
        lambda said: connection.send_event(msg["id"], said)
    )
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "forward/asks/answer",
        vol.Required("ask"): str,
        vol.Optional("problem"): str,
        vol.Optional("taken"): True,
        vol.Optional("words"): str,
        vol.Optional("more"): bool,
    }
)
@forward_only
@callback
def answer(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Forward says what came of something asked of it."""
    if entry := _entry(hass):
        if "taken" in msg:
            if not entry.runtime_data.taken(msg["ask"]):
                connection.send_error(msg["id"], "not_there", "")
                return
        elif "words" in msg:
            entry.runtime_data.said(
                msg["ask"], Turn(msg["words"], msg.get("more", False))
            )
        else:
            entry.runtime_data.answered(msg["ask"], msg.get("problem"))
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
