import streamlit as st
import pandas as pd
import geopandas as gpd
import folium
import os
import geemap.foliumap as geemap

st.set_page_config(page_title="Dashboard PKM Restorasi", layout="wide")
st.title("🛰️ Dashboard Monitoring Deforestasi & Degradasi — PKM Restorasi")

if not os.path.exists("data/summary_PKM.csv"):
    st.warning("Data belum tersedia. Silakan jalankan workflow GitHub Actions terlebih dahulu.")
    st.stop()

df_sum = pd.read_csv("data/summary_PKM.csv")
df_gc = pd.read_csv("data/groundcheck_PKM.csv") if os.path.exists("data/groundcheck_PKM.csv") else pd.DataFrame()
gdf_alerts = gpd.read_file("data/alerts_PKM.fgb") if os.path.exists("data/alerts_PKM.fgb") else gpd.GeoDataFrame()
gdf_rest = gpd.read_file("data/PKM_AOI.geojson").to_crs("EPSG:4326")
gdf_buf = gpd.read_file("data/PKM_Buffer5Km.geojson").to_crs("EPSG:4326")

# --- SIDEBAR FILTER ---
with st.sidebar:
    st.header("Filter Pengamatan")
    years = sorted(df_sum['year'].dropna().astype(str).unique(), reverse=True)
    sel_year = st.selectbox("Pilih Tahun", years)

    df_year = df_sum[df_sum['year'].astype(str) == sel_year]
    months = df_year['ym'].tolist()
    sel_ym = st.selectbox("Pilih Bulan (YYYY-MM)", months, index=len(months) - 1)

    sel_mode = st.selectbox(
        "Mode Filter Alert",
        ["Semua Alert (Degradasi & Deforestasi)", "Hanya Deforestasi", "Hanya Degradasi"]
    )

    st.divider()
    st.subheader("Legenda")
    legenda = [
        ("#d90429", "Poly Deforestasi"),
        ("#ff8c00", "Poly Degradasi"),
        ("#00ffff", "Batas PKM_restorasi"),
        ("#ff00ff", "Batas Buffer 5 km"),
    ]
    for c, lbl in legenda:
        st.markdown(f"<span style='background:{c};width:13px;height:13px;display:inline-block;border:1px solid #444;margin-right:7px;'></span>{lbl}", unsafe_allow_html=True)

# --- METRIK BULAN TERPILIH ---
row_m = df_year[df_year['ym'] == sel_ym].iloc[0]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Status Periode", row_m['status'], f"{int(row_m['count'])} scene | {row_m['src']}")
c2.metric("Restorasi (AOI)", f"Def: {row_m.get('r_def_ha', 0):.1f} ha", f"Deg: {row_m.get('r_deg_ha', 0):.1f} ha | dNDVI: {row_m.get('r_dndvi', 0):.2f}")
c3.metric("Buffer 5 km", f"Def: {row_m.get('b_def_ha', 0):.1f} ha", f"Deg: {row_m.get('b_deg_ha', 0):.1f} ha | dNDVI: {row_m.get('b_dndvi', 0):.2f}")
c4.metric("Warna Unik Bulan", sel_ym, f"Kode: {row_m['m_color']}")

# --- PETA & TABEL GROUND CHECK ---
col_map, col_info = st.columns([1.6, 1])

with col_map:
    st.subheader(f"Peta Sebaran Perubahan ({sel_ym})")
    center = gdf_rest.geometry.union_all().centroid
    m = geemap.Map(center=[center.y, center.x], zoom=12, basemap="HYBRID")

    # Filter Poligon Alert (Deforestasi & Degradasi)
    if not gdf_alerts.empty:
        sub_alerts = gdf_alerts[gdf_alerts['ym'] == sel_ym]
        if sel_mode == "Hanya Deforestasi":
            sub_alerts = sub_alerts[sub_alerts['jenis'] == 'DEFORESTASI']
        elif sel_mode == "Hanya Degradasi":
            sub_alerts = sub_alerts[sub_alerts['jenis'] == 'DEGRADASI']

        if not sub_alerts.empty:
            folium.GeoJson(
                sub_alerts,
                name=f"Alert Poligon ({sel_ym})",
                style_function=lambda f: {
                    'fillColor': '#d90429' if f['properties']['jenis'] == 'DEFORESTASI' else '#ff8c00',
                    'color': '#d90429' if f['properties']['jenis'] == 'DEFORESTASI' else '#ff8c00',
                    'weight': 1.5, 'fillOpacity': 0.55
                },
                tooltip=folium.GeoJsonTooltip(fields=['ym', 'jenis', 'luas_ha'], aliases=['Bulan:', 'Jenis:', 'Luas (Ha):'])
            ).add_to(m)

    # Batas Buffer & Restorasi di Paling Atas
    folium.GeoJson(
        gdf_buf, name="Batas Buffer 5 km",
        style_function=lambda x: {'fillColor': 'none', 'color': '#ff00ff', 'weight': 2}
    ).add_to(m)
    folium.GeoJson(
        gdf_rest, name="Batas PKM_restorasi",
        style_function=lambda x: {'fillColor': 'none', 'color': '#00ffff', 'weight': 2.5}
    ).add_to(m)

    m.to_streamlit(height=580)

with col_info:
    st.subheader(f"📍 Koordinat Ground Check ({sel_ym})")
    if not df_gc.empty:
        sub_gc = df_gc[df_gc['ym'] == sel_ym]
        if sel_mode == "Hanya Deforestasi":
            sub_gc = sub_gc[sub_gc['jenis_alert'] == 'DEFORESTASI']
        elif sel_mode == "Hanya Degradasi":
            sub_gc = sub_gc[sub_gc['jenis_alert'] == 'DEGRADASI']

        if not sub_gc.empty:
            st.dataframe(sub_gc[['zona', 'jenis_alert', 'latitude', 'longitude', 'estimasi_ha']], use_container_width=True, height=340)
            st.download_button(
                "⬇️ Download CSV Ground Check",
                data=sub_gc.to_csv(index=False).encode('utf-8'),
                file_name=f"GroundCheck_PKM_{sel_ym}.csv",
                mime="text/csv"
            )
        else:
            st.info("Tidak ada titik koordinat alert pada periode & filter ini.")
    else:
        st.info("Belum ada data koordinat lapangan.")
