"""Home Assistant's Store (a JSON file in .storage/) with its versions declared, an upgrade step
per version, a copy of the file before an upgrade, and a newer file refused, never written over.

    class GrantsStore(VersionedStore[dict[str, Any]]):
        VERSION = 1
        MINOR_VERSION = 2
        UPGRADES: ClassVar[Upgrades] = {
            (1, 2): add_notes,  # 1.2: grants have notes
        }

    store = GrantsStore(hass, f"{DOMAIN}.grants")
    data = await store.async_load()  # upgraded; None when there is no file

Versions follow Home Assistant's: a minor version adds to the data, and an older release still
reads it (it keeps what it does not know and saves it back with its own, older minor version, so
a minor step must leave data already in its shape unchanged); a major version changes the shape,
and an older release refuses the file (StoreTooNew) and writes nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import logging
from pathlib import Path
from typing import Any, ClassVar

from homeassistant.exceptions import (
    ConfigEntryError,
    HomeAssistantError,
    UnsupportedStorageVersionError,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import DOMAIN

_LOGGER = logging.getLogger(__name__)

type Upgrade = Callable[[Any], Any]
"""One step: the data at the version before, returned at the step's version."""

type Upgrades = Mapping[tuple[int, int], Upgrade]
"""The steps, by the version each one makes: {(1, 2): step, (2, 1): step}."""


class StoreTooNew(ConfigEntryError):
    """The file was saved by a newer release of the integration, with another major version."""

    def __init__(self, key: str, version: int) -> None:
        super().__init__(
            translation_domain=DOMAIN,
            translation_key="store_too_new",
            translation_placeholders={"name": key, "version": str(version)},
        )
        self.key = key
        self.version = version


class VersionedStore[T: Mapping[str, Any] | Sequence[Any]](Store[T]):
    """A Store whose subclass declares VERSION, MINOR_VERSION and UPGRADES: {(major, minor):
    step}, each step making the data of that version from the version before it."""

    VERSION: ClassVar[int] = 1
    MINOR_VERSION: ClassVar[int] = 1
    UPGRADES: ClassVar[Upgrades] = {}

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if problems := upgrade_problems(cls):
            raise TypeError(f"{cls.__name__}: {'; '.join(problems)}")

    def __init__(
        self,
        hass: Any,
        key: str,
        *,
        private: bool = False,
        atomic_writes: bool = False,
        copy_before_upgrade: bool = True,
    ) -> None:
        super().__init__(
            hass,
            self.VERSION,
            key,
            minor_version=self.MINOR_VERSION,
            private=private,
            atomic_writes=atomic_writes,
        )
        self.private = private
        self.copy_before_upgrade = copy_before_upgrade
        self.copied: str | None = None
        """The key of the copy made before the last upgrade (.storage/<key>)."""

    async def async_load(self) -> T | None:
        """The data, upgraded to this version (and saved so); None when there is no file.
        Raises StoreTooNew for a file of a newer major version, and then never writes it."""
        try:
            return await super().async_load()
        except UnsupportedStorageVersionError as err:
            self.make_read_only()
            raise StoreTooNew(self.key, err.found_version) from err

    async def _async_migrate_func(
        self, old_major_version: int, old_minor_version: int, old_data: Any
    ) -> Any:
        old = (old_major_version, old_minor_version)
        if old > (self.VERSION, self.MINOR_VERSION):
            # A newer minor version: readable as it is; nothing it added is dropped.
            _LOGGER.info("%s is from a newer release (%s.%s); kept as it is", self.key, *old)
            return old_data
        if self.copy_before_upgrade:
            self.copied = await self._async_copy(old, old_data)
        data = old_data
        for version in sorted(self.UPGRADES):
            if version > old:
                data = self.UPGRADES[version](data)
        return data

    async def _async_copy(self, old: tuple[int, int], data: Any) -> str:
        """The file as it is, saved as `<key>.v<major>.<minor>.<time>` next to it and read back:
        an upgrade goes ahead only when the copy is there."""
        stamp = dt_util.utcnow().strftime("%Y%m%dT%H%M%S")
        key = f"{self.key}.v{old[0]}.{old[1]}.{stamp}"
        copy: Store[Any] = Store(self.hass, old[0], key, minor_version=old[1], private=self.private)
        await copy.async_save(data)
        reread: Store[Any] = Store(self.hass, old[0], key, minor_version=old[1])
        if await reread.async_load() != data:
            raise HomeAssistantError(f"{self.key} was not upgraded: its copy {key} was not saved")
        _LOGGER.info("Copied %s to %s before upgrading it", self.key, key)
        return key


