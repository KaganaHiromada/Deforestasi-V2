import streamlit as st
import pandas as pd
import geopandas as gpd
import folium
from streamlit_folium import st_folium
import os

st.set_page_config(page_title="Peta Indikasi Deforestasi — PKM Restorasi", layout="wide")
st.title("🛰️ Peta Area Indikasi Deforestasi & Degradasi — PKM Restorasi")

if not os.path.exists("data/summary_PKM.csv"):
    st.warning("Data belum tersedia. Silakan jalankan workflow GitHub Actions terlebih dahulu.")
    st.stop()

@st.cache_data(ttl=3600)
def load_all_data():
    df_s = pd.read_csv("data/summary_PKM.csv")
    gdf_a = gpd.read_file("data/alerts_PKM.fgb") if os.path.exists("data/alerts_PKM.fgb") else gpd.GeoDataFrame()
    gdf_r = gpd.read_file("data/PKM_AOI.geojson").to_crs("EPSG:4326")
    gdf_b = gpd.read_file("data/PKM_Buffer5Km.geojson").to_crs("EPSG:4326")
    return df_s, gdf_a, gdf_r, gdf_b

df_sum, gdf_alerts, gdf_rest, gdf_buf = load_all_data()

# --- SIDEBAR FILTER ---
with st.sidebar:
    st.header("Filter Periode")
    years = sorted(df_sum['year'].dropna().astype(str).unique(), reverse=True)
    sel_year = st.selectbox("Pilih Tahun", years)

    df_year = df_sum[df_sum['year'].astype(str) == sel_year]
    months = df_year['ym'].tolist()
    sel_ym = st.selectbox("Pilih Bulan (YYYY-MM)", months, index=len(months) - 1)

    sel_mode = st.selectbox(
        "Jenis Area Indikasi",
        ["Semua Indikasi (Degradasi & Deforestasi)", "Hanya Deforestasi", "Hanya Degradasi"]
    )

    st.divider()
    st.subheader("Legenda")
    legenda = [
        ("#d90429", "Indikasi Deforestasi"),
        ("#ff8c00", "Indikasi Degradasi"),
        ("#00ffff", "Batas PKM_restorasi"),
        ("#ff00ff", "Batas Buffer 5 km"),
    ]
    for c, lbl in legenda:
        st.markdown(
            f"<div style='margin-bottom:4px;'><span style='background:{c};width:13px;height:13px;display:inline-block;border:1px solid #444;margin-right:7px;'></span>{lbl}</div>",
            unsafe_allow_html=True
        )

# --- FILTER DATA BULAN TERPILIH ---
row_m = df_year[df_year['ym'] == sel_ym].iloc[0]
sub_alerts = gdf_alerts[gdf_alerts['ym'] == sel_ym] if not gdf_alerts.empty else gpd.GeoDataFrame()

if not sub_alerts.empty:
    if sel_mode == "Hanya Deforestasi":
        sub_alerts = sub_alerts[sub_alerts['jenis'] == 'DEFORESTASI']
    elif sel_mode == "Hanya Degradasi":
        sub_alerts = sub_alerts[sub_alerts['jenis'] == 'DEGRADASI']

# Ringkasan singkat di atas peta
luas_def = sub_alerts[sub_alerts['jenis'] == 'DEFORESTASI']['luas_ha'].sum() if not sub_alerts.empty else 0.0
luas_deg = sub_alerts[sub_alerts['jenis'] == 'DEGRADASI']['luas_ha'].sum() if not sub_alerts.empty else 0.0

c1, c2, c3 = st.columns(3)
c1.metric("Periode & Sumber Citra", sel_ym, f"{int(row_m['count'])} scene | {row_m['src']}")
c2.metric("Indikasi Deforestasi", f"{luas_def:,.2f} Ha")
c3.metric("Indikasi Degradasi", f"{luas_deg:,.2f} Ha")

# --- PETA LAYAR PENUH (FOLIUM MURNI) ---
center = gdf_rest.geometry.union_all().centroid
m = folium.Map(
    location=[center.y, center.x],
    zoom_start=11,
    tiles="https://arcgisonline.com{z}/{y}/{x}",
    attr="Esri World Imagery"
)

# Tambahkan opsi basemap tambahan
folium.TileLayer("OpenStreetMap", name="OpenStreetMap").add_to(m)

if not sub_alerts.empty:
    folium.GeoJson(
        sub_alerts,
        name=f"Area Indikasi ({sel_ym})",
        style_function=lambda f: {
            'fillColor': '#d90429' if f['properties']['jenis'] == 'DEFORESTASI' else '#ff8c00',
            'color': '#d90429' if f['properties']['jenis'] == 'DEFORESTASI' else '#ff8c00',
            'weight': 1.5,
            'fillOpacity': 0.55
        },
        tooltip=folium.GeoJsonTooltip(
            fields=['ym', 'jenis', 'luas_ha'],
            aliases=['Bulan:', 'Indikasi:', 'Luas (Ha):']
        )
    ).add_to(m)
else:
    st.info(f"Tidak ditemukan area indikasi perubahan pada periode **{sel_ym}**.")

folium.GeoJson(
    gdf_buf,
    name="Batas Buffer 5 km",
    style_function=lambda x: {'fillColor': 'none', 'color': '#ff00ff', 'weight': 2}
).add_to(m)

folium.GeoJson(
    gdf_rest,
    name="Batas PKM_restorasi",
    style_function=lambda x: {'fillColor': 'none', 'color': '#00ffff', 'weight': 2.5}
).add_to(m)

folium.LayerControl().add_to(m)
st_folium(m, width=None, height=650, returned_objects=[])
