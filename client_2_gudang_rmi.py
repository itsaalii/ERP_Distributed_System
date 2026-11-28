from cluster_config import rmi_failover


def menu_gudang():
    print("=" * 40 + "\n      DIVISI GUDANG (RMI PROTOCOL)\n" + "=" * 40)
    while True:
        id_brg = input("\nID Barang (atau 'q'): ").strip()
        if id_brg.lower() == "q":
            break
        nama = input("Nama Barang: ")
        try:
            harga = int(input("Harga: "))
            stok = int(input("Stok Masuk: "))
            res, node = rmi_failover("tambah_stok", id_brg, nama, harga, stok)
            lc = res.get("lamport_clock", "-")
            print(f"\n[{res['status'].upper()} via Node {node['id']} | LC={lc}] {res['pesan']}")
        except Exception as e:
            print(f"[ERROR] {e}")


if __name__ == "__main__":
    menu_gudang()
