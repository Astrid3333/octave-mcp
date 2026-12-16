"""
fining_bubble_tool.py

Afinado de vidrio: velocidad de ascenso de burbujas en el metal
liquido (regimen de Stokes para esferas rigidas; Hadamard-Rybczynski
para burbuja con interior fluido, que es el caso fisico real) y el
tiempo de afinado a distintas viscosidades (= distintas temperaturas),
hasta el tamano minimo de burbuja que sale del horno antes de que el
vidrio salga del horno.

Modelos (SI: r en m, eta en Pa.s, rho en kg/m3, g = 9.81):
    Stokes  (esfera rigida): v = dRho * g * r^2 / (18 * eta)
    Hadamard (burbuja, lambda -> 0): v = dRho * g * r^2 / (9 * eta)
        = 2x Stokes; regime='hadamard' es el default
    Reynolds: Re = 2 * rho * v * r / eta  (Re > 1 avisa que Stokes
        no aplica -- burbujas grandes a baja viscosidad)
    Tiempo de subida: t = profundidad / v
    Tamano minimo que escapa en t_disponible:
        r_min = sqrt(k * eta * v_req / (dRho * g)),  k = 9 o 18,
        v_req = profundidad / t_disponible

La viscosidad se toma de:
    - eta_pa_s directo, o
    - temperature_c + tg_c (Fulcher de glass_properties_tool), o
    - temperature_c + composition (Tg calculado desde la composicion)

Modos:
  - bubble  : velocidad, tiempo de subida y r_min para una burbuja
  - validate: self-tests

data_confidence: media -- formulas de mecanica de fluidos exactas en
regimen laminar; la eta viene del modelo empirico de glass_properties.
"""

import math
from typing import Dict

from glass_properties_tool import _log10_eta_dpa_s, _normalize, _tg_c

G = 9.81  # m/s2
REGIMES = {"hadamard": 9.0, "stokes": 18.0}  # k en el numerador de v


def _eta_from_inputs(params: Dict) -> Dict:
    """Resuelve la viscosidad [Pa.s] desde los parametros dados."""
    eta = params.get("eta_pa_s")
    if eta is not None:
        if eta <= 0:
            raise ValueError("eta_pa_s debe ser > 0")
        return {"eta_pa_s": float(eta), "source": "directo"}

    t_c = params.get("temperature_c")
    if t_c is None:
        raise ValueError(
            "pase eta_pa_s, o temperature_c (+ tg_c o composition)"
        )
    tg_c = params.get("tg_c")
    comp = params.get("composition")
    if tg_c is None:
        if not comp:
            raise ValueError("temperature_c requiere tg_c o composition")
        frac, _ = _normalize(comp)
        tg_c = _tg_c(frac)
    log_eta_dpa = _log10_eta_dpa_s(float(t_c), float(tg_c))
    return {
        "eta_pa_s": 10.0 ** (log_eta_dpa - 1.0),
        "eta_dpa_s": 10.0 ** log_eta_dpa,
        "log10_eta_dpa_s": round(log_eta_dpa, 3),
        "tg_c_used": round(float(tg_c), 2),
        "temperature_c": float(t_c),
        "source": "fulcher_glass_properties",
    }


def _calc_bubble(params: Dict) -> Dict:
    regime = params.get("regime", "hadamard")
    if regime not in REGIMES:
        return {"error": f"regime debe ser {' | '.join(REGIMES)}, dio {regime}"}
    k = REGIMES[regime]

    try:
        eta_info = _eta_from_inputs(params)
    except ValueError as e:
        return {"error": str(e)}
    eta = eta_info["eta_pa_s"]

    radius_m = params.get("radius_mm")
    if radius_m is None:
        return {"error": "radius_mm es requerido"}
    radius_m = float(radius_m) / 1000.0
    if radius_m <= 0:
        return {"error": "radius_mm debe ser > 0"}

    depth_m = float(params.get("depth_m", 1.0))
    if depth_m <= 0:
        return {"error": "depth_m debe ser > 0"}
    available_time_s = float(params.get("available_time_s", 8.0 * 3600.0))
    if available_time_s <= 0:
        return {"error": "available_time_s debe ser > 0"}

    comp = params.get("composition")
    if comp:
        frac, _ = _normalize(comp)
        from glass_properties_tool import _density

        rho = _density(frac) * 1000.0  # g/cm3 -> kg/m3
    else:
        rho = float(params.get("glass_density_kg_m3", 2500.0))
    d_rho = rho  # densidad del gas es despreciable

    # Velocidad terminal
    v = d_rho * G * radius_m ** 2 / (k * eta)
    reynolds = 2.0 * rho * v * radius_m / eta
    rise_time_s = depth_m / v

    # Tamano minimo que escapa en el tiempo disponible
    v_req = depth_m / available_time_s
    r_min_m = math.sqrt(k * eta * v_req / (d_rho * G))

    warnings = []
    if reynolds > 1.0:
        warnings.append(
            f"Re={reynolds:.2f} > 1: el regimen laminar de Stokes/"
            "Hadamard no es valido para esta burbuja (velocidad "
            "sobrestimada)"
        )
    if r_min_m > 10e-3:
        warnings.append(
            f"r_min={r_min_m * 1e3:.2f} mm > 10 mm: ni las burbujas "
            "visibles escapan en el tiempo dado -- baje la viscosidad "
            "(suba la temperatura) o aumente el tiempo"
        )

    return {
        "mode": "bubble",
        "regime": regime,
        "k_used": k,
        "viscosity": eta_info,
        "radius_mm": params.get("radius_mm"),
        "glass_density_kg_m3": round(rho, 1),
        "depth_m": depth_m,
        "available_time_s": available_time_s,
        "rise_velocity_m_s": round(v, 8),
        "rise_time_s": round(rise_time_s, 2),
        "rise_time_min": round(rise_time_s / 60.0, 2),
        "reynolds": round(reynolds, 4),
        "r_min_mm": round(r_min_m * 1e3, 4),
        "r_min_escapes": bool(r_min_m <= radius_m),
        "warnings": warnings,
        "data_confidence": "media",
        "notes": [
            "Regimen laminar valido para Re < 1; el default hadamard "
            "(burbuja fluida) va 2x mas rapido que stokes (esfera rigida).",
            "La eta Fulcher de glass_properties es una approximation de "
            "familia; para afinado fino use una eta medida.",
            "Desprecia la densidad del gas y el efecto de la presion "
            "hidrostatica sobre el radio (burbujas en ascenso se expanden).",
        ],
    }


