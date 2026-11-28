"""Konfigurasi cluster Peer-to-Peer dan helper failover untuk client/gateway (mendukung multi-PC LAN)."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
import pickle
import socket
import threading
import urllib.request
import xmlrpc.client

from channel import Channel

_PORT_OFFSET = int(os.environ.get("ERP_PORT_OFFSET", "0"))
_DB_DIR = os.environ.get("ERP_DB_DIR", "")
_ALL_LOCAL = os.environ.get("ERP_ALL_LOCAL", "0") == "1"

# ==============================================================================
# KONFIGURASI IP CLUSTER (3 PC BERBEDA DI JARINGAN LOKAL / LAN)
# Pastikan file ini IDENTIK di PC 1, PC 2, dan PC 3!
# Gunakan IPv4 LAN masing-masing PC (cek lewat: ipconfig), JANGAN gunakan 127.0.0.1
# jika server dijalankan di PC yang berbeda.
# ==============================================================================
DEFAULT_HOSTS = {
    1: "172.16.15.200",   # IP LAN PC 1 (Node 1)
    2: "127.0.0.1",       # <-- GANTI dengan IP LAN PC 2 (Node 2)
    3: "172.16.11.253",   # IP LAN PC 3 (Node 3)
}


def _resolve_host(node_id: int) -> str:
    if _ALL_LOCAL:
        return "127.0.0.1"
    env_hosts = os.environ.get("ERP_HOSTS", "").strip()
    if env_hosts:
        parts = [p.strip() for p in env_hosts.split(",") if p.strip()]
        if len(parts) >= node_id:
            return parts[node_id - 1]
    return os.environ.get(f"ERP_HOST_{node_id}", DEFAULT_HOSTS[node_id])


NODES = [
    {
        "id": 1,
        "host": _resolve_host(1),
        "rpc_port": 9090 + _PORT_OFFSET,
        "rmi_port": 8000 + _PORT_OFFSET,
        "rest_port": 5000 + _PORT_OFFSET,
        "p2p_port": 7001 + _PORT_OFFSET,
        "db_file": os.path.join(_DB_DIR, "database_erp_node1.json") if _DB_DIR else "database_erp_node1.json",
    },
    {
        "id": 2,
        "host": _resolve_host(2),
        "rpc_port": 9091 + _PORT_OFFSET,
        "rmi_port": 8001 + _PORT_OFFSET,
        "rest_port": 5001 + _PORT_OFFSET,
        "p2p_port": 7002 + _PORT_OFFSET,
        "db_file": os.path.join(_DB_DIR, "database_erp_node2.json") if _DB_DIR else "database_erp_node2.json",
    },
    {
        "id": 3,
        "host": _resolve_host(3),
        "rpc_port": 9092 + _PORT_OFFSET,
        "rmi_port": 8002 + _PORT_OFFSET,
        "rest_port": 5002 + _PORT_OFFSET,
        "p2p_port": 7003 + _PORT_OFFSET,
        "db_file": os.path.join(_DB_DIR, "database_erp_node3.json") if _DB_DIR else "database_erp_node3.json",
    },
]

_LAST_NODE_LOCK = threading.Lock()
_LAST_GOOD_NODE = None


def get_node(node_id: int) -> dict:
    for node in NODES:
        if node["id"] == node_id:
            return node
    raise ValueError(f"Node ID {node_id} tidak ditemukan. Pilihan: {[n['id'] for n in NODES]}")


class _TimeoutTransport(xmlrpc.client.Transport):
    """Transport XML-RPC thread-safe dengan batas waktu koneksi."""

    def __init__(self, timeout=3.0):
        super().__init__()
        self._timeout = timeout

    def make_connection(self, host):
        if self._connection and host == self._connection[0]:
            return self._connection[1]
        chost, self._extra_headers, _ = self.get_host_info(host)
        conn = http.client.HTTPConnection(chost, timeout=self._timeout)
        self._connection = (host, conn)
        return conn


def _ordered_nodes(preferred_node=None):
    with _LAST_NODE_LOCK:
        target = preferred_node if preferred_node is not None else _LAST_GOOD_NODE
    if target is None:
        return list(NODES)
    return [n for n in NODES if n["id"] == target] + [n for n in NODES if n["id"] != target]


def _remember_good_node(node_id: int):
    global _LAST_GOOD_NODE
    with _LAST_NODE_LOCK:
        _LAST_GOOD_NODE = node_id


def tcp_rpc_node(node: dict, proc: str, params=(), timeout=3.0):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.connect((node["host"], node["rpc_port"]))
    ch = Channel(sock)
    try:
        ch.send_msg(pickle.dumps({"proc": proc, "params": params}))
        raw = ch.recv_msg()
        if raw is None:
            raise ConnectionError("Koneksi TCP RPC ditutup server.")
        return pickle.loads(raw)
    finally:
        ch.close()


def tcp_rpc_failover(proc: str, params=(), preferred_node=None, timeout=3.0):
    errors = []
    for node in _ordered_nodes(preferred_node):
        try:
            res = tcp_rpc_node(node, proc, params, timeout=timeout)
            _remember_good_node(node["id"])
            return res, node
        except Exception as e:
            errors.append(f"Node {node['id']} ({node['host']}:{node['rpc_port']}): {e}")
    raise ConnectionError("Semua server TCP RPC tidak dapat dihubungi. " + " | ".join(errors))


def rmi_failover(method: str, *args, preferred_node=None, timeout=3.0):
    errors = []
    for node in _ordered_nodes(preferred_node):
        try:
            proxy = xmlrpc.client.ServerProxy(
                f"http://{node['host']}:{node['rmi_port']}/",
                transport=_TimeoutTransport(timeout=timeout),
                allow_none=True,
            )
            res = getattr(proxy, method)(*args)
            _remember_good_node(node["id"])
            return res, node
        except Exception as e:
            errors.append(f"Node {node['id']} ({node['host']}:{node['rmi_port']}): {e}")
    raise ConnectionError("Semua server RMI tidak dapat dihubungi. " + " | ".join(errors))


def rest_failover(path: str, preferred_node=None, timeout=3.0):
    errors = []
    for node in _ordered_nodes(preferred_node):
        try:
            url = f"http://{node['host']}:{node['rest_port']}{path}"
            with urllib.request.urlopen(url, timeout=timeout) as r:
                res = json.loads(r.read().decode("utf-8"))
            _remember_good_node(node["id"])
            return res, node
        except Exception as e:
            errors.append(f"Node {node['id']} ({node['host']}:{node['rest_port']}): {e}")
    raise ConnectionError("Semua server REST tidak dapat dihubungi. " + " | ".join(errors))


def port_open(host: str, port: int, timeout=1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ping_p2p_node(node: dict, timeout=1.2):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((node["host"], node["p2p_port"]))
        ch = Channel(sock)
        try:
            ch.send_msg(json.dumps({"type": "PING"}).encode("utf-8"))
            raw = ch.recv_msg()
            return json.loads(raw.decode("utf-8")) if raw else None
        finally:
            ch.close()
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        return None


def _check_single_node_status(node: dict) -> dict:
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_rpc = pool.submit(port_open, node["host"], node["rpc_port"])
        f_rmi = pool.submit(port_open, node["host"], node["rmi_port"])
        f_rest = pool.submit(port_open, node["host"], node["rest_port"])
        f_p2p = pool.submit(ping_p2p_node, node)
        rpc_ok = f_rpc.result()
        rmi_ok = f_rmi.result()
        rest_ok = f_rest.result()
        p2p_info = f_p2p.result()
    return {
        "id": node["id"],
        "host": node["host"],
        "rpc_port": node["rpc_port"],
        "rmi_port": node["rmi_port"],
        "rest_port": node["rest_port"],
        "p2p_port": node["p2p_port"],
        "alive": bool(p2p_info and p2p_info.get("ok")),
        "rpc": rpc_ok,
        "rmi": rmi_ok,
        "rest": rest_ok,
        "clock": p2p_info.get("clock") if p2p_info else None,
        "version": p2p_info.get("version") if p2p_info else None,
    }


def get_cluster_status():
    with ThreadPoolExecutor(max_workers=len(NODES)) as pool:
        nodes_status = list(pool.map(_check_single_node_status, NODES))
    return {
        "rpc": any(n["rpc"] for n in nodes_status),
        "rmi": any(n["rmi"] for n in nodes_status),
        "rest": any(n["rest"] for n in nodes_status),
        "nodes": nodes_status,
    }
