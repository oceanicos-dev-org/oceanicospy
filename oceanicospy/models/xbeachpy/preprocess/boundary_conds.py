from wavespectra import read_swan
import numpy as np
import pandas as pd
import xarray as xr
import re
import os
import glob
import shutil
import shutil
from pathlib import Path
from ....downloads import *


from .... import utils

class BoundaryConditions:
    """
    Generate and register XBeach spectral boundary conditions from SWAN output.

    Starting from a SWAN spectral output file (``SpecSWAN.out``), this class
    converts the spectra to XBeach-compatible ``.sp2`` files, writes the
    corresponding ``filelist_<n>.txt`` and ``loclist.txt`` files under
    ``<run>/bounds_conds/``, and populates the boundary block of
    ``params.txt`` via :meth:`fill_boundaries_section`.

    Parameters
    ----------
    init : object
        Case initialization object.  Must expose ``ini_date``, ``end_date``,
        and ``dict_folders`` (a mapping with at least ``"input"`` and ``"run"``
        keys pointing to the respective directories).
    is_time_varying : bool, optional
        Whether the boundary condition is time-varying.  When ``True`` the
        ``wbctype`` key is set to ``'jons_table'``; when ``False`` it is set
        to ``'jons'`` and the input file is checked for ``'='`` symbols.
        Defaults to ``False``.
    is_spatial_varying : bool, optional
        Whether the boundary condition is spatially varying.  Not yet used in
        the current implementation.  Defaults to ``False``.

    """

    def __init__ (self,init,is_time_varying=False,is_spatial_varying=False):
        self.init = init
        self.is_time_varying = is_time_varying
        self.is_spatial_varying = is_spatial_varying
        self.direction_corrector = False
        self._purger()
        print('*** Initializing Boundary Conditions ***')

    def _purger(self):
        """
        Remove any previously generated boundary-condition files.

        Deletes the ``<run>/bounds_conds/`` directory and its entire contents
        so that each run starts from a clean slate.  Called automatically by
        :meth:`__init__`.
        """
        print('*** Cleaning Boundary Conditions ***')
        os.system(f'rm -rf {self.init.dict_folders["run"]}bounds_conds')

    # -------------------------------------------------------------------------
    # spectra_from_swan helpers
    # -------------------------------------------------------------------------

    def _load_dataset(self, input_filename,point_indexes=None):
        """
        Load a SWAN spectra output file and restrict it to the simulation time window.

        Parameters
        ----------
        input_filename : str
            Name of the SWAN output file (without extension) located in
            ``self.init.dict_folders["input"]``.
        point_indexes : array-like of int, optional
            Indices of the sites within the SWAN output to use as boundary
            locations.  When ``None``, all sites present in the file are used.

        Returns
        -------
        xarray.Dataset
            Dataset containing the spectral energy ``efth`` and coordinate
            variables ``time``, ``site``, ``lon``, and ``lat``, sliced to
            ``[self.init.ini_date, self.init.end_date]``.

        Raises
        ------
        RuntimeError
            If the loaded dataset does not contain a ``time`` coordinate.
        """
        self.dataset = read_swan(f'{self.init.dict_folders["input"]}{input_filename}',dirorder=False)

        if "time" not in self.dataset.coords:
            raise RuntimeError("Loaded dataset has no 'time' coordinate to filter on.")
        start = np.datetime64(self.init.ini_date)
        end = np.datetime64(self.init.end_date)

        if point_indexes is not None and self.is_spatial_varying:
            self.dataset = self.dataset.isel(site=point_indexes)
        return self.dataset.sel(time=slice(start, end))

    def _write_sp2_header(self, forigin, fdest, lon, lat):
        """
        Copy and transform the header block from a SWAN spectra file into an sp2 file.

        Reads ``forigin`` line-by-line until the ``'date and time'`` sentinel is
        encountered, writing each line to ``fdest`` after applying two in-place
        transformations:

        - **number of locations**: rewrites the location count to ``1`` and retains
          only the coordinate line that matches ``(lon, lat)``. The original count is
          read from the ``'number of locations'`` line itself, so exactly that many
          coordinate lines are consumed from ``forigin`` -- regardless of where the
          matching one falls among them -- leaving no unread leftovers to leak into
          the rest of the header.
        - **number of directions**: discards the raw 36 direction values (they are
          in the SWAN file's original, unsorted bin order) and instead writes
          ``self.dataset.dir.values``, i.e. the direction axis wavespectra already
          sorted when it was read (``read_swan`` defaults to ``dirorder=True``).
          This is the order the energy matrix columns in
          :meth:`_write_sp2_spectrum` are aligned to, so header and data must
          match. No degree offset is applied: the source file already declares
          nautical convention (``NDIR ... nautical directions``, from ``SET
          NAUT`` in the SWAN run), which is what XBeach assumes by default for
          ``wbctype = swan``.

        Parameters
        ----------
        forigin : file-like
            Opened ``SpecSWAN.out`` file positioned at the beginning of a
            header block.
        fdest : file-like
            Opened destination ``.sp2`` file to which the transformed header
            is written.
        lon : float
            Longitude of the target site, used to identify its coordinate line
            in the ``'number of locations'`` block.
        lat : float
            Latitude of the target site (formatted to 5 decimal places for
            string matching).

        Notes
        -----
        The function stops reading ``forigin`` as soon as the ``'date and time'``
        line is found, leaving the file cursor positioned immediately after that
        line so that the caller can continue reading the spectral data.
        """
        while True:
            line = forigin.readline()
            if 'date and time' in line:
                break
            # If the line contains the number of locations, we need to rewrite it to 1
            # and find the matching location line. Read exactly as many coordinate
            # lines as the original count says (rather than trying to detect the end
            # of the block from the line content) so every leftover line -- matching
            # or not -- is consumed and none of them leak into the rest of the header.
            elif 'number of locations' in line:
                n_locations = int(re.search(r'\d+', line).group())
                line = re.sub(r'\d+', "1", line)
                matched_line = None
                for _ in range(n_locations):
                    next_line = forigin.readline()
                    next_line_list = [float(x) for x in next_line.split('   ') if x]
                    if (lon in next_line_list) and (lat in next_line_list):
                        matched_line = next_line
                if matched_line is not None:
                    line += matched_line
                fdest.write(line)

            # If the line contains the number of directions, the following 36 lines
            # hold the raw NDIR block in the file's own (unsorted) bin order. We
            # discard them and write the directions in dataset order instead, since
            # that's the order _write_sp2_spectrum's energy columns are in.
            elif 'number of directions' in line:
                for _ in range(36):
                    next_line = forigin.readline()
                    if self.direction_corrector:
                        line = line + str(float(next_line) + 270) + '\n'
                    else:
                        line = line + next_line
                fdest.write(line)

            # if the line has two numeric values separated by three spaces, we assume it's a coordinate line 
            # and skip it (except for the matching location line handled above)
            elif all(x.strip()!= '' and x.isdigit() for x in line.split('   ')):
                continue
            else:
                fdest.write(line)

    def _write_sp2_spectrum(self, fdest, spec_matrix, time_str):
        """
        Write the spectral data block to an sp2 file.

        Appends the timestamp, the ``FACTOR`` header with its scaling value,
        and the normalised spectral energy matrix to ``fdest``.

        Parameters
        ----------
        fdest : file-like
            Opened destination ``.sp2`` file, already containing the header
            block written by :meth:`_write_sp2_header`.
        spec_matrix : numpy.ndarray, shape (n_freq, n_dir)
            Spectral energy array normalised by the FACTOR value (``0.1E-05``),
            so that each element is written as a rounded integer.
        time_str : str
            Timestamp string in SWAN format ``'YYYYMMDD.HHMMSS'``.
        """
        fdest.write(time_str + '\n')
        fdest.write('FACTOR\n')
        fdest.write('0.1E-05\n')
        for row in spec_matrix:
            np.savetxt(fdest, row, fmt='%7.0f')

    def _write_sp2_file(self, site_idx, time_idx, lon, lat,swan_spec_file='SpecSWAN.out'):
        """
        Write a single ``.sp2`` file for one site/time-step combination.

        Opens the source ``SpecSWAN.out`` and the destination ``.sp2`` file,
        then delegates to :meth:`_write_sp2_header` and
        :meth:`_write_sp2_spectrum` to produce a self-contained SWAN spectra
        file for a single location and timestamp.

        Parameters
        ----------
        site_idx : int
            Index of the boundary site within ``self.dataset.site``.
        time_idx : int
            Index of the time step within ``self.dataset.time``.
        lon : float
            Longitude of the site, forwarded to :meth:`_write_sp2_header`
            for location-line matching.
        lat : float
            Latitude of the site, forwarded to :meth:`_write_sp2_header`
            for location-line matching.

        Notes
        -----
        The output file is written to
        ``<run>/bounds_conds/point_<site_idx>/spec_time<time_idx>_point<site_idx>.sp2``.
        The spectral energy is normalised by ``0.1E-05`` before being passed
        to :meth:`_write_sp2_spectrum`.
        """

        try:
            spec_matrix = np.matrix(self.data_spectra[time_idx, site_idx, :, :]) / 0.1e-5
        except ValueError:
            spec_matrix = np.matrix(self.data_spectra[time_idx, 0, 0, :, :]) / 0.1e-5

        time_str = pd.to_datetime(self.dataset.time.values[time_idx]).strftime('%Y%m%d.%H%M%S')
        sp2_path = (
            f"{self.init.dict_folders['run']}"
            f"bounds_conds/point_{site_idx}/spec_time{time_idx}_point{site_idx}.sp2"
        )
        with open(f"{self.init.dict_folders['input']}{swan_spec_file}") as forigin:
            with open(sp2_path, "w") as fdest:
                self._write_sp2_header(forigin, fdest, lon, lat)
                self._write_sp2_spectrum(fdest, spec_matrix, time_str)

    def _write_site_filelist(self, site_idx,swan_spec_file='SpecSWAN.out'):
        """
        Create the output directory and ``filelist_<site_idx>.txt`` for one boundary site.

        For each time step in ``self.dataset.time``, calls :meth:`_write_sp2_file`
        to produce the individual ``.sp2`` spectra files and then records each
        entry (duration, directional spreading, relative path) in the filelist.

        Parameters
        ----------
        site_idx : int
            Index of the boundary site within ``self.dataset.site``.  Must be
            greater than or equal to 3 (sites 0–2 are reserved and skipped by
            :meth:`spectra_from_swan`).

        Notes
        -----
        The output directory ``<run>/bounds_conds/point_<site_idx>/`` is created
        with ``exist_ok=True``, so re-running is safe.  The filelist is written to
        ``<run>/bounds_conds/filelist_<site_idx>.txt`` with one entry per time step
        in the format expected by XBeach (``3600 0.2 '<relative_sp2_path>'``)
        
        Notice that the time step per site is defined as 0.2.
        """
        bounds_conds_path = os.path.join(
            self.init.dict_folders["run"], "bounds_conds", f"point_{site_idx}"
        )
        os.makedirs(bounds_conds_path, exist_ok=True)

        self.lon = self.dataset.lon[site_idx]
        self.lat = self.dataset.lat[site_idx]
        filelist_path = f"{self.init.dict_folders['run']}bounds_conds/filelist_{site_idx}.txt"

        with open(filelist_path, "w") as filelist:
            filelist.write('FILELIST\n')
            for idx_time in range(len(self.dataset.time)):
                self._write_sp2_file(site_idx, idx_time, self.lon.values, self.lat.values,swan_spec_file)
                filelist.write(
                    f"3600 0.2 'bounds_conds/point_{site_idx}/"
                    f"spec_time{idx_time}_point{site_idx}.sp2'\n"
                )

    def _write_loclist(self, location_points):
        """
        Write ``loclist.txt`` mapping each boundary site to its filelist.

        Iterates over all ``self.number_spectrum_locs`` sites and writes one
        entry per site to ``<run>/bounds_conds/loclist.txt``.  Each entry
        places the site at ``x = 0`` and ``y = -(site_idx) * 100`` and points
        to the corresponding ``filelist_<site_idx>.txt``.
        """
        loclist_path = f"{self.init.dict_folders['run']}bounds_conds/loclist.txt"
        with open(loclist_path, "w") as floc:
            floc.write('LOCLIST\n')
            for idx_site in range(self.number_spectrum_locs):
                x, y = location_points[idx_site]
                floc.write(f"{x} {y} 'bounds_conds/filelist_{idx_site}.txt'\n")

    def spectra_from_swan(self, input_filename,location_points=None, point_indexes=None):
        """
        Convert a SWAN spectral output file into XBeach boundary condition files.

        Orchestrates the full boundary-condition workflow:

        1. Loads the SWAN spectral dataset via :meth:`_load_dataset` and slices
           it to the simulation time window.
        2. For each boundary site, creates a subdirectory under
           ``<run>/bounds_conds/``, writes one ``.sp2`` file per time step, and
           records all entries in ``filelist_<site_idx>.txt``.
        3. Writes ``loclist.txt`` that maps every site to its filelist.
        4. Populates :attr:`dict_boundaries` with the ``params.txt`` keys
           required to activate spectral wave boundaries in XBeach
           (``w_bc_version``, ``n_spectrum_loc``, ``bcfilepath``).

        Parameters
        ----------
        input_filename : str
            Name of the SWAN output file (without directory) located in
            ``init.dict_folders["input"]``.  Must be readable by
            :func:`wavespectra.read_swan`.
        point_indexes : array-like of int, optional
            Indices of the sites within the SWAN output to use as boundary
            locations.  When ``None``, all sites present in the file are used.

        Notes
        -----
        When only one boundary site is found, a warning is printed reminding
        the user to remove the ``loclist`` section and ``nspectrumloc`` command
        from ``params.txt``; :attr:`dict_boundaries` is not populated in that
        case.
        """

        if self.is_spatial_varying and (location_points is None or point_indexes is None):
            raise ValueError("Spatially varying boundary conditions require both 'location_points' and 'point_indexes' to be provided.")

        self.dataset = self._load_dataset(input_filename, point_indexes)
        self.data_spectra = self.dataset.efth


        try:
            self.number_spectrum_locs = len(self.dataset.site)
        except AttributeError:
            self.number_spectrum_locs = len(self.dataset.lon)

        for idx_site in range(self.number_spectrum_locs):
            self._write_site_filelist(idx_site,input_filename)

        if self.is_spatial_varying:
            if self.number_spectrum_locs != len(location_points):
                raise ValueError(f"Number of location points ({len(location_points)}) does not match number of spectrum locations ({self.number_spectrum_locs}).")

            self._write_loclist(location_points)

            self.dict_boundaries = {
                            'wbctype': 'swan',
                            'w_bc_version': 3,
                            'n_spectrum_loc': self.number_spectrum_locs,
                            'bcfilepath': 'bounds_conds/loclist.txt',
                        }
        else:
            self.dict_boundaries = {
                'wbctype': 'swan',
                'bcfilepath': 'bounds_conds/filelist_0.txt',
            }

    def _write_parametric_file(self, method, filename, wave_params):
        filepath=f"{self.init.dict_folders['run']}{filename}"
        if method == 'jons':
            for k in ['Hm0','Tp','dir']:
                if k not in wave_params.keys():
                    raise ValueError(f"A values for {k} was not defined")

            with open(filepath, "w") as fjon:
                fjon.write(f"Hm0 = {wave_params['Hm0']}\nTp = {wave_params['Tp']}\nmainang ={wave_params['dir']}")
        elif method == 'jonstable':
            with open(filepath, "w") as fjon:
                for t in wave_params.keys():
                    fjon.write(f"{wave_params[t]['Hm0']} {wave_params[t]['Tp']} {wave_params[t]['dir']} 3.3 10 {wave_params[t]['dt']} 1\n")
                
            

    def parametric_jonswap(self, method, wave_params, txt_name='jonswap.txt'):
        "accepted methods jons, jonstable"
        self._write_parametric_file(method, txt_name, wave_params)
        self.dict_boundaries = {
            'bctype': method,
            'w_bc_version': 3,
            'n_spectrum_loc': 0,
            'bcfilepath': txt_name,
            }

    def reuse(self, reuse_dir):
        "copy bcf files to current directory"
        files = glob.glob(reuse_dir+'*.bcf')
        list_file = [f for f in files if 'list.bcf' in f]

        for f in files:
            shutil.copy2(f,self.init.dict_folders['run'])

        self.dict_boundaries = {
            'bctype': 'reuse',
            'w_bc_version': 3,
            'n_spectrum_loc': 0,
            'bcfilepath': list_file[0].replace('\\','/').split('/')[-1],
            }


    def _download_CMDS(self,utc_offset_hours, filepath=None,wave_info=None,format_localtime=False):
        """
        Download CMDS wave data for the specified region and time period.

        Initializes a :class:`CMDSDownloader` configured for wave variables
        and spatial bounds derived from *wind_info*, then downloads the data
        and optionally reformats timestamps to local time.

        Parameters
        ----------
        utc_offset_hours : int
            Time difference to UTC in hours for local-time conversion.
        filepath : str or None, optional
            Destination path for the downloaded CMDS NetCDF file.
            If ``None``, a default path is used.
        wind_info : dict or None, optional
            Spatial extent dictionary.  Expected keys: ``lon_ll_corner_wind``,
            ``lat_ll_corner_wind``, ``nx_wind``, ``ny_wind``, ``dx_wind``,
            ``dy_wind``.
        format_localtime : bool, optional
            If ``True``, converts timestamps to local time after download.
            Defaults to ``False``.

        Returns
        -------
        str
            Path to the downloaded (or local-time-formatted) NetCDF file.
        """
        filepath = Path(filepath)
        CMDSdownload_obj = CMDSDownloader.for_IBI_waves(
                        lon_min = wave_info['lon_ll_corner_wave'],
                        lon_max = wave_info['lon_ll_corner_wave'] + (wave_info['nx_wave'] * wave_info['dx_wave']),
                        lat_min = wave_info['lat_ll_corner_wave'],
                        lat_max = wave_info['lat_ll_corner_wave'] + (wave_info['ny_wave'] * wave_info['dy_wave']),
                        start_datetime_local = self.init.ini_date,
                        end_datetime_local = self.init.end_date,
                        utc_offset_hours = utc_offset_hours,
                        output_path = filepath.parent,
                        output_filename = filepath.name
                        )
        self.filepath_utc = CMDSdownload_obj.download()
        print("\t CMDS IBI wave data downloaded successfully")
        if format_localtime:
            self.filepath_localtime = CMDSdownload_obj.format_to_localtime()
            return self.filepath_localtime
        return self.filepath_utc

    def get_waves_from_CMDS(self,utc_offset_hours,waves_info_dict,filename='waves_ibi_cmds.nc',override=False,format_localtime=False):
        """
        Download CMDS wave data for the current domain, or skip if already present.

        Checks whether the CMDS wave NetCDF file already exists in the domain
        input directory.  If it does not exist (or *override* is ``True``),
        the data are downloaded via :meth:`_download_CMDS`.

        Parameters
        ----------
        utc_offset_hours : int
            Time difference to UTC in hours for local-time conversion.
        wind_info_dict : dict
            Spatial extent dictionary forwarded to :meth:`_download_CMDS`.
        filename : str, optional
            Name of the CMDS wave NetCDF output file.
            Defaults to ``'waves_cmds.nc'``.
        override : bool, optional
            If ``True``, re-downloads the file even if it already exists.
            Defaults to ``False``.
        format_localtime : bool, optional
            If ``True``, converts timestamps to local time after download.
            Defaults to ``False``.
        """
        filepath = f"{self.init.dict_folders['input']}/{filename}"
        file_exists = utils.verify_file(filepath)
        if not file_exists or override:
            self._download_CMDS(utc_offset_hours,wave_info=waves_info_dict,filepath=filepath,format_localtime=format_localtime)
        else:
            print("\t CMDS wave data already exists, skipping download")

    def create_jonswap_from_netcdf(self,nc_file='waves_ibi_cmds.nc', output_name='jonswap_table.txt',  gammajsp=3.3, s=20.0, duration=3600, dtbc=0.3):
        ds = xr.open_dataset(f"{self.init.dict_folders['input']}/{nc_file}")
        ds = ds.isel(longitude=0, latitude=0)  # Select the first grid point for simplicity
        hm0 = ds["VHM0"].values
        tp = ds["VTPK"].values
        dirn = ds["VMDR"].values

        if len(hm0.shape) > 1:
            hm0 = hm0.ravel()
            tp = tp.ravel()
            dirn = dirn.ravel()

        n = len(hm0)

        out = np.column_stack([
            hm0, tp, dirn,
            np.full(n, gammajsp),
            np.full(n, s),
            np.full(n, duration),
            np.full(n, dtbc),
        ])

        np.savetxt(f"{self.init.dict_folders['run']}/{output_name}", out, fmt="%.3f %.3f %.3f %.4f %.4f %.0f %.3f")
        ds.close()

        self.dict_boundaries = {
                'wbctype': 'jonstable',
                'bcfilepath': output_name,
            }

        print(f"JONSWAP table written to {output_name} ({n} rows)")

    def load_existing_jonswap_spectra(self, input_filename):
        """
        Generate boundary condition spectra using the JONSWAP definition.

        Sets the ``wbctype`` parameter in :attr:`dict_boundaries` based on
        :attr:`is_time_varying`: ``'jons_table'`` when time-varying is enabled,
        ``'jons'`` otherwise.  When time-varying is disabled, the input file
        is verified to contain at least one ``'='`` character (indicating a
        parameterised format).

        Parameters
        ----------
        input_filename : str
            Name of the JONSWAP input file located in
            ``self.init.dict_folders["input"]``.

        Raises
        ------
        ValueError
            If :attr:`is_time_varying` is ``False`` and the input file does not
            contain any ``'='`` symbol.
        """
        if not hasattr(self, 'dict_boundaries') or self.dict_boundaries is None:
            self.dict_boundaries = {}
        if self.is_time_varying:
            self.dict_boundaries['wbctype'] = 'jonstable'
        else:
            self.dict_boundaries['wbctype'] = 'jons'
            filepath = os.path.join(self.init.dict_folders["input"], input_filename)

            # quick validation to check if input file is in expected format (key=value pairs, at least one pair)
            with open(filepath, 'r') as f:
                content = f.read()
            if '=' not in content:
                raise ValueError(f"Input file must contain at least one '=' symbol.")
        
        input_folder = Path(self.init.dict_folders["input"])
        run_folder = Path(self.init.dict_folders["run"])

        input_path = input_folder / input_filename
        if not input_path.exists():
            raise FileNotFoundError(
                f"Input file '{input_filename}' not found in {input_folder}."
            )

        try:
            np.loadtxt(input_path)
        except ValueError as exc:
            raise ValueError(
                f"Could not parse '{input_filename}' as a numeric array: {exc}"
            ) from exc

        shutil.copy(str(input_path), str(run_folder / input_filename))

        self.dict_boundaries['bcfilepath'] = input_filename 

    def fill_boundaries_section(self, extra_params=None):
        """
        Write the boundary-condition parameters to ``params.txt``.

        Merges :attr:`DEFAULT_PROPAGATION_PARAMS` (the default "Waves:
        boundary and propagation" settings), :attr:`dict_boundaries`, and
        *extra_params*, converts every value to ``str`` (required by the
        placeholder-substitution engine), and calls :func:`utils.fill_files`
        to replace the corresponding ``$placeholder`` tokens in
        ``<run>/params.txt``.

        Must be called after :meth:`spectra_from_swan`,
        :meth:`create_jonswap_from_netcdf`, or
        :meth:`load_existing_jonswap_spectra` has populated
        :attr:`dict_boundaries`.

        Parameters
        ----------
        extra_params : dict, optional
            Overrides for the default "Waves: boundary and propagation"
            parameters (``lateralwave``, ``dtbc``, ``scheme``, ``waveform``,
            ``gamma``, ``gammax``, ``nspr``, ``nmax``, ``snells``). Any key
            present here takes precedence over the corresponding default in
            :attr:`DEFAULT_PROPAGATION_PARAMS`. Defaults to ``None`` (no
            overrides).
        """
        params_to_fill = {
            **self.dict_boundaries,
            **(extra_params or {}),
        }
        params_to_fill = {param: str(value) for param, value in params_to_fill.items()}

        print (f'\n*** Adding/Editing boundary information for domain in configuration file ***\n')
        utils.fill_files(f'{self.init.dict_folders["run"]}params.txt',params_to_fill)
