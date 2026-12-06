import datetime as dt
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from oceanicospy.models.xbeachpy.preprocess.waterlevel_forcing import WaterLevelForcing

INI = dt.datetime(2024, 1, 22, 12)
END = dt.datetime(2024, 1, 22, 16)


@pytest.fixture
def init(tmp_path):
    (tmp_path / "input").mkdir()
    (tmp_path / "run").mkdir()
    return SimpleNamespace(
        dict_folders={"input": str(tmp_path / "input") + "/", "run": str(tmp_path / "run") + "/"},
        ini_date=INI, end_date=END,
    )


def _uhslc(times, values):
    return pd.DataFrame({"depth[m]": values}, index=pd.DatetimeIndex(times))


class TestUHSLC:
    def test_writes_seconds_since_ini_date(self, init):
        times = pd.date_range(INI - pd.Timedelta(hours=1), END + pd.Timedelta(hours=1), freq="h")
        df = _uhslc(times, np.linspace(0.1, 0.7, len(times)))
        WaterLevelForcing(init)._UHSLC_csv_to_ascii(df, "water_levels.wl")
        data = np.loadtxt(init.dict_folders["input"] + "water_levels.wl")
        assert data[:, 0].tolist() == [0, 3600, 7200, 10800, 14400]
        assert data.shape == (5, 2)

    def test_gaps_are_kept_and_warned_by_default(self, init):
        # Every line keeps two fields: the default empty field for NaN used to
        # leave a line with the time only.
        times = pd.date_range(INI, END, freq="h")
        values = np.array([0.1, 0.2, np.nan, 0.3, 0.4])
        with pytest.warns(UserWarning, match="1 missing values written as 'nan'"):
            WaterLevelForcing(init)._UHSLC_csv_to_ascii(_uhslc(times, values), "water_levels.wl")
        lines = open(init.dict_folders["input"] + "water_levels.wl").read().splitlines()
        assert [len(l.split()) for l in lines] == [2] * 5
        assert lines[2] == "7200 nan"

    def test_gaps_are_interpolated_when_requested(self, init):
        times = pd.date_range(INI, END, freq="h")
        values = np.array([0.1, 0.2, np.nan, 0.4, 0.5])
        with pytest.warns(UserWarning, match="1 missing values filled by linear interpolation"):
            WaterLevelForcing(init)._UHSLC_csv_to_ascii(_uhslc(times, values), "water_levels.wl",
                                                        interpolate_gaps=True)
        data = np.loadtxt(init.dict_folders["input"] + "water_levels.wl")
        assert data[:, 1] == pytest.approx([0.1, 0.2, 0.3, 0.4, 0.5])

    def test_fill_values_count_as_gaps(self, init):
        times = pd.date_range(INI, END, freq="h")
        values = np.array([0.1, 0.2, -32.767, 0.3, 0.4])  # UHSLC fill value
        with pytest.warns(UserWarning, match="1 missing values"):
            WaterLevelForcing(init)._UHSLC_csv_to_ascii(_uhslc(times, values), "water_levels.wl")

    def test_window_without_valid_values_raises(self, init):
        times = pd.date_range(INI, END, freq="h")
        with pytest.raises(ValueError, match="no valid value"):
            WaterLevelForcing(init)._UHSLC_csv_to_ascii(_uhslc(times, np.full(5, np.nan)), "water_levels.wl")

    def test_series_starting_after_ini_date_raises(self, init):
        times = pd.date_range(INI + pd.Timedelta(hours=1), END, freq="h")
        with pytest.raises(ValueError, match="not at the simulation start"):
            WaterLevelForcing(init)._UHSLC_csv_to_ascii(_uhslc(times, np.zeros(len(times))), "water_levels.wl")


def _write_cecoldo(init, values, name="cecoldo.txt"):
    times = pd.date_range(INI, END, freq="h")
    header = ["Fecha [aaaa-mm-dd UT-5]", "Hora [hh:mm:ss UT-5]", "Latitud [deg]", "Longitud [deg]",
              "Estacion [#]", "Nivel_mar [m]", "QF [IODE]"]
    rows = ["\t".join(header), "\t".join(["units"] * len(header))]
    for t, v in zip(times, values):
        rows.append("\t".join([t.strftime("%Y-%m-%d"), t.strftime("%H:%M:%S"), "12.5", "-81.7", "1",
                               f"{v:.2f}", "1"]))
    with open(init.dict_folders["input"] + name, "w") as fh:
        fh.write("\n".join(rows) + "\n")
    return name


class TestCECOLDO:
    def test_wl_info_uses_output_filename(self, init):
        name = _write_cecoldo(init, [0.1, 0.2, 0.3, 0.2, 0.1])
        wl = WaterLevelForcing(init)
        wl.convert_data_from_CECOLDO("tide_cecoldo.txt", input_filename=name)
        assert wl.wl_info == {"sealevelfilepath": "tide_cecoldo.txt"}
        data = np.loadtxt(init.dict_folders["run"] + "tide_cecoldo.txt")
        assert data[:, 0].tolist() == [0, 3600, 7200, 10800, 14400]

    def test_gaps_are_kept_and_warned_by_default(self, init):
        name = _write_cecoldo(init, [0.1, 0.2, -99999.00, 0.2, 0.1])
        with pytest.warns(UserWarning, match="written as 'nan'"):
            WaterLevelForcing(init).convert_data_from_CECOLDO("tide_cecoldo.txt", input_filename=name)
        lines = open(init.dict_folders["run"] + "tide_cecoldo.txt").read().splitlines()
        assert [len(l.split()) for l in lines] == [2] * 5

    def test_gaps_are_interpolated_when_requested(self, init):
        name = _write_cecoldo(init, [0.1, 0.2, -99999.00, 0.4, 0.5])
        with pytest.warns(UserWarning, match="filled by linear interpolation"):
            WaterLevelForcing(init).convert_data_from_CECOLDO("tide_cecoldo.txt", input_filename=name,
                                                               interpolate_gaps=True)
        data = np.loadtxt(init.dict_folders["run"] + "tide_cecoldo.txt")
        assert data[:, 1] == pytest.approx(np.array([0.1, 0.2, 0.3, 0.4, 0.5]) - 0.3)
