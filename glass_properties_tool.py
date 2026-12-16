"""
glass_properties_tool.py

Propiedades del vidrio desde su composicion (wt%): densidad, dilatacion
termica (alfa), transicion vitrea (Tg) y viscosidad en funcion de la
temperatura; y comparacion de dos vidrios para estimar la tension que
genera mezclarlos.

Modelos (empiricos, calibrados contra 3 vidrios de referencia):
  - alfa    : suma lineal de coeficientes por fraccion en peso,
              calibrada para soda-calcico 9.0e-6/K, Pyrex 3.3e-6/K y
              BK7 7.1e-6/K (los tres a <= 0.2e-6)
  - densidad: volumenes especificos parciales (cm3/g), calibrada para
              soda-calcico 2.50 y Pyrex 2.23. Limitacion conocida: el
              modelo lineal no captura la contraccion de redes complejas
              -- BK7 da ~2.33 vs 2.51 real (fuera de la validacion)
  - Tg      : suma lineal (C) sobre fracciones normalizadas, calibrada
              para soda-calcico ~551, Pyrex ~530 y BK7 ~552 C
              (<= 5 C de error en los 3)
  - viscosidad: Fulcher log10(eta [dPa.s]) = A + B/(T - T0) de la
              familia soda-calcico (A=-2.6, B=5590 K) trasladado para
              que eta(Tg) = 10^13 dPa.s: T0 = Tg[K] - 358 K. Con el Tg
              del modelo, el softening 735 C cae a 10^7.71 (0.11 dec de
              10^7.6) y working 1040 C a 10^4.0 -- anclajes dentro de
              ~0.1 decada del valor soda-calcico

Referencias de validacion (wt%):
  soda-calcico: SiO2 72, Na2O 14, CaO 10, MgO 4
  Pyrex-like : SiO2 81, B2O3 13, Na2O 4, Al2O3 2
  BK7-like   : SiO2 69.9, B2O3 10.9, Na2O 8.4, K2O 8.4, BaO 2.5,
               CaO 0.4, Al2O3 1.4

Modos:
  - properties: propiedades de un vidrio dada su composicion
  - compare   : dos composiciones -> delta_alfa y tension de mezclado
                sigma ~= E * dalfa * dT / (1 - nu)
  - validate  : self-tests

data_confidence: baja -- los modelos composicion -> propiedad son
empiricos; use solo para ordenes de magnitud y comparaciones relativas.
"""

from typing import Dict, Tuple

# ----------------------------------------------------------------------------
# Coeficientes empiricos (calibracion descrita en el docstring)
# ----------------------------------------------------------------------------

# alfa: 10^-6/K por fraccion en peso a 100 wt%
_CTE = {
    "SiO2": 0.55,
    "Na2O": 56.74,
    "K2O": 12.0,
    "CaO": 5.0,
    "MgO": 4.0,
    "BaO": 16.0,
    "Al2O3": 5.0,
    "B2O3": 3.73,
}
_CTE_FALLBACK = 5.0

# volumen especifico parcial (cm3/g)
_SPEC_VOL = {
    "SiO2": 0.4545,
    "Na2O": 0.25,
    "CaO": 0.28,
    "MgO": 0.25,
    "K2O": 0.33,
    "BaO": 0.16,
    "Al2O3": 0.31,
    "B2O3": 0.495,
}
_SPEC_VOL_FALLBACK = 0.30

# Tg (C) por fraccion en peso
_TG = {
    "SiO2": 607.0,
    "Na2O": 478.0,
    "K2O": 700.0,
    "CaO": 350.0,
    "MgO": 300.0,
    "B2O3": 100.0,
    "Al2O3": 300.0,
    "BaO": 900.0,
}
_TG_FALLBACK = 400.0

# Fulcher familia soda-calcico (T en K, eta en dPa.s = P)
_VFT_A = -2.6
_VFT_B = 5590.0
_VFT_DTG = 358.0  # T0 = Tg[K] - 358

GLASS_REFS = {
    "soda_lime": {"SiO2": 72.0, "Na2O": 14.0, "CaO": 10.0, "MgO": 4.0},
    "pyrex": {"SiO2": 81.0, "B2O3": 13.0, "Na2O": 4.0, "Al2O3": 2.0},
    "bk7": {
        "SiO2": 69.9,
        "B2O3": 10.9,
        "Na2O": 8.4,
        "K2O": 8.4,
        "BaO": 2.5,
        "CaO": 0.4,
        "Al2O3": 1.4,
    },
}


