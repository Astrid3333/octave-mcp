"""
_arc_worker.py

Worker JSON de ARC (Atomic Rydberg Calculator) para atomic_rydberg_tool.
Corre en el venv `.venv-arc` (submotor opcional) y se comunica por
stdin/stdout con un unico objeto JSON, igual que _dft_worker.py.

Entrada (stdin):
    {"n_max": 6}

Salida (stdout, ultima linea):
    {"levels": [{"n": 1, "l": 0, "j": 0.5, "energy_eV": -13.598433}, ...]}
    o {"error": "..."}

ARC usa internamente los valores de nivel del NIST ASD, asi que su salida es
una referencia experimental independiente de la formula de Rydberg de Octave.

Este archivo NUNCA se importa desde server.py: solo se ejecuta como
subproceso con el interprete del venv.
"""

import json
import sys


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"stdin no es JSON: {exc}"}))
        return

    n_max = int(payload.get("n_max", 6))

    try:
        from arc import Hydrogen
    except ImportError as exc:
        print(json.dumps({"error": f"ARC no disponible: {exc}"}))
        return

    try:
        atom = Hydrogen()
    except Exception as exc:
        print(json.dumps({"error": f"no se pudo construir el atomo de H: {exc}"}))
        return

    levels = []
    try:
        for n in range(1, n_max + 1):
            for l_value in range(0, n):
                j_values = ([l_value + 0.5] if l_value == 0
                            else [l_value - 0.5, l_value + 0.5])
                for j in j_values:
                    energy = atom.getEnergy(n, l_value, j)
                    levels.append({
                        "n": n,
                        "l": l_value,
                        "j": j,
                        "energy_eV": float(energy),
                    })
    except Exception as exc:
        print(json.dumps({"error": f"ARC fallo al calcular niveles: {exc}"}))
        return

    print(json.dumps({"levels": levels, "n_max": n_max}))


if __name__ == "__main__":
    main()
