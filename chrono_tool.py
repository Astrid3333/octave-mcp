"""
Dinamica multi-cuerpo con Project Chrono (PyChrono), ejecutado en subprocess
aislado (.chrono) porque el binding de Chrono no es ABI-compatible con el
Python del sistema que corre server.py. Ver _chrono_worker.py para el
contrato JSON.

Modos:
  free_fall  - caida libre de un cuerpo bajo gravedad (contraste analitico)
  spring     - masa-muelle vertical con amortiguacion (equilibrio analitico)
  pendulum   - pendulo simple con ChLinkRevolute (periodo analitico)
  collision  - rebote de una esfera contra el suelo (coeficiente de restitucion)
  validate   - autochequeo de los cuatro modelos contra soluciones analiticas
"""
import json
import os
import subprocess

from tool_registry import register_tool

_HERE = os.path.dirname(os.path.abspath(__file__))
_CHRONO_PYTHON = os.path.join(_HERE, ".chrono", "bin", "python")
_WORKER = os.path.join(_HERE, "_chrono_worker.py")
_TIMEOUT_S = 120


def _require_chrono_env():
    if not os.path.exists(_CHRONO_PYTHON):
        raise RuntimeError(
            f"No se encontro el entorno de PyChrono en {_CHRONO_PYTHON}. "
            "Crear con: micromamba create -y -p .chrono -c conda-forge "
            "pychrono=10.0.0 python=3.12"
        )


def compute_chrono(mode, params=None):
    _require_chrono_env()
    payload = json.dumps({"mode": mode, "params": params or {}})
    result = subprocess.run(
        [_CHRONO_PYTHON, _WORKER],
        input=payload, capture_output=True, text=True, timeout=_TIMEOUT_S,
    )
    if result.returncode != 0 and not result.stdout.strip():
        raise RuntimeError(
            f"chrono worker fallo sin salida JSON: {result.stderr.strip()[:500]}"
        )
    try:
        out = json.loads(result.stdout.strip())
    except json.JSONDecodeError:
        raise RuntimeError(
            f"chrono worker devolvio salida no-JSON: {result.stdout!r} / "
            f"stderr: {result.stderr.strip()[:500]}"
        )
    if "error" in out:
        raise RuntimeError(f"chrono worker error ({out.get('error_type')}): {out['error']}")
    return out


CHRONO_TOOL_SCHEMA = {
    "name": "chrono_tool",
    "description": (
        "Dinamica multi-cuerpo con Project Chrono (PyChrono 10, motor C++ de Chrono) "
        "via subprocess aislado: free_fall (caida libre), spring (masa-muelle con "
        "amortiguacion), pendulum (pendulo con ChLinkRevolute), collision (rebote con "
        "coeficiente de restitucion) y validate (autochequeo de los cuatro contra "
        "soluciones analiticas: z=z0-g t^2/2, z_eq=rest-mg/k, T=2 pi sqrt(L/g), "
        "restitucion). Unidades SI: kg, m, s, N/m."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "default": "validate",
                "enum": ["free_fall", "spring", "pendulum", "collision", "validate"],
            },
            "params": {
                "type": "object",
                "properties": {
                    "mass_kg": {"type": "number", "default": 1.0, "description": "masa del cuerpo"},
                    "z0_m": {"type": "number", "default": 10.0, "description": "altura inicial (free_fall) o posicion inicial (spring)"},
                    "t_end_s": {"type": "number", "default": 2.0, "description": "tiempo de simulacion"},
                    "dt_s": {"type": "number", "default": 0.001, "description": "paso de integracion"},
                    "gravity_m_s2": {"type": "number", "default": -9.81, "description": "gravedad (negativa hacia -Z)"},
                    "k_n_m": {"type": "number", "default": 50.0, "description": "rigidez del muelle"},
                    "damping_n_s_m": {"type": "number", "default": 5.0, "description": "amortiguamiento del muelle"},
                    "rest_length_m": {"type": "number", "default": 1.0, "description": "longitud natural del muelle"},
                    "length_m": {"type": "number", "default": 1.0, "description": "longitud del pendulo"},
                    "theta0_deg": {"type": "number", "default": 30.0, "description": "amplitud inicial del pendulo"},
                    "v0_m_s": {"type": "number", "default": 5.0, "description": "velocidad inicial (collision)"},
                    "restitution": {"type": "number", "default": 0.5, "description": "coeficiente de restitucion (collision)"},
                },
            },
        },
        "required": ["mode"],
    },
}


def _handler(args):
    args = args or {}
    try:
        return compute_chrono(args.get("mode", "validate"), args.get("params"))
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


register_tool(
    name="chrono_tool",
    schema=CHRONO_TOOL_SCHEMA,
    handler=_handler,
)
