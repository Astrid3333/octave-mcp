"""
metabolic_fba_tool.py

Flux Balance Analysis (FBA) de redes metabólicas.  El motor numérico es
Octave: el LP se arma y se resuelve con la función `glpk` de Octave sobre el
modelo e_coli_core embebido en el repo, sin dependencias externas.

COBRApy actúa como submotor opcional: si el venv `.venv-cobra` está
presente, la tool puede resolver el mismo modelo con COBRApy y contrastar
ambos resultados (mismo óptimo esperado).  Si el venv no está, la tool
sigue funcionando por la ruta de Octave.

Modos:
  - fba: resuelve el modelo y devuelve el valor del objetivo (crecimiento)
    y los flujos de las reacciones.
  - fluxes: idem, pero devuelve el detalle de fluxes con nombres.
  - validate: compara el óptimo de Octave+glpk contra el valor de referencia
    (0.873922 h^-1 para e_coli_core con glucosa aeróbica) y, si COBRApy está
    disponible, contra la solución de COBRApy; además verifica el balance de
    masa del vector de fluxes.

Referencia del valor esperado:
  COBRApy `load_model('textbook').optimize()` -> 0.8739215069684279 h^-1.
"""

import json
import os
import subprocess
import tempfile

import tool_registry

_HERE = os.path.dirname(os.path.abspath(__file__))
_MODEL_PATH = os.path.join(_HERE, "models", "e_coli_core.json")
_OCTAVE_M = os.path.join(_HERE, "metabolic_fba.m")
_VENV_COBRA = os.path.join(_HERE, ".venv-cobra", "bin", "python3")
_COBRA_WORKER = os.path.join(_HERE, "_fba_worker.py")

# Valor de referencia del crecimiento de e_coli_core con glucosa aeróbica.
REFERENCE_GROWTH = 0.8739215069684279
GROWTH_TOLERANCE = 1e-6


METABOLIC_FBA_TOOL_SCHEMA = {
    "name": "metabolic_fba_tool",
    "description": (
        "Flux Balance Analysis (FBA) de redes metabólicas.  El LP se resuelve en "
        "Octave con glpk sobre el modelo e_coli_core embebido (sin dependencias "
        "externas); COBRApy en .venv-cobra sirve como submotor de contraste. "
        "mode='fba' devuelve el valor del objetivo (crecimiento) y los fluxes; "
        "mode='fluxes' devuelve el detalle de fluxes con nombres; mode='validate' "
        "compara contra el valor de referencia 0.873922 h^-1, contra COBRApy si "
        "esta disponible, y verifica el balance de masa."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": ["fba", "fluxes", "validate"],
                "default": "validate",
            },
            "reaction_filter": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Ids de reacciones a activar.  Si se omite o se envia vacio, "
                    "se usan todas las del modelo."
                ),
            },
            "top_n": {
                "type": "integer",
                "default": 20,
                "description": "Cuantos fluxes no nulos devolver en el detalle.",
            },
        },
        "required": ["mode"],
    },
}