def upgrade_problems(cls: type[VersionedStore[Any]]) -> list[str]:
    """What is wrong with a store's declared versions (empty when nothing is)."""
    current = (cls.VERSION, cls.MINOR_VERSION)
    problems = []
    if any(v <= (1, 1) for v in cls.UPGRADES):
        problems.append("version 1.1 is the first one: upgrades start at 1.2 or 2.1")
    if any(v > current for v in cls.UPGRADES):
        problems.append(f"an upgrade is newer than VERSION.MINOR_VERSION {current[0]}.{current[1]}")
    if current != (1, 1) and current not in cls.UPGRADES:
        problems.append(f"no upgrade makes version {current[0]}.{current[1]}")
    return problems


def keep_unknown(stored: Mapping[str, Any] | None, data: Mapping[str, Any]) -> dict[str, Any]:
    """`data` laid over what was loaded: keys a newer minor version added, which this release
    does not know, are saved back instead of dropped."""
    return {**(stored or {}), **data}


def versions(cls: type[VersionedStore[Any]]) -> list[tuple[int, int]]:
    """Every version of a store: 1.1 and the one each upgrade makes."""
    return sorted({(1, 1), *cls.UPGRADES})


async def upgrade_differences(hass: Any, cls: type[VersionedStore[Any]], folder: Path) -> list[str]:
    """For a test: a file saved at every version (`<folder>/v<major>.<minor>.json`, as Home
    Assistant writes it: version, minor_version, key, data) loads as the newest one's data, and
    the newest one's data saved back by a release of an older minor version of the same major
    loads unchanged. Returns what differs (empty when nothing does)."""
    import json  # only tests call this

    current = (cls.VERSION, cls.MINOR_VERSION)
    names = {v: f"v{v[0]}.{v[1]}.json" for v in versions(cls)}

    def read() -> dict[tuple[int, int], Any] | list[str]:
        if missing := [name for name in names.values() if not (folder / name).is_file()]:
            return [f"{folder}: no {', '.join(missing)} (a file saved at each version)"]
        return {v: json.loads((folder / name).read_text())["data"] for v, name in names.items()}

    saved = await hass.async_add_executor_job(read)
    if isinstance(saved, list):
        return saved
    want = saved[current]
    out = []

    async def load(version: tuple[int, int], data: Any) -> Any:
        key = f"kit_upgrade_test.{cls.__name__}"
        await Store(hass, version[0], key, minor_version=version[1]).async_save(data)
        store = cls.__new__(cls)
        VersionedStore.__init__(store, hass, key, copy_before_upgrade=False)
        try:
            return await store.async_load()
        finally:
            await store.async_remove()

    for version, data in saved.items():
        got = await load(version, data)
        if got != want:
            out.append(f"from {names[version]}: {got!r}, not {want!r}")
    for version in versions(cls):
        if version[0] == current[0] and version < current:
            got = await load(version, want)
            if got != want:
                out.append(
                    f"{current[0]}.{current[1]} data saved back as {version[0]}.{version[1]} "
                    f"(by an older release) loads as {got!r}: make the steps after it leave "
                    "data already in their shape unchanged"
                )
    return out
