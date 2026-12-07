import numpy as np
import pandas as pd
import pytest
import xarray as xr

hydromt_sfincs = pytest.importorskip("hydromt_sfincs")

from hydromt_sfincs import SfincsModel  # noqa: E402

from oceanicospy.models.sfincspy.preprocess.gridmaker import GridMaker  # noqa: E402
from oceanicospy.models.sfincspy.preprocess.waves_forcing import WavesForcing  # noqa: E402


# The grid has no water-level boundary cells; WaterLevelForcing warns about it.
pytestmark = pytest.mark.filterwarnings("ignore:The model has no water-level boundary cells")

GRID_KWARGS = dict(
    x0=423966, y0=1389496, dx=15, dy=15, mmax=75, nmax=65, rotation=38, epsg=32617,
)
X_BND, Y_BND = 424066.0, 1389596.0
G = 9.81
DEPTH = 3.5          # mean water depth at the XBeach point (m)
MEAN_LEVEL = 0.6     # slow mean level (m)
TIDE_AMP, TIDE_PERIOD = 0.25, 12.42 * 3600
IN_AMP, IN_PERIOD = 0.20, 100.0      # incoming infragravity wave
OUT_AMP, OUT_PERIOD = 0.10, 140.0    # reflected infragravity wave
SW_AMP, SW_PERIOD = 0.30, 10.0       # short waves
XBEACH_START = pd.Timestamp("2025-06-18 05:30")


@pytest.fixture
def model(tmp_path):
    m = SfincsModel(root=str(tmp_path / "run"), mode="w+")
    GridMaker(m).setup_grid(**GRID_KWARGS)
    m.setup_config(tref="20250618 000000", tstart="20250618 060000", tstop="20250618 080000")
    return m


def _components(t):
    """Slow level, incoming and reflected infragravity waves and short waves."""
    slow = MEAN_LEVEL + TIDE_AMP * np.sin(2 * np.pi * t / TIDE_PERIOD)
    eta_in = IN_AMP * np.cos(2 * np.pi * t / IN_PERIOD)
    eta_out = OUT_AMP * np.cos(2 * np.pi * t / OUT_PERIOD + 1.0)
    eta_sw = SW_AMP * np.cos(2 * np.pi * t / SW_PERIOD)
    return slow, eta_in, eta_out, eta_sw


def _write_point_nc(path, duration=3 * 3600, dt=1.0, variables=("zs", "hh", "u"),
                    hh_offset=0.0, time_s=None):
    """XBeach-shaped point output with linear long waves.

    Incoming waves have u = +sqrt(g/h) * eta and outgoing waves
    u = -sqrt(g/h) * eta (u positive onshore). Short waves travel onshore.
    """
    t = np.arange(0.0, duration + dt, dt) if time_s is None else np.asarray(time_s)
    slow, eta_in, eta_out, eta_sw = _components(t)
    zs = slow + eta_in + eta_out + eta_sw
    hh = np.maximum(DEPTH + zs + hh_offset, 0.01)  # XBeach depths are never negative
    u = np.sqrt(G / hh) * (eta_in - eta_out + eta_sw)
    data = {"zs": zs, "hh": hh, "u": u}
    ds = xr.Dataset(
        {f"point_{v}": (("pointtime", "points"), data[v][:, None]) for v in variables},
        coords={"pointtime": t, "pointx": ("points", [0.0]), "pointy": ("points", [0.0])},
    )
    ds.to_netcdf(path)
    return t


def _interior(df, margin=600):
    """Rows away from the window edges."""
    t0, t1 = df.index[0], df.index[-1]
    return df.loc[t0 + pd.Timedelta(seconds=margin): t1 - pd.Timedelta(seconds=margin)]


def _seconds_from_start(index):
    return (index - XBEACH_START).total_seconds().to_numpy()


def _run(model, nc_path, **kwargs):
    kwargs.setdefault("xbeach_start", XBEACH_START)
    return WavesForcing(model).from_xbeach(str(nc_path), x_bnd=X_BND, y_bnd=Y_BND, **kwargs)


