"""battery_sodium_tool.py - Celda de iones de sodio via PyBaMM (modelo BasicDFN).

Motor: PyBaMM (pybamm.sodium_ion.BasicDFN) con el parameter set 'Chayambuka2022'
(Chayambuka 2022, Electrochimica Acta 404, 139764), celda de 3 mAh.

Modos:
  discharge_curve: descarga a corriente constante; devuelve la curva
      voltaje/capacidad vs tiempo (submuestreada a max_points).
  validate: autochequeo con fisica conocida -- conservacion de carga
      (Q = I*t), caida de voltaje en descarga, y corte por voltaje en una
      descarga completa. Determinista, sin semilla aleatoria.

PyBaMM es una dependencia pesada; se importa de forma perezosa para no
penalizar el arranque del servidor.
"""
import math  # noqa: F401

from tool_registry import register_tool

_PYBAMM = None
_PARAM_SET = "Chayambuka2022"
_MODEL_NAME = "pybamm.sodium_ion.BasicDFN"
NOMINAL_CAPACITY_AH = 3e-3  # 'Nominal cell capacity [A.h]' en Chayambuka2022
DEFAULT_CURRENT_A = 3e-3    # 1C para la celda de 3 mAh
MAX_DURATION_S = 7200
MAX_CURRENT_A = 0.1         # ~33C; por encima el DAE no converge de forma fiable


def _pybamm():
    global _PYBAMM
    if _PYBAMM is None:
        import pybamm
        _PYBAMM = pybamm
    return _PYBAMM


def _run_discharge(current_a, duration_s=None, until_v=None):
    pybamm = _pybamm()
    model = pybamm.sodium_ion.BasicDFN()
    pv = pybamm.ParameterValues(_PARAM_SET)
    if until_v is not None:
        experiment = [f"Discharge at {current_a:.6g} A until {until_v} V"]
    else:
        experiment = [f"Discharge at {current_a:.6g} A for {duration_s} seconds"]
    sim = pybamm.Simulation(
        model,
        parameter_values=pv,
        experiment=experiment,
        output_variables=["Voltage [V]", "Discharge capacity [A.h]", "Time [s]"],
    )
    sol = sim.solve()
    return {
        "time_s": [float(v) for v in sol["Time [s]"].entries],
        "voltage_v": [float(v) for v in sol["Voltage [V]"].entries],
        "discharge_capacity_ah": [float(v) for v in sol["Discharge capacity [A.h]"].entries],
        "termination": str(sol.termination) if sol.termination is not None else None,
    }


def _downsample(xs, max_points):
    n = len(xs)
    if n <= max_points:
        return xs, list(range(n))
    step = (n - 1) / (max_points - 1)
    idx = sorted({int(round(i * step)) for i in range(max_points)})
    return [xs[i] for i in idx], idx


def _discharge_curve(args):
    current = args.get("current_a", DEFAULT_CURRENT_A)
    if isinstance(current, bool) or not isinstance(current, (int, float)):
        raise ValueError("'current_a' debe ser un numero")
    current = float(current)
    if not (0 < current <= MAX_CURRENT_A):
        raise ValueError(f"'current_a' debe estar en (0, {MAX_CURRENT_A}] A (1 A no converge: ~333C)")
    until_v = args.get("until_voltage_v")
    duration = args.get("duration_s", 60)
    if until_v is not None:
        if isinstance(until_v, bool) or not isinstance(until_v, (int, float)):
            raise ValueError("'until_voltage_v' debe ser un numero")
        until_v = float(until_v)
        if not (1.0 <= until_v <= 5.0):
            raise ValueError("'until_voltage_v' fuera de rango [1.0, 5.0]")
    else:
        if isinstance(duration, bool) or not isinstance(duration, (int, float)):
            raise ValueError("'duration_s' debe ser un numero")
        duration = float(duration)
        if not (0 < duration <= MAX_DURATION_S):
            raise ValueError(f"'duration_s' fuera de rango (0, {MAX_DURATION_S}]")
    max_points = args.get("max_points", 200)
    if isinstance(max_points, bool) or not isinstance(max_points, int) or max_points < 2:
        raise ValueError("'max_points' debe ser un entero >= 2")

    out = _run_discharge(current, duration_s=None if until_v is not None else duration,
                         until_v=until_v)
    n_raw = len(out["time_s"])
    _, idx = _downsample(out["time_s"], max_points)
    t = [out["time_s"][i] for i in idx]
    v = [out["voltage_v"][i] for i in idx]
    q = [out["discharge_capacity_ah"][i] for i in idx]
    termination = out.get("termination")
    duration_requested = None if until_v is not None else duration
    truncated = until_v is None and termination != "final time"
    return {
        "model": _MODEL_NAME,
        "parameter_set": _PARAM_SET,
        "current_a": current,
        "until_voltage_v": until_v,
        "duration_s": duration_requested,
        "truncated": truncated,
        "termination": termination,
        "n_points_raw": n_raw,
        "time_s": t,
        "voltage_v": v,
        "discharge_capacity_ah": q,
    }


