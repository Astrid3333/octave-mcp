"""
cobrapy_fba_tool.py

Puente hacia el submotor COBRApy (~/octave-mcp/submotors/cobrapy_core): FBA
sobre el modelo 'textbook' (e_coli_core) con el solver GLPK. COBRApy vive en
un venv propio del submotor para no contaminar el venv principal del servidor
MCP (optlang, swiglpk y python-libsbml pesan y no hacen falta para el resto de
tools): la tool invoca el script run_fba.py por subprocess con JSON por
stdin/stdout.

Modos:
- 'fba': calcula el crecimiento (u otra reaccion objetivo) con el medio
  minimo del modelo, con posibilidad de delecar genes y de cerrar el oxigeno.
- 'validate': bateria de checks contra la referencia publicada de e_coli_core
  (crecimiento aerobico 0.8739215069684305 h^-1) y comprobaciones internas
  (balance de masa, knockouts letales, via alternativa de la PPP), con un
  control negativo explicito: el detector de crecimiento debe RECHAZAR una
  referencia equivocada.

Instalacion del submotor: ver submotors/cobrapy_core/README.md.
"""
import json
import os
import subprocess

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
_SUBMOTOR = os.path.join(_REPO, "submotors", "cobrapy_core")
_PYTHON = os.path.join(_SUBMOTOR, ".venv", "bin", "python")
_SCRIPT = os.path.join(_SUBMOTOR, "run_fba.py")

# Referencia publicada de e_coli_core (modelo 'textbook' de COBRApy):
# crecimiento maximo en medio minimo con glucosa 10 mmol/gDW/h y oxigeno libre.
GROWTH_WT_AEROBIC_REFERENCE = 0.8739215069684305

_INSTALL_HINT = (
    f"submotor no disponible: falta el interprete {_PYTHON}. Crear el venv con "
    "python3 -m venv submotors/cobrapy_core/.venv y instalar COBRApy con "
    "'submotors/cobrapy_core/.venv/bin/pip install "
    "git+https://github.com/opencobra/cobrapy.git@devel' "
    "(ver submotors/cobrapy_core/README.md)."
)


def _require_submotor():
    if not (os.path.isfile(_PYTHON) and os.path.isfile(_SCRIPT)):
        raise FileNotFoundError(_INSTALL_HINT)