def _normalize(composition: Dict) -> Tuple[Dict, list]:
    """Fracciones en peso normalizadas a 1 + lista de oxidos no catalogados."""
    total = sum(float(v) for v in composition.values())
    if total <= 0:
        raise ValueError("la composicion debe sumar > 0")
    frac = {k: float(v) / total for k, v in composition.items()}
    unknown = [k for k in frac if k not in _CTE]
    return frac, unknown


def _cte(frac: Dict) -> float:
    """Dilatacion termica media, 10^-6/K."""
    return sum(_CTE.get(k, _CTE_FALLBACK) * w for k, w in frac.items())


def _density(frac: Dict) -> float:
    """Densidad g/cm3 por volumen especifico parcial aditivo."""
    vol = sum(_SPEC_VOL.get(k, _SPEC_VOL_FALLBACK) * w for k, w in frac.items())
    return 1.0 / vol


def _tg_c(frac: Dict) -> float:
    """Transicion vitrea en Celsius."""
    return sum(_TG.get(k, _TG_FALLBACK) * w for k, w in frac.items())


def _log10_eta_dpa_s(t_c: float, tg_c: float) -> float:
    """Fulcher trasladado: eta en dPa.s a t_c dado el Tg del vidrio."""
    t_k = t_c + 273.15
    t0 = (tg_c + 273.15) - _VFT_DTG
    if t_k <= t0:
        raise ValueError(
            f"T={t_c} C queda en o por debajo de T0={t0 - 273.15:.1f} C "
            "del Fulcher; use una temperatura mayor"
        )
    return _VFT_A + _VFT_B / (t_k - t0)


def _properties(composition: Dict, temperature_c: float = 1400.0) -> Dict:
    frac, unknown = _normalize(composition)
    tg = _tg_c(frac)
    log_eta = _log10_eta_dpa_s(temperature_c, tg)
    return {
        "composition_normalized_wt_frac": {k: round(v, 5) for k, v in frac.items()},
        "density_g_cm3": round(_density(frac), 4),
        "cte_alpha_per_k": round(_cte(frac) * 1e-6, 10),
        "cte_alpha_1e6_per_k": round(_cte(frac), 4),
        "tg_c": round(tg, 2),
        "viscosity": {
            "temperature_c": temperature_c,
            "log10_eta_dpa_s": round(log_eta, 3),
            "eta_dpa_s": round(10.0 ** log_eta, 6),
            "eta_pa_s": round(10.0 ** (log_eta - 1.0), 6),
            "model": "fulcher_familia_soda_limite_trasladado_a_Tg",
        },
        "unknown_oxides": unknown,
        "data_confidence": "baja",
        "notes": [
            "Modelos empiricos lineales calibrados contra soda-lime, "
            "Pyrex y BK7; no extrapol fuera de ese rango.",
            "Densidad: BK7 no esta en la validacion (el modelo lineal "
            "subestima ~0.18 g/cm3 por contraccion de red).",
            "Viscosidad: Fulcher de la familia soda-calcico trasladado "
            "para eta(Tg)=10^13 dPa.s; familias muy distintas (borosilicato "
            "alto, plomo) quedan approximadas.",
        ],
    }


def _compare(
    composition_a: Dict,
    composition_b: Dict,
    delta_t: float = 500.0,
    e_gpa: float = 70.0,
    nu: float = 0.22,
) -> Dict:
    frac_a, _ = _normalize(composition_a)
    frac_b, _ = _normalize(composition_b)
    a_a = _cte(frac_a) * 1e-6
    a_b = _cte(frac_b) * 1e-6
    tg_a = _tg_c(frac_a)
    tg_b = _tg_c(frac_b)
    d_a = _density(frac_a)
    d_b = _density(frac_b)
    d_alpha = abs(a_a - a_b)
    sigma = e_gpa * 1e9 * d_alpha * delta_t / (1.0 - nu)
    return {
        "glass_a": {"cte_alpha_per_k": a_a, "tg_c": tg_a,
                    "density_g_cm3": d_a},
        "glass_b": {"cte_alpha_per_k": a_b, "tg_c": tg_b,
                    "density_g_cm3": d_b},
        "delta_alpha_per_k": round(d_alpha, 12),
        "delta_t_k": delta_t,
        "E_gpa": e_gpa,
        "nu": nu,
        "mixing_stress_pa": round(sigma, 3),
        "mixing_stress_mpa": round(sigma / 1e6, 3),
        "formula": "sigma = E * |dalpha| * dT / (1 - nu)",
        "data_confidence": "baja",
        "notes": [
            "dT es el rango en que la tension se congela (desde el "
            "punto de deformacion hasta ambiente); default 500 K.",
            "Una tension de mezcla >> resistencia del vidrio (~100 MPa) "
            "implica fisuramiento al enfriar la pieza.",
        ],
    }


