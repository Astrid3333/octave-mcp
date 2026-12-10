"""Smoke test de CI para las tools con motor Octave.

Arranca el server stdio y ejecuta mode='validate' de las tres tools cuyo
motor numerico es Octave:

  - metabolic_fba_tool   (LP resuelto con glpk sobre e_coli_core)
  - gillespie_ssa_tool   (algoritmo de Gillespie, directo)
  - atomic_rydberg_tool  (formula de Rydberg con masa reducida)

Requiere el binario `octave` en el PATH.  Los submotores Python opcionales
(COBRApy, gillespy2, ARC) no hacen falta: si sus venv no estan, la tool
marca ese check como `skipped` y sigue validando por la ruta de Octave.

Los timeouts son reales: la lectura de stdout se hace en un hilo aparte con
una cola, de modo que un server colgado no bloquea el test indefinidamente.

Sale con codigo 0 si todo pasa, 1 si algo falla.
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INIT_TIMEOUT_S = 60.0
VALIDATE_TIMEOUT_S = 900.0

OCTAVE_TOOLS = (
    "metabolic_fba_tool",
    "gillespie_ssa_tool",
    "atomic_rydberg_tool",
)


def fail(msg):
    print(f"SMOKE-OCTAVE FAIL: {msg}")
    sys.exit(1)


def main():
    if shutil.which("octave") is None:
        fail("no se encontro el binario 'octave' en el PATH")

    err_file = tempfile.TemporaryFile(mode="w+")
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=err_file,
        cwd=ROOT,
        text=True,
        bufsize=1,
    )

    incoming = queue.Queue()

    def reader():
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                incoming.put(json.loads(line))
            except ValueError:
                continue
        incoming.put(None)

    threading.Thread(target=reader, daemon=True).start()

    def send(obj):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def recv(msg_id, timeout):
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                return None
            try:
                doc = incoming.get(timeout=remaining)
            except queue.Empty:
                return None
            if doc is None:
                return None
            if doc.get("id") == msg_id:
                return doc

    def stderr_tail():
        try:
            err_file.seek(0)
            return err_file.read()[-500:]
        except Exception:
            return ""

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        if recv(1, INIT_TIMEOUT_S) is None:
            fail(f"initialize sin respuesta; stderr={stderr_tail()}")
        print("SMOKE-OCTAVE: initialize ok")

        for i, tool in enumerate(OCTAVE_TOOLS, start=2):
            send({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                  "params": {"name": tool, "arguments": {"mode": "validate"}}})
            doc = recv(i, VALIDATE_TIMEOUT_S)
            if doc is None:
                fail(f"{tool} validate sin respuesta en "
                     f"{VALIDATE_TIMEOUT_S:.0f}s; stderr={stderr_tail()}")
            try:
                res = json.loads(doc["result"]["content"][0]["text"])
            except (KeyError, ValueError, IndexError) as e:
                fail(f"{tool} respuesta no-parseable: {e}; raw={str(doc)[:300]}")
            if res.get("validation_passed") is not True:
                failed = [c.get("name") for c in res.get("checks", [])
                          if not c.get("passed")]
                fail(f"{tool} validation_passed="
                     f"{res.get('validation_passed')} fallaron={failed}")
            print(f"SMOKE-OCTAVE: {tool} validate "
                  f"{res.get('n_passed')}/{res.get('n_checks')} ok")
    finally:
        try:
            proc.stdin.close()
            proc.wait(timeout=15)
        except Exception:
            proc.kill()
        err_file.close()

    print("SMOKE-OCTAVE PASS")


if __name__ == "__main__":
    main()
