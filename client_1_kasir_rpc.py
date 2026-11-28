from cluster_config import tcp_rpc_failover


def menu_kasir():
    print("=" * 40 + "\n      DIVISI PENJUALAN (TCP RPC)\n" + "=" * 40)
    while True:
        id_brg = input("\nID Barang (atau 'q'): ").strip()
        if id_brg.lower() == "q":
            break
        try:
            qty = int(input("Jumlah: "))
            res, node = tcp_rpc_failover("catat_transaksi", (id_brg, qty))
            if res["status"] == "success":
                data = res["data"]
                lc = res.get("lamport_clock", "-")
                print(
                    f"\n[STRUK via Node {node['id']} | LC={lc}] {data['id_transaksi']} | "
                    f"{data['nama_barang']} x{data['qty']} | Rp {data['total_harga']:,}"
                )
            else:
                print(f"[GAGAL via Node {node['id']}] {res['pesan']}")
        except Exception as e:
            print(f"[ERROR] {e}")


if __name__ == "__main__":
    menu_kasir()
