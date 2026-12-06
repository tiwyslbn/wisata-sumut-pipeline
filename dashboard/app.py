import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import psycopg2
import psycopg2.errors
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()

# ======================================================
# PENGATURAN
# ======================================================
NAMA_DB = "wisata_sumut"
SEGAR_DETIK = 30      # dashboard menyegarkan diri tiap sekian detik
TTL = 20              # hasil kueri disimpan sementara sekian detik
URL_REPO = "https://github.com/tiwyslbn/wisata-sumut-pipeline"
BERKAS_TAMPILAN = Path(__file__).parent / "tampilan.html"

ALUR = [  # (label, koleksi MongoDB)
    ("1 Mentah OSM", "raw_osm"), ("2 Mentah Wikidata", "raw_wikidata"),
    ("3 Cleaning OSM", "clean_osm"), ("4 Cleaning Wikidata", "clean_wikidata"),
    ("5 Dedup OSM", "dedup_osm"), ("6 Dedup Wikidata", "dedup_wikidata"),
    ("7 Gabungan 2 sumber", "wisata_final"), ("8 Finalisasi", "wisata_akhir"),
    ("9 Hasil akhir", "hasil_akhir"),
]
KATEGORI = ["Wisata Alam", "Wisata Budaya & Sejarah", "Wisata Buatan & Edukasi", "Wisata Religi", "Lainnya"]
STATUS_KODE = {"hanya_osm": 0, "hanya_wikidata": 1, "cocok": 2}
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

SQL_TEMPAT = """
SELECT t.id, t.nama_wisata, t.nama_en, k.nama AS kategori, t.wilayah, t.kabupaten_kota, t.alamat,
       t.deskripsi, t.harga_tiket, t.jam_operasional, t.website, t.lat, t.lon,
       t.status_pencocokan, array_to_string(t.sumber, ', ') AS sumber,
       t.kolom_terisi, t.dimuat_pada
FROM wisata_sumut.tempat_wisata t
JOIN wisata_sumut.kategori k ON k.id = t.kategori_id
ORDER BY t.nama_wisata
"""

# Cadangan: dipakai kalau tabel di PostgreSQL belum punya kolom kabupaten_kota
# (sebelum pipeline dijalankan ulang setelah langkah 08b ditambahkan).
SQL_TEMPAT_LAMA = SQL_TEMPAT.replace("t.kabupaten_kota", "NULL::text AS kabupaten_kota")

st.set_page_config(page_title="Wisata Sumatera Utara", page_icon="🗺️",
                   layout="wide", initial_sidebar_state="collapsed")
st.markdown("""<style>
.stApp {background:#110D0B;}
.block-container {padding:0 !important; max-width:100% !important;}
header[data-testid="stHeader"], [data-testid="stToolbar"], footer {display:none !important;}
[data-testid="stVerticalBlock"] {gap:0;}
iframe {border:0; display:block;}
</style>""", unsafe_allow_html=True)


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
    return [[label, db[koleksi].count_documents({})] for label, koleksi in ALUR]


@st.cache_data(ttl=TTL, show_spinner=False)
def mongo_kualitas():
    return mongo_db()["laporan_kualitas"].find_one({}, {"_id": 0})


@st.cache_data(ttl=TTL, show_spinner=False)
def mongo_ekstrak(n=6):
    return list(mongo_db()["log_ekstrak"].find({}, {"_id": 0}).sort("waktu", -1).limit(n))


# ======================================================
# MENYIAPKAN DATA UNTUK TAMPILAN
# ======================================================
def iso(dt):
    """Waktu ke teks ISO (UTC) agar bisa diubah ke WIB di tampilan."""
    if dt is None or not hasattr(dt, "isoformat"):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def teks_atau_none(v):
    return None if pd.isna(v) else " ".join(str(v).split())


def kunci_carto():
    """Kunci API CARTO (opsional). Tanpa kunci, peta dasar memakai OpenStreetMap."""
    k = (secret("CARTO_API_KEY") or "").strip().strip('"').strip("'")
    return k if re.fullmatch(r"[A-Za-z0-9_\-]{8,200}", k) else ""


def siapkan_tempat(df, ada_kab):
    """ada_kab: True bila kolom kabupaten_kota sudah terisi di database."""
    kolom_wil = "kabupaten_kota" if ada_kab else "wilayah"
    wilayah = sorted(df[kolom_wil].dropna().unique().tolist())
    indeks = {w: i for i, w in enumerate(wilayah)}
    baris = []
    for r in df.itertuples(index=False):
        desk = teks_atau_none(r.deskripsi)
        k = pd.to_numeric(r.kolom_terisi, errors="coerce")
        baris.append([
            teks_atau_none(r.nama_wisata),
            KATEGORI.index(r.kategori) if r.kategori in KATEGORI else 4,
            indeks.get(getattr(r, kolom_wil), -1) if pd.notna(getattr(r, kolom_wil)) else -1,
            round(float(r.lat), 5), round(float(r.lon), 5), desk,
            0 if pd.isna(k) else int(k),
            teks_atau_none(r.website), teks_atau_none(r.jam_operasional),
            STATUS_KODE.get(r.status_pencocokan, 0),
            teks_atau_none(r.nama_en), teks_atau_none(r.alamat), teks_atau_none(r.harga_tiket),
            # Lokasi asli dari sumber (bisa kecamatan atau desa), hanya bila berbeda dari kabupaten/kota
            teks_atau_none(r.wilayah) if ada_kab and r.wilayah != r.kabupaten_kota else None,
        ])
    return baris, wilayah


