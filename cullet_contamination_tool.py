"""
cullet_contamination_tool.py

Contaminacion del casco de vidrio (cullet): estres termico alrededor de
inclusiones por diferencia de dilatacion, tamano critico de defecto por
mecanica de fractura, y cascada de pureza en el reciclado.

Modelos (data_confidence: media):

    Estres termico (esfera rigida en matriz infinita):
        sigma = E * |delta_alpha| * delta_T / (1 - nu)   [Pa]
        E = modulo de Young del vidrio, nu = Poisson
        delta_alpha = alpha_inclusion - alpha_vidrio [1/K]
        El signo de delta_alpha indica tension (inclusion dilata mas,
        enfriamiento) o compresion; aqui se reporta la magnitud.

    Mecanica de fractura (defecto critico que el vidrio tolera):
        a_max = (K_IC / (Y * sigma))^2 / pi               [m]
        K_IC = tenacidad de fractura [MPa*m^0.5], default 0.75
        Y = factor geometrico, default 1.0 (grieta interna)
        sigma en MPa. a_max chico = alto riesgo.

    Cascada de reciclado:
        x_final = x0 * prod(1 - eps_i)
        x0 = pureza inicial, eps_i = perdida de cada etapa (0..1)

Presets de inclusion (alpha en 1e-6/K):
    steel 12, alumina 8, silica 0.5, ceramic 5 (vidrio default 9)

Modos:
  - thermal_stress: sigma, a_max y bandera de riesgo
  - recycle       : pureza por etapa y final de la cascada de reciclado
  - validate      : self-tests
"""

import math
from typing import Dict

INCLUSION_ALPHAS = {
    "steel": 12.0e-6,
    "alumina": 8.0e-6,
    "silica": 0.5e-6,
    "ceramic": 5.0e-6,
}

# Etapas tipicas de un tren de reciclado de casco
DEFAULT_RECYCLE_STAGES = [
    ("trituracion", 0.02),
    ("separacion_magnetica", 0.05),
    ("corrientes_eddy", 0.03),
    ("separacion_optica", 0.10),
    ("lavado", 0.02),
]


def _calc_stress(params: Dict) -> Dict:
    glass_alpha = float(params.get("glass_alpha", 9.0e-6))
    delta_alpha = params.get("delta_alpha")
    inclusion = params.get("inclusion", "steel")
    if delta_alpha is None:
        if inclusion not in INCLUSION_ALPHAS:
            return {
                "error": f"inclusion desconocida: {inclusion}. "
                f"Use {' | '.join(INCLUSION_ALPHAS)} o pase delta_alpha"
            }
        delta_alpha = INCLUSION_ALPHAS[inclusion] - glass_alpha
    delta_alpha = float(delta_alpha)

    delta_t = float(params.get("delta_t_c", 500.0))
    young = float(params.get("young_pa", 70.0e9))
    nu = float(params.get("poisson", 0.23))
    k_ic = float(params.get("k_ic_mpa_m05", 0.75))
    y_geo = float(params.get("y_geometry", 1.0))
    if not 0.0 <= nu < 0.5:
        return {"error": f"poisson debe estar en [0, 0.5), dio {nu}"}
    if k_ic <= 0 or y_geo <= 0 or young <= 0:
        return {"error": "k_ic, y_geometry y young_pa deben ser > 0"}

    sigma_pa = young * abs(delta_alpha) * delta_t / (1.0 - nu)
    sigma_mpa = sigma_pa / 1.0e6

    a_max_mm = None
    risk = "sin tension"
    if sigma_mpa > 0:
        a_max_m = (k_ic / (y_geo * sigma_mpa)) ** 2 / math.pi
        a_max_mm = a_max_m * 1e3
        if a_max_mm < 0.02:
            risk = "alto"
        elif a_max_mm < 0.1:
            risk = "medio"
        else:
            risk = "bajo"

    return {
        "mode": "thermal_stress",
        "inclusion": inclusion if params.get("delta_alpha") is None else "custom",
        "delta_alpha_per_k": delta_alpha,
        "delta_t_c": delta_t,
        "young_pa": young,
        "poisson": nu,
        "k_ic_mpa_m05": k_ic,
        "y_geometry": y_geo,
        "sigma_mpa": round(sigma_mpa, 3),
        "stress_sign": (
            "compresion en la matriz al enfriar"
            if delta_alpha > 0
            else "tension en la matriz al enfriar"
            if delta_alpha < 0
            else "sin desajuste de dilatacion"
        ),
        "a_max_mm": round(a_max_mm, 6) if a_max_mm is not None else None,
        "risk": risk,
        "data_confidence": "media",
        "notes": [
            "Modelo de esfera rigida en matriz infinita; geometrias "
            "reales (esquinas, formas alargadas) concentran mas estres.",
            "a_max es el defecto que el vidrio tolera a esa tension: "
            "inclusiones mayores que a_max disparan fractura.",
            "K_IC = 0.75 MPa*m^0.5 es tipico de sodico-calcico.",
        ],
    }