class TestBandSplit:
    def test_bzs_recovers_the_slow_level(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc)
        df = _interior(_run(model, nc))
        slow, *_ = _components(_seconds_from_start(df.index))
        np.testing.assert_allclose(df["bzs"], slow, atol=5e-3)

    def test_bzi_is_only_the_incoming_infragravity_wave(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc)
        df = _interior(_run(model, nc))
        _, eta_in, _, _ = _components(_seconds_from_start(df.index))
        np.testing.assert_allclose(df["bzi"], eta_in, atol=1e-2)

    def test_without_split_bzi_is_the_total_infragravity_signal(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc, variables=("zs",))
        df = _interior(_run(model, nc, incoming=False))
        _, eta_in, eta_out, _ = _components(_seconds_from_start(df.index))
        np.testing.assert_allclose(df["bzi"], eta_in + eta_out, atol=1e-2)

    def test_short_waves_are_kept_when_t_short_is_none(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc, variables=("zs",))
        df = _interior(_run(model, nc, incoming=False, t_short=None))
        _, eta_in, eta_out, eta_sw = _components(_seconds_from_start(df.index))
        np.testing.assert_allclose(df["bzi"], eta_in + eta_out + eta_sw, atol=1e-2)


class TestFiles:
    def test_bzi_has_the_same_rows_and_times_as_bzs(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc)
        _run(model, nc)

        bzs_times = pd.DatetimeIndex(model.forcing["bzs"]["time"].values)
        bzi = np.loadtxt(f"{model.root}/sfincs.bzi")
        tref = pd.Timestamp("2025-06-18 00:00")
        assert bzi.shape == (bzs_times.size, 2)
        np.testing.assert_allclose(bzi[:, 0], (bzs_times - tref).total_seconds())
        assert model.config["bzifile"] == "sfincs.bzi"

    def test_returns_series_within_the_model_period(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc)
        df = _run(model, nc)
        assert list(df.columns) == ["zs", "bzs", "bzi"]
        assert df.index[0] == pd.Timestamp("2025-06-18 06:00")
        assert df.index[-1] == pd.Timestamp("2025-06-18 08:00")

    def test_bzs_written_through_waterlevel_forcing(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc)
        df = _run(model, nc)
        bzs = model.forcing["bzs"].to_pandas().iloc[:, 0]
        np.testing.assert_allclose(bzs.to_numpy(), df["bzs"].to_numpy())

    def test_dt_out_subsamples_and_keeps_tstop(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc)
        df = _run(model, nc, dt_out=7)
        steps = np.diff(df.index.values[:-1]).astype("timedelta64[s]").astype(int)
        assert np.all(steps == 7)
        assert df.index[-1] == pd.Timestamp("2025-06-18 08:00")
        bzi = np.loadtxt(f"{model.root}/sfincs.bzi")
        assert bzi.shape[0] == len(df)


class TestTimeReference:
    def test_xbeach_start_sets_the_dates(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc)
        start = XBEACH_START - pd.Timedelta(minutes=10)
        df = _run(model, nc, xbeach_start=start)
        t = (df.index - start).total_seconds().to_numpy()
        slow, eta_in, eta_out, eta_sw = _components(t)
        np.testing.assert_allclose(df["zs"], slow + eta_in + eta_out + eta_sw, atol=1e-9)

    def test_raises_when_run_does_not_cover_the_model_period(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc, duration=3600)
        with pytest.raises(ValueError, match="does not cover"):
            _run(model, nc)

    def test_warns_when_margin_is_shorter_than_t_slow(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc, duration=2 * 3600 + 200)
        with pytest.warns(UserWarning, match="edge effects"):
            _run(model, nc, xbeach_start=pd.Timestamp("2025-06-18 05:59"))


class TestErrors:
    def test_raises_when_point_output_is_missing(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc, variables=("zs",))
        with pytest.raises(KeyError, match="point_hh"):
            _run(model, nc)

    def test_raises_when_point_index_is_out_of_range(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc)
        with pytest.raises(IndexError):
            _run(model, nc, point_index=3)

    def test_raises_when_time_step_varies(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        t = np.arange(0.0, 3 * 3600 + 1)
        t[5000:] += 0.5
        _write_point_nc(nc, time_s=t)
        with pytest.raises(ValueError, match="constant"):
            _run(model, nc)

    def test_raises_when_point_is_dry(self, model, tmp_path):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc, hh_offset=-DEPTH - 0.4)
        with pytest.raises(ValueError, match="stays wet"):
            _run(model, nc)

    @pytest.mark.parametrize(
        "kwargs, message",
        [
            (dict(t_short=300.0), "shorter than t_slow"),
            (dict(t_short=1.5), "twice the XBeach point time step"),
            (dict(dt_out=2.5), "integer multiple"),
            (dict(dt_out=13), "aliasing"),
            (dict(filter_order=0), "positive integer"),
        ],
    )
    def test_raises_on_invalid_parameters(self, model, tmp_path, kwargs, message):
        nc = tmp_path / "xb.nc"
        _write_point_nc(nc)
        with pytest.raises(ValueError, match=message):
            _run(model, nc, **kwargs)