def _run_fba(payload, timeout_s=300):
    _require_submotor()
    proc = subprocess.run(
        [_PYTHON, _SCRIPT],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    stdout = proc.stdout.strip()
    if not stdout:
        raise RuntimeError(
            f"submotor cobrapy sin salida (rc={proc.returncode}): "
            f"{proc.stderr.strip()[:500]}"
        )
    try:
        result = json.loads(stdout)
    except ValueError as exc:
        raise RuntimeError(
            f"submotor cobrapy devolvio salida no-JSON: {exc}; raw={stdout[:300]}"
        )
    if "error" in result:
        raise RuntimeError(f"submotor cobrapy fallo: {result['error']}")
    return result


def _growth_matches(observed, expected, tol):
    return abs(observed - expected) <= tol


def _validate():
    """Checks de referencia + comprobaciones internas + control negativo."""
    checks = []

    wt = _run_fba({"aerobic": True, "top_fluxes": 10})
    growth_wt = wt["objective_value"]
    checks.append(
        {
            "name": "fba_crecimiento_wt_aerobico",
            "passed": bool(
                _growth_matches(growth_wt, GROWTH_WT_AEROBIC_REFERENCE, 1e-6)
            ),
            "detail": {
                "crecimiento_observado": growth_wt,
                "referencia_publicada": GROWTH_WT_AEROBIC_REFERENCE,
                "tolerancia": 1e-6,
                "status": wt["status"],
            },
        }
    )

    imbalance = wt["mass_balance"]["max_abs_imbalance"]
    checks.append(
        {
            "name": "fba_balance_de_masa_en_estado_estacionario",
            "passed": bool(imbalance <= wt["mass_balance"]["tolerance"]),
            "detail": {
                "desbalance_maximo_absoluto": imbalance,
                "metabolito_peor": wt["mass_balance"]["worst_metabolite"],
                "tolerancia": wt["mass_balance"]["tolerance"],
            },
        }
    )

    ko_pgk = _run_fba({"aerobic": True, "knockouts": ["b2926"], "top_fluxes": 5})
    checks.append(
        {
            "name": "fba_knockout_pgk_sin_crecimiento",
            "passed": bool(abs(ko_pgk["objective_value"]) <= 1e-9),
            "detail": {
                "gen": "b2926 (PGK, fosfogliceratoquinasa)",
                "crecimiento": ko_pgk["objective_value"],
                "status": ko_pgk["status"],
            },
        }
    )

    ko_pgi = _run_fba({"aerobic": True, "knockouts": ["b4025"], "top_fluxes": 5})
    checks.append(
        {
            "name": "fba_knockout_pgi_conserva_crecimiento_por_ppp",
            "passed": bool(ko_pgi["objective_value"] > 0.5),
            "detail": {
                "gen": "b4025 (PGI, isomerasa fosfoglucosa)",
                "crecimiento": ko_pgi["objective_value"],
                "status": ko_pgi["status"],
                "nota": "la via oxidativa de la pentosa fosfato salva la deleccion",
            },
        }
    )

    anaerobico = _run_fba({"aerobic": False, "top_fluxes": 5})
    growth_anaerobico = anaerobico["objective_value"]
    checks.append(
        {
            "name": "fba_anaerobico_crece_menos_que_aerobico",
            "passed": bool(
                growth_anaerobico < growth_wt - 0.1 and growth_anaerobico >= 0.0
            ),
            "detail": {
                "crecimiento_anaerobico": growth_anaerobico,
                "crecimiento_aerobico": growth_wt,
                "status": anaerobico["status"],
                "nota": (
                    "valor medido con el medio minimo por defecto del modelo "
                    "e_coli_core (glucosa 10, O2 cerrado); no es un valor de "
                    "bibliografia"
                ),
            },
        }
    )

    referencia_mala = growth_anaerobico
    detectado = not _growth_matches(growth_wt, referencia_mala, 1e-6)
    checks.append(
        {
            "name": "control_negativo_detecta_referencia_erronea",
            "passed": bool(detectado),
            "detail": {
                "descripcion": (
                    "Se comparo el crecimiento aerobico contra la referencia "
                    "anaerobica; el detector debe RECHAZAR la comparacion."
                ),
                "crecimiento_aerobico": growth_wt,
                "referencia_indebida": referencia_mala,
                "diferencia": abs(growth_wt - referencia_mala),
                "detector_rechaza": bool(detectado),
            },
        }
    )

    all_passed = all(check["passed"] for check in checks)
    return {
        "validation_passed": all_passed,
        "checks_passed": sum(1 for check in checks if check["passed"]),
        "checks_total": len(checks),
        "checks": checks,
    }


def compute_cobrapy(mode, params=None):
    params = params or {}
    if mode == "validate":
        return _validate()
    if mode not in ("fba", "compute"):
        raise ValueError(
            f"mode desconocido: '{mode}'. Valores validos: fba | validate"
        )

    payload = {
        "aerobic": bool(params.get("aerobic", True)),
        "knockouts": params.get("knockouts") or [],
        "objective": params.get("objective", "Biomass_Ecoli_core"),
        "top_fluxes": int(params.get("top_fluxes", 12)),
        "solver": params.get("solver", "glpk"),
    }
    result = _run_fba(payload, timeout_s=int(params.get("timeout_s", 300)))
    return {
        "status": result["status"],
        "objective_value": result["objective_value"],
        "objective_reaction": result["objective_reaction"],
        "aerobic": result["aerobic"],
        "knockouts": result["knockouts"],
        "fluxes": result["fluxes"],
        "mass_balance": result["mass_balance"],
        "model": result["model"],
        "reference_growth_wt_aerobic": GROWTH_WT_AEROBIC_REFERENCE,
    }


COBRAPY_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {
            "type": "string",
            "enum": ["fba", "validate"],
            "default": "fba",
        },
        "aerobic": {
            "type": "boolean",
            "default": True,
            "description": "false cierra EX_o2_e (bounds 0,0) y fuerza anaerobiosis.",
        },
        "knockouts": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Ids de genes a deleccionar (e_coli_core usa ids b####; "
                "b2926=PGK, b4025=PGI, b3919=TPI)."
            ),
        },
        "objective": {
            "type": "string",
            "default": "Biomass_Ecoli_core",
            "description": "Reaccion objetivo del FBA.",
        },
        "top_fluxes": {
            "type": "integer",
            "default": 12,
            "description": "Cuantos flujos devolver ordenados por magnitud.",
        },
        "solver": {"type": "string", "default": "glpk"},
        "timeout_s": {"type": "integer", "default": 300},
    },
    "required": ["mode"],
}


try:
    from tool_registry import register_tool

    register_tool(
        name="cobrapy_fba_tool",
        schema={
            "name": "cobrapy_fba_tool",
            "description": (
                "Analisis de flujo balanceado (FBA) con COBRApy sobre e_coli_core "
                "(submotor en venv propio, subprocess + JSON). Modo 'fba': "
                "crecimiento con medio minimo, deleccion de genes y cierre de "
                "oxigeno, con fluxes y balance de masa. Modo 'validate': "
                "compara con la referencia publicada de e_coli_core (0.8739215 "
                "h^-1), verifica el balance de masa, knockouts letales (PGK) y "
                "la via alternativa de la PPP, e incluye un control negativo."
            ),
            "inputSchema": COBRAPY_TOOL_SCHEMA,
        },
        handler=lambda args: compute_cobrapy(args.get("mode"), args),
    )
except ImportError:
    pass
