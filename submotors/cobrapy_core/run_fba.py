"""Submotor COBRApy: FBA sobre e_coli_core (modelo 'textbook' de COBRApy).

Lee un JSON por stdin y escribe un JSON por stdout. Se ejecuta con el
interprete del venv propio del submotor:

    submotors/cobrapy_core/.venv/bin/python submotors/cobrapy_core/run_fba.py

Entrada:
    {
      "aerobic": true,              # false -> cierra EX_o2_e (bounds 0,0)
      "knockouts": ["b2926"],       # ids de genes del modelo
      "objective": "Biomass_Ecoli_core",
      "top_fluxes": 12,
      "solver": "glpk"
    }

Salida:
    {
      "status": "optimal",
      "objective_value": 0.8739215069684279,
      "objective_reaction": "Biomass_Ecoli_core",
      "fluxes": {"EX_glc__D_e": -10.0, ...},   # top N por |flujo|
      "all_fluxes": {...},
      "mass_balance": {"max_abs_imbalance": 1e-16, "worst_metabolite": "..."},
      "model": {"id": "e_coli_core", "n_reactions": 95, "n_genes": 137}
    }

Nota de solver: con cobrapy 0.32 + optlang 1.9 el flujo de una reaccion se
lee como (variable_directa - variable_inversa); se usa reaction.forward_variable
y reaction.reverse_variable, no los ids con sufijo.
"""
import json
import sys


def _build_model(aerobic, knockouts, solver_name):
    from cobra.io import load_model
    from cobra.manipulation import knock_out_model_genes

    model = load_model("textbook")
    if not aerobic:
        model.reactions.get_by_id("EX_o2_e").bounds = (0, 0)
    if knockouts:
        knock_out_model_genes(model, list(knockouts))
    model.solver = solver_name
    return model


def _fluxes(model):
    fluxes = {}
    for reaction in model.reactions:
        forward = model.solver.variables[reaction.forward_variable.name].primal
        reverse = model.solver.variables[reaction.reverse_variable.name].primal
        fluxes[reaction.id] = forward - reverse
    return fluxes


def _mass_balance(model, fluxes, tol=1e-6):
    worst_metabolite = None
    worst_value = 0.0
    for metabolite in model.metabolites:
        balance = 0.0
        for reaction in metabolite.reactions:
            coefficient = reaction.metabolites.get(metabolite)
            if coefficient is None:
                continue
            balance += coefficient * fluxes.get(reaction.id, 0.0)
        if abs(balance) > abs(worst_value):
            worst_value = balance
            worst_metabolite = metabolite.id
    return {
        "max_abs_imbalance": abs(worst_value),
        "worst_metabolite": worst_metabolite,
        "tolerance": tol,
    }


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError as exc:
        json.dump({"error": f"JSON de entrada invalido: {exc}"}, sys.stdout)
        return 1

    aerobic = bool(payload.get("aerobic", True))
    knockouts = payload.get("knockouts") or []
    objective = payload.get("objective", "Biomass_Ecoli_core")
    top_fluxes = int(payload.get("top_fluxes", 12))
    solver_name = payload.get("solver", "glpk")

    try:
        model = _build_model(aerobic, knockouts, solver_name)
        model.objective = model.reactions.get_by_id(objective)
        model.solver.optimize()
        status = model.solver.status
        objective_value = model.solver.objective.value
        fluxes = _fluxes(model)
    except Exception as exc:  # pragma: no cover - ruta de error del submotor
        json.dump({"error": f"{type(exc).__name__}: {exc}"}, sys.stdout)
        return 1

    ranked = sorted(fluxes.items(), key=lambda kv: -abs(kv[1]))
    result = {
        "status": status,
        "objective_value": objective_value,
        "objective_reaction": objective,
        "aerobic": aerobic,
        "knockouts": list(knockouts),
        "fluxes": dict(ranked[:top_fluxes]),
        "all_fluxes": fluxes,
        "mass_balance": _mass_balance(model, fluxes),
        "model": {
            "id": model.id,
            "n_reactions": len(model.reactions),
            "n_genes": len(model.genes),
            "n_metabolites": len(model.metabolites),
            "solver": model.solver.interface.__name__,
        },
    }
    json.dump(result, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
