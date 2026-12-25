"""Pairing: a short code shown in Home Assistant and typed into Forward.

Whoever presents the code is given the sign-in of the account named Forward, once.
The code is good for ten minutes and a few tries.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hmac
from ipaddress import ip_address
import logging
import secrets
from typing import TYPE_CHECKING, Any, Final

from aiohttp import web
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.auth.models import User
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.const import __version__ as HOME_ASSISTANT_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import instance_id
from homeassistant.helpers.network import (
    NoURLAvailableError,
    get_url,
    is_cloud_connection,
)
from homeassistant.util.hass_dict import HassKey
from homeassistant.util.network import is_local

from .const import ACCOUNT_NAME, DOMAIN, READS_FROM, VERSION, cannot_talk

if TYPE_CHECKING:
    from collections.abc import Mapping

_LOGGER = logging.getLogger(__name__)

GOOD_FOR_SECONDS: Final = 10 * 60
MOST_TRIES: Final = 5
# Nothing that is read as something else: no 0 and O, no 1, I and L.
ALPHABET: Final = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
MOST_BYTES: Final = 2048


@dataclass
class Pairing:
    """One code being shown, and who took it."""

    code: str
    paired: asyncio.Future[str]
    tries: int = 0
    taken: bool = field(default=False)

    @property
    def shown(self) -> str:
        """The code as it is read out: two groups of four."""
        return f"{self.code[:4]}-{self.code[4:]}"

    @property
    def open(self) -> bool:
        """Whether the code may still be presented."""
        return not self.taken and not self.paired.done()


DATA_PAIRING: HassKey[Pairing] = HassKey(f"{DOMAIN}_pairing")
DATA_VIEWS: HassKey[bool] = HassKey(f"{DOMAIN}_views")


class TooManyTries(Exception):
    """The code was guessed at too often, and is good no more."""


@callback
def begin(hass: HomeAssistant) -> Pairing:
    """Make a new code. One before it is good no more."""
    end(hass)
    pairing = Pairing(
        code="".join(secrets.choice(ALPHABET) for _ in range(8)),
        paired=hass.loop.create_future(),
    )
    hass.data[DATA_PAIRING] = pairing
    return pairing


@callback
def end(hass: HomeAssistant, pairing: Pairing | None = None) -> None:
    """Let go of the code being shown, or of this one if it still is."""
    held = hass.data.get(DATA_PAIRING)
    if held is None or (pairing is not None and held is not pairing):
        return
    del hass.data[DATA_PAIRING]
    if not held.paired.done():
        held.paired.cancel()


async def home(hass: HomeAssistant) -> dict[str, str]:
    """Which home this is."""
    return {
        "id": await instance_id.async_get(hass),
        "name": hass.config.location_name,
        "home_assistant": HOME_ASSISTANT_VERSION,
    }


@callback
def outside(hass: HomeAssistant) -> dict[str, str]:
    """The address this Home Assistant has away from home, if it has one."""
    try:
        # On the internet, only one nobody on the way can read.
        return {"outside": get_url(hass, allow_internal=False, require_ssl=True)}
    except NoURLAvailableError:
        return {}


async def make_account(hass: HomeAssistant) -> tuple[User, str]:
    """Make the account named Forward, and its sign-in."""
    user = await hass.auth.async_create_system_user(
        ACCOUNT_NAME, group_ids=[GROUP_ID_ADMIN]
    )
    sign_in = await hass.auth.async_create_refresh_token(user)
    return user, sign_in.token


async def new_sign_in(hass: HomeAssistant, user: User, keep: str | None) -> str:
    """Make the account another sign-in, beside the one in use. The one in use ends once the new one was seen to work."""
    end_other_sign_ins(hass, user, keep)
    return (await hass.auth.async_create_refresh_token(user)).token


@callback
def end_other_sign_ins(hass: HomeAssistant, user: User, keep: str | None) -> None:
    """End every sign-in of the account but the one in use, which closes what they had open."""
    if keep is None:
        return
    for sign_in in list(user.refresh_tokens.values()):
        if sign_in.id != keep:
            hass.auth.async_remove_refresh_token(sign_in)


async def remove_account(hass: HomeAssistant, user_id: str) -> None:
    """Remove the account, which ends its sign-in and closes what it had open."""
    if (user := await hass.auth.async_get_user(user_id)) is None:
        return
    for sign_in in list(user.refresh_tokens.values()):
        hass.auth.async_remove_refresh_token(sign_in)
    await hass.auth.async_remove_user(user)


async def accounts(hass: HomeAssistant) -> list[User]:
    """Every account named Forward made here, one just made for a window still open among them."""
    return [
        user
        for user in await hass.auth.async_get_users()
        if user.system_generated and user.name == ACCOUNT_NAME
    ]


async def remove_left_accounts(hass: HomeAssistant) -> None:
    """Remove an account made for a window that was gone before it was kept.

    Called only while Forward is not connected, when none of them is anyone's.
    """
    for user in await accounts(hass):
        await remove_account(hass, user.id)


@callback
def register_views(hass: HomeAssistant) -> None:
    """Answer at the two addresses, once however often it is asked."""
    if hass.data.get(DATA_VIEWS):
        return
    hass.data[DATA_VIEWS] = True
    hass.http.register_view(HelloView)
    hass.http.register_view(PairView)
    hass.http.register_view(ProveView)


class HelloView(HomeAssistantView):
    """Says that Forward's integration is here, and nothing of the home."""

    url = "/api/forward/hello"
    name = "api:forward:hello"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        """Answer whoever asks."""
        pairing = request.app[KEY_HASS].data.get(DATA_PAIRING)
        return self.json(
            {
                "forward": True,
                "version": VERSION,
                "reads_from": READS_FROM,
                "pairing": pairing is not None and pairing.open,
            }
        )


