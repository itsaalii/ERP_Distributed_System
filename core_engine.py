import copy
from datetime import datetime
import json
import os
import threading
import uuid

DB_FILE = "database_erp.json"


class ERPCore:
    """Mesin utama (State) yang dilindungi Mutex Lock lokal dan opsional koordinator Lamport P2P."""

    def __init__(self, db_file=DB_FILE, seed_file=DB_FILE, coordinator=None):
        self.lock = threading.Lock()
        self.db_file = db_file
        self.seed_file = seed_file
        self.coordinator = coordinator
        self.db = self.load_db()

    def set_coordinator(self, coordinator):
        self.coordinator = coordinator

    def _default_db(self):
        return {
            "version": 0,
            "inventaris": {
                "BRG001": {"nama": "Laptop Asus ROG", "harga": 15000000, "stok": 10},
                "BRG002": {"nama": "Mouse Wireless", "harga": 250000, "stok": 50},
            },
            "transaksi": [],
        }

    def load_db(self):
        path_to_read = self.db_file if os.path.exists(self.db_file) else self.seed_file
        if path_to_read and os.path.exists(path_to_read):
            with open(path_to_read, "r", encoding="utf-8") as f:
                data = json.load(f)
            data.setdefault("version", 0)
            data.setdefault("inventaris", {})
            data.setdefault("transaksi", [])
            if path_to_read != self.db_file:
                self._write_file(data)
            return data
        data = self._default_db()
        self._write_file(data)
        return data

    def _write_file(self, data):
        tmp_path = f"{self.db_file}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
        os.replace(tmp_path, self.db_file)

    def save_db(self):
        self._write_file(self.db)

    def get_version(self) -> int:
        with self.lock:
            return int(self.db.get("version", 0))

    def export_state(self) -> dict:
        with self.lock:
            return copy.deepcopy(self.db)

    def import_state(self, state: dict) -> bool:
        if not isinstance(state, dict):
            return False
        with self.lock:
            incoming_ver = int(state.get("version", 0))
            current_ver = int(self.db.get("version", 0))
            if incoming_ver <= current_ver:
                return False
            self.db = {
                "version": incoming_ver,
                "inventaris": copy.deepcopy(state.get("inventaris", {})),
                "transaksi": copy.deepcopy(state.get("transaksi", [])),
            }
            self.save_db()
            return True

    def _tambah_stok_local(self, id_barang, nama, harga, tambahan_stok):
        with self.lock:
            id_barang = str(id_barang).strip().upper()
            if not id_barang:
                return {"status": "error", "pesan": "ID Barang tidak boleh kosong."}
            if harga < 0 or tambahan_stok < 0:
                return {"status": "error", "pesan": "Harga dan stok masuk tidak boleh negatif."}

            inv = self.db["inventaris"]
            if id_barang in inv:
                inv[id_barang]["stok"] += tambahan_stok
                inv[id_barang]["harga"] = harga
                msg = f"Stok {id_barang} berhasil ditambahkan."
            else:
                inv[id_barang] = {"nama": nama, "harga": harga, "stok": tambahan_stok}
                msg = f"Barang baru {id_barang} berhasil didaftarkan."
            self.db["version"] = int(self.db.get("version", 0)) + 1
            self.save_db()
            return {"status": "success", "pesan": msg}

    def tambah_stok(self, id_barang, nama, harga, tambahan_stok):
        if self.coordinator is not None:
            return self.coordinator.run_in_cs(
                lambda: self._tambah_stok_local(id_barang, nama, harga, tambahan_stok)
            )
        return self._tambah_stok_local(id_barang, nama, harga, tambahan_stok)

    def cari_barang(self, keyword):
        with self.lock:
            keyword = str(keyword).lower()
            hasil = [
                {"id": k, **v}
                for k, v in self.db["inventaris"].items()
                if keyword in v["nama"].lower() or keyword in k.lower()
            ]
            return {"status": "success", "data": hasil}

    def _catat_transaksi_local(self, id_barang, qty):
        with self.lock:
            id_barang = str(id_barang).strip().upper()
            if qty <= 0:
                return {"status": "error", "pesan": "Jumlah pembelian harus lebih dari 0."}
            inv = self.db["inventaris"]
            if id_barang not in inv:
                return {"status": "error", "pesan": "ID Barang tidak ditemukan."}
            if inv[id_barang]["stok"] < qty:
                return {"status": "error", "pesan": f"Stok tidak cukup! Sisa: {inv[id_barang]['stok']}"}

            inv[id_barang]["stok"] -= qty
            total_harga = inv[id_barang]["harga"] * qty
            record = {
                "id_transaksi": "TRX-" + str(uuid.uuid4())[:8].upper(),
                "waktu": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "id_barang": id_barang,
                "nama_barang": inv[id_barang]["nama"],
                "qty": qty,
                "total_harga": total_harga,
            }
            self.db["transaksi"].append(record)
            self.db["version"] = int(self.db.get("version", 0)) + 1
            self.save_db()
            return {"status": "success", "data": record}

    def catat_transaksi(self, id_barang, qty):
        if self.coordinator is not None:
            return self.coordinator.run_in_cs(lambda: self._catat_transaksi_local(id_barang, qty))
        return self._catat_transaksi_local(id_barang, qty)

    def laporan_keuangan(self):
        with self.lock:
            trx = self.db["transaksi"]
            stok_kritis = [
                f"{k} ({v['nama']}) - Sisa {v['stok']}"
                for k, v in self.db["inventaris"].items()
                if v["stok"] < 10
            ]
            return {
                "status": "success",
                "data": {
                    "total_transaksi": len(trx),
                    "total_pendapatan": sum(t["total_harga"] for t in trx),
                    "total_item_terjual": sum(t["qty"] for t in trx),
                    "peringatan_stok": stok_kritis,
                    "riwayat_terakhir": trx[-5:],
                },
            }
