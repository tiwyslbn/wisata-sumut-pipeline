import html
import os
from datetime import datetime, timedelta, timezone

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import psycopg2
import streamlit as st
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()

# ======================================================
# PENGATURAN
# ======================================================
WIB = timezone(timedelta(hours=7))
NAMA_DB = "wisata_sumut"
SEGAR_DETIK = 30      # dashboard menyegarkan diri tiap sekian detik
TTL = 20              # hasil kueri disimpan sementara sekian detik
URL_REPO = "https://github.com/tiwyslbn/wisata-sumut-pipeline"

# Palet terinspirasi kain ulos: merah, hitam, emas, dengan hijau danau sebagai penyeimbang
TINTA = "#1C1917"
MERAH = "#A3201E"
EMAS = "#D4A24C"
HIJAU = "#2F6F5E"
UNGU = "#4B3F72"
ABU = "#B8B2A7"
REDUP = "#6B645B"
GARIS = "#E4DFD6"

WARNA_KATEGORI = {
    "Wisata Alam": HIJAU,
    "Wisata Budaya & Sejarah": MERAH,
    "Wisata Buatan & Edukasi": EMAS,
    "Wisata Religi": UNGU,
    "Lainnya": ABU,
}
LABEL_STATUS = {
    "cocok": "Ada di 2 sumber",
    "hanya_osm": "Hanya OpenStreetMap",
    "hanya_wikidata": "Hanya Wikidata",
}
WARNA_ASAL = {
    "Ada di 2 sumber": MERAH,
    "Hanya OpenStreetMap": HIJAU,
    "Hanya Wikidata": EMAS,
}
WARNA_SUMBER = {"OpenStreetMap": HIJAU, "Wikidata": EMAS, "Gabungan": MERAH}
WARNA_STATUS = {"berhasil": HIJAU, "gagal": "#B42318", "berjalan": EMAS,
                "dibatalkan": "#8A837A"}

ALUR = [  # (label, koleksi MongoDB)
    ("1 Mentah OSM", "raw_osm"), ("2 Mentah Wikidata", "raw_wikidata"),
    ("3 Cleaning OSM", "clean_osm"), ("4 Cleaning Wikidata", "clean_wikidata"),
    ("5 Dedup OSM", "dedup_osm"), ("6 Dedup Wikidata", "dedup_wikidata"),
    ("7 Gabungan 2 sumber", "wisata_final"), ("8 Finalisasi", "wisata_akhir"),
    ("9 Hasil akhir", "hasil_akhir"),
]
KOLOM_INFO = {
    "Nama Inggris": "nama_en", "Wilayah": "wilayah", "Alamat": "alamat",
    "Deskripsi": "deskripsi", "Harga tiket": "harga_tiket",
    "Jam operasional": "jam_operasional", "Website": "website",
}
LABEL_KONSISTENSI = {
    "kategori_tidak_valid": "Kategori tidak valid",
    "koordinat_bermasalah": "Koordinat bermasalah",
    "nama_muncul_lebih_dari_sekali": "Nama muncul lebih dari sekali",
    "nama_mirip_komentar": "Nama mirip kalimat/komentar",
    "nama_spasi_berlebih": "Nama dengan spasi berlebih",
    "catatan_kualitas": "Data bercatatan kualitas",
}
LABEL_PENCOCOKAN = {
    "diusulkan_otomatis": "Pasangan diusulkan program",
    "ditolak_manual": "Ditolak setelah pemeriksaan manual",
    "perlu_dicek": "Perlu dicek (tidak digabung)",
    "ada_di_kedua_sumber": "Tempat yang ada di kedua sumber",
}
TAMPILAN = ["Ringkasan", "Peta dan Data", "Pipeline", "Kualitas Data"]

SQL_TEMPAT = """
SELECT t.id, t.nama_wisata, t.nama_en, k.nama AS kategori, t.wilayah, t.alamat,
       t.deskripsi, t.harga_tiket, t.jam_operasional, t.website, t.lat, t.lon,
       t.status_pencocokan, array_to_string(t.sumber, ', ') AS sumber,
       t.kolom_terisi, t.dimuat_pada
FROM wisata_sumut.tempat_wisata t
JOIN wisata_sumut.kategori k ON k.id = t.kategori_id
ORDER BY t.nama_wisata
"""

