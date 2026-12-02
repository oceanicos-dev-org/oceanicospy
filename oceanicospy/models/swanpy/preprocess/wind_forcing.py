import xarray as xr
import numpy as np
import pandas as pd
import glob as glob

from .... import utils
from ....utils.wind import download_era5_winds, download_cmds_winds
from ._timing import nonstat_time_info, read_ascii_times

WIND_TIME_FORMAT = '%Y%m%d.%H%M'

class WindForcing:
    """
    Utility class for generating and managing wind forcing files for SWAN.

    Parameters
    ----------
    init : object
        An initialization object containing configuration data and folder paths.
    domain_number : int
        Identifier for the domain being processed.
    wind_info : dict or None, optional
        Dictionary containing spatial wind information. If None, winds must be provided via `filename`.
    filename : str or None, optional
        Path to the file containing wind data. If None, wind must be provided via `wind_info`.
    share_winds : bool, optional
        If True, shares wind data across domains. Defaults to True.
    use_link : bool or None, optional
        If True, creates symbolic links for wind files instead of copying them.
        If False, copies the files. If None, no file placement is performed.
    """

    def __init__(self,init,domain_number,wind_info=None,filename=None,share_winds=True,use_link=None):
        self.init = init
        self.domain_number = domain_number
        self.wind_info = wind_info
        self.filename = filename
        self.share_winds = share_winds
        self.use_link = use_link
        print(f'\n*** Initializing winds for domain {self.domain_number} ***\n')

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
        """
        download_cmds_winds(self.wind_info, self.init.ini_date, self.init.end_date, utc_offset_hours, filepath,
                            format_localtime, product=product)

    def _ERA5_nc_to_ascii(self,era5_filename,ascii_filename):
        """
        Converts ERA5 wind data from a NetCDF file to a custom ASCII format.
        Parameters
        ----------
        era5_filename : str
            Name of the ERA5 NetCDF file containing wind data (u10, v10, valid_time).
        ascii_filename : str
            Name of the output ASCII file to write the formatted wind data.
        """

        ds_era5 = xr.load_dataset(f'{self.init.dict_folders["input"]}domain_0{self.domain_number}/{era5_filename}',engine='netcdf4')
        ds_era5 = self._south_to_north(ds_era5)

        v10 = ds_era5.variables['v10'].values
        u10 = ds_era5.variables['u10'].values
        time = pd.to_datetime(ds_era5.variables['valid_time'].values)
<<<<<<< HEAD
        time_to_write = time.map(lambda x: x.strftime('%Y%m%d.%H%M'))

        file = open(f'{self.init.dict_folders["input"]}domain_0{self.domain_number}/{ascii_filename}','w')
        for idx,t in enumerate(time_to_write):
            file.write(t)
            file.write('\n')
            u10_to_write=u10[idx,::-1,:] # the order in the latitude is reversed because higher lats are first
            v10_to_write=v10[idx,::-1,:]
            file.write(pd.DataFrame(u10_to_write).to_csv(index=False, header=False, na_rep=0, float_format='%7.3f').replace(',', ' '))
            file.write(pd.DataFrame(v10_to_write).to_csv(index=False, header=False, na_rep=0, float_format='%7.3f').replace(',', ' '))
        file.close()
=======
        self._write_wind_ascii(time, u10, v10, ascii_filename)
>>>>>>> lroserom/bug/swan-nonstat-inputs

    def _CMDS_nc_to_ascii(self,cmds_filename,ascii_filename):
        """
        Convert CMDS wind data from a NetCDF file to a custom ASCII format.

        Parameters
        ----------
        cmds_filename : str
            Name of the CMDS NetCDF file containing wind data (eastward_wind,
            northward_wind, time).
        ascii_filename : str
            Name of the output ASCII file to write the formatted wind data.
        """

        ds_cdms = xr.load_dataset(f'{self.init.dict_folders["input"]}domain_0{self.domain_number}/{cmds_filename}',engine='netcdf4')
        ds_cdms = self._south_to_north(ds_cdms)

        v10 = ds_cdms.variables['northward_wind'].values
        u10 = ds_cdms.variables['eastward_wind'].values
        time = pd.to_datetime(ds_cdms.variables['time'].values)
<<<<<<< HEAD
        time_to_write = time.map(lambda x: x.strftime('%Y%m%d.%H%M'))
        # time_to_write = time.format(formatter=lambda x: x.strftime('%Y%m%d.%H%M'))
=======
        self._write_wind_ascii(time, u10, v10, ascii_filename)
>>>>>>> lroserom/bug/swan-nonstat-inputs

    @staticmethod
    def _south_to_north(ds):
        """
        Order the dataset with latitude ascending (south to north) and longitude
        ascending (west to east).

        The wind file is read by SWAN with ``idla = 3`` (the same layout as the
        bathymetry, friction and water-level files): the first row of each field
        is the southern row. ERA5 delivers latitude in descending order, so
        without this step the field is read north-south mirrored.
        """
        for name in ('latitude', 'lat'):
            if name in ds.dims:
                ds = ds.sortby(name)
                break
        else:
            raise ValueError('Wind dataset has no latitude dimension (latitude or lat).')
        for name in ('longitude', 'lon'):
            if name in ds.dims:
                ds = ds.sortby(name)
                break
        return ds

    def _write_wind_ascii(self, time, u10, v10, ascii_filename):
        """
        Write wind fields to a SWAN ASCII file: for each time step, one header
        line with the date (``YYYYMMDD.HHMM``), then all x-components and then
        all y-components, row by row from south to north.
        """
        filepath = f'{self.init.dict_folders["input"]}domain_0{self.domain_number}/{ascii_filename}'
        time_to_write = pd.DatetimeIndex(time).strftime(WIND_TIME_FORMAT)
        with open(filepath, 'w') as file:
            for idx, t in enumerate(time_to_write):
                file.write(t)
                file.write('\n')
                file.write(pd.DataFrame(u10[idx]).to_csv(index=False, header=False, na_rep=0, float_format='%7.3f').replace(',', ' '))
                file.write(pd.DataFrame(v10[idx]).to_csv(index=False, header=False, na_rep=0, float_format='%7.3f').replace(',', ' '))

    def _wind_grid_info(self, nc_dir, nc_filename):
        """
        Return the INPGRID WIND parameters of the grid actually written to the ASCII file.

        The wind file holds the grid of the downloaded dataset, which is not the
        grid requested in ``wind_info``: CMEMS delivers its native 0.125 deg grid,
        while ERA5 is delivered interpolated to the requested spacing. If
        ``INPGRID WIND`` declared another grid, SWAN would read the wrong number of
        values per field and drift through the file. Longitudes follow the
        convention of the user's ``lon_ll_corner_wind`` (0-360 or -180-180).
        """
        ds = self._south_to_north(xr.load_dataset(f'{nc_dir}{nc_filename}', engine='netcdf4'))
        lat_name = 'latitude' if 'latitude' in ds.dims else 'lat'
        lon_name = 'longitude' if 'longitude' in ds.dims else 'lon'
        lat = ds[lat_name].values.astype(float)
        lon = ds[lon_name].values.astype(float)
        user_lon = (self.wind_info or {}).get('lon_ll_corner_wind')
        if user_lon is not None and user_lon > 180:
            lon = np.where(lon < 0, lon + 360.0, lon)
        elif user_lon is not None and user_lon < 0:
            lon = np.where(lon > 180, lon - 360.0, lon)
        info = {}
        for coord, key in ((lon, 'x'), (lat, 'y')):
            steps = np.diff(coord)
            if len(coord) < 2 or not np.allclose(steps, steps[0], rtol=1e-4, atol=1e-6):
                raise ValueError(f'Wind dataset {key}-coordinate must be regular with at least two points.')
            info[f'n{key}_wind'] = len(coord) - 1
            info[f'd{key}_wind'] = round(float(steps[0]), 6)
        info['lon_ll_corner_wind'] = round(float(lon[0]), 6)
        info['lat_ll_corner_wind'] = round(float(lat[0]), 6)
        return info

    def _wind_time_info(self, ascii_dir, ascii_filename):
        """Return the NONSTAT parameters (start, step, end) of a written wind file."""
        times = read_ascii_times(f'{ascii_dir}{ascii_filename}', WIND_TIME_FORMAT)
        return nonstat_time_info(times, 'wind')

    def get_winds_from_ERA5(self,utc_offset_hours,filename='winds_era5.nc',format_localtime=False,override=False):
        """
        Download ERA5 wind data for the current domain, or skip if already present.

        Checks if the ERA5 NetCDF file exists in the domain input directory. If not,
        downloads it. When `share_winds` is True, only domain 1 downloads the data;
        other domains reuse it.

        Parameters
        ----------
        utc_offset_hours : int
            Time difference to UTC in hours for local time conversion.
        filename : str, optional
            Name of the ERA5 NetCDF output file. Defaults to ``'winds_era5.nc'``.
        format_localtime : bool, optional
            If True, formats the time in local time. Defaults to False.
        override : bool, optional
            If True, re-downloads the file even if it already exists. Defaults to False.
        """
        filepath = f"{self.init.dict_folders['input']}domain_0{self.domain_number}/{filename}"
        file_exists = utils.verify_file(filepath)

        if not self.share_winds:
            if not file_exists or override:
                self._download_ERA5(utc_offset_hours, filepath=filepath, format_localtime=format_localtime)
            else:
                print("\t ERA5 wind data already exists, skipping download")
        else:
            if self.domain_number == 1:
                if not file_exists or override:
                    self._download_ERA5(utc_offset_hours, filepath=filepath, format_localtime=format_localtime)
                else:
                    print("\t ERA5 wind data already exists, skipping download")
            else:
                    print("\t ERA5 wind data already exists in domain 1, skipping download")

    def get_winds_from_CMDS(self,utc_offset_hours,filename='winds_cmds.nc',format_localtime=False,override=False,product='nrt'):
        """
        Download CMDS wind data for the current domain, or skip if already present.

        Checks if the CMDS NetCDF file exists in the domain input directory. If not,
        downloads it. When `share_winds` is True, only domain 1 downloads the data;
        other domains reuse it.

        Parameters
        ----------
        utc_offset_hours : int
            Time difference to UTC in hours for local time conversion.
        filename : str, optional
            Name of the CMDS NetCDF output file. Defaults to ``'winds_cmds.nc'``.
        format_localtime : bool, optional
            If True, formats the time in local time. Defaults to False.
        override : bool, optional
            If True, re-downloads the file even if it already exists. Defaults to False.
        product : str, optional
            CMEMS wind stream: ``'nrt'`` (default, near-real-time) or ``'my'``
            (multi-year reprocessed). The near-real-time archive only covers the
            recent period; use ``'my'`` for older periods.
        """
        filepath = f"{self.init.dict_folders['input']}domain_0{self.domain_number}/{filename}"
        file_exists = utils.verify_file(filepath)

        if not self.share_winds:
            if not file_exists or override:
                self._download_CMDS(utc_offset_hours, filepath=filepath, format_localtime=format_localtime, product=product)
            else:
                print("\t CMDS wind data already exists, skipping download")
        else:
            if self.domain_number == 1:
                if not file_exists or override:
                    self._download_CMDS(utc_offset_hours, filepath=filepath, format_localtime=format_localtime, product=product)
                else:
                    print("\t CMDS wind data already exists, skipping download")
            else:
                    print("\t CMDS wind data already exists in domain 1, skipping download")

    def write_ERA5_ascii(self,era5_filename,ascii_filename):
        """
        Convert ERA5 wind data to ASCII and place it for the SWAN model run.

        Converts the ERA5 NetCDF wind file to ASCII format and ensures the output
        is correctly placed or linked in the domain run directory. When `share_winds`
        is True, only domain 1 performs the conversion; other domains link to it.

        Parameters
        ----------
        era5_filename : str
            Name of the ERA5 NetCDF wind file located in the domain input directory.
        ascii_filename : str
            Name of the output ASCII file to be generated or linked.

        Returns
        -------
        dict or None
            Updated wind information dictionary if ``self.wind_info`` is not None,
            otherwise None.
        """
        
        run_domain_dir = f'{self.init.dict_folders["run"]}domain_0{self.domain_number}/'
        origin_domain_dir = f'{self.init.dict_folders["input"]}domain_0{self.domain_number}/'


        if not self.share_winds:
            self._ERA5_nc_to_ascii(era5_filename, ascii_filename)
            print(f"\t ERA5 wind data converted to ASCII format and saved as {ascii_filename}")
        else:
            if self.domain_number == 1:
                self._ERA5_nc_to_ascii(era5_filename, ascii_filename)
                print(f"\t ERA5 wind data converted to ASCII format and saved as {ascii_filename}")

            else:
                origin_domain_dir = f'{self.init.dict_folders["input"]}domain_01/'
                print(f"\t ERA5 wind data converted to ASCII format and saved as {ascii_filename} in domain 01, linking to domain {self.domain_number}")

        utils.deploy_input_file(ascii_filename, origin_domain_dir, run_domain_dir, self.use_link)

        if self.wind_info!=None:
            if not self.share_winds:
                self.wind_info.update({"winds_file":f"../../input/domain_0{self.domain_number}/winds.wnd"})
            else:
                self.wind_info.update({"winds_file":f"../../input/domain_01/winds.wnd"})
            self.wind_info.update(self._wind_time_info(origin_domain_dir, ascii_filename))
            self.wind_info.update(self._wind_grid_info(origin_domain_dir, era5_filename))
            return self.wind_info
        return None

    def write_CMDS_ascii(self,cdms_filename,ascii_filename):
        """
        Convert CMDS wind data to ASCII and place it for the SWAN model run.

        Converts the CMDS NetCDF wind file to ASCII format and ensures the output
        is correctly placed or linked in the domain run directory. When `share_winds`
        is True, only domain 1 performs the conversion; other domains link to it.

        Parameters
        ----------
        cdms_filename : str
            Name of the CMDS NetCDF wind file located in the domain input directory.
        ascii_filename : str
            Name of the output ASCII file to be generated or linked.

        Returns
        -------
        dict or None
            Updated wind information dictionary if ``self.wind_info`` is not None,
            otherwise None.
        """
        
        run_domain_dir = f'{self.init.dict_folders["run"]}domain_0{self.domain_number}/'
        origin_domain_dir = f'{self.init.dict_folders["input"]}domain_0{self.domain_number}/'

        if not self.share_winds:
            self._CMDS_nc_to_ascii(cdms_filename, ascii_filename)
            print(f"\t CMDS wind data converted to ASCII format and saved as {ascii_filename}")
        else:
            if self.domain_number == 1:
                self._CMDS_nc_to_ascii(cdms_filename, ascii_filename)
                print(f"\t CMDS wind data converted to ASCII format and saved as {ascii_filename}")

            else:
                origin_domain_dir = f'{self.init.dict_folders["input"]}domain_01/'
                print(f"\t CMDS wind data converted to ASCII format and saved as {ascii_filename} in domain 01, linking to domain {self.domain_number}")

        utils.deploy_input_file(ascii_filename, origin_domain_dir, run_domain_dir, self.use_link)

        if self.wind_info!=None:
            if not self.share_winds:
                self.wind_info.update({"winds_file":f"../../input/domain_0{self.domain_number}/winds.wnd"})
            else:
                self.wind_info.update({"winds_file":f"../../input/domain_01/winds.wnd"})
            self.wind_info.update(self._wind_time_info(origin_domain_dir, ascii_filename))
            self.wind_info.update(self._wind_grid_info(origin_domain_dir, cdms_filename))
            return self.wind_info

    def use_constant_wind(self,wind_speed,wind_dir):
        """
        Return a constant wind field configuration for the SWAN model.

        Does not perform any file handling. Returns a dictionary with the wind
        speed and direction needed to configure a spatially uniform wind field.

        Parameters
        ----------
        wind_speed : float
            Constant wind speed in meters per second (m/s).
        wind_dir : float
            Constant wind direction in degrees under nautical convention
            (0° = North, 90° = East).

        Returns
        -------
        dict
            Dictionary with keys ``'wind_speed'`` and ``'wind_dir'``.
        """
        constant_wind_info =  {"wind_speed":wind_speed, "wind_dir":wind_dir}

        if self.wind_info != None:
            self.wind_info.update(constant_wind_info)
        else:
            self.wind_info = constant_wind_info
        return self.wind_info

    def fill_wind_section(self):
        """
        Write wind configuration into the SWAN run file for the current domain. 
        Uses the information in ``self.wind_info`` to fill the appropriate section of the .swn file.

        Raises
        ------
        ValueError
            If no wind information was provided at initialization.
        """

        if self.wind_info == None:
            raise ValueError(f'Wind information is not provided for domain {self.domain_number}.')
        self.wind_info.update({"ini_wind_date":self.init.ini_date.strftime("%Y%m%d.%H%M%S"),
                                      "end_wind_date":self.init.end_date.strftime("%Y%m%d.%H%M%S")})
        print (f'\n \t*** Adding/Editing winds information for domain {self.domain_number} in configuration file ***\n')
        utils.fill_files(f'{self.init.dict_folders["run"]}domain_0{self.domain_number}/run.swn',self.wind_info)
