"""Helpers for the time axis of XBeach time-series input files."""

from __future__ import annotations

import pandas as pd


def seconds_since_start(times, ini_date, end_date, label: str) -> list[int]:
    """
    Convert the times of a forcing series to seconds since the simulation start.

    XBeach reads the first column of time-series inputs (``windfile``,
    ``zs0file``) as seconds since the start of the simulation, so the series
    must start exactly at ``ini_date`` and reach ``end_date``.

    Parameters
    ----------
    times : array-like of datetime
        Times of the series, already clipped to ``[ini_date, end_date]``.
    ini_date, end_date : datetime
        Simulation start and end, in the same time reference as ``times``.
    label : str
        Name of the forcing, used in the error messages (e.g. ``"Wind"``).

    Returns
    -------
    list of int
        Seconds since ``ini_date`` for every time in ``times``.

    Raises
    ------
    ValueError
        If the series is empty, starts after ``ini_date`` or ends before
        ``end_date``.
    """
    times = pd.DatetimeIndex(pd.to_datetime(times))
    ini_date, end_date = pd.Timestamp(ini_date), pd.Timestamp(end_date)
    if len(times) == 0:
        raise ValueError(f"{label}: no data within the simulation dates {ini_date} - {end_date}.")
    if times[0] != ini_date:
        raise ValueError(
            f"{label}: the series starts at {times[0]}, not at the simulation start {ini_date}. "
            "Check the time reference of the file (UTC vs local time) and its coverage."
        )
    if times[-1] < end_date:
        raise ValueError(
            f"{label}: the series ends at {times[-1]}, before the simulation end {end_date}."
        )
    return ((times - ini_date).total_seconds()).astype(int).tolist()