st.set_page_config(page_title="Dashboard Wisata Sumatera Utara",
                   page_icon="🗺️", layout="wide", initial_sidebar_state="collapsed")

# Motif belah ketupat bergaya ulos (SVG kecil yang diulang)
POLA = ("url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='56' height='56' "
        "viewBox='0 0 56 56'%3E%3Crect width='56' height='56' fill='%23A3201E'/%3E"
        "%3Cpath d='M28 4L52 28L28 52L4 28Z' fill='%231C1917'/%3E"
        "%3Cpath d='M28 14L42 28L28 42L14 28Z' fill='%23D4A24C'/%3E"
        "%3Cpath d='M28 22L34 28L28 34L22 28Z' fill='%23A3201E'/%3E%3C/svg%3E\")")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;700&family=Fraunces:opsz,wght@9..144,600;9..144,700&display=swap');
:root {--tinta: #1C1917; --merah: #A3201E; --emas: #D4A24C; --hijau: #2F6F5E;
       --redup: #6B645B; --garis: #E4DFD6;}
html, body, .stApp, .stMarkdown, button, input, textarea {font-family: 'DM Sans', 'Segoe UI', sans-serif;}
.block-container {padding-top: 1.4rem; padding-bottom: 2rem; max-width: 1240px;}
footer {visibility: hidden;}
header[data-testid="stHeader"] {background: transparent;}
.stApp h2, .stApp h3, [data-testid="stMetricValue"] {font-family: 'Fraunces', Georgia, serif; color: var(--tinta);}
.stApp h3 {font-size: 1.3rem; font-weight: 600;}
[data-testid="stVerticalBlockBorderWrapper"] {border-radius: 6px;}

.hero {display: grid; grid-template-columns: 1fr 260px; background: #16110F; border-radius: 6px;
       overflow: hidden; margin-bottom: 18px; color: #F5EFE6;}
.hero-isi {padding: 34px 38px 30px 38px;}
.hero-atas {font-size: .72rem; letter-spacing: .2em; color: var(--emas); font-weight: 700;}
.hero-judul {font-family: 'Fraunces', Georgia, serif; font-size: 3.1rem; font-weight: 700;
             line-height: 1.05; margin: 10px 0 12px 0; color: #fff;}
.hero-sub {max-width: 640px; font-size: 1.02rem; line-height: 1.55; color: #D9D1C5;}
.hero-status {display: flex; flex-wrap: wrap; gap: 8px 26px; margin-top: 22px; font-size: .84rem; color: #BFB6A8;}
.titik {display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 8px;
        background: var(--w);}
.hero-pola {background-color: #A3201E; background-image: __POLA__; background-size: 56px 56px;}

.stat-baris {display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); background: #fff;
             border: 1px solid var(--garis); border-radius: 6px; margin-bottom: 18px;}
.stat {padding: 18px 22px; border-right: 1px solid var(--garis);}
.stat:last-child {border-right: 0;}
.stat-judul {font-size: .72rem; letter-spacing: .12em; text-transform: uppercase;
             color: var(--redup); font-weight: 700; margin-bottom: 10px;}
.stat-nilai {font-family: 'Fraunces', Georgia, serif; font-size: 2.5rem; font-weight: 700;
             line-height: 1; color: var(--tinta);}
.stat-ket {font-size: .84rem; color: var(--redup); margin-top: 8px;}

.bagian-kecil {font-size: .72rem; letter-spacing: .16em; color: var(--merah); font-weight: 700;}
.bagian-judul {font-family: 'Fraunces', Georgia, serif; font-size: 1.6rem; font-weight: 600;
               color: var(--tinta); margin: 2px 0 12px 0;}
.sorot {display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 22px;}
.tempat {background: #fff; border: 1px solid var(--garis); border-radius: 6px; padding: 18px 20px;
         display: flex; flex-direction: column; gap: 9px;}
.tempat-tag {align-self: flex-start; font-size: .68rem; font-weight: 700; letter-spacing: .08em;
             text-transform: uppercase; color: #fff; background: var(--w); padding: 3px 9px; border-radius: 2px;}
.tempat-nama {font-family: 'Fraunces', Georgia, serif; font-size: 1.28rem; font-weight: 600;
              line-height: 1.2; color: var(--tinta);}
.tempat-wil {font-size: .82rem; color: var(--redup);}
.tempat-desk {font-size: .9rem; line-height: 1.5; color: #3D3832; display: -webkit-box;
              -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;}
.tempat-foot {margin-top: auto; padding-top: 8px; font-size: .78rem; color: var(--redup);
              display: flex; align-items: center; gap: 4px;}
.tempat-foot span {margin-right: 6px;}
.pip {display: inline-block; width: 14px; height: 5px; background: var(--garis); border-radius: 1px;}
.pip.on {background: var(--w);}
.catatan {font-size: .82rem; color: var(--redup);}

@media (max-width: 900px) {
  .hero {grid-template-columns: 1fr;}
  .hero-pola {display: none;}
  .hero-judul {font-size: 2.3rem;}
  .stat-baris {grid-template-columns: repeat(2, minmax(0, 1fr));}
  .stat:nth-child(2) {border-right: 0;}
  .stat:nth-child(-n+2) {border-bottom: 1px solid var(--garis);}
  .sorot {grid-template-columns: repeat(2, minmax(0, 1fr));}
}
@media (max-width: 600px) {
  .sorot {grid-template-columns: minmax(0, 1fr);}
  .stat-nilai {font-size: 2rem;}
  .stat {padding: 16px;}
}
</style>
""".replace("__POLA__", POLA)
st.markdown(CSS, unsafe_allow_html=True)


# ======================================================
# KONEKSI DAN PENGAMBILAN DATA
# ======================================================
def secret(nama):
    """Kata sandi dari st.secrets (saat deploy) atau dari .env (saat lokal)."""
    try:
        if nama in st.secrets:
            return st.secrets[nama]
    except Exception:
        pass
    return os.getenv(nama)


def bersihkan_uri(nilai, nama):
    """Merapikan kesalahan tempel yang umum: spasi, tanda kutip, dan awalan 'NAMA='."""
    if not nilai:
        return None
    v = str(nilai).strip()
    if v.upper().startswith(nama.upper() + "="):
        v = v.split("=", 1)[1].strip()
    return v.strip('"').strip("'").strip()


@st.cache_data(ttl=TTL, show_spinner=False)
def pg_query(sql):
    uri = bersihkan_uri(secret("POSTGRES_URI"), "POSTGRES_URI")
    if not uri:
        raise ValueError("POSTGRES_URI belum diatur")
    conn = psycopg2.connect(uri, connect_timeout=15)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            kolom = [d[0] for d in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=kolom)
    finally:
        conn.close()


@st.cache_resource
def mongo_db():
    uri = bersihkan_uri(secret("MONGODB_URI"), "MONGODB_URI")
    if not uri:
        raise ValueError("MONGODB_URI belum diatur")
    return MongoClient(uri, serverSelectionTimeoutMS=8000)[NAMA_DB]


@st.cache_data(ttl=TTL, show_spinner=False)
def mongo_runs(n=10):
    return list(mongo_db()["log_pipeline"].find({}, {"_id": 0}).sort("mulai", -1).limit(n))


@st.cache_data(ttl=TTL, show_spinner=False)
def mongo_alur():
    db = mongo_db()
    return {label: db[koleksi].count_documents({}) for label, koleksi in ALUR}


@st.cache_data(ttl=TTL, show_spinner=False)
def mongo_kualitas():
    return mongo_db()["laporan_kualitas"].find_one({}, {"_id": 0})


@st.cache_data(ttl=TTL, show_spinner=False)
def mongo_ekstrak(n=6):
    return list(mongo_db()["log_ekstrak"].find({}, {"_id": 0}).sort("waktu", -1).limit(n))


# ======================================================
# BANTUAN TAMPILAN
# ======================================================
def ke_wib(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB)


def fmt(dt):
    d = ke_wib(dt)
    return d.strftime("%d/%m/%Y %H:%M:%S") if d else "-"


def lalu(dt):
    d = ke_wib(dt)
    if not d:
        return "-"
    detik = int((datetime.now(WIB) - d).total_seconds())
    if detik < 60:
        return f"{max(detik, 0)} detik lalu"
    if detik < 3600:
        return f"{detik // 60} menit lalu"
    if detik < 86400:
        return f"{detik // 3600} jam lalu"
    return f"{detik // 86400} hari lalu"


def stat(judul, nilai, ket):
    return (f'<div class="stat"><div class="stat-judul">{html.escape(judul)}</div>'
            f'<div class="stat-nilai">{html.escape(str(nilai))}</div>'
            f'<div class="stat-ket">{html.escape(ket)}</div></div>')


def judul_bagian(kecil, judul):
    return (f'<div class="bagian-kecil">{html.escape(kecil)}</div>'
            f'<div class="bagian-judul">{html.escape(judul)}</div>')


def pilih_sorotan(df):
    """Satu tempat dengan informasi paling lengkap dari tiap kategori (selain 'Lainnya')."""
    d = df.copy()
    d["_n"] = pd.to_numeric(d["kolom_terisi"], errors="coerce").fillna(0)
    d["_desk"] = d["deskripsi"].notna().astype(int)
    d = d.sort_values(["_n", "_desk", "nama_wisata"], ascending=[False, False, True])
    hasil = []
    for kat in WARNA_KATEGORI:
        if kat == "Lainnya":
            continue
        cuplikan = d[d["kategori"] == kat].head(1)
        if len(cuplikan):
            hasil.append(cuplikan.iloc[0])
    return hasil


def kartu_tempat(r):
    warna = WARNA_KATEGORI.get(r["kategori"], ABU)
    n = pd.to_numeric(r["kolom_terisi"], errors="coerce")
    terisi = 0 if pd.isna(n) else int(n)
    wil = r["wilayah"] if pd.notna(r["wilayah"]) else "Wilayah belum tercatat"
    desk = (" ".join(str(r["deskripsi"]).split()) if pd.notna(r["deskripsi"])
            else "Belum ada deskripsi di sumber data.")
    pip = "".join(f'<i class="pip{" on" if i < terisi else ""}"></i>' for i in range(7))
    return (f'<div class="tempat" style="--w:{warna}">'
            f'<div class="tempat-tag">{html.escape(str(r["kategori"]))}</div>'
            f'<div class="tempat-nama">{html.escape(str(r["nama_wisata"]))}</div>'
            f'<div class="tempat-wil">{html.escape(str(wil))}</div>'
            f'<div class="tempat-desk">{html.escape(desk)}</div>'
            f'<div class="tempat-foot"><span>Informasi</span>{pip}<span>&nbsp;{terisi}/7</span></div>'
            '</div>')


def tampil_plotly(fig, tinggi=None):
    """Menampilkan grafik Plotly dengan gaya seragam (tahan beda versi Streamlit)."""
    fig.update_layout(
        template="plotly_white", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="DM Sans, Segoe UI, sans-serif", size=13, color=TINTA),
        margin=dict(l=8, r=8, t=8, b=8),
    )
    if tinggi:
        fig.update_layout(height=tinggi)
    try:
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    except Exception:
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


def tampil_tabel(df, **kw):
    try:
        st.dataframe(df, hide_index=True, width="stretch", **kw)
    except Exception:
        st.dataframe(df, hide_index=True, use_container_width=True, **kw)


def bingkai():
    try:
        return st.container(border=True)
    except TypeError:
        return st.container()


def pilih_tampilan():
    if hasattr(st, "segmented_control"):
        pilihan = st.segmented_control("Tampilan", TAMPILAN, default=TAMPILAN[0],
                                       key="tampilan", label_visibility="collapsed")
    else:
        pilihan = st.radio("Tampilan", TAMPILAN, horizontal=True, key="tampilan",
                           label_visibility="collapsed")
    return pilihan or TAMPILAN[0]


def tombol_segarkan():
    try:
        return st.button("Segarkan data", width="stretch")
    except Exception:
        return st.button("Segarkan data")


def bar_horizontal(label, nilai, warna, teks=None, rentang_x=None):
    fig = go.Figure(go.Bar(
        x=list(nilai), y=list(label), orientation="h",
        marker=dict(color=warna), text=teks or list(nilai), textposition="outside",
        textfont=dict(color=TINTA), cliponaxis=False,
        hovertemplate="%{y}: %{x}<extra></extra>",
    ))
    try:  # sudut batang membulat (hanya di Plotly versi baru)
        fig.update_traces(marker_cornerradius=4)
    except Exception:
        pass
    fig.update_layout(bargap=0.4)
    fig.update_yaxes(autorange="reversed", showgrid=False, tickfont=dict(color=REDUP))
    fig.update_xaxes(showgrid=True, gridcolor="#ECE7DE", zeroline=False,
                     tickfont=dict(color=REDUP))
    if rentang_x:
        fig.update_xaxes(range=rentang_x)
    return fig


# ======================================================
# HALAMAN UTAMA (menyegarkan diri otomatis)
# ======================================================
@st.fragment(run_every=f"{SEGAR_DETIK}s")
def dashboard():
    # ---- Ambil data dari dua database ----
    df, runs, kual = None, [], None
    galat = []
    try:
        df = pg_query(SQL_TEMPAT)
    except Exception as e:
        galat.append(f"PostgreSQL tidak dapat diakses ({type(e).__name__}).")
    try:
        runs = mongo_runs()
        kual = mongo_kualitas()
    except Exception as e:
        galat.append(f"MongoDB tidak dapat diakses ({type(e).__name__}).")

    terakhir = runs[0] if runs else None
    status = str(terakhir.get("status", "-")) if terakhir else "-"
    warna_status = WARNA_STATUS.get(status, "#8A837A")

    # ---- Spanduk judul ----
    status_html = (f'<span><i class="titik" style="--w:{warna_status}"></i>'
                   f'Pipeline {html.escape(status)} · {html.escape(lalu(terakhir.get("mulai")))}</span>'
                   ) if terakhir else ""
    st.markdown(
        '<div class="hero"><div class="hero-isi">'
        '<div class="hero-atas">PROYEK MSBD · DATA PIPELINE</div>'
        '<div class="hero-judul">Wisata Sumatera Utara</div>'
        '<div class="hero-sub">Data tempat wisata dari OpenStreetMap dan Wikidata yang '
        'dibersihkan, dicocokkan, dan digabung oleh pipeline ETL otomatis.</div>'
        f'<div class="hero-status">{status_html}'
        f'<span>Diperbarui {datetime.now(WIB).strftime("%H:%M:%S")} WIB</span>'
        f'<span>Segar otomatis tiap {SEGAR_DETIK} detik</span></div>'
        '</div><div class="hero-pola"></div></div>',
        unsafe_allow_html=True,
    )
    for pesan in galat:
        st.error(pesan)

    # ---- Angka utama ----
    total = len(df) if df is not None else "-"
    n_kat = df["kategori"].nunique() if df is not None else "-"
    n_cocok = int((df["status_pencocokan"] == "cocok").sum()) if df is not None else "-"
    lengkap = f"{kual.get('kelengkapan_keseluruhan_persen', 0)}%" if kual else "-"
    if terakhir:
        p_nilai = f"{terakhir.get('durasi_detik') or 0:.0f} dtk"
        p_ket = f"{status} · {lalu(terakhir.get('mulai'))}"
    else:
        p_nilai, p_ket = "-", "belum ada catatan"
    st.markdown(
        '<div class="stat-baris">'
        + stat("Tempat wisata", total, f"{n_kat} kategori")
        + stat("Ada di dua sumber", n_cocok, "tergabung dari OSM dan Wikidata")
        + stat("Kelengkapan informasi", lengkap, "rata-rata tujuh kolom informasi")
        + stat("Pipeline terakhir", p_nilai, p_ket)
        + '</div>',
        unsafe_allow_html=True,
    )

    kiri, kanan = st.columns([5, 1])
    with kiri:
        tampilan = pilih_tampilan()
    with kanan:
        if tombol_segarkan():
            st.cache_data.clear()

    # ================= RINGKASAN =================
    if tampilan == TAMPILAN[0] and df is not None:
        sorotan = pilih_sorotan(df)
        if sorotan:
            st.markdown(
                judul_bagian("SOROTAN", "Satu tempat terbaik dari tiap kategori")
                + '<div class="sorot">' + "".join(kartu_tempat(r) for r in sorotan) + '</div>',
                unsafe_allow_html=True)

        a, b = st.columns(2)
        with a, bingkai():
            st.subheader("Komposisi kategori")
            hitung = df["kategori"].value_counts()
            urut = [k for k in WARNA_KATEGORI if k in hitung.index] + \
                   [k for k in hitung.index if k not in WARNA_KATEGORI]
            fig = go.Figure(go.Pie(
                labels=urut, values=[int(hitung[k]) for k in urut], hole=0.66, sort=False,
                marker=dict(colors=[WARNA_KATEGORI.get(k, ABU) for k in urut],
                            line=dict(color="#fff", width=3)),
                textinfo="value", hovertemplate="%{label}: %{value} (%{percent})<extra></extra>",
            ))
            fig.add_annotation(text=f"<b>{len(df)}</b><br>tempat", showarrow=False,
                               font=dict(size=22, family="Fraunces, Georgia, serif"))
            fig.update_layout(legend=dict(orientation="v", y=0.5))
            tampil_plotly(fig, 340)
        with b, bingkai():
            st.subheader("Asal data tempat wisata")
            asal = df["status_pencocokan"].map(LABEL_STATUS).value_counts()
            fig = bar_horizontal(asal.index, asal.values,
                                 [WARNA_ASAL.get(k, ABU) for k in asal.index])
            tampil_plotly(fig, 340)

        c, d = st.columns(2)
        with c, bingkai():
            st.subheader("10 wilayah dengan tempat wisata terbanyak")
            wil = df["wilayah"].dropna().value_counts().head(10)
            if len(wil):
                tampil_plotly(bar_horizontal(wil.index, wil.values, MERAH), 380)
            st.markdown(f'<div class="catatan">Kolom wilayah hanya terisi pada '
                        f'{int(df["wilayah"].notna().sum())} dari {len(df)} data karena '
                        f'keterbatasan sumber.</div>', unsafe_allow_html=True)
        with d, bingkai():
            st.subheader("Alur jumlah data (MongoDB)")
            try:
                alur = mongo_alur()
                dfa = pd.DataFrame({"Tahap": list(alur), "Jumlah": list(alur.values())})
                dfa["Sumber"] = dfa["Tahap"].map(
                    lambda t: "OpenStreetMap" if "OSM" in t
                    else "Wikidata" if "Wikidata" in t and "2 sumber" not in t else "Gabungan")
                fig = bar_horizontal(dfa["Tahap"], dfa["Jumlah"],
                                     [WARNA_SUMBER[s] for s in dfa["Sumber"]])
                tampil_plotly(fig, 380)
                st.markdown('<div class="catatan">Hijau: OpenStreetMap · Emas: Wikidata · '
                            'Merah: hasil gabungan. Dari data mentah hingga hasil akhir.</div>',
                            unsafe_allow_html=True)
            except Exception as e:
                st.error(f"MongoDB tidak dapat diakses ({type(e).__name__}).")

    # ================= PETA DAN DATA =================
    elif tampilan == TAMPILAN[1] and df is not None:
        semua_kat = [k for k in WARNA_KATEGORI if k in set(df["kategori"])] + \
                    sorted(set(df["kategori"]) - set(WARNA_KATEGORI))
        semua_status = list(LABEL_STATUS.values())
        with bingkai():
            f1, f2, f3 = st.columns(3)
            pilih_kat = f1.multiselect("Kategori", semua_kat, default=semua_kat, key="f_kat")
            pilih_status = f2.multiselect("Asal data", semua_status, default=semua_status,
                                          key="f_status")
            cari = f3.text_input("Cari nama tempat", key="f_cari", placeholder="mis. museum")

        d = df[df["kategori"].isin(pilih_kat)].copy()
        d["asal_data"] = d["status_pencocokan"].map(LABEL_STATUS)
        d = d[d["asal_data"].isin(pilih_status)]
        if cari:
            d = d[d["nama_wisata"].str.contains(cari, case=False, na=False, regex=False)]

        st.markdown(f"Menampilkan **{len(d)}** dari {len(df)} tempat wisata")
        if len(d):
            d["wilayah_tampil"] = d["wilayah"].fillna("-")
            kwargs = dict(
                lat="lat", lon="lon", color="kategori", color_discrete_map=WARNA_KATEGORI,
                hover_name="nama_wisata",
                hover_data={"kategori": True, "wilayah_tampil": True, "asal_data": True,
                            "lat": False, "lon": False},
                labels={"wilayah_tampil": "Wilayah", "asal_data": "Asal data", "kategori": "Kategori"},
                zoom=6, center={"lat": 2.1, "lon": 99.0}, height=560,
            )
            try:
                fig = px.scatter_map(d, map_style="carto-positron", **kwargs)
            except AttributeError:
                fig = px.scatter_mapbox(d, mapbox_style="carto-positron", **kwargs)
            fig.update_traces(marker=dict(size=12, opacity=0.9))
            fig.update_layout(legend=dict(orientation="h", y=1.03, x=0, title_text=""))
            with bingkai():
                tampil_plotly(fig)

            tabel_d = d.copy()
            tabel_d["kolom_terisi"] = pd.to_numeric(tabel_d["kolom_terisi"], errors="coerce").fillna(0)
            kolom = ["nama_wisata", "kategori", "wilayah", "deskripsi", "jam_operasional",
                     "website", "asal_data", "kolom_terisi"]
            konfig = {
                "nama_wisata": st.column_config.TextColumn("Nama", width="medium"),
                "kategori": "Kategori", "wilayah": "Wilayah",
                "deskripsi": st.column_config.TextColumn("Deskripsi", width="large"),
                "jam_operasional": "Jam operasional",
                "website": st.column_config.LinkColumn("Website"),
                "asal_data": "Asal data",
                "kolom_terisi": st.column_config.ProgressColumn(
                    "Kelengkapan", min_value=0, max_value=7, format="%d/7"),
            }
            tampil_tabel(tabel_d, column_order=kolom, column_config=konfig)
            st.download_button("Unduh data yang tampil (CSV)",
                               d.drop(columns=["wilayah_tampil"]).to_csv(index=False).encode("utf-8-sig"),
                               "wisata_sumut_terpilih.csv", "text/csv")
        else:
            st.info("Tidak ada data yang cocok dengan filter.")

    # ================= PIPELINE =================
    elif tampilan == TAMPILAN[2]:
        if not runs:
            st.info("Belum ada catatan eksekusi pipeline. Jalankan python pipeline.py.")
        else:
            j = terakhir.get("jumlah") or {}
            teks = (f"Eksekusi terakhir: **{status.upper()}** · run `{terakhir.get('run_id')}` · "
                    f"mulai {fmt(terakhir.get('mulai'))} WIB · pemicu **{terakhir.get('pemicu')}** · "
                    f"mode {terakhir.get('mode')}")
            if status == "berhasil":
                st.success(teks)
            elif status == "gagal":
                st.error(teks + f" · berhenti di {terakhir.get('gagal_di')}")
            else:
                st.info(teks)

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Durasi", f"{terakhir.get('durasi_detik') or 0:.0f} detik")
            m2.metric("Data di MongoDB", j.get("mongo_hasil_akhir", "-"))
            m3.metric("Data di PostgreSQL", j.get("postgres_tempat_wisata", "-"))
            m4.metric("Dua database", "Konsisten" if j.get("konsisten") else "Periksa")

            langkah = terakhir.get("langkah") or []
            a, b = st.columns([3, 2])
            with a, bingkai():
                st.subheader("Lama tiap langkah")
                if langkah:
                    dl = pd.DataFrame(langkah)[["berkas", "keterangan", "status", "detik"]]
                    fig = bar_horizontal(dl["berkas"], dl["detik"],
                                         [WARNA_STATUS.get(s, "#8A837A") for s in dl["status"]],
                                         teks=[f"{x:.0f} dtk" for x in dl["detik"]])
                    tampil_plotly(fig, 420)
                else:
                    st.caption("Belum ada langkah tercatat.")
            with b, bingkai():
                st.subheader("Riwayat eksekusi")
                riwayat = pd.DataFrame([{
                    "Mulai (WIB)": fmt(r.get("mulai")),
                    "Pemicu": r.get("pemicu"),
                    "Status": r.get("status"),
                    "Detik": round(r.get("durasi_detik") or 0),
                } for r in runs])
                tampil_tabel(riwayat)

        try:
            eks = mongo_ekstrak()
            if eks:
                with bingkai():
                    st.subheader("Pengambilan data dari sumber")
                    tampil_tabel(pd.DataFrame([{
                        "Waktu (WIB)": fmt(e.get("waktu")), "Sumber": e.get("sumber"),
                        "Status": e.get("status"), "Baris baru": e.get("jumlah_baru"),
                        "Muncul baru": e.get("muncul_baru"), "Hilang": e.get("hilang"),
                        "Data diganti": "ya" if e.get("diganti") else "tidak",
                    } for e in eks]))
        except Exception:
            pass

    # ================= KUALITAS DATA =================
    elif tampilan == TAMPILAN[3]:
        a, b = st.columns([3, 2])
        with a, bingkai():
            st.subheader("Kelengkapan per kolom")
            if df is not None:
                persen = {label: round(float(df[kol].notna().mean() * 100), 1)
                          for label, kol in KOLOM_INFO.items()}
                persen["Koordinat (lat, lon)"] = round(float(df[["lat", "lon"]].notna().all(axis=1).mean() * 100), 1)
                urut = sorted(persen.items(), key=lambda x: -x[1])
                warna = [HIJAU if v >= 80 else EMAS if v >= 30 else "#B42318" for _, v in urut]
                fig = bar_horizontal([k for k, _ in urut], [v for _, v in urut], warna,
                                     teks=[f"{v}%" for _, v in urut], rentang_x=[0, 112])
                tampil_plotly(fig, 400)
                st.markdown('<div class="catatan">Hijau: ≥ 80% · Emas: 30–79% · Merah: &lt; 30%. '
                            'Alamat, harga tiket, dan jam operasional rendah karena sumber '
                            'tidak mencatatnya.</div>', unsafe_allow_html=True)
        with b, bingkai():
            st.subheader("Konsistensi data")
            if kual:
                kons = kual.get("konsistensi", {})
                tampil_tabel(pd.DataFrame([{
                    "Pemeriksaan": LABEL_KONSISTENSI.get(k, k), "Jumlah": v,
                    "Status": "Baik" if v == 0 else "Perlu dicek",
                } for k, v in kons.items()]))
                st.caption(f"Laporan dibuat {fmt(kual.get('waktu'))} WIB")
            else:
                st.caption("Belum ada laporan kualitas.")

        if kual:
            with bingkai():
                st.subheader("Pencocokan dua sumber")
                cocok = kual.get("pencocokan", {})
                cols = st.columns(len(LABEL_PENCOCOKAN))
                for kol, (kunci, label) in zip(cols, LABEL_PENCOCOKAN.items()):
                    kol.metric(label, cocok.get(kunci, "-"))
                st.caption("Hasil pencocokan berdasarkan pemeriksaan manual, bukan akurasi "
                           "terhadap data acuan yang lengkap.")

    # ---- Kaki halaman ----
    st.divider()
    waktu_muat = fmt(df["dimuat_pada"].max()) + " WIB" if df is not None and len(df) else "-"
    st.markdown(
        f'<div class="catatan">Data tempat wisata terakhir dimuat ke PostgreSQL: {waktu_muat}. '
        'Sumber: © OpenStreetMap contributors (ODbL) dan Wikidata (CC0). '
        'Data tempat wisata disimpan di PostgreSQL (Supabase); data mentah, log pipeline, dan '
        f'laporan kualitas di MongoDB Atlas. · <a href="{URL_REPO}" target="_blank">Kode di GitHub</a>'
        '</div>', unsafe_allow_html=True)


dashboard()