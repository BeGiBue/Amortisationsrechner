"""Speicherdatei, die im laufenden Betrieb höchstens einmal am Tag geschrieben wird."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import LAZY_SAVE_DELAY, STORAGE_VERSION


class LazyStore:
    """Schreibt Änderungen gesammelt, spätestens beim Beenden von Home Assistant."""

    def __init__(
        self, hass: HomeAssistant, key: str, get_data: Callable[[], dict[str, Any]]
    ) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, key, atomic_writes=True)
        self._get_data = get_data
        self._pending = False
        self._closed = False

    async def async_load(self) -> Any:
        return await self._store.async_load()

    def _data(self) -> dict[str, Any]:
        self._pending = False
        return self._get_data()

    async def async_save(self) -> None:
        if not self._closed:
            await self._store.async_save(self._data())

    def save_later(self) -> None:
        # Ein erneuter Aufruf würde den Termin nach hinten schieben
        if not self._pending and not self._closed:
            self._pending = True
            self._store.async_delay_save(self._data, LAZY_SAVE_DELAY)

    async def async_close(self) -> None:
        self._closed = True
        if self._pending:
            await self._store.async_save(self._data())
