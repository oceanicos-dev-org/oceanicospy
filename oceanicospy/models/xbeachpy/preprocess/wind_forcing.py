import xarray as xr
import pandas as pd
import numpy as np
import glob as glob

from pathlib import Path

from .... import utils
from ....utils.wind import download_era5_winds, download_cmds_winds
from ._timing import seconds_since_start


class WindForcing:
    """
    Preprocess wind forcing files for XBeach.

    Parameters
    ----------
    init : object
        Project initialization object.  Must provide ``init.ini_date``,
        ``init.end_date``, and ``init.dict_folders`` with keys
        ``"input"`` and ``"run"``.
    input_filename : str or None, optional
        Name of a pre-existing wind file in the input folder.
    wind_info : dict or None, optional
        Dictionary containing spatial wind domain information.  Required
        by the download and conversion methods.  Expected keys:
        ``lon_ll_corner_wind``, ``lat_ll_corner_wind``, ``nx_wind``,
        ``ny_wind``, ``dx_wind``, ``dy_wind``.
    use_link : bool or None, optional
        If ``True``, deploy wind files as symbolic links.
        If ``False``, copy them physically.
        If ``None``, no file deployment is performed.
    """

    def __init__(self, init, input_filename=None, wind_info=None, use_link=None):
        self.init = init
        self.input_filename = input_filename
        self.wind_info = wind_info
        self.use_link = use_link
        # NetCDF file expected by the ASCII writers, set by get_winds_from_*
        # (the "_localtime" file when format_localtime=True).
        self.wind_nc_filename = None
        print(f'\n*** Initializing winds ***\n')

    def _download_ERA5(self, utc_offset_hours, filepath=None, format_localtime=False):
        """
        Download ERA5 wind data for the specified region and time period.

        Parameters
        ----------
        utc_offset_hours : int
            Time difference to UTC in hours for local time conversion.
        filepath : str or None, optional
            Full path where the downloaded ERA5 file will be saved.
        format_localtime : bool, optional
            If True, formats the time in local time. Defaults to False.
        """
        download_era5_winds(self.wind_info, self.init.ini_date, self.init.end_date, utc_offset_hours, filepath, format_localtime)

    def _download_CMDS(self, utc_offset_hours, filepath=None, format_localtime=False, product="nrt"):
        """
        Download CMDS wind data for the specified region and time period.

        Parameters
        ----------
        utc_offset_hours : int
            Time difference to UTC in hours for local time conversion.
        filepath : str or None, optional
            Full path where the downloaded CMDS file will be saved.
        format_localtime : bool, optional
            If True, formats the time in local time. Defaults to False.
        product : str, optional
            CMEMS wind stream: ``"nrt"`` (default, near-real-time) or ``"my"``
            (multi-year reprocessed, for past periods).
        """
        download_cmds_winds(self.wind_info, self.init.ini_date, self.init.end_date, utc_offset_hours, filepath,
                            format_localtime, product=product)

    def get_winds_from_ERA5(self, utc_offset_hours, filename='winds_era5.nc', format_localtime=False, override=False):
        """
        Download ERA5 wind data, or skip if already present.

        Checks if the ERA5 NetCDF file exists in the input directory.  If not,
        downloads it using the parameters in ``self.wind_info``.

        Parameters
        ----------
        utc_offset_hours : int
            Time difference to UTC in hours for local time conversion.
        filename : str, optional
            Name of the ERA5 NetCDF output file. Defaults to
            ``'winds_era5.nc'``.
        format_localtime : bool, optional
            If True, formats the time in local time. Defaults to False.
        override : bool, optional
            If ``True``, re-downloads the file even if it already exists.
            Defaults to ``False``.
        """
        filepath = f"{self.init.dict_folders['input']}{filename}"
        file_exists = utils.verify_file(filepath)

        if not file_exists or override:
            self._download_ERA5(utc_offset_hours, filepath=filepath, format_localtime=format_localtime)
        else:
            print("\t ERA5 wind data already exists, skipping download")
        self.wind_nc_filename = self._expected_nc_filename(filename, format_localtime)

    def get_winds_from_CMDS(self, utc_offset_hours, filename='winds_cmds.nc', format_localtime=False, override=False,
                            product='nrt'):
        """
        Download CMDS wind data, or skip if already present.

        Checks if the CMDS NetCDF file exists in the input directory.  If not,
        downloads it using the parameters in ``self.wind_info``.

        Parameters
        ----------
        utc_offset_hours : int
            Time difference to UTC in hours for local time conversion.
        filename : str, optional
            Name of the CMDS NetCDF output file. Defaults to
            ``'winds_cmds.nc'``.
        format_localtime : bool, optional
            If True, formats the time in local time. Defaults to False.
        override : bool, optional
            If ``True``, re-downloads the file even if it already exists.
            Defaults to ``False``.
        product : str, optional
            CMEMS wind stream: ``"nrt"`` (default, near-real-time) or ``"my"``
            (multi-year reprocessed). Use ``"my"`` for periods older than the
            near-real-time archive.
        """
        filepath = f"{self.init.dict_folders['input']}{filename}"
        file_exists = utils.verify_file(filepath)

        if not file_exists or override:
            self._download_CMDS(utc_offset_hours, filepath=filepath, format_localtime=format_localtime, product=product)
        else:
            print("\t CMDS wind data already exists, skipping download")
        self.wind_nc_filename = self._expected_nc_filename(filename, format_localtime)

    @staticmethod
    def _expected_nc_filename(filename, format_localtime):
        """Name of the NetCDF file the downloaders leave for the ASCII writers."""
        if format_localtime:
            path = Path(filename)
            return f"{path.stem}_localtime{path.suffix}"
        return filename

    def _resolve_nc_filename(self, nc_filename):
        """
        Return the NetCDF file to convert, defaulting to the one set by get_winds_from_*.

        Raises
        ------
        ValueError
            If no file is given and none was set, or if the given file is not the
            one get_winds_from_* prepared (e.g. the UTC file instead of the
            ``_localtime`` one), which would shift the series in time.
        """
        if nc_filename is None:
            if self.wind_nc_filename is None:
                raise ValueError("No wind NetCDF file given and none set by get_winds_from_ERA5/CMDS.")
            return self.wind_nc_filename
        if self.wind_nc_filename is not None and nc_filename != self.wind_nc_filename:
            raise ValueError(
                f"get_winds_from_* prepared '{self.wind_nc_filename}', but '{nc_filename}' was given. "
                "Using another file (e.g. the UTC one instead of the '_localtime' one) shifts the wind "
                "series in time; omit the argument to use the prepared file."
            )
        return nc_filename

    def _ERA5_nc_to_ascii(self, era5_filename, ascii_filename, lon_target=None, lat_target=None):
        """
        Convert ERA5 wind data from a NetCDF file to XBeach ASCII format.

        Reads ``u10`` and ``v10`` from the NetCDF file, clips to the
        simulation period, computes wind speed and nautical direction, and
        writes a space-separated time-series file suitable for XBeach.

        Parameters
        ----------
        era5_filename : str
            Name of the ERA5 NetCDF file (``u10``, ``v10``, ``valid_time``)
            located in the input folder.
        ascii_filename : str
            Name of the output ASCII file to write in the input folder.
        lon_target : float
            Target longitude for single-point extraction.
        lat_target : float
            Target latitude for single-point extraction.

        Raises
        ------
        ValueError
            If ``lon_target`` or ``lat_target`` is ``None`` or outside the grid,
            if the interpolated wind has missing values, or if the data do not
            cover the simulation period (see :meth:`_nc_to_ascii`).
        """
        self._nc_to_ascii(era5_filename, ascii_filename, 'u10', 'v10', lon_target, lat_target, 'ERA5')

    def _CMDS_nc_to_ascii(self, cmds_filename, ascii_filename, lon_target=None, lat_target=None):
        """
        Convert CMDS wind data from a NetCDF file to XBeach ASCII format.

        Reads ``eastward_wind`` and ``northward_wind`` from the NetCDF file,
        clips to the simulation period, computes wind speed and nautical
        direction, and writes a space-separated time-series file suitable
        for XBeach.

        Parameters
        ----------
        cmds_filename : str
            Name of the CMDS NetCDF file (``eastward_wind``, ``northward_wind``,
            ``time``) located in the input folder.
        ascii_filename : str
            Name of the output ASCII file to write in the input folder.
        lon_target : float
            Target longitude for single-point extraction.
        lat_target : float
            Target latitude for single-point extraction.

        Raises
        ------
        ValueError
            If ``lon_target`` or ``lat_target`` is ``None`` or outside the grid,
            if the interpolated wind has missing values, or if the data do not
            cover the simulation period (see :meth:`_nc_to_ascii`).
        """
        self._nc_to_ascii(cmds_filename, ascii_filename, 'eastward_wind', 'northward_wind',
                          lon_target, lat_target, 'CMDS')

    def _nc_to_ascii(self, nc_filename, ascii_filename, u_name, v_name, lon_target, lat_target, source):
        """
        Write the XBeach wind file (time, speed, nautical direction) at one point.

        The u and v components are interpolated bilinearly to the target point
        and only then converted to speed and direction, so the direction is not
        averaged across the 0/360 discontinuity. The target longitude is brought
        to the convention of the file (0-360 or -180-180) before interpolating.

        Parameters
        ----------
        nc_filename : str
            NetCDF wind file in the input folder.
        ascii_filename : str
            Output ASCII file to write in the input folder.
        u_name, v_name : str
            Names of the eastward and northward wind components.
        lon_target, lat_target : float
            Target point, in either longitude convention.
        source : str
            Data source, used in the error messages (``"ERA5"`` or ``"CMDS"``).

        Raises
        ------
        ValueError
            If the target point is not given or falls outside the grid of the
            file, if the interpolated wind has missing values, or if the series
            does not cover the simulation period.
        """
        if lon_target is None or lat_target is None:
            raise ValueError(f"lon_target and lat_target must be specified for {source} wind extraction.")

        ds = xr.load_dataset(f'{self.init.dict_folders["input"]}{nc_filename}', engine='netcdf4')
        lon_name = 'longitude' if 'longitude' in ds.coords else 'lon'
        lat_name = 'latitude' if 'latitude' in ds.coords else 'lat'
        time_name = 'time' if 'time' in ds.coords else 'valid_time'
        # Interpolation needs ascending coordinates (ERA5 latitude is descending).
        ds = ds.sortby([lat_name, lon_name])

        # Bring the target longitude to the convention of the file. Requests made
        # with negative longitudes return -180-180 files, so a fixed +360 would
        # fall outside the grid and silently pick its eastern edge.
        lons = ds[lon_name].values
        lon_target = float(lon_target) % 360 if lons.max() > 180 else ((float(lon_target) + 180) % 360) - 180
        lats = ds[lat_name].values
        if not (lons.min() <= lon_target <= lons.max() and lats.min() <= lat_target <= lats.max()):
            raise ValueError(
                f"Target point ({lon_target}, {lat_target}) is outside the {source} grid "
                f"(lon {lons.min()} to {lons.max()}, lat {lats.min()} to {lats.max()})."
            )

        times = pd.to_datetime(ds[time_name].values)
        mask = (times >= self.init.ini_date) & (times <= self.init.end_date)
        time_to_write = seconds_since_start(times[mask], self.init.ini_date, self.init.end_date, f"{source} wind")

        point = ds[[u_name, v_name]].isel({time_name: mask}).interp(
            {lon_name: lon_target, lat_name: lat_target}, method='linear'
        )
        u10, v10 = point[u_name].values, point[v_name].values
        if np.isnan(u10).any() or np.isnan(v10).any():
            raise ValueError(
                f"{source} wind has missing values at ({lon_target}, {lat_target}) "
                "(e.g. a land cell next to the point); XBeach cannot read NaN."
            )

        wind_speed = np.sqrt(u10 ** 2 + v10 ** 2)
        wind_dir_naut = (270 - np.degrees(np.arctan2(v10, u10))) % 360
        df_to_save = pd.DataFrame({'Time': time_to_write, 'Vel': wind_speed, 'Dir': wind_dir_naut})
        df_to_save.to_csv(f'{self.init.dict_folders["input"]}{ascii_filename}', sep=' ', header=False, index=False)

    def write_ERA5_ascii(self, era5_filename=None, ascii_filename='winds.wnd', lon_target=None, lat_target=None):
        """
        Convert ERA5 wind data to XBeach ASCII format and deploy it to the run folder.

        Converts the ERA5 NetCDF wind file to ASCII format and places the
        result in the run folder either as a symbolic link or a physical copy,
        depending on ``self.use_link``.

        Parameters
        ----------
        era5_filename : str or None, optional
            Name of the ERA5 NetCDF wind file in the input folder. Defaults to
            the file prepared by :meth:`get_winds_from_ERA5` (the ``_localtime``
            file when ``format_localtime=True``); a different name raises a
            ``ValueError`` to avoid shifting the series in time.
        ascii_filename : str, optional
            Name of the output ASCII file to generate and deploy. Defaults to
            ``'winds.wnd'``.
        lon_target : float or None, optional
            Target longitude for single-point extraction.
        lat_target : float or None, optional
            Target latitude for single-point extraction.

        Returns
        -------
        dict or None
            Updated wind information dictionary if ``self.wind_info`` is not
            ``None``, otherwise ``None``.
        """
        input_dir = self.init.dict_folders["input"]
        run_dir = self.init.dict_folders["run"]

        era5_filename = self._resolve_nc_filename(era5_filename)
        self._ERA5_nc_to_ascii(era5_filename, ascii_filename, lon_target, lat_target)
        print(f"\t ERA5 wind data converted to ASCII format and saved as {ascii_filename}")

        utils.deploy_input_file(ascii_filename, input_dir, run_dir, self.use_link)

        if self.wind_info is not None:
            self.wind_info.update({"windfilepath": ascii_filename})
            return self.wind_info
        return None

    def write_CMDS_ascii(self, cmds_filename=None, ascii_filename='winds.wnd', lon_target=None, lat_target=None):
        """
        Convert CMDS wind data to XBeach ASCII format and deploy it to the run folder.

        Converts the CMDS NetCDF wind file to ASCII format and places the
        result in the run folder either as a symbolic link or a physical copy,
        depending on ``self.use_link``.

        Parameters
        ----------
        cmds_filename : str or None, optional
            Name of the CMDS NetCDF wind file in the input folder. Defaults to
            the file prepared by :meth:`get_winds_from_CMDS` (the ``_localtime``
            file when ``format_localtime=True``); a different name raises a
            ``ValueError`` to avoid shifting the series in time.
        ascii_filename : str, optional
            Name of the output ASCII file to generate and deploy. Defaults to
            ``'winds.wnd'``.
        lon_target : float or None, optional
            Target longitude for single-point extraction.
        lat_target : float or None, optional
            Target latitude for single-point extraction.

        Returns
        -------
        dict or None
            Updated wind information dictionary if ``self.wind_info`` is not
            ``None``, otherwise ``None``.
        """
        input_dir = self.init.dict_folders["input"]
        run_dir = self.init.dict_folders["run"]

        cmds_filename = self._resolve_nc_filename(cmds_filename)
        self._CMDS_nc_to_ascii(cmds_filename, ascii_filename, lon_target, lat_target)
        print(f"\t CMDS wind data converted to ASCII format and saved as {ascii_filename}")

        utils.deploy_input_file(ascii_filename, input_dir, run_dir, self.use_link)

        if self.wind_info is not None:
            self.wind_info.update({"windfilepath": ascii_filename})
            return self.wind_info
        return None

    def fill_wind_section(self):
        """
        Write wind configuration into the XBeach params file.

        Raises
        ------
        ValueError
            No wind information is available in ``self.wind_info`` to fill the params file.
        """

        if self.wind_info == None:
            raise ValueError("No wind information available to fill in params file.")

        print('\n*** Adding/Editing winds information in params file ***\n')
        utils.fill_files(f'{self.init.dict_folders["run"]}params.txt', self.wind_info)
