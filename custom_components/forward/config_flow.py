"""Adding Forward: a code is shown until Forward presents it."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.core import callback

from . import pairing
from .const import CONF_USER_ID, DOMAIN


class ForwardConfigFlow(ConfigFlow, domain=DOMAIN):
    """Shows the code, and waits for it."""

    VERSION = 1

    _pairing: pairing.Pairing | None = None
    _waiting: asyncio.Task[str] | None = None
    _user_id: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Say what is about to happen, before any code is made."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        # Forward looks for these addresses to know that the integration is here.
        pairing.register_views(self.hass)
        if user_input is None:
            return self.async_show_form(step_id="user")
        return await self.async_step_code()

    async def async_step_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the code until Forward presents it."""
        if self._waiting is None:
            await pairing.remove_left_accounts(self.hass)
            self._pairing = pairing.begin(self.hass)
            self._waiting = self.hass.async_create_background_task(
                self._wait(self._pairing), "Waiting for Forward to give the code"
            )
        assert self._pairing is not None
        if not self._waiting.done():
            return self.async_show_progress(
                step_id="code",
                progress_action="waiting",
                description_placeholders={"code": self._pairing.shown},
                progress_task=self._waiting,
            )
        waited, self._waiting = self._waiting, None
        try:
            self._user_id = waited.result()
        except (TimeoutError, pairing.TooManyTries, asyncio.CancelledError) as why:
            tried = isinstance(why, pairing.TooManyTries)
            return self.async_show_progress_done(
                next_step_id="tried" if tried else "expired"
            )
        finally:
            pairing.end(self.hass, self._pairing)
        return self.async_show_progress_done(next_step_id="paired")

    async def _wait(self, shown: pairing.Pairing) -> str:
        async with asyncio.timeout(pairing.GOOD_FOR_SECONDS):
            # Shielded, so the time running out is told apart from the code being let go of.
            return await asyncio.shield(shown.paired)

    async def async_step_expired(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The ten minutes went by: offer a new code."""
        if user_input is None:
            return self.async_show_form(step_id="expired")
        return await self.async_step_code()

    async def async_step_tried(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The code was typed wrong too often: offer a new one."""
        if user_input is None:
            return self.async_show_form(step_id="tried")
        return await self.async_step_code()

    async def async_step_paired(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Forward has its sign-in: keep which account it is."""
        user_id, self._user_id = self._user_id, None
        return self.async_create_entry(title="Forward", data={CONF_USER_ID: user_id})

    @callback
    def async_remove(self) -> None:
        """The window was closed: the code is good no more, nor an account made for it."""
        if self._pairing is None:
            return
        shown = self._pairing.paired
        made = self._user_id
        # Paired in the moment before the window closed.
        if (
            made is None
            and self._waiting is not None
            and shown.done()
            and not shown.cancelled()
            and shown.exception() is None
        ):
            made = shown.result()
        pairing.end(self.hass, self._pairing)
        if self._waiting is not None:
            self._waiting.cancel()
        if made is not None:
            self.hass.async_create_task(pairing.remove_account(self.hass, made))
