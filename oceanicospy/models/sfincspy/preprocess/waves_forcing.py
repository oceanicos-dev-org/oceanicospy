import os
import warnings
from typing import Optional

import numpy as np
import pandas as pd
import xarray as xr
from scipy.signal import butter, sosfiltfilt
from hydromt_sfincs import SfincsModel, utils

from .waterlevel_forcing import WaterLevelForcing


GRAVITY = 9.81
# Shallowest water depth (m) accepted at the boundary point for the
# incoming/outgoing split.
MIN_DEPTH = 0.05
# Absolute tolerance (s) on the spacing of the XBeach point-output times.
TIME_STEP_TOLERANCE = 1e-6


def _uniform_time_step(time_s: np.ndarray) -> float:
    """Return the constant time step of a series, or raise if it varies."""
    if time_s.size < 2:
        raise ValueError("The XBeach point output has fewer than two times.")
    steps = np.diff(time_s)
    dt = float(np.median(steps))
    if dt <= 0 or not np.allclose(steps, dt, rtol=0, atol=TIME_STEP_TOLERANCE):
        raise ValueError(
            "The XBeach point output must have a constant, increasing time step."
        )
    return dt


def _lowpass(x: np.ndarray, dt: float, period: float, order: int) -> np.ndarray:
    """Zero-phase Butterworth low-pass filter.

    Keeps periods longer than ``period`` (cut-off frequency ``1 / period``,
    at -3 dB). The filter runs forwards and backwards, so the output has no
    phase shift and the effective order is ``2 * order``. The series is
    extended at both ends by odd reflection over three cut-off periods,
    which keeps the value and slope at the edges and limits edge effects.
    """
    sos = butter(order, 1.0 / period, btype="low", fs=1.0 / dt, output="sos")
    padlen = min(x.size - 1, int(np.ceil(3 * period / dt)))
    return sosfiltfilt(sos, x, padtype="odd", padlen=padlen)


