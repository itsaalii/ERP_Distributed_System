"""Gateway Web UI.
Menyajikan antarmuka web (static/index.html) dan meneruskan aksi pengguna ke cluster P2P
server_hybrid.py dengan failover otomatis: TCP RPC, XML-RPC/RMI, dan REST.
"""
import argparse
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import threading
import time
from urllib.parse import parse_qs, urlparse

if __name__ == "__main__":
    _p = argparse.ArgumentParser(description="Web UI Gateway ERP (P2P Failover)")
    _p.add_argument("--preferred-node", type=int, default=0, choices=[0, 1, 2, 3, 4], help="Node prioritas (1-4)")
    _p.add_argument("--hosts", type=str, default="", help="Override IP 4 node, mis. IP1,IP2,IP3,IP4")
    _args = _p.parse_args()
    if _args.hosts:
        os.environ["ERP_HOSTS"] = _args.hosts
    if _args.preferred_node:
        os.environ["ERP_PREFERRED_NODE"] = str(_args.preferred_node)

from cluster_config import (
    get_cluster_status,
    rest_failover,
    rmi_failover,
    tcp_rpc_failover,
)

WEB_PORT = 8080
PREFERRED_NODE = int(os.environ.get("ERP_PREFERRED_NODE", "0")) or None
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
ADMIN_PASSWORD = "1234"
ADMIN_SESSIONS = set()
SESSION_LOCK = threading.Lock()


def timed(protocol, fn):
    t = time.perf_counter()
    node_info = None
    try:
        res, node = fn()
        node_info = f"Node {node['id']}"
    except Exception as e:
        res = {"status": "error", "pesan": f"Tidak dapat terhubung ke server ({protocol}): {e}"}
    meta = {"protocol": protocol, "ms": round((time.perf_counter() - t) * 1000, 1)}
    if node_info:
        meta["node"] = node_info
    if isinstance(res, dict) and "lamport_clock" in res:
        meta["lamport_clock"] = res["lamport_clock"]
    res["_meta"] = meta
    return res


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _admin_token(self):
        try:
            c = SimpleCookie()
            c.load(self.headers.get("Cookie", ""))
            m = c.get("admin_session")
            return m.value if m else None
        except Exception:
            return None

    def _is_admin(self):
        tok = self._admin_token()
        if not tok:
            return False
        with SESSION_LOCK:
            return tok in ADMIN_SESSIONS

    def _json(self, obj, code=200, extra_headers=None):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra_headers or ()):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/status":
            return self._json(get_cluster_status())
        if u.path == "/api/cari":
            kw = q.get("q", [""])[0]
            return self._json(timed("TCP RPC", lambda: tcp_rpc_failover("cari_barang", (kw,), preferred_node=PREFERRED_NODE)))
        if u.path == "/api/laporan":
            if not self._is_admin():
                return self._json({"status": "error", "pesan": "Akses ditolak. Silakan login terlebih dahulu."}, 401)
            return self._json(timed("REST", lambda: rest_failover("/api/laporan", preferred_node=PREFERRED_NODE)))

        routes = {"/": "index.html", "": "index.html", "/admin": "admin.html", "/admin/": "admin.html"}
        name = routes.get(u.path, u.path.lstrip("/"))
        if name == "admin.html" and not self._is_admin():
            name = "admin_login.html"
        fp = os.path.normpath(os.path.join(STATIC_DIR, name))
        if fp.startswith(STATIC_DIR) and os.path.isfile(fp):
            mime = {
                ".html": "text/html; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
            }
            ext = os.path.splitext(fp)[1].lower()
            ctype = mime.get(ext, "application/octet-stream")
            with open(fp, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if name in ("admin.html", "admin_login.html"):
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json({"status": "error", "pesan": "Body JSON tidak valid"}, 400)
        path = urlparse(self.path).path
        if path == "/api/admin/login":
            pwd = str(body.get("password", ""))
            if secrets.compare_digest(pwd, ADMIN_PASSWORD):
                tok = secrets.token_urlsafe(24)
                with SESSION_LOCK:
                    ADMIN_SESSIONS.add(tok)
                return self._json(
                    {"status": "success"},
                    extra_headers=[("Set-Cookie", f"admin_session={tok}; Path=/; HttpOnly; SameSite=Lax")],
                )
            return self._json({"status": "error", "pesan": "Password salah."}, 401)
        if path == "/api/admin/logout":
            tok = self._admin_token()
            if tok:
                with SESSION_LOCK:
                    ADMIN_SESSIONS.discard(tok)
            return self._json(
                {"status": "success"},
                extra_headers=[("Set-Cookie", "admin_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")],
            )
        try:
            if path == "/api/transaksi":
                idb, qty = str(body["id_barang"]).strip(), int(body["qty"])
                return self._json(timed("TCP RPC", lambda: tcp_rpc_failover("catat_transaksi", (idb, qty), preferred_node=PREFERRED_NODE)))
            if path == "/api/stok":
                if not self._is_admin():
                    return self._json({"status": "error", "pesan": "Akses ditolak. Silakan login terlebih dahulu."}, 401)
                a = (str(body["id_barang"]).strip(), str(body["nama"]), int(body["harga"]), int(body["stok"]))
                return self._json(timed("RMI (XML-RPC)", lambda: rmi_failover("tambah_stok", *a, preferred_node=PREFERRED_NODE)))
        except (KeyError, ValueError) as e:
            return self._json({"status": "error", "pesan": f"Input tidak valid: {e}"}, 400)
        self._json({"status": "error", "pesan": "Endpoint tidak ditemukan"}, 404)


if __name__ == "__main__":
    pref_info = f" (Prioritas: Node {PREFERRED_NODE})" if PREFERRED_NODE else ""
    print(f"Web UI ERP (P2P Failover) berjalan di http://127.0.0.1:{WEB_PORT}{pref_info}")
    try:
        ThreadingHTTPServer(("0.0.0.0", WEB_PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        print("\nWeb UI dimatikan.")
