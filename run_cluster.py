"""Peluncur cluster P2P 3 Node (Node 1, Node 2, Node 3) sekaligus."""
import subprocess
import sys
import time


def main():
    procs = []
    try:
        for node_id in (1, 2, 3):
            p = subprocess.Popen([sys.executable, "server_hybrid.py", "--node", str(node_id)])
            procs.append((node_id, p))
            time.sleep(0.4)
        print("\nSemua 3 node P2P aktif. Tekan Ctrl+C untuk menghentikan seluruh cluster.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nMenghentikan seluruh node cluster...")
        for _, p in procs:
            p.terminate()
        for _, p in procs:
            p.wait(timeout=5)


if __name__ == "__main__":
    main()
