"""StatisticsSink: import historical readings into HA's long-term statistics.

Calls `async_add_external_statistics` once per (usage_point, reading_type) batch.
HA's recorder upserts on `(statistic_id, start_ts)`, so re-importing the same
hour is idempotent: a sync reads the last days again. Manual backfill passes a
`replace_window` so existing rows in that half-open range of days are deleted
first and stale hours are removed.

HA requires statistics timestamps at the top of the hour. Source readings are
15-minute samples (KOLICINA — per-interval deltas) or 24-hour state (STANJE —
cumulative meter total). Both need different handling:
- Energy 15-min (A_/R_ KOLICINA): readings are stamped at the end of their
  slot, so each goes into the hour of `timestamp - 1 s`
  (`_closing_hour_start`). Aggregate the 4 quarter-hour values into a
  single hourly delta, then accumulate forward from the last sum stored before
  them. (Without that baseline, each chunked batch restarts cumulative
  at 0 and HA reads the boundary as a negative-consumption meter reset.)
  Stored hours the API left out this time keep their energy, and every row after
  the written ones is shifted by what changed, so the sum never steps.
- Energy daily (A_/R_ STANJE): each value is already the cumulative meter
  total; `sum = value` directly, no accumulation. The row is placed at the
  Europe/Ljubljana midnight that starts the day the reading closes (see
  `_closing_day_start`).
- Power (P_/Q_): instantaneous, not cumulative — report mean/min/max across
  the 4 fifteen-minute samples instead of a running sum.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import logging
from typing import Final
from zoneinfo import ZoneInfo

from homeassistant.components.recorder.core import Recorder
from homeassistant.components.recorder.db_schema import Statistics, StatisticsMeta
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
)
from homeassistant.components.recorder.tasks import SynchronizeTask
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance, session_scope
from homeassistant.util import dt as dt_util
from sqlalchemy import delete, select

from custom_components.mojelektro_stats import (
    _bootstrap,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
from custom_components.mojelektro_stats._naming import (
    slug_reading_type,
    slug_usage_point,
    unit,
    unit_class,
)
from custom_components.mojelektro_stats.const import STATISTIC_ID_PREFIX
from mojelektro_api import IntervalReading, ReadingTypeInfo

_LOGGER: Final = logging.getLogger(__name__)
_VRSTA_STATE: Final = "STANJE"
# Moj Elektro day boundaries are Slovenian local time, whatever HA's own
# time zone is set to.
_METER_TZ: Final = ZoneInfo("Europe/Ljubljana")


@dataclass(frozen=True)
class _Stored:
    """What the recorder holds of one statistic around a span of hours."""

    before: float | None  # the sum of the last row before the span; None: there is no such row
    rows: list[tuple[datetime, float]]  # (hour, sum) in the span, in order
    more: bool  # there are rows after the span

    @property
    def last_sum(self) -> float:
        """The sum the rows after the span go on from."""
        return self.rows[-1][1] if self.rows else self.before or 0.0

    def energy(self) -> dict[datetime, float]:
        """Each stored hour's own energy."""
        energy: dict[datetime, float] = {}
        previous = self.before or 0.0
        for hour, total in self.rows:
            energy[hour] = total - previous
            previous = total
        return energy


