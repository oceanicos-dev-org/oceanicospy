"""Helpers for the time axis of non-stationary SWAN input fields."""

from __future__ import annotations

import pandas as pd


def nonstat_time_info(times, prefix: str) -> dict:
    """
    Build the ``NONSTATIONARY`` parameters of a SWAN ``INPGRID`` command.

    SWAN reads a time-varying input field (``INPGRID ... NONSTAT tbeginp deltinp
    MIN tendinp``) as a sequence of fields, one per time step. Without the
    ``NONSTAT`` option the field is taken as stationary and only the first
    field of the file is used for the whole computation.

    Parameters
    ----------
    times : array-like of datetime
        Times of the fields written to the ASCII file, in file order.
    prefix : str
        Prefix of the returned keys (e.g. ``"wind"`` or ``"wl"``).

    Returns
    -------
    dict
        ``{prefix}_ini_date`` and ``{prefix}_end_date`` (``YYYYMMDD.HHMMSS``) and
        ``{prefix}_dt_min`` (time step in minutes).

    Raises
    ------
    ValueError
        If there are fewer than two times or the time step is not uniform.
    """
    times = pd.DatetimeIndex(pd.to_datetime(times))
    if len(times) < 2:
        raise ValueError(f"{prefix}: at least two time steps are needed for a non-stationary field.")
    steps = times[1:] - times[:-1]
    if (steps != steps[0]).any() or steps[0] <= pd.Timedelta(0):
        raise ValueError(f"{prefix}: the time step of the input field must be uniform and positive.")
    dt_min = steps[0] / pd.Timedelta(minutes=1)
    return {
        f"{prefix}_ini_date": times[0].strftime("%Y%m%d.%H%M%S"),
        f"{prefix}_end_date": times[-1].strftime("%Y%m%d.%H%M%S"),
        f"{prefix}_dt_min": f"{dt_min:g}",
    }


def read_ascii_times(filepath, time_format: str) -> pd.DatetimeIndex:
    """
    Read the time-header lines of a SWAN ASCII input file written by swanpy.

    Header lines are the lines that hold a single token for wind files
    (``YYYYMMDD.HHMM``) or two tokens for water-level files (``YYYYMMDD HHMMSS``);
    data lines hold one value per grid column.

    Parameters
    ----------
    filepath : str or Path
        ASCII file with one header line before each time step.
    time_format : str
        ``strftime`` format of the header lines.

    Returns
    -------
    pandas.DatetimeIndex
    """
    n_tokens = len(pd.Timestamp("2000-01-01").strftime(time_format).split())
    times = []
    with open(filepath) as fh:
        for line in fh:
            parts = line.split()
            if len(parts) == n_tokens and parts[0][:8].isdigit() and len(parts[0]) >= 8:
                times.append(pd.to_datetime(" ".join(parts), format=time_format))
    return pd.DatetimeIndex(times)
