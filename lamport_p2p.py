"""Implementasi Peer-to-Peer Lamport Distributed Mutual Exclusion, Replikasi State, dan Heartbeat Failover."""
from concurrent.futures import ThreadPoolExecutor
import json
import socket
import threading
import time

from channel import Channel
from cluster_config import NODES


class LamportP2PNode:
    """Koordinator P2P berbasis Lamport Logical Clock & Mutual Exclusion dengan deteksi kegagalan node."""

    def __init__(self, node_cfg: dict, core, heartbeat_interval=1.2, p2p_timeout=2.5):
        self.node_id = node_cfg["id"]
        self.host = node_cfg["host"]
        self.p2p_port = node_cfg["p2p_port"]
        self.core = core
        self.heartbeat_interval = heartbeat_interval
        self.p2p_timeout = p2p_timeout

        self.peers = {n["id"]: n for n in NODES if n["id"] != self.node_id}
        self.alive_peers = set()
        self._last_peer_err = {}

        self.clock = 0
        self.queue = set()  # Set of (timestamp, node_id)
        self.active_req = None  # (timestamp, node_id) untuk request lokal yang sedang menunggu/berjalan
        self.replies = set()  # node_id peer yang sudah mengirim REPLY

        self.state_lock = threading.Lock()
        self.queue_cond = threading.Condition(self.state_lock)
        self.cs_local_lock = threading.Lock()

        self._running = False
        self._server_sock = None

    def get_clock(self) -> int:
        with self.state_lock:
            return self.clock

    def get_alive_peers(self) -> list:
        with self.state_lock:
            return sorted(self.alive_peers)

    def start(self):
        self._running = True
        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.bind(("0.0.0.0", self.p2p_port))
        self._server_sock.listen(32)
        self._server_sock.settimeout(0.5)

        threading.Thread(target=self._serve_p2p, daemon=True).start()
        self._initial_discovery_and_sync()
        threading.Thread(target=self._heartbeat_loop, daemon=True).start()

    def stop(self):
        self._running = False
        if self._server_sock:
            try:
                self._server_sock.close()
            except OSError:
                pass

    def _send_p2p(self, peer: dict, payload: dict):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.p2p_timeout)
        try:
            sock.connect((peer["host"], peer["p2p_port"]))
            ch = Channel(sock)
            try:
                ch.send_msg(json.dumps(payload).encode("utf-8"))
                raw = ch.recv_msg()
                if raw is None:
                    self._last_peer_err[peer["id"]] = "Koneksi ditutup peer"
                    return None
                self._last_peer_err.pop(peer["id"], None)
                return json.loads(raw.decode("utf-8"))
            finally:
                ch.close()
        except Exception as e:
            self._last_peer_err[peer["id"]] = str(e)
            try:
                sock.close()
            except OSError:
                pass
            return None

    def _mark_peer_dead(self, peer_id: int):
        peer = self.peers.get(peer_id)
        with self.state_lock:
            changed = peer_id in self.alive_peers
            self.alive_peers.discard(peer_id)
            before = len(self.queue)
            self.queue = {req for req in self.queue if req[1] != peer_id}
            if changed or len(self.queue) != before:
                self.queue_cond.notify_all()
        if changed and peer:
            err = self._last_peer_err.get(peer_id, "tidak merespons")
            print(f"[Node {self.node_id} | P2P] Node {peer_id} ({peer['host']}:{peer['p2p_port']}) terputus: {err}")

    def _mark_peer_alive(self, peer_id: int):
        peer = self.peers.get(peer_id)
        with self.state_lock:
            was_dead = peer_id not in self.alive_peers
            self.alive_peers.add(peer_id)
        if was_dead and peer:
            print(f"[Node {self.node_id} | P2P] Terhubung ke Node {peer_id} ({peer['host']}:{peer['p2p_port']})")

    def _initial_discovery_and_sync(self):
        """Deteksi peer aktif saat startup dan sinkronkan state versi tertinggi."""
        best_state = None
        best_version = self.core.get_version()
        max_remote_clock = 0

        for pid, peer in self.peers.items():
            resp = self._send_p2p(peer, {"type": "GET_STATE", "from_id": self.node_id})
            if resp and resp.get("ok"):
                self._mark_peer_alive(pid)
                max_remote_clock = max(max_remote_clock, int(resp.get("clock", 0)))
                st = resp.get("state")
                if st and st.get("version", 0) > best_version:
                    best_version = st["version"]
                    best_state = st
            else:
                self._mark_peer_dead(pid)

        if best_state is not None:
            self.core.import_state(best_state)
        with self.state_lock:
            self.clock = max(self.clock, max_remote_clock)

    def _heartbeat_loop(self):
        while self._running:
            time.sleep(self.heartbeat_interval)
            if not self._running:
                break
            local_ver = self.core.get_version()
            for pid, peer in self.peers.items():
                resp = self._send_p2p(peer, {"type": "PING", "from_id": self.node_id})
                if resp and resp.get("ok"):
                    self._mark_peer_alive(pid)
                    remote_ver = int(resp.get("version", 0))
                    if remote_ver > local_ver:
                        self._pull_state_from_peer(peer)
                        local_ver = self.core.get_version()
                else:
                    self._mark_peer_dead(pid)

    def _pull_state_from_peer(self, peer: dict):
        with self.state_lock:
            if self.active_req is not None:
                return
        resp = self._send_p2p(peer, {"type": "GET_STATE", "from_id": self.node_id})
        if resp and resp.get("ok") and resp.get("state"):
            self.core.import_state(resp["state"])
            with self.state_lock:
                self.clock = max(self.clock, int(resp.get("clock", 0)))

    def _serve_p2p(self):
        while self._running:
            try:
                client, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_p2p_client, args=(client,), daemon=True).start()

    def _handle_p2p_client(self, client: socket.socket):
        ch = Channel(client)
        try:
            raw = ch.recv_msg()
            if not raw:
                return
            msg = json.loads(raw.decode("utf-8"))
            mtype = msg.get("type")

            if mtype == "PING":
                resp = {
                    "ok": True,
                    "node_id": self.node_id,
                    "clock": self.get_clock(),
                    "version": self.core.get_version(),
                }
                ch.send_msg(json.dumps(resp).encode("utf-8"))

            elif mtype == "GET_STATE":
                resp = {
                    "ok": True,
                    "node_id": self.node_id,
                    "clock": self.get_clock(),
                    "state": self.core.export_state(),
                }
                ch.send_msg(json.dumps(resp).encode("utf-8"))

            elif mtype == "REQUEST":
                sender_id = int(msg["node_id"])
                sender_ts = int(msg["ts"])
                with self.state_lock:
                    self.alive_peers.add(sender_id)
                    self.clock = max(self.clock, sender_ts) + 1
                    self.queue.add((sender_ts, sender_id))
                    self.clock += 1
                    reply_ts = self.clock
                    # Sertakan active_req lokal agar pengirim mengetahui request konkuren meski melewati koneksi TCP terpisah
                    local_req = list(self.active_req) if self.active_req is not None else None
                    self.queue_cond.notify_all()
                resp = {
                    "ok": True,
                    "type": "REPLY",
                    "node_id": self.node_id,
                    "ts": reply_ts,
                    "active_req": local_req,
                }
                ch.send_msg(json.dumps(resp).encode("utf-8"))

            elif mtype == "RELEASE":
                sender_id = int(msg["node_id"])
                sender_ts = int(msg["ts"])
                rel_req = tuple(msg["req"])
                replicated_state = msg.get("state")
                if replicated_state is not None:
                    self.core.import_state(replicated_state)
                with self.state_lock:
                    self.alive_peers.add(sender_id)
                    self.clock = max(self.clock, sender_ts) + 1
                    self.queue.discard(rel_req)
                    self.queue_cond.notify_all()
                ch.send_msg(json.dumps({"ok": True, "node_id": self.node_id}).encode("utf-8"))

        except Exception:
            pass
        finally:
            ch.close()

    def _probe_missing_peers(self, pending_ids: set):
        for pid in list(pending_ids):
            peer = self.peers.get(pid)
            if not peer:
                continue
            resp = self._send_p2p(peer, {"type": "PING", "from_id": self.node_id})
            if not (resp and resp.get("ok")):
                self._mark_peer_dead(pid)

    def run_in_cs(self, fn):
        """Eksekusi fungsi di dalam Critical Section terdistribusi menggunakan algoritma Lamport."""
        with self.cs_local_lock:
            # 1. Buat REQUEST dengan Lamport timestamp baru
            with self.state_lock:
                self.clock += 1
                req = (self.clock, self.node_id)
                self.active_req = req
                self.queue.add(req)
                self.replies.clear()
                expected_peers = set(self.alive_peers)

            # 2. Kirim REQUEST ke semua peer aktif secara paralel
            if expected_peers:
                req_msg = {"type": "REQUEST", "node_id": self.node_id, "ts": req[0]}
                with ThreadPoolExecutor(max_workers=len(expected_peers)) as pool:
                    futures = {
                        pid: pool.submit(self._send_p2p, self.peers[pid], req_msg)
                        for pid in expected_peers
                    }
                    for pid, fut in futures.items():
                        resp = fut.result()
                        if resp and resp.get("ok"):
                            with self.state_lock:
                                self.clock = max(self.clock, int(resp.get("ts", 0))) + 1
                                self.replies.add(pid)
                                peer_active = resp.get("active_req")
                                if peer_active is not None:
                                    self.queue.add((int(peer_active[0]), int(peer_active[1])))
                                self.queue_cond.notify_all()
                        else:
                            expected_peers.discard(pid)
                            self._mark_peer_dead(pid)

            # 3. Tunggu syarat masuk CS Lamport:
            #    (a) req menjadi elemen terkecil (head) di queue
            #    (b) semua expected_peers yang masih hidup sudah mengirim REPLY
            wait_start = time.monotonic()
            with self.state_lock:
                while True:
                    active_expected = expected_peers & self.alive_peers
                    is_head = bool(self.queue) and min(self.queue) == req
                    all_replied = active_expected.issubset(self.replies)
                    if is_head and all_replied:
                        break
                    self.queue_cond.wait(timeout=0.5)
                    # Jika menunggu lama, cek apakah node di head antrean masih hidup
                    if time.monotonic() - wait_start > 2.0 and self.queue:
                        head_req = min(self.queue)
                        if head_req != req:
                            head_id = head_req[1]
                            self.state_lock.release()
                            try:
                                self._probe_missing_peers({head_id})
                            finally:
                                self.state_lock.acquire()
                            wait_start = time.monotonic()

            # 4. Critical Section: jalankan operasi lokal & ambil snapshot state terbaru
            try:
                result = fn()
                snapshot = self.core.export_state()
            finally:
                # 5. Keluar dari CS: hapus request lokal dan siapkan RELEASE + replikasi state
                with self.state_lock:
                    self.clock += 1
                    rel_ts = self.clock
                    self.queue.discard(req)
                    self.active_req = None
                    self.replies.clear()
                    release_targets = [self.peers[pid] for pid in sorted(self.alive_peers)]
                    self.queue_cond.notify_all()

                if release_targets:
                    rel_msg = {
                        "type": "RELEASE",
                        "node_id": self.node_id,
                        "ts": rel_ts,
                        "req": [req[0], req[1]],
                        "state": snapshot,
                    }
                    with ThreadPoolExecutor(max_workers=len(release_targets)) as pool:
                        futs = {
                            p["id"]: pool.submit(self._send_p2p, p, rel_msg)
                            for p in release_targets
                        }
                        for pid, fut in futs.items():
                            resp = fut.result()
                            if not (resp and resp.get("ok")):
                                self._mark_peer_dead(pid)

            if isinstance(result, dict):
                result.setdefault("node_id", self.node_id)
                result.setdefault("lamport_clock", rel_ts)
            return result
