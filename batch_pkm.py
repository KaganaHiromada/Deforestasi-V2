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

# 2. Baca & Bersihkan GeoJSON Lokal
def load_clean_ee_geom(filepath):
    gdf = gpd.read_file(filepath).to_crs('EPSG:4326')
    gdf = gdf[gdf.geometry.notnull() & ~gdf.geometry.is_empty].copy()
    gdf['geometry'] = shapely.force_2d(gdf.geometry.make_valid())
    unified = gdf.geometry.union_all().simplify(0.0005, preserve_topology=True)
    return ee.Geometry(unified.__geo_interface__)

geom_rest = load_clean_ee_geom('data/PKM_AOI.geojson')
geom_buf = load_clean_ee_geom('data/PKM_Buffer5Km.geojson')
study_area = geom_rest.union(geom_buf, 100)

# 3. Konstanta & Parameter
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
    optical = img.select(['B2', 'B4', 'B8', 'B11']).multiply(0.0001).updateMask(cs_clear.And(scl_clear))
    optical = optical.updateMask(optical.select('B2').lt(0.14))
    ndvi = optical.normalizedDifference(['B8', 'B4']).rename('NDVI')
    ndmi = optical.normalizedDifference(['B8', 'B11']).rename('NDMI')
    return ndvi.addBands(ndmi).copyProperties(img, ['system:time_start'])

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

# Cek progres lama (Incremental)
existing_summary = pd.read_csv('data/summary_PKM.csv') if os.path.exists('data/summary_PKM.csv') else pd.DataFrame()
existing_alerts = gpd.read_file('data/alerts_PKM.fgb') if os.path.exists('data/alerts_PKM.fgb') else gpd.GeoDataFrame()

done_months = set(existing_summary['ym'].tolist()) if not existing_summary.empty else set()
months_to_run = [ym for ym in MONTH_LABELS if ym <= current_ym_limit and (ym not in done_months or ym == current_ym_limit)]

summary_rows = existing_summary[existing_summary['ym'] != current_ym_limit].to_dict('records') if not existing_summary.empty else []
all_alerts_list = [existing_alerts[existing_alerts['ym'] != current_ym_limit]] if not existing_alerts.empty else []

# 5. Iterasi Bulan & Ekstraksi Area Indikasi
for ym in months_to_run:
    print(f"Memproses bulan: {ym}...", flush=True)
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
        'src': ee.Algorithms.If(clean_count.gt(0), 'S2_SR_HARMONIZED (<30% AWAN)', ee.Algorithms.If(fb_count.gt(0), 'KOMPOSIT FALLBACK (±30 HARI)', 'TIDAK ADA DATA'))
    }).getInfo()

    if meta['count'] == 0:
        summary_rows.append({'ym': ym, 'year': ym[:4], 'month': ym[5:], 'src': meta['src'], 'count': 0, 'm_color': m_color})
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

    # Ekstrak Poligon Area Indikasi (1x reduceToVectors skala 30m)
    combined_alert = ee.Image(0).where(degrad_mask, 1).where(deforest_mask, 2).selfMask().toInt().rename('cls')
    connected = combined_alert.connectedPixelCount(32, False)
    filtered_alert = combined_alert.updateMask(connected.gte(4))

    fc = filtered_alert.reduceToVectors(
        geometry=study_area, scale=30, geometryType='polygon',
        eightConnected=False, labelProperty='cls', maxPixels=1e13, bestEffort=True
    ).limit(4500).getInfo()

    if fc and fc.get('features'):
        gdf_tmp = gpd.GeoDataFrame.from_features(fc['features'], crs='EPSG:4326')
        gdf_tmp['ym'] = ym
        gdf_tmp['year'] = ym[:4]
        gdf_tmp['jenis'] = gdf_tmp['cls'].map({1: 'DEGRADASI', 2: 'DEFORESTASI'})
        gdf_tmp['m_color'] = m_color
        gdf_tmp['luas_ha'] = (gdf_tmp.to_crs('EPSG:6933').geometry.area / 10000).round(2)
        all_alerts_list.append(gdf_tmp[['ym', 'year', 'jenis', 'm_color', 'luas_ha', 'geometry']])

    summary_rows.append({'ym': ym, 'year': ym[:4], 'month': ym[5:], 'src': meta['src'], 'count': meta['count'], 'm_color': m_color})

    # Simpan progres setiap selesai 1 bulan
    pd.DataFrame(summary_rows).sort_values('ym').to_csv('data/summary_PKM.csv', index=False)
    if all_alerts_list:
        valid_gdfs = [g for g in all_alerts_list if not g.empty]
        if valid_gdfs:
            pd.concat(valid_gdfs, ignore_index=True).to_file('data/alerts_PKM.fgb', driver='FlatGeobuf')
    print(f"  -> Selesai bulan {ym}", flush=True)

print("Selesai! Data area indikasi PKM berhasil diperbarui.")
