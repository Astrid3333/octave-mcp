"""
glass_color_redox_tool.py

Color y redox del vidrio: relacion Fe2+/Fe3+, transmision por
Beer-Lambert con bandas de absorcion empiricas, y efecto de
decolorantes (cerio, selenio, cobalto).

Modelo (data_confidence: baja -- datos de absorcion empiricos y
variables entre hornos, lotes y matrices de vidrio):

    c_total_Fe [mol/L] = ppm(Fe2O3) * rho * 1e-3 / M(Fe2O3) * 2
        (rho en g/cm3; factor 2: mol Fe por mol Fe2O3)
    c_Fe2 = f2 * c_total ; c_Fe3 = (1 - f2) * c_total
        f2 = fe2_fraction (molar del Fe total; default 0.4)
    alpha(lambda) = sum_i A_i * c_i * gauss(lambda; mu_i, sigma_i)
        [L/(mol*cm)] * [mol/L] = [1/cm]
    T(lambda) = exp(-alpha * espesor_cm)

Bandas (A en L/mol/cm, mu nm, sigma nm):
    Fe2+ : A 178, mu 1050, sigma 300  (rojo/IR: el vidrio verde)
    Fe3+ : A 332, mu 290,  sigma 70   (UV: cola amarilla)
    Ce   : A  60, mu 330,  sigma 90   (UV; ademas oxida Fe2+ -> Fe3+:
           f2_eff = f2 / (1 + ppm_Ce/200))
    Se   : A 900, mu 480,  sigma 80   (absorbe azul-verde: rosa)
    Co   : A 5000, mu 570, sigma 80   (absorbe amarillo: azul)

Calibracion interna: con 1000 ppm Fe2O3, f2=0.4 y 0.4 cm de espesor,
T(550) cae en 0.5-0.95 (verde contenedor tipico); con 20 ppm Co,
T(570) < 0.5 (azul cobalto fuerte).

Modos:
  - transmission: T en un lambda + proxy RGB (450/550/650) y desglose
  - validate     : self-tests

data_confidence: baja -- use para ordenes de magnitud y tendencias,
no para especificaciones de color.
"""

import math
from typing import Dict

# M (g/mol)
M_FE2O3 = 159.69
M_CE = 140.12
M_SE = 78.97
M_CO = 58.93

# Bandas: especie -> (A L/mol/cm, mu nm, sigma nm)
_BANDS = {
    "fe2": (178.0, 1050.0, 300.0),
    "fe3": (332.0, 290.0, 70.0),
    "ce": (60.0, 330.0, 90.0),
    "se": (900.0, 480.0, 80.0),
    "co": (5000.0, 570.0, 80.0),
}

RGB_NM = (450.0, 550.0, 650.0)


def _gauss(lam: float, mu: float, sigma: float) -> float:
    return math.exp(-(((lam - mu) / sigma) ** 2))


def _species_concentrations(params: Dict) -> Dict:
    """Concentraciones molares [mol/L] de cada especie absorbedora."""
    rho = float(params.get("glass_density_g_cm3", 2.5))
    fe_ppm = float(params.get("fe_total_ppm", 1000.0))
    f2 = float(params.get("fe2_fraction", 0.4))
    ce_ppm = float(params.get("ce_ppm", 0.0))
    se_ppm = float(params.get("se_ppm", 0.0))
    co_ppm = float(params.get("co_ppm", 0.0))

    if not 0.0 <= f2 <= 1.0:
        raise ValueError(f"fe2_fraction debe estar en [0, 1], dio {f2}")
    for name, val in (("fe_total_ppm", fe_ppm), ("ce_ppm", ce_ppm),
                      ("se_ppm", se_ppm), ("co_ppm", co_ppm)):
        if val < 0:
            raise ValueError(f"{name} no puede ser negativo")

    # g Fe2O3 por litro de vidrio: ppm*1e-6 * rho*1000 g/L
    fe2o3_g_l = fe_ppm * 1e-6 * rho * 1000.0
    c_fe_total = fe2o3_g_l / M_FE2O3 * 2.0  # mol Fe / L

    # El cerio oxida Fe2+ -> Fe3+ (menos Fe2+ con mas Ce)
    f2_eff = f2 / (1.0 + ce_ppm / 200.0)
    f2_eff = min(max(f2_eff, 0.0), 1.0)

    return {
        "fe2": c_fe_total * f2_eff,
        "fe3": c_fe_total * (1.0 - f2_eff),
        "ce": ce_ppm * 1e-6 * rho * 1000.0 / M_CE,
        "se": se_ppm * 1e-6 * rho * 1000.0 / M_SE,
        "co": co_ppm * 1e-6 * rho * 1000.0 / M_CO,
        "_meta": {
            "c_fe_total_mol_l": c_fe_total,
            "fe2_fraction_eff": f2_eff,
            "fe2_fraction_input": f2,
        },
    }


