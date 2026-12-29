import ee
import json
import os
import shapely
import pandas as pd
import geopandas as gpd
from datetime import datetime, timezone

# 1. Autentikasi GEE
sa_info = json.loads(os.environ['GEE_SERVICE_ACCOUNT_JSON'])
credentials = ee.ServiceAccountCredentials(sa_info['client_email'], key_data=json.dumps(sa_info))
ee.Initialize(credentials)

# 2. Baca & Bersihkan GeoJSON Lokal (2D Valid Geometry)
def load_clean_ee_geom(filepath):
    gdf = gpd.read_file(filepath).to_crs('EPSG:4326')
    gdf = gdf[gdf.geometry.notnull() & ~gdf.geometry.is_empty].copy()
    gdf['geometry'] = shapely.force_2d(gdf.geometry.make_valid())
    return ee.Geometry(gdf.geometry.union_all().__geo_interface__)

geom_rest = load_clean_ee_geom('data/PKM_AOI.geojson')
geom_buf = load_clean_ee_geom('data/PKM_Buffer5Km.geojson')
geom_out_aoi = geom_buf.difference(geom_rest, 100)  # Otomatis potong area inti dari poligon buffer utuh
study_area = geom_rest.union(geom_buf, 100)

# 3. Konstanta & Parameter Sesuai Skrip Asli
MONTH_LABELS = [
    '2026-01', '2026-02', '2026-03', '2026-04', '2026-05', '2026-06',
    '2026-07', '2026-08', '2026-09', '2026-10', '2026-11', '2026-12',
    '2027-01', '2027-02', '2027-03', '2027-04', '2027-05', '2027-06',
    '2027-07', '2027-08', '2027-09', '2027-10', '2027-11', '2027-12'
]

MONTH_COLOR_PALETTE = [
    '#e6194b', '#3cb44b', '#ffe119', '#4363d8', '#f58231', '#911eb4',
    '#46f0f0', '#f032e6', '#bcf60c', '#fabebe', '#008080', '#e6beff',
    '#9a6324', '#fffac8', '#800000', '#aaffc3', '#808000', '#ffd8b1',
    '#000075', '#808080', '#ff1493', '#00ced1', '#ffa500', '#7cfc00'
]

MAX_CLOUD_PCT = 30
BASELINE_START = '2024-01-01'
BASELINE_END = '2025-12-31'
FOREST_BASE_NDVI_MIN = 0.55
DEGRAD_DELTA_MIN = -0.10
DEGRAD_NDMI_MIN = -0.12
DEFOREST_DELTA_MAX = -0.25
DEFOREST_NDVI_MAX = 0.35
NEW_OPENING_CIRCLE_RADIUS_M = 140

now_dt = datetime.now(timezone.utc)
auto_now = ee.Date(int(now_dt.timestamp() * 1000))
filter_end_date = auto_now.advance(1, 'day').format('YYYY-MM-dd').getInfo()
current_ym_limit = now_dt.strftime('%Y-%m')

# 4. Koleksi Sentinel-2 & Cloud Score+
cs_plus = ee.ImageCollection('GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED')

def prep_s2(img, cs_thresh):
    cs_clear = img.select('cs_cdf').gte(cs_thresh)
    scl = img.select('SCL')
    scl_clear = scl.neq(3).And(scl.neq(8)).And(scl.neq(9)).And(scl.neq(10)).And(scl.neq(11))
    cloud_dilated = cs_clear.Not().Or(scl_clear.Not()).focal_max(radius=30, units='meters').Not()
    optical = img.select(['B2', 'B3', 'B4', 'B8', 'B11', 'B12']).multiply(0.0001).updateMask(cloud_dilated)
    optical = optical.updateMask(optical.select('B2').lt(0.14))
    ndvi = optical.normalizedDifference(['B8', 'B4']).rename('NDVI')
    ndmi = optical.normalizedDifference(['B8', 'B11']).rename('NDMI')
    return optical.addBands([ndvi, ndmi]).copyProperties(img, ['system:time_start'])

s2_clean = (ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED')
            .filterBounds(study_area).filterDate(BASELINE_START, filter_end_date)
            .filter(ee.Filter.lt('CLOUDY_PIXEL_PERCENTAGE', MAX_CLOUD_PCT))
            .linkCollection(cs_plus, ['cs_cdf']).map(lambda img: prep_s2(img, 0.65)))

s2_all_masked = (ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED')
                 .filterBounds(study_area).filterDate(BASELINE_START, filter_end_date)
                 .linkCollection(cs_plus, ['cs_cdf']).map(lambda img: prep_s2(img, 0.55)))

baseline_col = s2_clean.filterDate(BASELINE_START, BASELINE_END)
ndvi_before = baseline_col.select('NDVI').median().rename('NDVI_Before').clip(study_area)
ndmi_before = baseline_col.select('NDMI').median().rename('NDMI_Before').clip(study_area)
baseline_forest_mask = ndvi_before.gte(FOREST_BASE_NDVI_MIN)
pixel_area_ha = ee.Image.pixelArea().divide(10000)

