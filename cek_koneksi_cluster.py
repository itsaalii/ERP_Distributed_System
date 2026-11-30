"""Skrip diagnostik koneksi jaringan lokal (LAN) untuk cluster P2P 4 PC."""
import argparse
import os
import socket


def probe_port(host: str, port: int, timeout=2.0) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return "OPEN"
    except socket.timeout:
        return "TIMEOUT (Firewall / Client Isolation / IP tidak ada)"
    except ConnectionRefusedError:
        return "REFUSED (PC terjangkau, tapi server belum dijalankan)"
    except OSError as e:
        return f"ERROR ({e})"
    finally:
        s.close()


def main():
    parser = argparse.ArgumentParser(description="Cek konektivitas LAN ke seluruh node cluster")
    parser.add_argument("--hosts", type=str, default="", help="Opsional override IP 4 node, mis. IP1,IP2,IP3,IP4")
    args = parser.parse_args()
    if args.hosts:
        os.environ["ERP_HOSTS"] = args.hosts

    from cluster_config import NODES

    print("=" * 72)
    print(f" DIAGNOSTIK KONEKSI CLUSTER P2P ({len(NODES)} NODE / LAN)")
    print("=" * 72)
    for n in NODES:
        print(f"\nNode {n['id']} -> {n['host']}")
        if n["host"] == "127.0.0.1":
            print("  [PERINGATAN] Host masih 127.0.0.1! Tidak bisa diakses dari PC lain.")
        for label, key in [("P2P ", "p2p_port"), ("RPC ", "rpc_port"), ("RMI ", "rmi_port"), ("REST", "rest_port")]:
            status = probe_port(n["host"], n[key])
            print(f"  {label} :{n[key]} -> {status}")


if __name__ == "__main__":
    main()
