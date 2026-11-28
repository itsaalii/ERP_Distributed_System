from cluster_config import rest_failover


def menu_manajer():
    print("=" * 40 + "\n      DIVISI MANAJEMEN (REST API)\n" + "=" * 40)
    input("Tekan ENTER untuk mengirim HTTP GET Request ke Server...")

    try:
        res, node = rest_failover("/api/laporan")
        if res["status"] == "success":
            data = res["data"]
            print(f"\n======= LAPORAN KINERJA (Node {node['id']}) =======")
            print(f"Total Pendapatan : Rp {data['total_pendapatan']:,}")
            print(f"Item Terjual     : {data['total_item_terjual']} Unit")
            print("\n[!] STOK KRITIS:")
            for alert in data["peringatan_stok"]:
                print(f" - {alert}")
    except Exception as e:
        print(f"[ERROR] {e}")


if __name__ == "__main__":
    menu_manajer()