def _calc_recycle(params: Dict) -> Dict:
    x0 = float(params.get("initial_purity", 0.90))
    if not 0.0 < x0 <= 1.0:
        return {"error": f"initial_purity debe estar en (0, 1], dio {x0}"}

    stages = params.get("stages")
    if stages is None:
        stages = DEFAULT_RECYCLE_STAGES
    # stages: lista de [nombre, eps] o dicts {name, loss}
    norm = []
    for s in stages:
        if isinstance(s, dict):
            name, eps = s.get("name", "etapa"), s.get("loss")
        else:
            name, eps = s[0], s[1]
        eps = float(eps)
        if not 0.0 <= eps < 1.0:
            return {"error": f"perdida de '{name}' debe estar en [0, 1), dio {eps}"}
        norm.append((str(name), eps))

    purity = x0
    per_stage = []
    for name, eps in norm:
        purity *= (1.0 - eps)
        per_stage.append({"stage": name, "loss": eps, "purity": round(purity, 6)})

    return {
        "mode": "recycle",
        "initial_purity": x0,
        "stages": per_stage,
        "final_purity": round(purity, 6),
        "total_loss_fraction": round(1.0 - purity / x0, 6),
        "n_stages": len(norm),
        "data_confidence": "media",
        "notes": [
            "Cascada multiplicativa: cada etapa retiene (1-eps) de la "
            "pureza que recibe; no modela arrastre selectivo de impurezas.",
            "Las perdidas default son tipicas de planta, ajustar con "
            "datos propios.",
        ],
    }


# ============================================================================
# DISPATCHER Y MODO VALIDATE
# ============================================================================

TOOL_NAME = "cullet_contamination_tool"
TOOL_MODES = ["thermal_stress", "recycle", "validate"]


