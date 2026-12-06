import datetime as dt
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from oceanicospy.models.xbeachpy.preprocess import wind_forcing as wf_module
from oceanicospy.models.xbeachpy.preprocess.wind_forcing import WindForcing

# ---------------------------------------------------------------------------
# Synthetic ERA5-like file: 3x3 grid around San Andrés, hourly, 3 time steps.
# u grows linearly with longitude and v is zero, so the bilinear value at a
# point between nodes is known exactly and the direction is 270 (from west).
# ---------------------------------------------------------------------------

INI = dt.datetime(2024, 1, 22, 12)
END = dt.datetime(2024, 1, 22, 14)
LONS_180 = np.array([-81.75, -81.50, -81.25])
LATS_DESC = np.array([12.75, 12.50, 12.25])  # ERA5 latitude is descending


def _u_of_lon(lon_180):
    return 10.0 + 4.0 * (lon_180 - LONS_180[0])  # 10 m/s at the west edge, +1 m/s per 0.25 deg


def _era5_dataset(lons, times, u_offset=0.0):
    lon_180 = np.where(lons > 180, lons - 360, lons)
    u_row = _u_of_lon(lon_180) + u_offset
    u = np.broadcast_to(u_row, (len(times), len(LATS_DESC), len(lons))).copy()
    v = np.zeros_like(u)
    return xr.Dataset(
        {"u10": (("valid_time", "latitude", "longitude"), u),
         "v10": (("valid_time", "latitude", "longitude"), v)},
        coords={"valid_time": times, "latitude": LATS_DESC, "longitude": lons},
    )


@pytest.fixture
def init(tmp_path):
    (tmp_path / "input").mkdir()
    (tmp_path / "run").mkdir()
    return SimpleNamespace(
        dict_folders={"input": str(tmp_path / "input") + "/", "run": str(tmp_path / "run") + "/"},
        ini_date=INI, end_date=END,
    )


def _write(init, ds, name="winds_era5.nc"):
    ds.to_netcdf(init.dict_folders["input"] + name)
    return name


def _read_wnd(init, name="winds.wnd"):
    return np.loadtxt(init.dict_folders["input"] + name, ndmin=2)


HOURLY = pd.date_range(INI, END, freq="h")


class TestLongitudeConvention:
    @pytest.mark.parametrize("lons", [LONS_180, LONS_180 + 360], ids=["file_-180_180", "file_0_360"])
    @pytest.mark.parametrize("lon_target", [-81.625, 278.375], ids=["target_negative", "target_0_360"])
    def test_same_point_for_any_convention(self, init, lons, lon_target):
        # Before, a -180..180 file with a negative target picked the eastern
        # edge of the box (+360 put the target outside the grid).
        name = _write(init, _era5_dataset(lons, HOURLY))
        WindForcing(init)._ERA5_nc_to_ascii(name, "winds.wnd", lon_target=lon_target, lat_target=12.5)
        speed = _read_wnd(init)[:, 1]
        assert speed == pytest.approx(_u_of_lon(-81.625))

    def test_point_outside_grid_raises(self, init):
        name = _write(init, _era5_dataset(LONS_180, HOURLY))
        with pytest.raises(ValueError, match="outside the ERA5 grid"):
            WindForcing(init)._ERA5_nc_to_ascii(name, "winds.wnd", lon_target=-80.0, lat_target=12.5)