def _validate():
    checks = []

    def chk(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    pybamm = _pybamm()
    chk("pybamm importa y version", bool(pybamm.__version__), f"version={pybamm.__version__}")

    pv = pybamm.ParameterValues(_PARAM_SET)
    nominal = float(pv["Nominal cell capacity [A.h]"])
    chk("capacidad nominal = 3 mAh", abs(nominal - NOMINAL_CAPACITY_AH) < 1e-12, f"{nominal}")

    # 1) Descarga corta: conservacion de carga Q == I * t
    short = _run_discharge(DEFAULT_CURRENT_A, duration_s=30.0)
    q_end = short["discharge_capacity_ah"][-1]
    t_end = short["time_s"][-1]
    expected = DEFAULT_CURRENT_A * t_end / 3600.0
    rel = abs(q_end - expected) / max(expected, 1e-12)
    chk("Q = I*t en descarga de 30 s", rel < 1e-6, f"Q={q_end:.3e} Ah, I*t={expected:.3e} Ah, rel_err={rel:.2e}")

    # 2) El voltaje cae durante la descarga
    v_start, v_end = short["voltage_v"][0], short["voltage_v"][-1]
    chk("voltaje cae en descarga", v_end < v_start, f"V0={v_start:.4f} V -> Vf={v_end:.4f} V")

    # 3) Descarga completa hasta el corte: termina en ~2.0 V y Q <= nominal
    full = _run_discharge(DEFAULT_CURRENT_A, until_v=2.0)
    q_full, v_full = full["discharge_capacity_ah"][-1], full["voltage_v"][-1]
    chk("descarga completa termina en corte 2.0 V", abs(v_full - 2.0) < 0.05, f"V_final={v_full:.4f} V")
    chk("capacidad extraida <= nominal", 0.0 < q_full <= nominal, f"Q={q_full:.4f} Ah (nominal {nominal})")
    chk("capacidad util > 50% de nominal", q_full > 0.5 * nominal, f"Q={q_full:.4f} Ah")

    # 4) Camino de error: current_a fuera de rango
    try:
        _discharge_curve({"current_a": 10.0})
        chk("rechaza corriente fuera de rango", False, "no lanzo error")
    except ValueError:
        chk("rechaza corriente fuera de rango", True)

    return {"all_passed": all(c["ok"] for c in checks),
            "checks": checks,
            "model": _MODEL_NAME,
            "parameter_set": _PARAM_SET,
            "pybamm_version": pybamm.__version__}


def battery_sodium_tool(args):
    try:
        args = args or {}
        mode = args.get("mode", "validate")
        if mode == "validate":
            return _validate()
        if mode == "discharge_curve":
            return _discharge_curve(args)
        raise ValueError("mode invalido: use 'validate' o 'discharge_curve'")
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


BATTERY_SODIUM_TOOL_SCHEMA = {
    "name": "battery_sodium_tool",
    "description": (
        "Celda de iones de sodio con PyBaMM (modelo BasicDFN, parametros Chayambuka2022, "
        "celda de 3 mAh): discharge_curve (descarga a corriente constante; devuelve "
        "voltaje y capacidad extraida vs tiempo, con 'truncated'=true y 'termination' "
        "cuando el evento de corte de voltaje corta la simulacion corta esperada, y "
        "validate (autochequeo: conservacion de carga Q=I*t, caida de voltaje, corte en "
        "2.0 V, capacidad <= nominal). "
        "model='pybamm.sodium_ion.BasicDFN'. Llamada tipica: 1C = 3e-3 A."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {"type": "string", "default": "validate",
                     "enum": ["discharge_curve", "validate"]},
            "current_a": {"type": "number", "default": DEFAULT_CURRENT_A,
                          "description": "Corriente de descarga en A (3e-3 = 1C)"},
            "duration_s": {"type": "number", "default": 60,
                           "description": "Duracion de la descarga en s (solo discharge_curve, ignorado si until_voltage_v esta dado)"},
            "until_voltage_v": {"type": "number",
                                "description": "Si se da, descarga hasta este voltaje de corte en vez de duration_s"},
            "max_points": {"type": "integer", "default": 200,
                           "description": "Puntos maximos devueltos en la curva"},
        },
        "required": ["mode"],
    },
}


register_tool(
    name="battery_sodium_tool",
    schema=BATTERY_SODIUM_TOOL_SCHEMA,
    handler=battery_sodium_tool,
)
