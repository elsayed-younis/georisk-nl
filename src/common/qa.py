import geopandas as gpd

def qa_vector(gdf: gpd.GeoDataFrame, name: str, id_col: str, aoi_buffered_rd=None) -> dict:
    assert gdf.crs is not None and gdf.crs.to_epsg() == 28992, f"{name}: CRS must be EPSG:28992"
    assert len(gdf) > 0, f"{name}: empty"
    assert gdf.geometry.notna().all() and (~gdf.geometry.is_empty).all(), f"{name}: null/empty geometry"
    assert gdf.geometry.is_valid.all(), f"{name}: invalid geometry"
    assert gdf[id_col].notna().all() and gdf[id_col].is_unique, f"{name}: {id_col} must be unique"
    assert not gdf.geometry.has_z.any(), f"{name}: drop Z (use gdf.force_2d())"
    return {"name": name, "rows": len(gdf), "crs": "EPSG:28992", "geom_types": sorted(gdf.geom_type.unique().tolist())}