class StatisticsSink:
    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def write(
        self,
        usage_point: str,
        reading_type: ReadingTypeInfo,
        readings: list[IntervalReading],
        *,
        replace_window: tuple[date, date] | None = None,
    ) -> None:
        if not readings:
            return
        unit_str = unit(reading_type)
        unit_class_str = unit_class(reading_type)
        prefix = reading_type.name.split("_", 1)[0]
        is_energy = prefix in ("A", "R")
        is_state = reading_type.vrsta == _VRSTA_STATE
        # Both KOLICINA (delta) and STANJE (cumulative state) feed `sum`.
        # Power types (P/Q) are instantaneous samples -> arithmetic mean.
        has_sum = is_energy

        # HA's statistic_id regex (VALID_STATISTIC_ID) allows only [a-z0-9_]
        # in each half — flatten the dash-friendly slug we use for unique_ids.
        up_slug = slug_usage_point(usage_point)
        rt_slug = slug_reading_type(reading_type).replace("-", "_")
        statistic_id = f"{STATISTIC_ID_PREFIX}:{up_slug}_{rt_slug}"
        metadata = StatisticMetaData(
            mean_type=(StatisticMeanType.NONE if has_sum else StatisticMeanType.ARITHMETIC),
            has_sum=has_sum,
            name=f"{usage_point} {reading_type.naziv or reading_type.opis}",
            source=STATISTIC_ID_PREFIX,
            statistic_id=statistic_id,
            unit_class=unit_class_str,
            unit_of_measurement=unit_str,
        )

        hourly: dict[datetime, list[float]] = defaultdict(list)
        for r in readings:
            ts = _parse_ts(r.get("timestamp"))
            if ts is None:
                continue
            value = _parse_value(r.get("value"))
            if value is None:
                continue
            hour = _closing_day_start(ts) if is_state else _closing_hour_start(ts)
            hourly[hour].append(value)

        if not hourly:
            return

        window = None if replace_window is None else _window_to_datetimes(replace_window)
        span_start, span_stop = min(hourly), max(hourly) + timedelta(hours=1)
        if window is not None:
            span_start, span_stop = min(span_start, window[0]), max(span_stop, window[1])
        stored = await self._stored(statistic_id, span_start, span_stop)

        data: list[StatisticData]
        if is_state:
            # STANJE: each reading is the meter's lifetime total at that moment. Pick the
            # latest sample within the bucket (typically just one for 24 h period).
            totals = {hour: round(max(values), 4) for hour, values in hourly.items()}
            if stored.before is None:
                first = min(totals)
                totals[_previous_day_start(first)] = totals[first]
            data = [StatisticData(start=hour, sum=totals[hour]) for hour in sorted(totals)]
        elif is_energy:
            energy = {
                hour: value
                for hour, value in stored.energy().items()
                if window is None or not window[0] <= hour < window[1]
            }
            energy.update({hour: sum(values) for hour, values in hourly.items()})
            cumulative = stored.before or 0.0
            data = []
            for hour in sorted(energy):
                cumulative += energy[hour]
                data.append(StatisticData(start=hour, sum=round(cumulative, 4)))
        else:
            # Instantaneous power (P/Q): not cumulative, so report the
            # hour's distribution — mean plus the min/max envelope.
            data = [
                StatisticData(
                    start=hour,
                    mean=round(sum(values) / len(values), 4),
                    min=round(min(values), 4),
                    max=round(max(values), 4),
                )
                for hour, values in sorted(hourly.items())
            ]

        if window is not None:
            # Only what the new rows do not replace: interrupted here, nothing is missing.
            await self._delete_statistics_in_window(
                statistic_id, *window, keep=[row["start"] for row in data]
            )
        async_add_external_statistics(self._hass, metadata, data)
        if is_energy and not is_state and stored.more:
            shift = round(cumulative - stored.last_sum, 4)
            if shift:
                get_instance(self._hass).async_adjust_statistics(
                    statistic_id, span_stop, shift, unit_str or ""
                )
        _LOGGER.debug(
            "Imported %d hourly statistics rows for %s (from %d raw samples)",
            len(data),
            statistic_id,
            sum(len(v) for v in hourly.values()),
        )

    async def _stored(self, statistic_id: str, start: datetime, stop: datetime) -> _Stored:
        """The stored sums around ``[start, stop)``, after everything queued is written (the
        previous chunk's rows are)."""
        recorder = get_instance(self._hass)
        await async_wait_written(recorder)
        return await recorder.async_add_executor_job(
            _stored_sums, recorder, statistic_id, start, stop
        )

    async def _delete_statistics_in_window(
        self,
        statistic_id: str,
        window_start: datetime,
        window_stop: datetime,
        *,
        keep: list[datetime],
    ) -> None:
        """Remove long-term statistics rows in ``[window_start, window_stop)`` but `keep`."""
        recorder = get_instance(self._hass)
        await recorder.async_add_executor_job(
            _delete_statistics_in_window,
            recorder,
            statistic_id,
            window_start,
            window_stop,
            keep,
        )


async def async_wait_written(recorder: Recorder) -> None:
    """Until the recorder has written everything queued so far.

    Not `Recorder.async_block_till_done`: it returns at once when the queue is empty, which it
    also is while the recorder still writes the last import it took from it. The sums read then
    are the old ones, and the energy statistics step.
    """
    written: asyncio.Future[None] = recorder.hass.loop.create_future()
    recorder.queue_task(SynchronizeTask(written))
    await written


