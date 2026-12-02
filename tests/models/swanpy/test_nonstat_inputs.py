"""
Non-stationary wind and water-level inputs for SWAN.

SWAN uses only the first field of a time-varying input unless the INPGRID
command carries ``NONSTAT tbeginp deltinp unit tendinp``; the READINP command
must also skip the date line written before each field (``nhedt = 1``). The
wind field must be written south to north because it is read with ``idla = 3``.
"""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import shutil

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from oceanicospy.models.swanpy.preprocess import WindForcing, WaterLevelForcing
from oceanicospy.models.swanpy.preprocess._timing import nonstat_time_info, read_ascii_times
from oceanicospy import utils

TEMPLATE = Path(__file__).resolve().parents[3] / "data/model_config_templates/swan/run_base_nonstat.swn"


@pytest.fixture
def case(tmp_path):
    folders = {}
    for name in ("input", "run"):
        (tmp_path / name / "domain_01").mkdir(parents=True)
        folders[name] = f"{tmp_path / name}/"
    return SimpleNamespace(dict_folders=folders, ini_date=datetime(2022, 10, 2, 0),
                           end_date=datetime(2022, 10, 2, 3))


@pytest.fixture
def era5_file(case):
    """ERA5-like file: latitude descending (as delivered), u10 = latitude, v10 = -longitude."""
    lat = np.array([12.9, 12.6, 12.3])
    lon = np.array([278.0, 278.3])
    time = pd.date_range("2022-10-02 00:00", periods=4, freq="h")
    u = np.broadcast_to(lat[None, :, None], (4, 3, 2)) + np.arange(4)[:, None, None] * 100
    v = -np.broadcast_to(lon[None, None, :], (4, 3, 2))
    ds = xr.Dataset({"u10": (("valid_time", "latitude", "longitude"), u),
                     "v10": (("valid_time", "latitude", "longitude"), v)},
                    coords={"valid_time": time, "latitude": lat, "longitude": lon})
    path = Path(case.dict_folders["input"]) / "domain_01" / "winds_era5.nc"
    ds.to_netcdf(path)
    return path.name


def test_nonstat_time_info():
    t = pd.date_range("2022-10-02", periods=217, freq="h")
    assert nonstat_time_info(t, "wind") == {"wind_ini_date": "20221002.000000",
                                            "wind_end_date": "20221011.000000",
                                            "wind_dt_min": "60"}


def test_nonstat_time_info_rejects_irregular_step():
    t = pd.DatetimeIndex(["2022-10-02 00:00", "2022-10-02 01:00", "2022-10-02 03:00"])
    with pytest.raises(ValueError):
        nonstat_time_info(t, "wl")


def test_era5_wind_written_south_to_north_with_time_info(case, era5_file):
    wind = WindForcing(init=case, domain_number=1, wind_info={}, share_winds=True, use_link=False)
    info = wind.write_ERA5_ascii(era5_file, "winds.wnd")

    lines = (Path(case.dict_folders["input"]) / "domain_01" / "winds.wnd").read_text().splitlines()
    assert lines[0] == "20221002.0000"
    # first block: 3 rows of u (south first) then 3 rows of v
    u_rows = [float(l.split()[0]) for l in lines[1:4]]
    assert u_rows == pytest.approx([12.3, 12.6, 12.9])
    assert [float(x) for x in lines[4].split()] == pytest.approx([-278.0, -278.3])
    # second time step starts after 1 + 6 lines
    assert lines[7] == "20221002.0100"
    assert float(lines[8].split()[0]) == pytest.approx(112.3)

    assert info["wind_ini_date"] == "20221002.000000"
    assert info["wind_end_date"] == "20221002.030000"
    assert info["wind_dt_min"] == "60"
    assert list(read_ascii_times(Path(case.dict_folders["input"]) / "domain_01" / "winds.wnd",
                                 "%Y%m%d.%H%M")) == list(pd.date_range("2022-10-02", periods=4, freq="h"))


def _water_level_case(case):
    bot = np.array([[10.0, 5.0], [2.0, -1.0]])
    np.savetxt(Path(case.dict_folders["input"]) / "domain_01" / "test.bot", bot)
    idx = pd.date_range("2022-10-01 22:00", "2022-10-02 05:00", freq="h")
    return pd.DataFrame({"depth[m]": np.linspace(0.1, 0.8, len(idx))}, index=idx)


def test_water_level_time_info(case):
    df = _water_level_case(case)
    wl = WaterLevelForcing(init=case, domain_number=1, wl_info={}, share_wl=False, use_link=False)
    info = wl.write_UHSLC_ascii(df, "water_levels.wl", detrend_wl=False)
    assert info["wl_ini_date"] == "20221002.000000"
    assert info["wl_end_date"] == "20221002.030000"
    assert info["wl_dt_min"] == "60"
    text = (Path(case.dict_folders["input"]) / "domain_01" / "water_levels.wl").read_text()
    assert text.count("20221002 0") == 4


def test_water_level_with_gaps_raises(case):
    df = _water_level_case(case)
    df.loc["2022-10-02 01:00", "depth[m]"] = np.nan
    wl = WaterLevelForcing(init=case, domain_number=1, wl_info={}, share_wl=False, use_link=False)
    with pytest.raises(ValueError, match="missing values"):
        wl.write_UHSLC_ascii(df, "water_levels.wl", detrend_wl=False)


def test_template_lines_are_nonstationary(case, era5_file):
    swn = Path(case.dict_folders["run"]) / "domain_01" / "run.swn"
    shutil.copy(TEMPLATE, swn)
    wind_info = dict(lon_ll_corner_wind=278, lat_ll_corner_wind=12.3, nx_wind=1, ny_wind=2,
                     dx_wind=0.3, dy_wind=0.3)
    wind = WindForcing(init=case, domain_number=1, wind_info=wind_info, use_link=False)
    wind.write_ERA5_ascii(era5_file, "winds.wnd")
    wind.fill_wind_section()

    df = _water_level_case(case)
    wl_info = dict(lon_ll_corner_wl=278, lat_ll_corner_wl=12.3, nx_wl=1, ny_wl=1, dx_wl=0.1, dy_wl=0.1)
    wl = WaterLevelForcing(init=case, domain_number=1, wl_info=wl_info, share_wl=False, use_link=False)
    wl.write_UHSLC_ascii(df, "water_levels.wl", detrend_wl=False)
    wl.fill_wl_section()

    lines = swn.read_text().splitlines()
    assert "INP WIND REG 278 12.3 0. 1 2 0.3 0.3 NONSTAT 20221002.000000 60 MIN 20221002.030000" in lines
    assert "READ WIND 1 '../../input/domain_01/winds.wnd' 3 0 1 0 FREE" in lines
    assert ("INP WLEV REG 278 12.3 0. 1 1 0.1 0.1 EXC -9999. NONSTAT 20221002.000000 60 MIN "
            "20221002.030000") in lines
    # scalar field: no nhedvec (SWAN rejects a fourth number before FREE for WLEV)
    assert "READ WLEV 1 '../../input/domain_01/water_levels.wl' 3 0 1 FREE" in lines
