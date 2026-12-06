"""
Langkah 08b: menentukan kabupaten/kota setiap tempat dari koordinatnya.

Masalah: kolom `wilayah` berasal dari alamat OpenStreetMap dan Wikidata, jadi
tingkatnya campur (kabupaten, kota, kecamatan, bahkan desa) dan hanya terisi
sekitar 20%. Langkah ini menambahkan kolom BARU `kabupaten_kota` yang terisi
dari titik koordinat, dengan tingkat yang selalu sama. Kolom `wilayah` tidak
diubah, supaya data asli dari sumber tetap tersimpan.

Cara kerja: titik (lat, lon) dicocokkan dengan batas 33 kabupaten/kota
Sumatera Utara (data/batas/kabupaten_sumut.geojson). Titik yang jatuh sedikit
di luar batas (karena batas disederhanakan, mis. di pantai) diberi kabupaten
terdekat bila jaraknya tidak lebih dari TOLERANSI_KM. Selebihnya dibiarkan
kosong dan ditampilkan, karena kemungkinan berada di luar Sumatera Utara.

Dijalankan setelah 08_gabung_manual.py dan sebelum 09_kualitas.py.
Mode periksa tanpa mengubah apa pun:  python 08b_isi_wilayah.py --cek
"""
import argparse
import json
import math
import os
from collections import Counter

import pandas as pd
from pymongo import UpdateOne

from koneksi import get_db

# Dicari relatif terhadap lokasi skrip ini, jadi tidak bergantung pada folder tempat perintah dijalankan
BERKAS_BATAS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "data", "batas", "kabupaten_sumut.geojson")
TOLERANSI_KM = 3.0

# Penyeragaman nama agar sama dengan 07_finalisasi.py (nama lama -> nama baku)
ALIAS_NAMA = {"Toba Samosir": "Toba"}


# ======================================================
# FUNGSI GEOMETRI (tanpa library tambahan)
# ======================================================

def muat_batas(path=BERKAS_BATAS):
    """Membaca GeoJSON menjadi daftar wilayah: nama, poligon, kotak pembatas, luas kasar."""
    with open(path, encoding="utf-8") as f:
        geo = json.load(f)
    hasil = []
    for fitur in geo["features"]:
        nama = fitur["properties"]["name"].strip()
        nama = ALIAS_NAMA.get(nama, nama)
        g = fitur["geometry"]
        poligon = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        xs = [p[0] for poly in poligon for p in poly[0]]
        ys = [p[1] for poly in poligon for p in poly[0]]
        kotak = (min(xs), min(ys), max(xs), max(ys))
        hasil.append({"nama": nama, "poligon": poligon, "kotak": kotak,
                      "luas": (kotak[2] - kotak[0]) * (kotak[3] - kotak[1])})
    return hasil


def dalam_cincin(lon, lat, cincin):
    """Uji titik-dalam-poligon dengan metode sinar (ray casting)."""
    di_dalam = False
    j = len(cincin) - 1
    for i in range(len(cincin)):
        xi, yi = cincin[i][0], cincin[i][1]
        xj, yj = cincin[j][0], cincin[j][1]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            di_dalam = not di_dalam
        j = i
    return di_dalam


def dalam_poligon(lon, lat, poly):
    """Cincin pertama = batas luar, sisanya = lubang (mis. kota yang dikelilingi kabupaten)."""
    if not dalam_cincin(lon, lat, poly[0]):
        return False
    return not any(dalam_cincin(lon, lat, lubang) for lubang in poly[1:])


def jarak_titik_segmen_km(lon, lat, a, b):
    """Jarak titik ke ruas garis a-b dalam km (pendekatan bidang datar lokal)."""
    kx = 111.32 * math.cos(math.radians(lat))
    ky = 110.57
    px, py = 0.0, 0.0
    ax, ay = (a[0] - lon) * kx, (a[1] - lat) * ky
    bx, by = (b[0] - lon) * kx, (b[1] - lat) * ky
    dx, dy = bx - ax, by - ay
    panjang2 = dx * dx + dy * dy
    t = 0.0 if panjang2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / panjang2))
    return math.hypot(ax + t * dx - px, ay + t * dy - py)


def jarak_ke_wilayah_km(lon, lat, wilayah):
    terdekat = float("inf")
    for poly in wilayah["poligon"]:
        cincin = poly[0]
        for i in range(len(cincin) - 1):
            terdekat = min(terdekat, jarak_titik_segmen_km(lon, lat, cincin[i], cincin[i + 1]))
    return terdekat


