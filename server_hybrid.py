import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import pickle
import socket
from socketserver import ThreadingMixIn
import sys
import threading
import time
from xmlrpc.server import SimpleXMLRPCServer

HOST = "0.0.0.0"


class ThreadingXMLRPCServer(ThreadingMixIn, SimpleXMLRPCServer):
    daemon_threads = True


def _detect_lan_ips():
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if not ip.startswith("127.") and ip not in ips:
            ips.append(ip)
    except OSError:
        pass
    return ips


def start_node(node_id: int):
    from channel import Channel
    from cluster_config import NODES, get_node
    from core_engine import ERPCore
    from lamport_p2p import LamportP2PNode

    cfg = get_node(node_id)
    core = ERPCore(db_file=cfg["db_file"])
    p2p = LamportP2PNode(cfg, core)
    core.set_coordinator(p2p)
    p2p.start()

    allowed_rpc = {"cari_barang", "catat_transaksi", "tambah_stok", "laporan_keuangan"}

    # --- 1. PELADEN RPC KUSTOM (TCP) ---
    def handle_tcp_client(client: socket.socket):
        ch = Channel(client)
        try:
            raw = ch.recv_msg()
            if raw:
                req = pickle.loads(raw)
                proc = req.get("proc")
                params = req.get("params", ())
                method = getattr(core, proc, None) if proc in allowed_rpc else None
                res = method(*params) if callable(method) else {"status": "error", "pesan": "Metode Invalid"}
                ch.send_msg(pickle.dumps(res))
        except Exception:
            pass
        finally:
            ch.close()

    def run_tcp_rpc():
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((HOST, cfg["rpc_port"]))
            sock.listen(32)
            print(f"[Node {node_id} | RPC TCP] Port {cfg['rpc_port']} (Kasir & CS)")
            while True:
                client, _ = sock.accept()
                threading.Thread(target=handle_tcp_client, args=(client,), daemon=True).start()
        except OSError as e:
            print(f"[ERROR] Gagal membuka port RPC {cfg['rpc_port']}: {e}", file=sys.stderr)

    # --- 2. PELADEN RMI (XML-RPC) ---
    def run_rmi():
        try:
            server = ThreadingXMLRPCServer((HOST, cfg["rmi_port"]), allow_none=True, logRequests=False)
            server.register_instance(core)
            print(f"[Node {node_id} | RMI API] Port {cfg['rmi_port']} (Gudang)")
            server.serve_forever()
        except OSError as e:
            print(f"[ERROR] Gagal membuka port RMI {cfg['rmi_port']}: {e}", file=sys.stderr)

    # --- 3. PELADEN REST API (HTTP) ---
    class RESTHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            if self.path == "/api/laporan":
                self.send_response(200)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                res = core.laporan_keuangan()
                res["node_id"] = node_id
                res["lamport_clock"] = p2p.get_clock()
                self.wfile.write(json.dumps(res).encode("utf-8"))
            else:
                self.send_response(404)
                self.end_headers()

    def run_rest():
        try:
            server = ThreadingHTTPServer((HOST, cfg["rest_port"]), RESTHandler)
            print(f"[Node {node_id} | REST API] Port {cfg['rest_port']} (Manajer)")
            server.serve_forever()
        except OSError as e:
            print(f"[ERROR] Gagal membuka port REST {cfg['rest_port']}: {e}", file=sys.stderr)

    lan_ips = _detect_lan_ips()
    print("=" * 64)
    print(f" MEMULAI HYBRID P2P SERVER ERP — NODE {node_id} (P2P :{cfg['p2p_port']})")
    print(f" IP LAN PC ini : {', '.join(lan_ips) if lan_ips else 'tidak terdeteksi'}")
    print(f" Host Konfig   : {cfg['host']} | DB: {cfg['db_file']}")
    print(" Daftar Cluster:")
    for n in NODES:
        tanda = " (INI)" if n["id"] == node_id else ""
        print(f"  - Node {n['id']}{tanda}: {n['host']} [P2P:{n['p2p_port']} RPC:{n['rpc_port']} RMI:{n['rmi_port']} REST:{n['rest_port']}]")
    print(f" Peer Terhubung Awal: {p2p.get_alive_peers()}")
    print("=" * 64)

    threading.Thread(target=run_tcp_rpc, daemon=True).start()
    threading.Thread(target=run_rmi, daemon=True).start()
    threading.Thread(target=run_rest, daemon=True).start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print(f"\nNode {node_id} dimatikan.")
        p2p.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Hybrid Multi-Protocol P2P ERP Server (Lamport)")
    parser.add_argument("--node", type=int, default=1, choices=[1, 2, 3, 4], help="ID Node P2P (1, 2, 3, atau 4)")
    parser.add_argument(
        "--hosts",
        type=str,
        default="",
        help="Opsional override IP 4 node dipisah koma, mis. 172.16.15.200,172.16.15.201,172.16.11.253,172.16.11.254",
    )
    args = parser.parse_args()
    if args.hosts:
        os.environ["ERP_HOSTS"] = args.hosts
    start_node(args.node)
