"""Pengujian otomatis untuk P2P Lamport Mutual Exclusion, Replikasi State, Failover, dan Recovery."""
from concurrent.futures import ThreadPoolExecutor
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

# Gunakan port offset & direktori DB sementara agar tidak bentrok dengan server lain yang mungkin berjalan
os.environ["ERP_PORT_OFFSET"] = "10000"
os.environ["ERP_ALL_LOCAL"] = "1"
TEMP_DB_DIR = tempfile.mkdtemp(prefix="erp_lamport_test_")
os.environ["ERP_DB_DIR"] = TEMP_DB_DIR

from cluster_config import (
    NODES,
    get_cluster_status,
    get_node,
    rest_failover,
    rmi_failover,
    tcp_rpc_failover,
    tcp_rpc_node,
)


def wait_until_ports_up(node_ids, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = get_cluster_status()
        by_id = {n["id"]: n for n in st["nodes"]}
        if all(by_id[nid]["alive"] and by_id[nid]["rpc"] and by_id[nid]["rmi"] and by_id[nid]["rest"] for nid in node_ids):
            return
        time.sleep(0.25)
    raise TimeoutError(f"Node {node_ids} gagal aktif dalam {timeout} detik.")


def main():
    procs = {}
    env = os.environ.copy()
    try:
        for nid in (1, 2, 3):
            procs[nid] = subprocess.Popen(
                [sys.executable, "server_hybrid.py", "--node", str(nid)],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        wait_until_ports_up([1, 2, 3])
        time.sleep(1.8)

        # 1. Uji 3 request pembelian bersamaan ke 3 node berbeda (stok awal BRG001 = 5, masing-masing minta 4)
        barrier = threading.Barrier(3)

        def buy_from_node(nid):
            node = get_node(nid)
            barrier.wait(timeout=5)
            return tcp_rpc_node(node, "catat_transaksi", ("BRG001", 4))

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(buy_from_node, [1, 2, 3]))

        successes = [r for r in results if r["status"] == "success"]
        failures = [r for r in results if r["status"] == "error"]
        assert len(successes) == 1, f"Seharusnya tepat 1 sukses, hasil: {results}"
        assert len(failures) == 2, f"Seharusnya tepat 2 gagal, hasil: {results}"
        assert all("node_id" in r and "lamport_clock" in r for r in results), f"Metadata Lamport hilang: {results}"
        print(f"[PASS] Concurrency Lamport 3-node: 1 transaksi sukses (Node {successes[0]['node_id']}, LC={successes[0]['lamport_clock']}), 2 ditolak.")

        # Cek konsistensi stok di ketiga node
        stocks = {}
        for nid in (1, 2, 3):
            res = tcp_rpc_node(get_node(nid), "cari_barang", ("BRG001",))
            stocks[nid] = res["data"][0]["stok"]
        assert stocks == {1: 1, 2: 1, 3: 1}, f"Stok tidak sinkron antar node: {stocks}"
        print(f"[PASS] Replikasi state konsisten di semua node: {stocks}")

        # 2. Uji validasi input negatif
        neg_trx, _ = tcp_rpc_failover("catat_transaksi", ("BRG001", -5))
        assert neg_trx["status"] == "error"
        neg_rmi, _ = rmi_failover("tambah_stok", "BRG001", "Laptop Asus ROG", 100, -5)
        assert neg_rmi["status"] == "error"
        print("[PASS] Validasi input negatif ditolak (RPC & RMI).")

        # 3. Uji Failover: matikan Node 1, pastikan request otomatis dialihkan ke Node 2
        procs[1].terminate()
        procs[1].wait(timeout=5)
        del procs[1]
        time.sleep(1.5)

        cari_res, served_cari = tcp_rpc_failover("cari_barang", ("BRG001",))
        assert cari_res["status"] == "success" and served_cari["id"] == 2
        trx_res, served_trx = tcp_rpc_failover("catat_transaksi", ("BRG001", 1))
        assert trx_res["status"] == "success" and served_trx["id"] == 2
        rmi_res, served_rmi = rmi_failover("tambah_stok", "BRG001", "Laptop Asus ROG", 100, 10)
        assert rmi_res["status"] == "success" and served_rmi["id"] == 2
        rest_res, served_rest = rest_failover("/api/laporan")
        assert rest_res["status"] == "success" and served_rest["id"] == 2

        n3_stok = tcp_rpc_node(get_node(3), "cari_barang", ("BRG001",))["data"][0]["stok"]
        assert n3_stok == 10, f"Node 3 seharusnya stok=10, dapat {n3_stok}"
        print("[PASS] Failover otomatis Node 1 -> Node 2 (RPC, RMI, REST) & replikasi ke Node 3 sukses.")

        # 4. Uji Recovery: hidupkan kembali Node 1, pastikan sinkron ke stok terbaru (10)
        procs[1] = subprocess.Popen(
            [sys.executable, "server_hybrid.py", "--node", "1"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait_until_ports_up([1])
        n1_stok = tcp_rpc_node(get_node(1), "cari_barang", ("BRG001",))["data"][0]["stok"]
        assert n1_stok == 10, f"Node 1 gagal recovery sync, stok={n1_stok}"
        print("[PASS] Recovery Node 1 sukses menyinkronkan stok terbaru (stok=10).")
    finally:
        for p in procs.values():
            p.terminate()
        for p in procs.values():
            try:
                p.wait(timeout=5)
            except Exception:
                p.kill()
        shutil.rmtree(TEMP_DB_DIR, ignore_errors=True)


if __name__ == "__main__":
    main()
