"""Selection of the CMEMS L4 wind stream (near-real-time or multi-year) in CMDSDownloader.for_winds."""
from datetime import datetime

import pytest

from oceanicospy.downloads.download_CMDS_data import CMDSDownloader, CMDS_WIND_DATASETS

KW = dict(lon_min=278.0, lon_max=278.6, lat_min=12.3, lat_max=12.9,
          start_datetime_local=datetime(2023, 5, 7), end_datetime_local=datetime(2023, 6, 30, 23),
          utc_offset_hours=-5, output_path=".")


def test_default_is_near_real_time():
    assert CMDSDownloader.for_winds(**KW).dataset_id == "cmems_obs-wind_glo_phy_nrt_l4_0.125deg_PT1H"


def test_multi_year_product():
    d = CMDSDownloader.for_winds(**KW, product="my")
    assert d.dataset_id == "cmems_obs-wind_glo_phy_my_l4_0.125deg_PT1H"
    assert d.dataset_id == CMDS_WIND_DATASETS["my"]


def test_unknown_product_raises():
    with pytest.raises(ValueError, match="product must be one of"):
        CMDSDownloader.for_winds(**KW, product="reanalysis")