def cari_wilayah(lat, lon, batas):
    """Mengembalikan (nama, metode, jarak_km). metode: 'dalam', 'terdekat', atau 'luar'."""
    cocok = [
        w for w in batas
        if w["kotak"][0] <= lon <= w["kotak"][2] and w["kotak"][1] <= lat <= w["kotak"][3]
        and any(dalam_poligon(lon, lat, p) for p in w["poligon"])
    ]
    if cocok:
        return min(cocok, key=lambda w: w["luas"])["nama"], "dalam", 0.0
    jarak, wil = min(((jarak_ke_wilayah_km(lon, lat, w), w) for w in batas), key=lambda x: x[0])
    if jarak <= TOLERANSI_KM:
        return wil["nama"], "terdekat", jarak
    return None, "luar", jarak


# ======================================================
# PROGRAM UTAMA
# ======================================================

def main():
    parser = argparse.ArgumentParser(description="Mengisi kabupaten/kota dari koordinat")
    parser.add_argument("--cek", action="store_true",
                        help="hanya menampilkan hasil, tanpa mengubah MongoDB dan CSV")
    args = parser.parse_args()

    batas = muat_batas()
    print(f"Batas wilayah dimuat: {len(batas)} kabupaten/kota")

    db = get_db()
    data = list(db["hasil_akhir"].find({}))
    if not data:
        raise SystemExit("Koleksi hasil_akhir kosong. Jalankan 08_gabung_manual.py dulu.")

    metode = Counter()
    terdekat, luar, beda = [], [], []
    nama_batas = {w["nama"].lower(): w["nama"] for w in batas}
    perintah = []
    for d in data:
        nama, cara, jarak = cari_wilayah(d["lat"], d["lon"], batas)
        metode[cara] += 1
        if cara == "terdekat":
            terdekat.append((d["nama_wisata"], nama, jarak))
        elif cara == "luar":
            luar.append((d["nama_wisata"], jarak))
        # Pemeriksaan silang: wilayah dari sumber yang sudah berupa nama kabupaten/kota
        asal = (d.get("wilayah") or "").strip().lower()
        if nama and asal in nama_batas and nama_batas[asal] != nama:
            beda.append((d["nama_wisata"], d.get("wilayah"), nama))
        d["kabupaten_kota"] = nama
        perintah.append(UpdateOne({"_id": d["_id"]}, {"$set": {"kabupaten_kota": nama}}))

    total = len(data)
    terisi = sum(1 for d in data if d["kabupaten_kota"])
    print("\n" + "=" * 60)
    print("RINGKASAN PENGISIAN KABUPATEN/KOTA")
    print("=" * 60)
    print(f"Data diperiksa        : {total}")
    print(f"Di dalam batas        : {metode['dalam']}")
    print(f"Memakai yang terdekat : {metode['terdekat']} (jarak <= {TOLERANSI_KM:g} km)")
    print(f"Di luar batas, kosong : {metode['luar']}")
    print(f"Terisi                : {terisi} dari {total} ({terisi / total * 100:.0f}%)")

    if terdekat:
        print("\nDiberi kabupaten terdekat (titik di tepi batas):")
        for n, w, j in terdekat:
            print(f"  {n}  ->  {w}  ({j:.1f} km)")
    if luar:
        print("\nDi luar batas Sumatera Utara (dibiarkan kosong, perlu dicek):")
        for n, j in luar:
            print(f"  {n}  (terdekat {j:.0f} km dari batas)")
    if beda:
        print("\nBERBEDA dengan wilayah dari sumber (perlu dicek manual):")
        for n, asal, baru in beda:
            print(f"  {n}: sumber '{asal}', koordinat '{baru}'")
    else:
        print("\nPemeriksaan silang: tidak ada yang berbeda dengan wilayah dari sumber.")

    print("\n10 kabupaten/kota terbanyak:")
    for w, n in Counter(d["kabupaten_kota"] for d in data if d["kabupaten_kota"]).most_common(10):
        print(f"  {w}: {n}")

    if args.cek:
        print("\nMode --cek: tidak ada yang diubah.")
        return

    # Simpan ke MongoDB (koleksi hasil_akhir)
    db["hasil_akhir"].bulk_write(perintah)

    # Perbarui CSV dengan aturan yang sama seperti 08_gabung_manual.py
    os.makedirs("output", exist_ok=True)
    df = pd.DataFrame([{k: v for k, v in d.items() if k != "_id"} for d in data])
    for kolom in ["nama_alternatif", "wilayah_alternatif", "sumber",
                  "id_digabung", "kemungkinan_duplikat"]:
        if kolom in df.columns:
            df[kolom] = df[kolom].apply(
                lambda x: "; ".join(map(str, x)) if isinstance(x, list) else x
            )
    df.to_csv(os.path.join("output", "wisata_sumut_final.csv"),
              index=False, encoding="utf-8-sig")
    print("\nSELESAI. Koleksi hasil_akhir diperbarui; "
          "output/wisata_sumut_final.csv diperbarui (kolom kabupaten_kota).")


if __name__ == "__main__":
    main()
