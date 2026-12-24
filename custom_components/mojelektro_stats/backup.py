"""Home Assistant backups: writes to the raw readings' database wait while the file is copied
(_kit/backup.py), so the copy is never from the middle of a write."""

from __future__ import annotations

from custom_components.mojelektro_stats._kit.backup import hold_writes_during_backup
from custom_components.mojelektro_stats.const import DOMAIN

async_pre_backup, async_post_backup = hold_writes_during_backup(
    DOMAIN, lambda entry: entry.runtime_data.raw.access
)