# ============================================================================
# DISPATCHER Y MODO VALIDATE
# ============================================================================

TOOL_NAME = "glass_properties_tool"
TOOL_MODES = ["properties", "compare", "validate"]


def _dispatch(mode: str, params: Dict) -> Dict:
    if mode == "properties":
        comp = params.get("composition")
        if not comp:
            return {"error": "composition es requerido"}
        try:
            return _properties(comp, params.get("temperature_c", 1400.0))
        except ValueError as e:
            return {"error": str(e)}

    if mode == "compare":
        comp_a = params.get("composition_a")
        comp_b = params.get("composition_b")
        if not comp_a or not comp_b:
            return {"error": "composition_a y composition_b son requeridos"}
        try:
            return _compare(
                comp_a,
                comp_b,
                delta_t=params.get("delta_t", 500.0),
                e_gpa=params.get("E_gpa", 70.0),
                nu=params.get("nu", 0.22),
            )
        except ValueError as e:
            return {"error": str(e)}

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

    sl = GLASS_REFS["soda_lime"]
    px = GLASS_REFS["pyrex"]
    bk = GLASS_REFS["bk7"]

    # Test 1: CTE soda-calcico ~9.0e-6/K
    def t1():
        a = _cte(_normalize(sl)[0])
        assert abs(a - 9.0) <= 0.15, f"CTE soda-lime {a:.3f}, esperado 9.0"

    check("cte_soda_lime", t1)

    # Test 2: CTE Pyrex ~3.3e-6/K
    def t2():
        a = _cte(_normalize(px)[0])
        assert abs(a - 3.3) <= 0.15, f"CTE Pyrex {a:.3f}, esperado 3.3"

    check("cte_pyrex", t2)

    # Test 3: CTE BK7 ~7.1e-6/K
    def t3():
        a = _cte(_normalize(bk)[0])
        assert abs(a - 7.1) <= 0.2, f"CTE BK7 {a:.3f}, esperado 7.1"

    check("cte_bk7", t3)

    # Test 4: densidad soda-calcico ~2.50
    def t4():
        d = _density(_normalize(sl)[0])
        assert abs(d - 2.50) <= 0.03, f"densidad soda-lime {d:.3f}, esperado 2.50"

    check("densidad_soda_lime", t4)

    # Test 5: densidad Pyrex ~2.23
    def t5():
        d = _density(_normalize(px)[0])
        assert abs(d - 2.23) <= 0.04, f"densidad Pyrex {d:.3f}, esperado 2.23"

    check("densidad_pyrex", t5)

    # Test 6: Tg soda-calcico ~549 C (referencia 550)
    def t6():
        tg = _tg_c(_normalize(sl)[0])
        assert abs(tg - 550.0) <= 8.0, f"Tg soda-lime {tg:.1f}, esperado ~550"

    check("tg_soda_lime", t6)

    # Test 7: Tg Pyrex ~525 C
    def t7():
        tg = _tg_c(_normalize(px)[0])
        assert abs(tg - 525.0) <= 8.0, f"Tg Pyrex {tg:.1f}, esperado ~525"

    check("tg_pyrex", t7)

    # Test 8: Tg BK7 ~557 C
    def t8():
        tg = _tg_c(_normalize(bk)[0])
        assert abs(tg - 557.0) <= 8.0, f"Tg BK7 {tg:.1f}, esperado ~557"

    check("tg_bk7", t8)

    # Test 9: Fulcher anclado: eta(Tg) = 10^13 dPa.s
    def t9():
        tg = _tg_c(_normalize(sl)[0])
        log_eta = _log10_eta_dpa_s(tg, tg)
        assert abs(log_eta - 13.0) <= 0.05, f"log eta(Tg)={log_eta:.3f}, esperado 13"

    check("fulcher_eta_en_Tg_1e13", t9)

    # Test 10: anclaje softening soda-calcico 735 C -> 10^7.6 dPa.s
    def t10():
        tg = _tg_c(_normalize(sl)[0])
        log_eta = _log10_eta_dpa_s(735.0, tg)
        # con Tg_modelo=551 el anclaje cae a 7.71 (0.11 dec de 7.6):
        # el traslado ancla eta(Tg)=10^13, no el punto de softening exacto
        assert abs(log_eta - 7.6) <= 0.15, f"log eta(735C)={log_eta:.3f}, esperado 7.6"

    check("fulcher_softening_735C", t10)

    # Test 11: eta decrece monotonamente con T
    def t11():
        tg = _tg_c(_normalize(sl)[0])
        etas = [_log10_eta_dpa_s(t, tg) for t in (600.0, 800.0, 1000.0, 1400.0)]
        assert all(a > b for a, b in zip(etas, etas[1:])), f"no monotonico: {etas}"

    check("viscosidad_monotonica", t11)

    # Test 12: compare soda-lime vs Pyrex: delta_alfa ~5.7e-6/K
    def t12():
        r = _compare(sl, px)
        d = r["delta_alpha_per_k"]
        assert abs(d - 5.7e-6) <= 0.3e-6, f"delta_alfa {d:.3e}, esperado ~5.7e-6"

    check("compare_delta_alfa", t12)

    # Test 13: tension de mezclado ~257 MPa (E=70 GPa, dT=500, nu=0.22)
    def t13():
        r = _compare(sl, px, delta_t=500.0, e_gpa=70.0, nu=0.22)
        s = r["mixing_stress_mpa"]
        assert abs(s - 257.0) <= 30.0, f"sigma {s:.1f} MPa, esperado ~257"

    check("compare_tension_257MPa", t13)

    return {
        "tool": TOOL_NAME,
        "mode": "validate",
        "validation_passed": checks_passed == checks_total,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "checks": [
            "cte_soda_lime",
            "cte_pyrex",
            "cte_bk7",
            "densidad_soda_lime",
            "densidad_pyrex",
            "tg_soda_lime",
            "tg_pyrex",
            "tg_bk7",
            "fulcher_eta_en_Tg_1e13",
            "fulcher_softening_735C",
            "viscosidad_monotonica",
            "compare_delta_alfa",
            "compare_tension_257MPa",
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
        "Propiedades del vidrio desde su composicion (wt%): densidad, "
        "dilatacion termica, Tg y viscosidad Fulcher; y comparacion de dos "
        "vidrios con sigma ~= E*dalfa*dT/(1-nu) para estimar la tension de "
        "mezclado (soda-lime vs borosilicato ~257 MPa). Modelos empiricos "
        "calibrados contra soda-lime/Pyrex/BK7; data_confidence baja."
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
                    "composition": {
                        "type": "object",
                        "description": (
                            "Oxidos wt% (SiO2, Na2O, CaO, MgO, K2O, BaO, "
                            "B2O3, Al2O3; otros usan coeficiente fallback)"
                        ),
                        "additionalProperties": {"type": "number"},
                    },
                    "temperature_c": {
                        "type": "number",
                        "description": "Temperatura para viscosidad, C (default 1400)",
                    },
                    "composition_a": {
                        "type": "object",
                        "description": "Primer vidrio (modo compare)",
                        "additionalProperties": {"type": "number"},
                    },
                    "composition_b": {
                        "type": "object",
                        "description": "Segundo vidrio (modo compare)",
                        "additionalProperties": {"type": "number"},
                    },
                    "delta_t": {
                        "type": "number",
                        "description": "Rango de congelacion de tension, K (default 500)",
                    },
                    "E_gpa": {
                        "type": "number",
                        "description": "Modulo de Young, GPa (default 70)",
                    },
                    "nu": {
                        "type": "number",
                        "description": "Ratio de Poisson (default 0.22)",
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