def _alpha_at(lam: float, conc: Dict) -> float:
    """Coeficiente de absorcion [1/cm] en lam (nm)."""
    total = 0.0
    for species, (a, mu, sigma) in _BANDS.items():
        c = conc.get(species, 0.0)
        if c > 0.0:
            total += a * c * _gauss(lam, mu, sigma)
    return total


def _transmission(params: Dict) -> Dict:
    try:
        conc = _species_concentrations(params)
    except ValueError as e:
        return {"error": str(e)}

    thickness = float(params.get("thickness_cm", 0.4))
    if thickness <= 0:
        return {"error": "thickness_cm debe ser > 0"}
    lam = params.get("wavelength_nm")

    def t_at(lam_x: float) -> float:
        return math.exp(-_alpha_at(lam_x, conc) * thickness)

    rgb = {str(int(lam_rgb)): round(t_at(lam_rgb), 5) for lam_rgb in RGB_NM}
    t_vis = sum(t_at(lam_rgb) for lam_rgb in RGB_NM) / 3.0

    # Color proxy: el canal mas transmitido domina
    names = {"450": "azul", "550": "verde", "650": "rojo"}
    dominant = max(rgb, key=lambda k: rgb[k])
    color_hint = names[dominant]
    spread = max(rgb.values()) - min(rgb.values())
    if spread < 0.05:
        color_hint = "neutro/gris"
    else:
        color_hint = f"{color_hint} dominante"

    result = {
        "mode": "transmission",
        "thickness_cm": thickness,
        "fe_total_ppm_fe2o3": params.get("fe_total_ppm", 1000.0),
        "fe2_fraction_eff": conc["_meta"]["fe2_fraction_eff"],
        "c_fe_total_mol_l": round(conc["_meta"]["c_fe_total_mol_l"], 6),
        "rgb_transmission": rgb,
        "t_visible_mean": round(t_vis, 5),
        "color_hint": color_hint,
        "data_confidence": "baja",
        "notes": [
            "Bandas gaussianas empiricas; los coeficientes A cambian "
            "con la matriz del vidrio y el estado de la carga.",
            "t_visible_mean es el promedio de 450/550/650 nm, no un "
            "integral CIE real.",
            "El cerio oxida Fe2+ con f2_eff = f2/(1 + ppm_Ce/200).",
        ],
    }

    if lam is not None:
        lam_f = float(lam)
        alpha = _alpha_at(lam_f, conc)
        result["wavelength_nm"] = lam_f
        result["alpha_per_cm"] = round(alpha, 6)
        # sin redondear: T(2l) == T(l)^2 debe ser exacto en validate
        result["transmission"] = math.exp(-alpha * thickness)
        result["absorption_breakdown_per_cm"] = {
            sp: round(a * conc.get(sp, 0.0) * _gauss(lam_f, mu, sig), 6)
            for sp, (a, mu, sig) in _BANDS.items()
            if conc.get(sp, 0.0) > 0.0
        }

    return result


# ============================================================================
# DISPATCHER Y MODO VALIDATE
# ============================================================================

TOOL_NAME = "glass_color_redox_tool"
TOOL_MODES = ["transmission", "validate"]