class WavesForcing:
    """
    Water-level boundary forcing from a 1D XBeach run: slow level
    (``bzsfile``) and incoming infragravity waves (``bzifile``).

    SFINCS sets the boundary level as ``bzs + bzi``. With the Riemann-type
    (absorbing-generating) boundary, ``bzi`` must contain only the waves
    travelling **into** the domain; the outgoing waves are let out by the
    boundary itself.

    Parameters
    ----------
    model : SfincsModel
        SFINCS model instance initialised with HydroMT.

    Notes
    -----
    :meth:`from_xbeach` splits the free-surface elevation at an XBeach
    point into three frequency bands:

    - periods longer than ``t_slow`` (tide, surge and wave setup): the slow
      level, written to ``bzsfile``;
    - periods between ``t_short`` and ``t_slow`` (infragravity waves): their
      incoming part is written to ``bzifile``;
    - periods shorter than ``t_short`` (short waves, if resolved): removed.

    ``bzs`` and ``bzi`` are written with the same times. SFINCS reads
    ``bzifile`` with exactly as many rows as ``bzsfile`` and ignores its
    times, so both files must match row by row.

    The approach follows the XBeach-SFINCS coupling of Gaido-Lasserre et
    al. (2024), who force SFINCS at a shallow profile point with the
    XBeach slow level plus the incoming infragravity signal (split after
    Guza et al., 1984), and of Nederhoff et al. (2024), who drop periods
    shorter than 25 s from the coupled signal.

    References
    ----------
    Gaido-Lasserre, C., Nederhoff, K., Storlazzi, C. D., Reniers, A. J. H.
    M., & van Ormondt, M. (2024). Improved efficient physics-based
    computational modeling of regional wave-driven coastal flooding for
    reef-lined coastlines. Ocean Modelling, 189, 102358.

    Guza, R. T., Thornton, E. B., & Holman, R. A. (1984). Swash on steep
    and shallow beaches. Proceedings of the 19th Conference on Coastal
    Engineering, 708-723.

    Nederhoff, K., Leijnse, T. W. B., Parker, K., Thomas, J., O'Neill, A.,
    van Ormondt, M., McCall, R., Erikson, L., Barnard, P. L., Foxgrover,
    A., Klessens, W., Nadal-Caraballo, N. C., & Massey, T. C. (2024).
    Tropical or extratropical cyclones: what drives the compound flood
    hazard, impact, and risk for the United States Southeast Atlantic
    coast? Natural Hazards, 120, 8779-8825.
    """

    def __init__(self, model: SfincsModel) -> None:
        self.model = model

    def from_xbeach(
        self,
        nc_path: str,
        xbeach_start,
        x_bnd: float,
        y_bnd: float,
        point_index: int = 0,
        incoming: bool = True,
        t_slow: float = 250.0,
        t_short: Optional[float] = 25.0,
        dt_out: Optional[float] = None,
        filter_order: int = 4,
        bzs_filename: str = "bzs.csv",
        bzi_filename: str = "sfincs.bzi",
    ) -> pd.DataFrame:
        """
        Set the water-level boundary (``bzs``) and the incoming
        infragravity waves (``bzi``) from an XBeach point output.

        Parameters
        ----------
        nc_path : str
            XBeach NetCDF output of a 1D run, with point output of ``zs``
            (and ``hh`` and ``u`` when ``incoming`` is ``True``).
        xbeach_start : str or datetime-like
            Date and time of the XBeach time origin (``t = 0``), in the
            model time zone.
        x_bnd, y_bnd : float
            SFINCS water-level boundary point, in the model CRS.
        point_index : int, optional
            Index of the XBeach output point (``points`` dimension) used as
            the boundary. Default 0.
        incoming : bool, optional
            Keep only the incoming infragravity waves in ``bzi`` (default
            ``True``). If ``False``, ``bzi`` holds the total infragravity
            signal, incoming plus reflected.
        t_slow : float, optional
            Period (s) separating the slow level from the infragravity
            band. Longer periods go to ``bzs``. Default 250 s (0.004 Hz).
        t_short : float or None, optional
            Period (s) below which the signal is removed (short waves).
            Default 25 s. ``None`` keeps every period shorter than
            ``t_slow`` in ``bzi``.
        dt_out : float, optional
            Output time step (s), an integer multiple of the XBeach point
            time step. Default: the XBeach point time step.
        filter_order : int, optional
            Order of the Butterworth filter (default 4).
        bzs_filename : str, optional
            Copy of the slow level written in the model folder (default
            ``"bzs.csv"``).
        bzi_filename : str, optional
            Name of the ``bzifile`` (default ``"sfincs.bzi"``).

        Returns
        -------
        pandas.DataFrame
            Series within ``tstart``-``tstop`` at the output time step,
            with columns ``zs`` (XBeach free surface), ``bzs`` (slow level)
            and ``bzi`` (infragravity forcing). ``bzs`` can also be used as
            the downstream level of a drainage model.

        Raises
        ------
        KeyError
            If the point output variables are missing.
        IndexError
            If ``point_index`` is out of range.
        ValueError
            If the periods, ``dt_out`` or ``filter_order`` are not valid,
            the point output has a varying time step or non-finite values,
            the water depth at the point is below 0.05 m, or the XBeach run
            does not cover ``tstart``-``tstop``.

        Warns
        -----
        UserWarning
            If the XBeach run extends less than ``t_slow`` beyond the model
            period on either side, where filter edge effects can remain.

        Notes
        -----
        Steps:

        1. Read ``zs`` (and ``hh``, ``u``) at the XBeach point and convert
           ``pointtime`` to dates from ``xbeach_start``.
        2. Low-pass ``zs`` with a zero-phase Butterworth filter at
           ``t_slow``: the slow level :math:`\\bar{\\eta}`, written as ``bzs``.
        3. Band-pass ``zs`` and ``u`` between ``t_short`` and ``t_slow``
           (difference of two low-passes): :math:`\\eta'` and :math:`u'`.
        4. Split the incoming waves after Guza et al. (1984), linear
           long-wave theory in shallow water:

           .. math::

               \\eta'_{in} = \\frac{\\eta' c + h u'}{2c}, \\qquad c = \\sqrt{g h}

           with :math:`h` the low-passed water depth ``hh``. ``u`` must be
           positive onshore, as in XBeach 1D runs with the offshore
           boundary at ``x = 0``.
        5. Clip to ``tstart``-``tstop``, subsample to ``dt_out``, write
           ``bzs`` (through :class:`WaterLevelForcing`, with the same
           checks) and ``bzi`` with the same rows, and register
           ``bzifile``.

        The XBeach run should start some time before ``tstart`` (spin-up)
        and end after ``tstop``, so the filter edges fall outside the
        model period. The global XBeach output is too coarse for the
        infragravity band; use point output at about 1 s.

        Examples
        --------
        >>> waves = WavesForcing(model)
        >>> df = waves.from_xbeach(
        ...     "xboutput.nc", xbeach_start="2022-10-08 00:00",
        ...     x_bnd=424650.0, y_bnd=1390120.0, point_index=0, dt_out=2,
        ... )
        >>> outfall_level = df["bzs"]
        """
        # Check the arguments before reading the file.
        if int(filter_order) != filter_order or filter_order < 1:
            raise ValueError("filter_order must be a positive integer.")
        filter_order = int(filter_order)
        if t_slow is None or t_slow <= 0:
            raise ValueError("t_slow must be a positive period in seconds.")
        if t_short is not None and not 0 < t_short < t_slow:
            raise ValueError("t_short must be positive and shorter than t_slow.")

        tref = utils.parse_datetime(self.model.config["tref"])
        tstart = utils.parse_datetime(self.model.config["tstart"])
        tstop = utils.parse_datetime(self.model.config["tstop"])

        required = ["pointtime", "point_zs"]
        if incoming:
            required += ["point_hh", "point_u"]

        with xr.open_dataset(nc_path, decode_times=False) as ds:
            missing = [name for name in required if name not in ds]
            if missing:
                raise KeyError(
                    f"XBeach point output variables not found: {missing}. Write "
                    "point output of zs (and hh, u for the incoming split) at "
                    "about 1 s; the global output is too coarse."
                )
            n_points = ds["point_zs"].sizes["points"]
            if not -n_points <= point_index < n_points:
                raise IndexError(
                    f"point_index {point_index} out of range for {n_points} XBeach points."
                )
            time_s = ds["pointtime"].values.astype(float)
            point = {
                name: ds[f"point_{name}"].isel(points=point_index).values.astype(float)
                for name in (["zs", "hh", "u"] if incoming else ["zs"])
            }

        dt = _uniform_time_step(time_s)
        for name, values in point.items():
            if not np.all(np.isfinite(values)):
                raise ValueError(f"The XBeach point series '{name}' has non-finite values.")

        # The filters need cut-off periods above the Nyquist period.
        shortest = t_short if t_short is not None else t_slow
        if shortest <= 2 * dt:
            raise ValueError(
                f"The filter periods must exceed twice the XBeach point time step ({2 * dt:g} s)."
            )

        step = 1
        if dt_out is not None:
            step = int(round(dt_out / dt))
            if step < 1 or not np.isclose(step * dt, dt_out):
                raise ValueError(
                    f"dt_out must be an integer multiple of the XBeach point time step ({dt:g} s)."
                )
            if t_short is not None and dt_out >= t_short / 2:
                raise ValueError("dt_out must be shorter than t_short / 2 to avoid aliasing.")

        times = pd.Timestamp(xbeach_start) + pd.to_timedelta(time_s, unit="s")
        if times[0] > tstart or times[-1] < tstop:
            raise ValueError(
                f"The XBeach run ({times[0]} to {times[-1]}) does not cover the "
                f"model period ({tstart} to {tstop})."
            )
        margin = min((tstart - times[0]).total_seconds(), (times[-1] - tstop).total_seconds())
        if margin < t_slow:
            warnings.warn(
                f"The XBeach run extends only {margin:g} s beyond the model period "
                f"(less than t_slow = {t_slow:g} s); filter edge effects can remain "
                "near tstart or tstop.",
                stacklevel=2,
            )

        def band(x: np.ndarray, slow: np.ndarray) -> np.ndarray:
            """Infragravity band: periods between t_short and t_slow."""
            fast = x if t_short is None else _lowpass(x, dt, t_short, filter_order)
            return fast - slow

        zs = point["zs"]
        zs_slow = _lowpass(zs, dt, t_slow, filter_order)
        eta_ig = band(zs, zs_slow)

        if incoming:
            if np.any(point["hh"] < MIN_DEPTH):
                raise ValueError(
                    f"The water depth at the XBeach point drops below {MIN_DEPTH} m; "
                    "choose a point that stays wet."
                )
            depth = _lowpass(point["hh"], dt, t_slow, filter_order)
            u_ig = band(point["u"], _lowpass(point["u"], dt, t_slow, filter_order))
            celerity = np.sqrt(GRAVITY * depth)
            bzi = (eta_ig * celerity + depth * u_ig) / (2 * celerity)
        else:
            bzi = eta_ig

        df = pd.DataFrame({"zs": zs, "bzs": zs_slow, "bzi": bzi}, index=times)
        df.index.name = "time"
        df = df.loc[tstart:tstop]
        if step > 1:
            keep = df.index[::step]
            if keep[-1] != df.index[-1]:
                keep = keep.append(df.index[-1:])
            df = df.loc[keep]

        # bzs goes through WaterLevelForcing for the same checks and the
        # HydroMT boundary setup; it replaces any previous boundary.
        WaterLevelForcing(self.model).from_dataframe(
            df[["bzs"]], column_name="bzs", x_bnd=x_bnd, y_bnd=y_bnd,
            out_filename=bzs_filename, invalid_value=None,
        )

        # Write bzi with exactly the rows of the bzs forcing.
        bzs_times = pd.DatetimeIndex(self.model.forcing["bzs"]["time"].values)
        bzi_rows = df["bzi"].reindex(bzs_times)
        if bzi_rows.isna().any():
            raise RuntimeError("bzi could not be aligned with the bzs times.")
        self._write_bzi(bzi_rows, tref, bzi_filename)

        return df

    def _write_bzi(self, series: pd.Series, tref, out_filename: str) -> str:
        """Write ``time [s since tref]  bzi [m]`` and register ``bzifile``."""
        time_sec = (series.index - tref).total_seconds()
        out_path = os.path.join(self.model.root, out_filename)
        np.savetxt(
            out_path, np.column_stack([time_sec, series.to_numpy()]), fmt=["%.1f", "%.4f"],
        )
        self.model.set_config("bzifile", out_filename)
        return out_path

    def from_dataframe(
        self,
        df: pd.DataFrame,
        column_name: str,
        out_filename: str = "sfincs.bzi",
    ) -> str:
        """
        Write the wave forcing from a prepared series.

        The signal is written as given: the column must already be an
        oscillation centred on zero (e.g. the ``bzi`` column returned by
        :meth:`from_xbeach`). Only ``bzifile`` is written; the boundary
        level (``bzsfile``) must be set separately with the **same times**,
        because SFINCS reads ``bzifile`` row by row against ``bzsfile``.

        Parameters
        ----------
        df : pandas.DataFrame
            Datetime index in local time (the model times) and a water-level
            oscillation column (m), centred on zero.
        column_name : str
            Oscillation column.
        out_filename : str, optional
            Output file name (default ``"sfincs.bzi"``).

        Returns
        -------
        str
            Path of the written file.

        Raises
        ------
        ValueError
            If ``column_name`` is not in ``df``.
        RuntimeError
            If no values are left within the model period.
        """
        tref = utils.parse_datetime(self.model.config["tref"])
        tstart = utils.parse_datetime(self.model.config["tstart"])
        tstop = utils.parse_datetime(self.model.config["tstop"])

        if column_name not in df.columns:
            raise ValueError(f"Column '{column_name}' not found in df.")

        serie = df[[column_name]].copy().loc[tstart:tstop]
        if serie.empty:
            raise RuntimeError("The wave series is empty within the model period.")

        time_sec = (serie.index - tref).total_seconds().astype(int)
        df_out = pd.DataFrame({"time": time_sec, "bzi": serie[column_name].values})

        out_path = os.path.join(self.model.root, out_filename)
        df_out.to_csv(out_path, sep=" ", index=False, header=False, float_format="%.6f")

        self.model.set_config("bzifile", out_filename)
        return out_path