def siapkan_runs(runs):
    hasil = []
    for r in runs:
        hasil.append({
            "status": r.get("status"), "mulai": iso(r.get("mulai")),
            "durasi": r.get("durasi_detik") or 0, "pemicu": r.get("pemicu"),
            "mode": r.get("mode"), "run_id": r.get("run_id"), "gagal_di": r.get("gagal_di"),
            "jumlah": r.get("jumlah") or {},
            "langkah": [{"berkas": s.get("berkas"), "status": s.get("status"),
                         "detik": s.get("detik") or 0} for s in (r.get("langkah") or [])],
        })
    return hasil


def siapkan_kualitas(kual):
    if not kual:
        return None
    return {
        "kelengkapan": kual.get("kelengkapan_keseluruhan_persen", 0),
        "waktu": iso(kual.get("waktu")),
        "konsistensi": [[LABEL_KONSISTENSI.get(k, k), v] for k, v in (kual.get("konsistensi") or {}).items()],
        "pencocokan": [[LABEL_PENCOCOKAN.get(k, k), kual.get("pencocokan", {}).get(k, "-")]
                       for k in LABEL_PENCOCOKAN],
    }


def siapkan_ekstrak(eks):
    return [{"waktu": iso(e.get("waktu")), "sumber": e.get("sumber"), "status": e.get("status"),
             "jumlah_baru": e.get("jumlah_baru"), "muncul_baru": e.get("muncul_baru"),
             "hilang": e.get("hilang"), "diganti": bool(e.get("diganti"))} for e in eks]


def tampilkan_halaman(halaman):
    """Menanam halaman HTML. Memakai st.iframe (Streamlit baru); kalau belum ada, memakai cara lama."""
    if hasattr(st, "iframe"):
        st.iframe(halaman, height="content")
    else:
        components.html(halaman, height=1500, scrolling=False)


# ======================================================
# HALAMAN UTAMA (menyegarkan diri otomatis)
# ======================================================
@st.fragment(run_every=f"{SEGAR_DETIK}s")
def dashboard():
    df, runs, kual, alur, eks, galat = None, [], None, None, [], []
    try:
        try:
            df = pg_query(SQL_TEMPAT)
        except psycopg2.errors.UndefinedColumn:
            df = pg_query(SQL_TEMPAT_LAMA)
    except Exception as e:
        galat.append(f"PostgreSQL tidak dapat diakses ({type(e).__name__}).")
    try:
        runs = mongo_runs()
        kual = mongo_kualitas()
        alur = mongo_alur()
        eks = mongo_ekstrak()
    except Exception as e:
        galat.append(f"MongoDB tidak dapat diakses ({type(e).__name__}).")
    for pesan in galat:
        st.error(pesan)
    if df is None or not len(df):
        st.info("Menunggu data dari PostgreSQL.")
        return

    ada_kab = bool(df["kabupaten_kota"].notna().any())
    baris, wilayah = siapkan_tempat(df, ada_kab)
    kolom = [["Kabupaten/kota" if (ada_kab and label == "Wilayah") else label,
              round(float(df["kabupaten_kota" if (ada_kab and kol == "wilayah") else kol].notna().mean() * 100), 1)]
             for label, kol in KOLOM_INFO.items()]
    kolom.append(["Koordinat", round(float(df[["lat", "lon"]].notna().all(axis=1).mean() * 100), 1)])
    kolom.sort(key=lambda x: -x[1])
    data = {
        "rows": baris, "wil": wilayah, "kab": ada_kab, "kol": kolom, "segar": SEGAR_DETIK, "repo": URL_REPO,
        "runs": siapkan_runs(runs), "alur": alur,
        "kual": siapkan_kualitas(kual), "ekstrak": siapkan_ekstrak(eks),
        "dimuat": iso(df["dimuat_pada"].max()), "carto": kunci_carto(),
    }
    muatan = json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/")
    halaman = BERKAS_TAMPILAN.read_text(encoding="utf-8").replace("__DATA__", muatan)
    # Isi halaman hanya berubah bila data di database berubah, jadi pilihan peta tidak ter-reset.
    tampilkan_halaman(halaman)


dashboard()
