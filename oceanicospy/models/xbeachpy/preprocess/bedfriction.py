import numpy as np
import glob as glob
from scipy.interpolate import griddata
import geopandas as gpd
import os

from .... import utils

class BedFriction:
    def __init__(self, fric_model, df_covertures, filename, xy_coord, xy_epsg, run_path, *args, **kwargs):
        self.fric_model = fric_model
        self.df_covertures = df_covertures
        self.filename = filename #a file path to open
        self.xy_coord = xy_coord #an existant df of coordinates
        self.xy_epsg = xy_epsg
        self.run_path = run_path
        self.dict_bedfric = {}
        pass

    def from_shpfile(self, df_cov_column, df_cf_column):
        polygons = gpd.read_file(self.filename)
        points = gpd.GeoDataFrame(self.xy_coord, 
                geometry=gpd.points_from_xy(self.xy_coord['x'], self.xy_coord['y']),
                crs=self.xy_epsg)

        if points.crs != polygons.crs:
            points = points.to_crs(polygons.crs)

        #Merge dict covertures
        polygons = polygons.merge(self.df_covertures, on=df_cov_column)
        
        target_polygons = polygons[[df_cov_column, df_cf_column, 'geometry']]
        joined_gdf = gpd.sjoin(points, target_polygons, how="left", predicate="within")
        joined_gdf = joined_gdf.drop(columns=['index_right'])

        #write file
        # os.system(f'touch {self.run_path}bedfricfile.txt')

        # with open(f'{self.run_path}bedfricfile.txt', 'w') as f:
        #     f.write(f'{}')
        np.savetxt(self.run_path+'run/bedfricfile.txt', joined_gdf[df_cf_column].fillna(0).values.T, fmt="%.4f")

        self.dict_bedfric['bedfric_file'] = 'bedfricfile.txt'
        self.dict_bedfric['bedfric_model'] = self.fric_model

        return joined_gdf.fillna(0)

    def fill_bedfriction_section(self):
        """
        Write friction configuration into the XBeach ``params.txt`` file.

        Converts every value in :attr:`dict_bedfric` to ``str`` (required by the
        placeholder-substitution engine) and calls :func:`utils.fill_files` to
        replace the corresponding ``$placeholder`` tokens in
        ``<run>/params.txt``.
        """
        for param in self.dict_bedfric:
            self.dict_bedfric[param] = f"{self.dict_bedfric[param]:.6f}" if isinstance(self.dict_bedfric[param], float) else str(self.dict_bedfric[param])
        utils.fill_files(f'{self.run_path}/run/params.txt', self.dict_bedfric)
        

        