def _closing_hour_start(ts: datetime) -> datetime:
    """UTC start of the hour a 15-minute reading belongs to.

    Interval readings are stamped at the *end* of their slot: 00:15 covers
    00:00-00:15 and 01:00 covers 00:45-01:00. Taking the hour of
    ``timestamp - 1 s`` keeps each slot in the hour (and day, and month) it
    describes. Truncating the stamp itself would move every :00 slot into the
    next hour, and two back-to-back API windows (each returns 00:15 of its first
    day to 00:00 after its last) would share an hour.
    """
    return (ts - timedelta(seconds=1)).replace(minute=0, second=0, microsecond=0)


def _closing_day_start(ts: datetime) -> datetime:
    """UTC start of the meter-local day a STANJE reading closes.

    The API stamps each daily register reading at the local midnight
    *after* the day it describes. Subtracting one second and taking the
    local date gives that day, also on 23/25-hour DST days where a fixed
    24 h shift would land on the wrong date.
    """
    local_day = (ts.astimezone(_METER_TZ) - timedelta(seconds=1)).date()
    return _local_midnight_utc(local_day)


def _previous_day_start(day_start: datetime) -> datetime:
    """UTC start of the meter-local day before ``day_start``."""
    local_day = day_start.astimezone(_METER_TZ).date() - timedelta(days=1)
    return _local_midnight_utc(local_day)


def _local_midnight_utc(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=_METER_TZ).astimezone(dt_util.UTC)


def _window_to_datetimes(window: tuple[date, date]) -> tuple[datetime, datetime]:
    """The window's days as the API returns them: Slovenian days, not UTC ones."""
    start, stop = window
    return _local_midnight_utc(start), _local_midnight_utc(stop)


def _delete_statistics_in_window(
    instance: Recorder,
    statistic_id: str,
    window_start: datetime,
    window_stop: datetime,
    keep: list[datetime],
) -> None:
    start_ts = window_start.timestamp()
    stop_ts = window_stop.timestamp()
    with session_scope(session=instance.get_session()) as session:
        row = session.execute(
            select(StatisticsMeta.id).where(StatisticsMeta.statistic_id == statistic_id)
        ).one_or_none()
        if row is None:
            return
        metadata_id = row[0]
        session.execute(
            delete(Statistics).where(
                Statistics.metadata_id == metadata_id,
                Statistics.start_ts >= start_ts,
                Statistics.start_ts < stop_ts,
                Statistics.start_ts.not_in([start.timestamp() for start in keep]),
            )
        )


def _stored_sums(instance: Recorder, statistic_id: str, start: datetime, stop: datetime) -> _Stored:
    start_ts, stop_ts = start.timestamp(), stop.timestamp()
    with session_scope(session=instance.get_session(), read_only=True) as session:
        row = session.execute(
            select(StatisticsMeta.id).where(StatisticsMeta.statistic_id == statistic_id)
        ).one_or_none()
        if row is None:
            return _Stored(None, [], False)
        sums = (
            select(Statistics.start_ts, Statistics.sum)
            .where(Statistics.metadata_id == row[0])
            .where(Statistics.sum.is_not(None))
        )
        before = session.execute(
            sums.where(Statistics.start_ts < start_ts).order_by(Statistics.start_ts.desc()).limit(1)
        ).one_or_none()
        rows = session.execute(
            sums.where(Statistics.start_ts >= start_ts, Statistics.start_ts < stop_ts).order_by(
                Statistics.start_ts
            )
        ).all()
        after = session.execute(sums.where(Statistics.start_ts >= stop_ts).limit(1)).first()
        return _Stored(
            None if before is None else float(before[1] or 0.0),
            [
                (datetime.fromtimestamp(ts or 0.0, tz=dt_util.UTC), float(total or 0.0))
                for ts, total in rows
            ],
            after is not None,
        )


def _parse_ts(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = dt_util.parse_datetime(value)
    if parsed is None:
        return None
    return dt_util.as_utc(parsed)


def _parse_value(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except TypeError, ValueError:
        return None
