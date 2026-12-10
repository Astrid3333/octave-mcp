"""
_fba_worker.py

Worker JSON de COBRApy para metabolic_fba_tool.  Corre en el venv
`.venv-cobra` (submotor opcional) y se comunica por stdin/stdout con un
unico objeto JSON, igual que _dft_worker.py.

Entrada (stdin):
    {"reaction_filter": ["EX_glc__D_e", ...]}

Salida (stdout, ultima linea):
    {"growth": 0.8739215069684279, "fluxes": {...}, "n_reactions": 95}
    o {"error": "..."}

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

    reaction_filter = payload.get("reaction_filter") or []

    try:
        from cobra.io import load_model
    except ImportError as exc:
        print(json.dumps({"error": f"COBRApy no disponible: {exc}"}))
        return

    try:
        model = load_model("textbook")
    except Exception as exc:
        print(json.dumps({"error": f"no se pudo cargar el modelo textbook: {exc}"}))
        return

    if reaction_filter:
        for rid in reaction_filter:
            try:
                model.reactions.get_by_id(rid)
            except KeyError:
                print(json.dumps({"error": f"reaccion desconocida: {rid}"}))
                return
        keep = set(reaction_filter)
        model.reactions = [r for r in model.reactions if r.id in keep]

    try:
        solution = model.optimize()
    except Exception as exc:
        print(json.dumps({"error": f"la optimizacion fallo: {exc}"}))
        return

    if solution.status != "optimal":
        print(json.dumps({"error": f"estado del solver: {solution.status}"}))
        return

    fluxes = {rid: float(val) for rid, val in solution.fluxes.items()
              if abs(float(val)) > 1e-9}
    print(json.dumps({
        "growth": float(solution.objective_value),
        "fluxes": fluxes,
        "n_reactions": len(model.reactions),
        "status": solution.status,
        "solver": model.solver.interface.__name__,
    }))


if __name__ == "__main__":
    main()