def _dispatch(mode: str, params: Dict) -> Dict:
    if mode == "thermal_stress":
        return _calc_stress(params or {})
    if mode == "recycle":
        return _calc_recycle(params or {})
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

    # Test 1: sigma numerico -- E 70 GPa, dAlpha 5e-6, dT 500, nu 0.23
    def t1():
        r = _calc_stress({"delta_alpha": 5.0e-6, "delta_t_c": 500.0})
        expected = 70e9 * 5e-6 * 500.0 / (1.0 - 0.23) / 1e6
        assert abs(r["sigma_mpa"] - expected) / expected < 0.01, (
            f"sigma={r['sigma_mpa']}, esperado {expected}"
        )

    check("sigma_caso_numerico", t1)

    # Test 2: a_max numerico -- K_IC 0.75, sigma 100 MPa, Y 1
    def t2():
        # forzar sigma=100 MPa: delta_t = 100*0.77e6/(70e9*5e-6)
        r = _calc_stress(
            {"delta_alpha": 5.0e-6, "delta_t_c": 100.0 * 0.77e6 / (70e9 * 5e-6),
             "k_ic_mpa_m05": 0.75, "y_geometry": 1.0}
        )
        assert abs(r["sigma_mpa"] - 100.0) < 1.0, f"sigma={r['sigma_mpa']}"
        expected_mm = (0.75 / 100.0) ** 2 / math.pi * 1e3
        assert abs(r["a_max_mm"] - expected_mm) / expected_mm < 0.01, (
            f"a_max={r['a_max_mm']}, esperado {expected_mm}"
        )

    check("a_max_caso_numerico", t2)

    # Test 3: sigma monotonica en |delta_alpha|
    def t3():
        a = _calc_stress({"delta_alpha": 2.0e-6})
        b = _calc_stress({"delta_alpha": 6.0e-6})
        assert b["sigma_mpa"] > a["sigma_mpa"]

    check("sigma_monotonica_en_dalpha", t3)

    # Test 4: inclusion de silice genera mas estres que acero (mayor desajuste)
    def t4():
        si = _calc_stress({"inclusion": "silica"})
        st = _calc_stress({"inclusion": "steel"})
        assert si["sigma_mpa"] > st["sigma_mpa"], (
            f"silica {si['sigma_mpa']} vs steel {st['sigma_mpa']}"
        )
        # steel dilata mas que el vidrio -> compresion al enfriar
        assert "compresion" in st["stress_sign"]
        assert "tension" in si["stress_sign"]

    check("silica_vs_acero_signos", t4)

    # Test 5: a_max decrece con sigma creciente
    def t5():
        a = _calc_stress({"delta_alpha": 2.0e-6})
        b = _calc_stress({"delta_alpha": 6.0e-6})
        assert b["a_max_mm"] < a["a_max_mm"]

    check("a_max_decrece_con_sigma", t5)

    # Test 6: una etapa al 50% -> pureza a la mitad
    def t6():
        r = _calc_recycle({"initial_purity": 0.9, "stages": [["unica", 0.5]]})
        assert abs(r["final_purity"] - 0.45) < 1e-9, r["final_purity"]

    check("reciclado_una_etapa_50pct", t6)

    # Test 7: sin etapas -> pureza final = inicial
    def t7():
        r = _calc_recycle({"initial_purity": 0.9, "stages": []})
        assert r["final_purity"] == 0.9
        assert r["total_loss_fraction"] == 0.0

    check("reciclado_sin_etapas", t7)

    # Test 8: cascada default de 5 etapas cae en rango esperado
    def t8():
        r = _calc_recycle({"initial_purity": 0.9})
        assert r["n_stages"] == 5
        assert 0.65 <= r["final_purity"] <= 0.80, (
            f"pureza final {r['final_purity']}, esperado ~0.717"
        )

    check("reciclado_cascada_default", t8)

    # Test 9: delta_t = 0 -> sin estres ni a_max
    def t9():
        r = _calc_stress({"delta_alpha": 5.0e-6, "delta_t_c": 0.0})
        assert r["sigma_mpa"] == 0.0
        assert r["a_max_mm"] is None
        assert r["risk"] == "sin tension"

    check("sin_dT_sin_estres", t9)

    # Test 10: banderas de riesgo coherentes con a_max
    def t10():
        alto = _calc_stress({"inclusion": "steel", "delta_t_c": 500.0})
        assert alto["risk"] == "alto", (
            f"steel 500C: a_max={alto['a_max_mm']}, risk={alto['risk']}"
        )
        bajo = _calc_stress({"delta_alpha": 1.0e-7, "delta_t_c": 10.0})
        assert bajo["risk"] == "bajo", (
            f"desajuste minimo: a_max={bajo['a_max_mm']}, risk={bajo['risk']}"
        )

    check("banderas_riesgo", t10)

    # Test 11: guardas
    def t11():
        assert "error" in _calc_stress({"inclusion": "otro"})
        assert "error" in _calc_stress({"poisson": 0.6})
        assert "error" in _calc_stress({"k_ic_mpa_m05": 0.0})
        assert "error" in _calc_recycle({"initial_purity": 0.0})
        assert "error" in _calc_recycle({"stages": [["mala", 1.5]]})

    check("guardas_entrada", t11)

    return {
        "tool": TOOL_NAME,
        "mode": "validate",
        "validation_passed": checks_passed == checks_total,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "checks": [
            "sigma_caso_numerico",
            "a_max_caso_numerico",
            "sigma_monotonica_en_dalpha",
            "silica_vs_acero_signos",
            "a_max_decrece_con_sigma",
            "reciclado_una_etapa_50pct",
            "reciclado_sin_etapas",
            "reciclado_cascada_default",
            "sin_dT_sin_estres",
            "banderas_riesgo",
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
        "Contaminacion del casco de vidrio: estres termico de inclusiones "
        "(sigma = E*dAlpha*dT/(1-nu)), defecto critico por fractura "
        "(a_max = (K_IC/(Y*sigma))^2/pi) con bandera de riesgo, y cascada "
        "de pureza del reciclado (x0 * prod(1-eps_i)). Presets de "
        "inclusion: steel, alumina, silica, ceramic."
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
                    "inclusion": {
                        "type": "string",
                        "enum": ["steel", "alumina", "silica", "ceramic"],
                        "description": "Preset de inclusion (default steel)",
                    },
                    "delta_alpha": {"type": "number", "description": "Desajuste alpha_inclusion - alpha_vidrio, 1/K (sobreescribe preset)"},
                    "glass_alpha": {"type": "number", "description": "CTE del vidrio, 1/K (default 9e-6)"},
                    "delta_t_c": {"type": "number", "description": "Salto termico, C (default 500)"},
                    "young_pa": {"type": "number", "description": "Modulo de Young, Pa (default 70e9)"},
                    "poisson": {"type": "number", "description": "Poisson (default 0.23)"},
                    "k_ic_mpa_m05": {"type": "number", "description": "Tenacidad K_IC, MPa*m^0.5 (default 0.75)"},
                    "y_geometry": {"type": "number", "description": "Factor geometrico Y (default 1.0)"},
                    "initial_purity": {"type": "number", "description": "recycle: pureza inicial (default 0.90)"},
                    "stages": {
                        "type": "array",
                        "description": "recycle: etapas [[nombre, perdida], ...] o {name, loss}; default tren de 5 etapas",
                        "items": {},
                    },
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
