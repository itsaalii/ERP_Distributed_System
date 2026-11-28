from cluster_config import tcp_rpc_failover


def menu_cs():
    print("=" * 40 + "\n      CUSTOMER SERVICE (TCP RPC)\n" + "=" * 40)
    while True:
        keyword = input("\nCari barang (atau 'q'): ").strip()
        if keyword.lower() == "q":
            break
        try:
            res, node = tcp_rpc_failover("cari_barang", (keyword,))
            if res["status"] == "success":
                print(f"[Dilayani oleh Node {node['id']}]")
                for item in res["data"]:
                    print(f"[{item['id']}] {item['nama']} | Rp {item['harga']} | Stok: {item['stok']}")
        except Exception as e:
            print(f"[ERROR] {e}")


if __name__ == "__main__":
    menu_cs()