# 5. Iterasi Bulan yang Sudah Berjalan
valid_months = [ym for ym in MONTH_LABELS if ym <= current_ym_limit]
all_alerts_list = []
all_circles_list = []
all_gc_list = []
summary_rows = []

for ym in valid_months:
    print(f"Memproses bulan: {ym}...")
    m_idx = MONTH_LABELS.index(ym)
    m_color = MONTH_COLOR_PALETTE[m_idx]
    m_start = ee.Date(ym + '-01')
    m_end = m_start.advance(1, 'month')
    max_bound = ee.Date(filter_end_date)
    effective_end = ee.Date(ee.Algorithms.If(m_end.millis().gt(max_bound.millis()), max_bound, m_end))

    m_clean = s2_clean.filterDate(m_start, effective_end)
    clean_count = m_clean.size()

    mid_date = m_start.advance(15, 'day')
    fb_start = ee.Date(ee.Algorithms.If(mid_date.advance(-30, 'day').millis().lt(ee.Date(BASELINE_START).millis()), ee.Date(BASELINE_START), mid_date.advance(-30, 'day')))
    fb_end = ee.Date(ee.Algorithms.If(mid_date.advance(30, 'day').millis().gt(max_bound.millis()), max_bound, mid_date.advance(30, 'day')))
    m_fb = s2_all_masked.filterDate(fb_start, fb_end)
    fb_count = m_fb.size()

    is_fallback = clean_count.eq(0).And(fb_count.gt(0))
    chosen_col = ee.ImageCollection(ee.Algorithms.If(clean_count.gt(0), m_clean, m_fb))

    meta = ee.Dictionary({
        'count': chosen_col.size(),
        'is_fb': is_fallback,
        'src': ee.Algorithms.If(clean_count.gt(0), 'S2_SR_HARMONIZED (<30% AWAN)', ee.Algorithms.If(fb_count.gt(0), 'KOMPOSIT FALLBACK (±30 HARI)', 'TIDAK ADA DATA'))
    }).getInfo()

    if meta['count'] == 0:
        summary_rows.append({'ym': ym, 'year': ym[:4], 'month': ym[5:], 'status': 'TIDAK ADA DATA', 'src': meta['src'], 'count': 0, 'm_color': m_color})
        continue

    m_med = chosen_col.select(['NDVI', 'NDMI']).median().clip(study_area)
    valid_mask = m_med.select('NDVI').mask()
    ndvi_after = m_med.select('NDVI').rename('NDVI_After').updateMask(valid_mask)
    ndmi_after = m_med.select('NDMI').rename('NDMI_After').updateMask(valid_mask)

    before_paired = ndvi_before.updateMask(valid_mask).rename('NDVI_Before')
    d_ndvi = ndvi_after.subtract(before_paired).rename('dNDVI')
    d_ndmi = ndmi_after.subtract(ndmi_before.updateMask(valid_mask)).rename('dNDMI')
    forest_paired = baseline_forest_mask.updateMask(valid_mask)

    deforest_mask = forest_paired.And(d_ndvi.lte(DEFOREST_DELTA_MAX)).And(ndvi_after.lte(DEFOREST_NDVI_MAX))
    degrad_rule = ee.Image(ee.Algorithms.If(
        is_fallback,
        d_ndvi.lte(DEGRAD_DELTA_MIN).And(d_ndmi.lte(DEGRAD_NDMI_MIN)),
        d_ndvi.lte(DEGRAD_DELTA_MIN).Or(d_ndmi.lte(DEGRAD_NDMI_MIN).And(d_ndvi.lt(-0.04)))
    ))
    degrad_mask = forest_paired.And(deforest_mask.Not()).And(degrad_rule)

    # Hitung Statistik Zona Restorasi & Buffer
    def get_zone_stat(geom):
        img_stat = ee.Image.cat([
            before_paired, ndvi_after, d_ndvi,
            degrad_mask.selfMask().multiply(pixel_area_ha).rename('deg_ha'),
            deforest_mask.selfMask().multiply(pixel_area_ha).rename('def_ha')
        ])
        res = img_stat.reduceRegion(reducer=ee.Reducer.mean().combine(ee.Reducer.sum(), '', True), geometry=geom, scale=10, maxPixels=1e13, tileScale=8, bestEffort=True).getInfo()
        return res or {}

    st_rest = get_zone_stat(geom_rest)
    st_buf = get_zone_stat(geom_buf)

    r_deg = st_rest.get('deg_ha_sum') or 0.0
    r_def = st_rest.get('def_ha_sum') or 0.0
    b_deg = st_buf.get('deg_ha_sum') or 0.0
    b_def = st_buf.get('def_ha_sum') or 0.0

    status_txt = 'AMAN'
    if (r_def + b_def) > 0:
        status_txt = 'ALERT DEFORESTASI'
    elif (r_deg + b_deg) > 0:
        status_txt = 'ALERT DEGRADASI'

    summary_rows.append({
        'ym': ym, 'year': ym[:4], 'month': ym[5:], 'status': status_txt,
        'src': meta['src'], 'is_fb': meta['is_fb'], 'count': meta['count'], 'm_color': m_color,
        'r_ndvi_bef': st_rest.get('NDVI_Before_mean'), 'r_ndvi_aft': st_rest.get('NDVI_After_mean'),
        'r_dndvi': st_rest.get('dNDVI_mean'), 'r_deg_ha': r_deg, 'r_def_ha': r_def,
        'b_ndvi_bef': st_buf.get('NDVI_Before_mean'), 'b_ndvi_aft': st_buf.get('NDVI_After_mean'),
        'b_dndvi': st_buf.get('dNDVI_mean'), 'b_deg_ha': b_deg, 'b_def_ha': b_def
    })

    # Ekstrak Poligon Degradasi & Deforestasi
    for mask_obj, jenis_lbl in [(degrad_mask, 'DEGRADASI'), (deforest_mask, 'DEFORESTASI')]:
        fc = mask_obj.selfMask().toInt().rename('cls').reduceToVectors(
            geometry=study_area, scale=30, geometryType='polygon', eightConnected=False, maxPixels=1e13, bestEffort=True
        ).getInfo()
        if fc and fc.get('features'):
            gdf_tmp = gpd.GeoDataFrame.from_features(fc['features'], crs='EPSG:4326')
            gdf_tmp['ym'] = ym
            gdf_tmp['year'] = ym[:4]
            gdf_tmp['jenis'] = jenis_lbl
            gdf_tmp['m_color'] = m_color
            gdf_tmp['luas_ha'] = (gdf_tmp.to_crs('EPSG:6933').geometry.area / 10000).round(2)
            all_alerts_list.append(gdf_tmp[['ym', 'year', 'jenis', 'm_color', 'luas_ha', 'geometry']])

    # Deteksi Bukaan Baru & Lingkaran 140m (Dalam & Luar AOI)
    opening_all = deforest_mask.Or(forest_paired.And(ndvi_after.lte(DEFOREST_NDVI_MAX)).And(d_ndvi.lte(-0.18))).updateMask(valid_mask)
    prior_col = s2_all_masked.filterDate(BASELINE_END, m_start)
    prior_mask = ee.Image(ee.Algorithms.If(
        prior_col.size().gt(0),
        (lambda p_med: baseline_forest_mask.And(p_med.select('NDVI').subtract(ndvi_before).lte(-0.18)))(prior_col.select(['NDVI']).median().clip(study_area)).unmask(0),
        ee.Image(0)
    ))
    new_open = opening_all.And(prior_mask.Not()).selfMask()

    for z_geom, z_tag in [(geom_rest, 'IN_AOI'), (geom_out_aoi, 'OUT_AOI')]:
        cents = new_open.clip(z_geom).selfMask().toInt().reduceToVectors(
            geometry=z_geom, scale=30, geometryType='centroid', maxPixels=1e13, bestEffort=True
        )
        circs = cents.map(lambda pt: ee.Feature(pt.geometry().buffer(NEW_OPENING_CIRCLE_RADIUS_M), {
            'ym': ym, 'year': ym[:4], 'zona': z_tag,
            'lon': pt.geometry().coordinates().get(0),
            'lat': pt.geometry().coordinates().get(1)
        })).getInfo()
        if circs and circs.get('features'):
                      gdf_c = gpd.GeoDataFrame.from_features(circs['features'], crs='EPSG:4326')
            all_circles_list.append(gdf_c[['ym', 'year', 'zona', 'lon', 'lat', 'geometry']])

    # Ekstrak Koordinat Ground Check
    any_change = ee.Image(0).where(degrad_mask, 1).where(deforest_mask, 2).selfMask().rename('code')
    for z_geom, z_name in [(geom_rest, 'PKM_restorasi'), (geom_buf, 'aoi_buffer_5k')]:
        pts = any_change.addBands(ee.Image.pixelLonLat()).addBands(pixel_area_ha.rename('ha')).sample(
            region=z_geom, scale=30, numPixels=8, seed=42, geometries=True
        ).getInfo()
        for f in pts.get('features', []):
            p = f['properties']
            lat, lon = p['latitude'], p['longitude']
            all_gc_list.append({
                'ym': ym, 'year': ym[:4], 'zona': z_name,
                'jenis_alert': 'DEFORESTASI' if p['code'] == 2 else 'DEGRADASI',
                'latitude': round(lat, 6), 'longitude': round(lon, 6),
                'estimasi_ha': round(p['ha'], 3),
                'gmaps_url': f"https://google.com{lat:.6f},{lon:.6f}"
            })

# 6. Simpan Semua Hasil ke Folder data/
pd.DataFrame(summary_rows).to_csv('data/summary_PKM.csv', index=False)
pd.DataFrame(all_gc_list).to_csv('data/groundcheck_PKM.csv', index=False)

if all_alerts_list:
    pd.concat(all_alerts_list, ignore_index=True).to_file('data/alerts_PKM.fgb', driver='FlatGeobuf')
if all_circles_list:
    pd.concat(all_circles_list, ignore_index=True).to_file('data/circles_PKM.fgb', driver='FlatGeobuf')

print("Selesai! Semua data PKM berhasil diperbarui.")