def _dispatch(mode: str, params: Dict) -> Dict:
    if mode == "transmission":
        return _transmission(params or {})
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

    clear = {"fe_total_ppm": 0.0}

    # Test 1: sin absorbedores T = 1 en todo el espectro
    def t1():
        r = _transmission(dict(clear, wavelength_nm=550.0))
        assert r["transmission"] == 1.0, f"T={r['transmission']}, esperado 1"
        assert r["t_visible_mean"] == 1.0

    check("sin_absorbedores_T_1", t1)

    # Test 2: T siempre en [0, 1] con entradas extremas
    def t2():
        r = _transmission(
            {"fe_total_ppm": 10000.0, "fe2_fraction": 1.0,
             "thickness_cm": 10.0, "wavelength_nm": 650.0,
             "co_ppm": 100.0}
        )
        assert 0.0 <= r["transmission"] <= 1.0, r["transmission"]

    check("T_en_rango", t2)

    # Test 3: mas hierro -> menos transmision en 550
    def t3():
        a = _transmission({"fe_total_ppm": 500.0, "wavelength_nm": 550.0})
        b = _transmission({"fe_total_ppm": 2000.0, "wavelength_nm": 550.0})
        assert b["transmission"] < a["transmission"], (
            f"T(2000ppm)={b['transmission']} >= T(500ppm)={a['transmission']}"
        )

    check("mas_Fe_menos_T", t3)

    # Test 4: mas Fe2+ absorbe mas rojo (650) -> vidrio mas verde
    def t4():
        red2 = _transmission(
            {"fe2_fraction": 0.7, "wavelength_nm": 650.0}
        )
        red3 = _transmission(
            {"fe2_fraction": 0.2, "wavelength_nm": 650.0}
        )
        assert red2["transmission"] < red3["transmission"], (
            "mas Fe2+ deberia absorber mas rojo"
        )

    check("Fe2_absorbe_rojo", t4)

    # Test 5: el cerio oxida Fe2+ y sube la T en 650 (decolora)
    def t5():
        no_ce = _transmission({"wavelength_nm": 650.0, "ce_ppm": 0.0})
        con_ce = _transmission({"wavelength_nm": 650.0, "ce_ppm": 400.0})
        assert con_ce["transmission"] > no_ce["transmission"], (
            f"Ce no decolora: {con_ce['transmission']} <= "
            f"{no_ce['transmission']}"
        )
        assert con_ce["fe2_fraction_eff"] < no_ce["fe2_fraction_eff"]

    check("cerio_decolora_oxidando_Fe2", t5)

    # Test 6: cobalto -> fuerte absorcion en 570, azul dominante
    def t6():
        r = _transmission({"co_ppm": 20.0, "fe_total_ppm": 0.0})
        t570 = _transmission(
            {"co_ppm": 20.0, "fe_total_ppm": 0.0, "wavelength_nm": 570.0}
        )["transmission"]
        assert t570 < 0.5, f"T(570) con 20 ppm Co = {t570}, esperado < 0.5"
        assert "azul" in r["color_hint"], r["color_hint"]

    check("cobalto_azul", t6)

    # Test 7: selenio -> absorbe azul-verde, rojo transmitido
    def t7():
        r = _transmission({"se_ppm": 50.0, "fe_total_ppm": 0.0})
        assert r["rgb_transmission"]["650"] > r["rgb_transmission"]["450"], (
            "Se deberia transmitir mas rojo que azul (rosa)"
        )
        t480 = _transmission(
            {"se_ppm": 50.0, "fe_total_ppm": 0.0, "wavelength_nm": 480.0}
        )["transmission"]
        assert t480 < 0.75, f"T(480) con 50 ppm Se = {t480}, esperado < 0.75"

    check("selenio_rosa", t7)

    # Test 8: referencia contenedor -- 1000 ppm, f2=0.4, 4 mm -> T550 en rango
    def t8():
        r = _transmission(
            {"fe_total_ppm": 1000.0, "fe2_fraction": 0.4,
             "thickness_cm": 0.4, "wavelength_nm": 550.0}
        )
        t = r["transmission"]
        assert 0.5 <= t <= 0.95, f"T(550)={t:.3f}, esperado 0.5-0.95"

    check("referencia_contenedor_T550", t8)

    # Test 9: Beer-Lambert -- doblar espesor al cuadrado la transmision
    def t9():
        a = _transmission({"thickness_cm": 0.4, "wavelength_nm": 550.0})
        b = _transmission({"thickness_cm": 0.8, "wavelength_nm": 550.0})
        assert abs(b["transmission"] - a["transmission"] ** 2) < 1e-9, (
            "no cumple T(2l) = T(l)^2"
        )

    check("beer_lambert_doble_espesor", t9)

    # Test 10: guardas
    def t10():
        assert "error" in _transmission({"fe2_fraction": 1.5})
        assert "error" in _transmission({"thickness_cm": 0.0})
        assert "error" in _transmission({"fe_total_ppm": -10.0})

    check("guardas_entrada", t10)

    return {
        "tool": TOOL_NAME,
        "mode": "validate",
        "validation_passed": checks_passed == checks_total,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "checks": [
            "sin_absorbedores_T_1",
            "T_en_rango",
            "mas_Fe_menos_T",
            "Fe2_absorbe_rojo",
            "cerio_decolora_oxidando_Fe2",
            "cobalto_azul",
            "selenio_rosa",
            "referencia_contenedor_T550",
            "beer_lambert_doble_espesor",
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
        "Color y redox del vidrio: relacion Fe2+/Fe3+, transmision por "
        "Beer-Lambert con bandas empiricas Fe2+(1050 nm)/Fe3+(290 nm) y "
        "efecto de decolorantes Ce (oxida Fe2+), Se (rosa) y Co (azul). "
        "Devuelve T en un lambda y proxy RGB. data_confidence: baja."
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
                    "fe_total_ppm": {
                        "type": "number",
                        "description": "Hierro total como Fe2O3, wt ppm (default 1000)",
                    },
                    "fe2_fraction": {
                        "type": "number",
                        "description": "Fraccion molar Fe2+ del Fe total, 0..1 (default 0.4)",
                    },
                    "thickness_cm": {"type": "number", "description": "Espesor del vidrio, cm (default 0.4)"},
                    "wavelength_nm": {"type": "number", "description": "Lambda puntual opcional, nm"},
                    "ce_ppm": {"type": "number", "description": "Cerio, ppm (default 0)"},
                    "se_ppm": {"type": "number", "description": "Selenio, ppm (default 0)"},
                    "co_ppm": {"type": "number", "description": "Cobalto, ppm (default 0)"},
                    "glass_density_g_cm3": {"type": "number", "description": "Densidad del vidrio (default 2.5)"},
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