class TestInterpolationAndDirection:
    def test_bilinear_value_between_nodes(self, init):
        name = _write(init, _era5_dataset(LONS_180, HOURLY))
        WindForcing(init)._ERA5_nc_to_ascii(name, "winds.wnd", lon_target=-81.6, lat_target=12.4)
        assert _read_wnd(init)[:, 1] == pytest.approx(_u_of_lon(-81.6))

    @pytest.mark.parametrize("u, v, expected", [(5.0, 0.0, 270.0), (0.0, 5.0, 180.0), (-5.0, 0.0, 90.0), (0.0, -5.0, 0.0)])
    def test_nautical_direction(self, init, u, v, expected):
        ds = _era5_dataset(LONS_180, HOURLY)
        ds["u10"][:] = u
        ds["v10"][:] = v
        name = _write(init, ds)
        WindForcing(init)._ERA5_nc_to_ascii(name, "winds.wnd", lon_target=-81.5, lat_target=12.5)
        direction = _read_wnd(init)[:, 2] % 360
        assert direction == pytest.approx(expected % 360)

    def test_missing_values_raise(self, init):
        ds = _era5_dataset(LONS_180, HOURLY)
        ds["u10"][:, :, 0] = np.nan  # e.g. a land cell west of the point
        name = _write(init, ds)
        with pytest.raises(ValueError, match="missing values"):
            WindForcing(init)._ERA5_nc_to_ascii(name, "winds.wnd", lon_target=-81.6, lat_target=12.5)


class TestTimeAxis:
    def test_seconds_since_ini_date(self, init):
        times = pd.date_range(INI - pd.Timedelta(hours=2), END + pd.Timedelta(hours=2), freq="h")
        name = _write(init, _era5_dataset(LONS_180, times))
        WindForcing(init)._ERA5_nc_to_ascii(name, "winds.wnd", lon_target=-81.5, lat_target=12.5)
        assert _read_wnd(init)[:, 0].tolist() == [0, 3600, 7200]

    def test_series_starting_after_ini_date_raises(self, init):
        # e.g. a UTC file read as local time: the series would be shifted.
        times = pd.date_range(INI + pd.Timedelta(hours=1), END + pd.Timedelta(hours=5), freq="h")
        name = _write(init, _era5_dataset(LONS_180, times))
        with pytest.raises(ValueError, match="not at the simulation start"):
            WindForcing(init)._ERA5_nc_to_ascii(name, "winds.wnd", lon_target=-81.5, lat_target=12.5)

    def test_series_ending_before_end_date_raises(self, init):
        times = pd.date_range(INI, END - pd.Timedelta(hours=1), freq="h")
        name = _write(init, _era5_dataset(LONS_180, times))
        with pytest.raises(ValueError, match="before the simulation end"):
            WindForcing(init)._ERA5_nc_to_ascii(name, "winds.wnd", lon_target=-81.5, lat_target=12.5)


class TestPreparedFile:
    def test_writer_defaults_to_localtime_file(self, init, monkeypatch):
        monkeypatch.setattr(wf_module, "download_era5_winds", lambda *a, **k: None)
        _write(init, _era5_dataset(LONS_180, HOURLY), "winds_era5_localtime.nc")
        wind = WindForcing(init)
        wind.get_winds_from_ERA5(utc_offset_hours=-5, filename="winds_era5.nc", format_localtime=True)
        assert wind.wind_nc_filename == "winds_era5_localtime.nc"
        wind.write_ERA5_ascii(lon_target=-81.5, lat_target=12.5)
        assert _read_wnd(init).shape == (3, 3)

    def test_writer_rejects_other_file(self, init, monkeypatch):
        monkeypatch.setattr(wf_module, "download_era5_winds", lambda *a, **k: None)
        wind = WindForcing(init)
        wind.get_winds_from_ERA5(utc_offset_hours=-5, filename="winds_era5.nc", format_localtime=True)
        with pytest.raises(ValueError, match="shifts the wind series in time"):
            wind.write_ERA5_ascii("winds_era5.nc", lon_target=-81.5, lat_target=12.5)

    def test_cmds_product_is_passed_to_the_downloader(self, init, monkeypatch):
        calls = {}
        monkeypatch.setattr(wf_module, "download_cmds_winds", lambda *a, **k: calls.update(k))
        WindForcing(init).get_winds_from_CMDS(utc_offset_hours=-5, product="my")
        assert calls["product"] == "my"