class PairView(HomeAssistantView):
    """Gives the sign-in to whoever presents the code, once."""

    url = "/api/forward/pair"
    name = "api:forward:pair"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        """Take a code."""
        hass = request.app[KEY_HASS]
        if (request.content_length or 0) > MOST_BYTES:
            return self._refuse("bad_request", 400)
        try:
            asked: Mapping[str, Any] = await request.json()
            code = asked["code"]
            version, reads_from = int(asked["version"]), int(asked["reads_from"])
        except ValueError, KeyError, TypeError:
            return self._refuse("bad_request", 400)
        if not isinstance(code, str):
            return self._refuse("bad_request", 400)
        # Said before the code is looked at, so it is still good once one side is updated.
        if why := cannot_talk(version, reads_from):
            return self._refuse(why, 409)
        pairing = hass.data.get(DATA_PAIRING)
        if pairing is None or not pairing.open:
            return self._refuse("no_code", 410)
        typed = "".join(each for each in code.upper() if each.isalnum())
        if not hmac.compare_digest(typed.encode(), pairing.code.encode()):
            pairing.tries += 1
            if pairing.tries >= MOST_TRIES:
                pairing.paired.set_exception(TooManyTries())
                _LOGGER.warning("Too many wrong codes were tried to pair Forward")
                return self._refuse("too_many_tries", 429)
            return self._refuse("wrong_code", 403)
        # Taken before anything is waited for, so the same code twice at once is given one sign-in.
        pairing.taken = True
        user, sign_in = await make_account(hass)
        if pairing.paired.done():
            # The window that showed the code was closed meanwhile.
            await remove_account(hass, user.id)
            return self._refuse("no_code", 410)
        pairing.paired.set_result(user.id)
        return self.json(
            {"sign_in": sign_in, "home": await home(hass), **outside(hass)}
        )

    def _refuse(self, why: str, status: int) -> web.Response:
        return self.json({"error": why}, status_code=status)


class ProveView(HomeAssistantView):
    """Shows that this is the home Forward was given its sign-in by, before the sign-in is sent.

    On a network of somebody else's, the address of the home may be anything. Each sign-in of the account answers with
    what only it can make of the words asked, and none of them is told.
    """

    url = "/api/forward/prove"
    name = "api:forward:prove"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        """Answer whoever asks on this home's own network.

        Asked from outside, it may be for somebody who answers in this home's place on another network and
        would pass the answer on as their own. From outside, the address itself shows whose it is.
        """
        hass = request.app[KEY_HASS]
        if is_cloud_connection(hass) or not self._here(request.remote):
            return self.json({"error": "not_here"}, status_code=403)
        try:
            if (request.content_length or 0) > MOST_BYTES:
                raise ValueError
            nonce = (await request.json())["nonce"]
            if not isinstance(nonce, str) or not 32 <= len(nonce) <= 128:
                raise ValueError
        except ValueError, KeyError, TypeError:
            return self.json({"error": "bad_request"}, status_code=400)
        proofs = [
            hmac.new(
                sign_in.token.encode(), f"forward {nonce}".encode(), "sha256"
            ).hexdigest()
            for user in await accounts(hass)
            for sign_in in user.refresh_tokens.values()
        ]
        return self.json({"home": await instance_id.async_get(hass), "proofs": proofs})

    def _here(self, remote: str | None) -> bool:
        try:
            return is_local(ip_address(remote or ""))
        except ValueError:
            return False