# ============================================================================
# DISPATCHER Y MODO VALIDATE
# ============================================================================

TOOL_NAME = "fining_bubble_tool"
TOOL_MODES = ["bubble", "validate"]


def _dispatch(mode: str, params: Dict) -> Dict:
    if mode == "bubble":
        return _calc_bubble(params or {})
    if mode == "validate":
        return _mode_validate()
    return {"error": f"modo desconocido: {mode}. Use {' | '.join(TOOL_MODES)}"}


def _mode_validate() -> Dict:
    checks_total = 0
    checks_passed = 0
    errors = []

    def check(name, fn):
        nonlocal checks_total, checks_passed
        checks_total += 1
        try:
            fn()
            checks_passed += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e}")

    # Test 1: caso numerico conocido -- 1 mm, 10 Pa.s, dRho 2500, hadamard
    def t1():
        r = _calc_bubble(
            {"radius_mm": 1.0, "eta_pa_s": 10.0, "depth_m": 1.0,
             "glass_density_kg_m3": 2500.0, "regime": "hadamard"}
        )
        v = r["rise_velocity_m_s"]
        v_expected = 2500.0 * 9.81 * (1e-3) ** 2 / (9.0 * 10.0)
        assert abs(v - v_expected) / v_expected < 0.01, (
            f"v={v}, esperado {v_expected}"
        )

    check("velocidad_hadamard_caso_numerico", t1)

    # Test 2: hadamard = 2x stokes para mismos parametros
    def t2():
        base = {"radius_mm": 1.0, "eta_pa_s": 10.0, "depth_m": 1.0}
        h = _calc_bubble(dict(base, regime="hadamard"))
        s = _calc_bubble(dict(base, regime="stokes"))
        ratio = h["rise_velocity_m_s"] / s["rise_velocity_m_s"]
        assert abs(ratio - 2.0) < 1e-9, f"ratio hadamard/stokes = {ratio}"

    check("ratio_hadamard_stokes_2x", t2)

    # Test 3: r_min crece con sqrt(eta) (eta x4 -> r_min x2)
    def t3():
        a = _calc_bubble({"radius_mm": 1.0, "eta_pa_s": 10.0, "depth_m": 1.0})
        b = _calc_bubble({"radius_mm": 1.0, "eta_pa_s": 40.0, "depth_m": 1.0})
        ratio = b["r_min_mm"] / a["r_min_mm"]
        assert abs(ratio - 2.0) < 0.01, f"ratio r_min(40)/r_min(10) = {ratio}"

    check("r_min_raiz_de_eta", t3)

    # Test 4: eta(Tg) = 1e12 Pa.s via composition + temperature
    def t4():
        r = _calc_bubble(
            {
                "radius_mm": 1.0,
                "composition": {"SiO2": 72.0, "Na2O": 14.0,
                                "CaO": 10.0, "MgO": 4.0},
                "tg_c": 550.96,
                "temperature_c": 550.96,
                "depth_m": 1.0,
            }
        )
        eta = r["viscosity"]["eta_pa_s"]
        log_eta = math.log10(eta)
        assert abs(log_eta - 12.0) <= 0.05, f"log10 eta(Tg)={log_eta:.3f}, esperado 12"

    check("eta_en_Tg_1e12_Pa_s", t4)

    # Test 5: caso de afinado tipico -- 100 Pa.s, 4 h, 1 m -> r_min ~1.6 mm
    def t5():
        r = _calc_bubble(
            {"radius_mm": 1.0, "eta_pa_s": 100.0, "depth_m": 1.0,
             "available_time_s": 4.0 * 3600.0}
        )
        r_min = r["r_min_mm"]
        assert 0.5 <= r_min <= 5.0, f"r_min {r_min} mm, esperado ~1.6"

    check("r_min_afinado_tipico", t5)

    # Test 6: burbuja grande a baja eta -> aviso de Re > 1
    def t6():
        r = _calc_bubble(
            {"radius_mm": 5.0, "eta_pa_s": 0.01, "depth_m": 1.0}
        )
        assert r["reynolds"] > 1.0, f"Re={r['reynolds']}, esperado > 1"
        assert any("Re" in w for w in r["warnings"]), "falta aviso de Re"

    check("aviso_Re_grande", t6)

    # Test 7: tiempo de subida = profundidad / velocidad
    def t7():
        r = _calc_bubble(
            {"radius_mm": 1.0, "eta_pa_s": 10.0, "depth_m": 1.0}
        )
        v = r["rise_velocity_m_s"]
        assert abs(r["rise_time_s"] - 1.0 / v) < 0.01, "t != d/v"

    check("tiempo_subida_consistente", t7)

    # Test 8: con la composicion soda-lime, eta(1400 C) en rango fisico
    def t8():
        r = _calc_bubble(
            {
                "radius_mm": 1.0,
                "composition": {"SiO2": 72.0, "Na2O": 14.0,
                                "CaO": 10.0, "MgO": 4.0},
                "temperature_c": 1400.0,
                "depth_m": 1.0,
            }
        )
        eta = r["viscosity"]["eta_pa_s"]
        assert 1.0 <= eta <= 100.0, f"eta(1400C)={eta} Pa.s, esperado 1-100"

    check("eta_fulcher_1400C_fisica", t8)

    # Test 9: guardas
    def t9():
        assert "error" in _calc_bubble({"eta_pa_s": 10.0})  # sin radius
        assert "error" in _calc_bubble({"radius_mm": 1.0})  # sin eta/T
        assert "error" in _calc_bubble(
            {"radius_mm": 1.0, "eta_pa_s": 10.0, "regime": "otro"}
        )

    check("guardas_entrada", t9)

    return {
        "tool": TOOL_NAME,
        "mode": "validate",
        "validation_passed": checks_passed == checks_total,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "checks": [
            "velocidad_hadamard_caso_numerico",
            "ratio_hadamard_stokes_2x",
            "r_min_raiz_de_eta",
            "eta_en_Tg_1e12_Pa_s",
            "r_min_afinado_tipico",
            "aviso_Re_grande",
            "tiempo_subida_consistente",
            "eta_fulcher_1400C_fisica",
            "guardas_entrada",
        ],
        "errors": errors,
        "status": "PASSED" if checks_passed == checks_total else "FAILED",
    }