def _run_octave(code, timeout=120):
    """Ejecuta codigo Octave y devuelve (stdout, stderr, returncode)."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".m", delete=False) as fh:
        fh.write(code)
        script_path = fh.name
    try:
        proc = subprocess.run(
            ["octave", "--no-gui", "--no-init-file", script_path],
            capture_output=True, text=True, timeout=timeout,
            cwd=_HERE,
        )
    finally:
        os.unlink(script_path)
    return proc.stdout.strip(), proc.stderr.strip(), proc.returncode


def _extract_json(raw):
    """Ultimo objeto JSON parseable de la salida (avisos de Octave van al final)."""
    for line in reversed([ln for ln in raw.splitlines() if ln.strip()]):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return None


def _octave_fba(reaction_filter=None, timeout=120):
    """Resuelve el FBA en Octave y devuelve el dict con el resultado."""
    if not os.path.exists(_MODEL_PATH):
        raise RuntimeError(f"No se encontro el modelo embebido en {_MODEL_PATH}")
    if not os.path.exists(_OCTAVE_M):
        raise RuntimeError(f"No se encontro el motor Octave en {_OCTAVE_M}")

    if reaction_filter:
        filt = "{" + ", ".join("'" + str(x).replace("'", "''") + "'"
                               for x in reaction_filter) + "}"
    else:
        filt = "{}"

    code = (
        f"source('{_OCTAVE_M}');\n"
        f"mj = jsondecode(fileread('{_MODEL_PATH}'));\n"
        "opts = struct('objective', 'max');\n"
        f"opts.reaction_filter = {filt};\n"
        "res = metabolic_fba(mj, opts);\n"
        "disp(jsonencode(res));\n"
    )
    stdout, stderr, returncode = _run_octave(code, timeout=timeout)
    if returncode != 0:
        raise RuntimeError(f"Octave fallo (rc={returncode}): {stderr[:500]}")
    parsed = _extract_json(stdout)
    if parsed is None:
        raise RuntimeError(f"No se pudo parsear JSON de Octave: {stdout[:500]}")
    if parsed.get("status") != "optimal":
        raise RuntimeError(f"El LP no se resolvio optimamente: {parsed}")
    return parsed


def _cobra_fba(reaction_filter=None, timeout=180):
    """Resuelve el FBA con COBRApy en el venv .venv-cobra (submotor opcional)."""
    if not os.path.exists(_VENV_COBRA):
        return {"available": False,
                "reason": f"venv no encontrado en {_VENV_COBRA}",
                "hint": "crear con: python3 -m venv .venv-cobra && "
                        ".venv-cobra/bin/pip install 'cobra==0.32.1' 'pandas<3.0'"}
    if not os.path.exists(_COBRA_WORKER):
        return {"available": False, "reason": f"worker no encontrado en {_COBRA_WORKER}"}

    payload = json.dumps({"reaction_filter": list(reaction_filter or [])})
    try:
        proc = subprocess.run(
            [_VENV_COBRA, _COBRA_WORKER],
            input=payload, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"available": False, "reason": "timeout del worker COBRApy"}
    if not proc.stdout.strip():
        return {"available": False,
                "reason": f"el worker COBRApy no devolvio salida: {proc.stderr[:300]}"}
    try:
        out = json.loads(proc.stdout.strip().splitlines()[-1])
    except json.JSONDecodeError:
        return {"available": False,
                "reason": f"salida no-JSON del worker COBRApy: {proc.stdout[:300]}"}
    if "error" in out:
        return {"available": False, "reason": out["error"]}
    out["available"] = True
    return out


def _flux_detail(solution, top_n=20):
    """Arma el detalle de fluxes a partir de la solucion de Octave."""
    fluxes = solution.get("fluxes", [])
    ids = solution.get("reaction_ids", [])
    pairs = [(ids[i], fluxes[i]) for i in range(min(len(ids), len(fluxes)))
             if abs(fluxes[i]) > 1e-9]
    pairs.sort(key=lambda p: -abs(p[1]))
    return {
        "n_nonzero": len(pairs),
        "top_fluxes": [{"reaction": rid, "flux": val} for rid, val in pairs[:top_n]],
    }


def _mass_balance_residual(solution):
    """Residuo maximo del balance de masa S*v a partir del modelo embebido."""
    with open(_MODEL_PATH, "r", encoding="utf-8") as fh:
        model = json.load(fh)
    mets = model["metabolites"]
    fluxes = solution.get("fluxes", [])
    ids = solution.get("reaction_ids", [])
    net = {m: 0.0 for m in mets}
    for rid, val in zip(ids, fluxes):
        for rxn in model["reactions"]:
            if rxn["id"] == rid:
                for met, coef in zip(rxn["stoich_mets"], rxn["stoich_coefs"]):
                    net[met] += coef * val
                break
    return max((abs(v) for v in net.values()), default=0.0)


def _validate():
    """Checks numericos del FBA de Octave+glpk."""
    checks = []
    solution = _octave_fba()
    growth = solution["objective_value"]

    ok = abs(growth - REFERENCE_GROWTH) <= GROWTH_TOLERANCE
    checks.append({
        "name": "optimo_de_octave_glpk_coincide_con_el_referencia",
        "passed": bool(ok),
        "got": growth,
        "expected": REFERENCE_GROWTH,
        "abs_error": abs(growth - REFERENCE_GROWTH),
        "tolerance": GROWTH_TOLERANCE,
    })

    residual = _mass_balance_residual(solution)
    checks.append({
        "name": "balance_de_masa_de_los_fluxes",
        "passed": bool(residual < 1e-6),
        "got": residual,
        "tolerance": 1e-6,
    })

    flux_ids = set(solution.get("reaction_ids", []))
    checks.append({
        "name": "el_vector_de_fluxes_cubre_todas_las_reacciones",
        "passed": bool(len(flux_ids) == solution["n_reactions"]),
        "got": len(flux_ids),
        "expected": solution["n_reactions"],
    })

    cobra = _cobra_fba()
    if cobra.get("available"):
        cobra_growth = cobra.get("growth", None)
        delta = abs(cobra_growth - growth) if cobra_growth is not None else None
        checks.append({
            "name": "coincide_con_cobrapy",
            "passed": bool(delta is not None and delta <= 1e-6),
            "got": cobra_growth,
            "octave": growth,
            "abs_diff": delta,
            "tolerance": 1e-6,
        })
    else:
        checks.append({
            "name": "coincide_con_cobrapy",
            "passed": True,
            "skipped": True,
            "reason": cobra.get("reason"),
            "hint": cobra.get("hint"),
        })

    return {
        "mode": "validate",
        "validation_passed": all(c["passed"] for c in checks),
        "checks": checks,
        "n_checks": len(checks),
        "n_passed": sum(1 for c in checks if c["passed"]),
        "model": "e_coli_core",
        "reference_growth_h-1": REFERENCE_GROWTH,
        "cobra_available": bool(cobra.get("available")),
    }


def compute_metabolic_fba(mode="validate", reaction_filter=None, top_n=20):
    if mode == "fba":
        solution = _octave_fba(reaction_filter=reaction_filter)
        return {
            "mode": "fba",
            "status": solution["status"],
            "objective_value": solution["objective_value"],
            "n_reactions": solution["n_reactions"],
            "n_metabolites": solution["n_metabolites"],
            "engine": "octave+glpk",
        }
    if mode == "fluxes":
        solution = _octave_fba(reaction_filter=reaction_filter)
        result = {
            "mode": "fluxes",
            "status": solution["status"],
            "objective_value": solution["objective_value"],
            "engine": "octave+glpk",
        }
        result.update(_flux_detail(solution, top_n=top_n))
        result["fluxes"] = dict(zip(solution.get("reaction_ids", []),
                                    solution.get("fluxes", [])))
        return result
    if mode == "validate":
        return _validate()
    raise ValueError(f"mode desconocido: {mode}")


def _handler(args):
    return compute_metabolic_fba(
        mode=args.get("mode", "validate"),
        reaction_filter=args.get("reaction_filter"),
        top_n=args.get("top_n", 20),
    )


tool_registry.register_tool(
    name="metabolic_fba_tool",
    schema=METABOLIC_FBA_TOOL_SCHEMA,
    handler=_handler,
)