def run(arguments: Dict) -> Dict:
    """Punto de entrada para el handler del servidor."""
    mode = arguments.get("mode", "validate")
    params = arguments.get("params", {})
    return _dispatch(mode, params or {})


# ============================================================================
# REGISTRO
# ============================================================================

TOOL_SCHEMA = {
    "name": TOOL_NAME,
    "description": (
        "Afinado de vidrio: velocidad de ascenso de burbujas "
        "(Stokes/Hadamard), tiempo de subida y tamano minimo que escapa "
        "del horno antes de que el vidrio salga, a distintas viscosidades "
        "(temperaturas). La eta se toma directa o desde la Fulcher de "
        "glass_properties_tool via temperature_c + composition."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": TOOL_MODES,
                "description": "Modo de operacion",
            },
            "params": {
                "type": "object",
                "properties": {
                    "radius_mm": {"type": "number", "description": "Radio de la burbuja, mm (requerido)"},
                    "eta_pa_s": {"type": "number", "description": "Viscosidad directa, Pa.s"},
                    "temperature_c": {"type": "number", "description": "Temperatura para eta Fulcher, C"},
                    "tg_c": {"type": "number", "description": "Tg del vidrio, C (si no se pasa composition)"},
                    "composition": {
                        "type": "object",
                        "description": "Oxidos wt% para calcular Tg y densidad",
                        "additionalProperties": {"type": "number"},
                    },
                    "depth_m": {"type": "number", "description": "Profundidad del metal, m (default 1.0)"},
                    "available_time_s": {"type": "number", "description": "Tiempo disponible, s (default 28800 = 8 h)"},
                    "regime": {"type": "string", "enum": ["hadamard", "stokes"], "description": "Default hadamard (burbuja fluida)"},
                    "glass_density_kg_m3": {"type": "number", "description": "Densidad del vidrio si no hay composition (default 2500)"},
                },
            },
        },
        "required": ["mode"],
    },
}


def _register():
    from tool_registry import register_tool

    register_tool(name=TOOL_NAME, schema=TOOL_SCHEMA, handler=run)


_register()


if __name__ == "__main__":
    import json

    print(json.dumps(_mode_validate(), indent=2, ensure_ascii=False))
