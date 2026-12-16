"""
glass_wash_tool.py

Lavado y neutralizacion del casco de vidrio: dosis de acido para
neutralizar la contaminacion alcalina (NaOH residual de etiquetas,
contenido y tratamiento), pH final del bano y sal generada.

Quimica (data_confidence: alta para la estequiometria; el pH real
depende de buffers y otras impurezas):

    NaOH + HCl -> NaCl + H2O        (1:1 molar)

    n_NaOH [mol] = naoh_g_per_kg * cullet_kg / 40.00
    n_HCl_dosis  = n_NaOH * excess_factor
    V_HCl [L]    = n_HCl_dosis / hcl_concentration_mol_l
    m_NaCl [g]   = n_NaOH * 58.44

    pH del bano (volumen total = agua + acido anadido):
        excess_factor = 1  -> pH = 7.0 (neutralizacion exacta)
        exceso de acido    -> [H+]  = n_HCl_exceso / V_total ; pH = -log10
        defecto de acido   -> [OH-] = n_NaOH_restante / V_total
                              pH = 14 + log10([OH-])

Modos:
  - neutralization: dosis de HCl, pH final, NaCl generado
  - validate      : self-tests
"""

import math
from typing import Dict

M_NAOH = 40.00   # g/mol
M_HCL = 36.46    # g/mol
M_NACL = 58.44   # g/mol


def _calc_neutralization(params: Dict) -> Dict:
    cullet_kg = float(params.get("cullet_kg", 1000.0))
    naoh_g_kg = float(params.get("naoh_g_per_kg", 2.0))
    conc = float(params.get("hcl_concentration_mol_l", 1.0))
    excess = float(params.get("excess_factor", 1.05))
    water_l = params.get("water_volume_l")
    water_l = float(water_l) if water_l is not None else 2.0 * cullet_kg

    if cullet_kg < 0:
        return {"error": "cullet_kg no puede ser negativo"}
    if naoh_g_kg < 0:
        return {"error": "naoh_g_per_kg no puede ser negativo"}
    if conc <= 0:
        return {"error": "hcl_concentration_mol_l debe ser > 0"}
    if excess <= 0:
        return {"error": "excess_factor debe ser > 0"}
    if water_l <= 0:
        return {"error": "water_volume_l debe ser > 0"}

    n_naoh = naoh_g_kg * cullet_kg / M_NAOH
    n_hcl_dose = n_naoh * excess
    v_hcl_l = n_hcl_dose / conc
    m_nacl_g = n_naoh * M_NACL
    m_hcl_g = n_hcl_dose * M_HCL

    v_total = water_l + v_hcl_l
    n_excess_hcl = n_hcl_dose - n_naoh  # >0 acido, <0 base sobrante

    ph = 7.0
    regime = "neutro"
    if n_naoh > 0:
        if abs(n_excess_hcl) < 1e-12:
            ph, regime = 7.0, "neutralizacion exacta"
        elif n_excess_hcl > 0:
            h_plus = n_excess_hcl / v_total
            ph = -math.log10(h_plus)
            regime = "acido (exceso de HCl)"
        else:
            oh_minus = -n_excess_hcl / v_total
            ph = 14.0 + math.log10(oh_minus)
            regime = "alcalino (NaOH sin neutralizar)"
    ph = max(0.0, min(14.0, ph))

    return {
        "mode": "neutralization",
        "cullet_kg": cullet_kg,
        "naoh_g_per_kg": naoh_g_kg,
        "naoh_total_g": round(n_naoh * M_NAOH, 3),
        "n_naoh_mol": round(n_naoh, 4),
        "hcl_concentration_mol_l": conc,
        "excess_factor": excess,
        "n_hcl_dose_mol": round(n_hcl_dose, 4),
        "hcl_volume_l": round(v_hcl_l, 4),
        "hcl_mass_g": round(m_hcl_g, 3),
        "nacl_mass_g": round(m_nacl_g, 3),
        "water_volume_l": water_l,
        "bath_volume_l": round(v_total, 3),
        "final_ph": round(ph, 3),
        "regime": regime,
        "data_confidence": "alta_estequiometria",
        "notes": [
            "Estequiometria 1:1 NaOH:HCl; el NaCl queda disuelto en el "
            "bano y debe considerarse en la purga.",
            "El pH calculado asume disociacion completa y ausencia de "
            "buffers; carbonatos y silicatos reales amortiguan el bano.",
            "Volumen de agua default = 2 L/kg de casco (razon de lavado "
            "tipica); ajustar con el caudal real.",
        ],
    }


# ============================================================================
# DISPATCHER Y MODO VALIDATE
# ============================================================================

TOOL_NAME = "glass_wash_tool"
TOOL_MODES = ["neutralization", "validate"]


def _dispatch(mode: str, params: Dict) -> Dict:
    if mode == "neutralization":
        return _calc_neutralization(params or {})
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

    base = {"cullet_kg": 1000.0, "naoh_g_per_kg": 2.0,
            "hcl_concentration_mol_l": 1.0}

    # Test 1: dosis estequiometrica -- 1 t, 2 g/kg -> 50 mol NaOH
    def t1():
        r = _calc_neutralization(dict(base, excess_factor=1.0))
        assert abs(r["n_naoh_mol"] - 50.0) < 0.01, r["n_naoh_mol"]
        assert abs(r["hcl_volume_l"] - 50.0) < 0.1, r["hcl_volume_l"]
        # con exceso 1.05 -> 52.5 L
        r2 = _calc_neutralization(dict(base, excess_factor=1.05))
        assert abs(r2["hcl_volume_l"] - 52.5) < 0.1, r2["hcl_volume_l"]

    check("dosis_estequiometrica_HCl", t1)

    # Test 2: masa de NaCl = 50 mol * 58.44
    def t2():
        r = _calc_neutralization(dict(base))
        assert abs(r["nacl_mass_g"] - 50.0 * 58.44) < 1.0, r["nacl_mass_g"]

    check("masa_NaCl", t2)

    # Test 3: neutralizacion exacta -> pH 7
    def t3():
        r = _calc_neutralization(dict(base, excess_factor=1.0))
        assert r["final_ph"] == 7.0, r["final_ph"]
        assert "exacta" in r["regime"]

    check("pH_7_neutralizacion_exacta", t3)

    # Test 4: exceso 1.05 -> bano acido, pH ~2.9
    def t4():
        r = _calc_neutralization(dict(base, excess_factor=1.05))
        assert r["final_ph"] < 7.0, r["final_ph"]
        assert 2.0 <= r["final_ph"] <= 4.0, (
            f"pH={r['final_ph']}, esperado ~2.9"
        )

    check("pH_acido_con_exceso", t4)

    # Test 5: defecto 0.5 -> bano alcalino, pH ~12
    def t5():
        r = _calc_neutralization(dict(base, excess_factor=0.5))
        assert r["final_ph"] > 11.0, r["final_ph"]
        assert "alcalino" in r["regime"]

    check("pH_alcalino_con_defecto", t5)

    # Test 6: mas contaminacion -> mas acido
    def t6():
        a = _calc_neutralization(dict(base, naoh_g_per_kg=1.0))
        b = _calc_neutralization(dict(base, naoh_g_per_kg=4.0))
        assert b["hcl_volume_l"] > a["hcl_volume_l"]

    check("monotonia_contaminacion_acido", t6)

    # Test 7: sin contaminacion -> sin acido, pH 7, sin sal
    def t7():
        r = _calc_neutralization(dict(base, naoh_g_per_kg=0.0))
        assert r["hcl_volume_l"] == 0.0
        assert r["nacl_mass_g"] == 0.0
        assert r["final_ph"] == 7.0

    check("sin_contaminacion_neutro", t7)

    # Test 8: consistencia masa HCl = mol * M
    def t8():
        r = _calc_neutralization(dict(base, excess_factor=1.05))
        assert abs(r["hcl_mass_g"] - r["n_hcl_dose_mol"] * 36.46) < 0.5, (
            "masa HCl inconsistente con los moles"
        )

    check("consistencia_masa_HCl", t8)

    # Test 9: guardas
    def t9():
        assert "error" in _calc_neutralization({"cullet_kg": -1.0})
        assert "error" in _calc_neutralization(
            {"hcl_concentration_mol_l": 0.0}
        )
        assert "error" in _calc_neutralization({"excess_factor": 0.0})
        assert "error" in _calc_neutralization({"water_volume_l": 0.0})

    check("guardas_entrada", t9)

    return {
        "tool": TOOL_NAME,
        "mode": "validate",
        "validation_passed": checks_passed == checks_total,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "checks": [
            "dosis_estequiometrica_HCl",
            "masa_NaCl",
            "pH_7_neutralizacion_exacta",
            "pH_acido_con_exceso",
            "pH_alcalino_con_defecto",
            "monotonia_contaminacion_acido",
            "sin_contaminacion_neutro",
            "consistencia_masa_HCl",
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
        "Lavado del casco de vidrio: dosis de HCl para neutralizar la "
        "contaminacion alcalina (NaOH + HCl -> NaCl + H2O), pH final del "
        "bano (exceso/defecto de acido sobre el volumen total) y NaCl "
        "generado. Estequiometria exacta; el pH real depende de buffers."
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
                    "cullet_kg": {"type": "number", "description": "Casco a lavar, kg (default 1000)"},
                    "naoh_g_per_kg": {"type": "number", "description": "Contaminacion NaOH, g/kg de casco (default 2.0)"},
                    "hcl_concentration_mol_l": {"type": "number", "description": "Concentracion del acido, mol/L (default 1.0)"},
                    "excess_factor": {"type": "number", "description": "Factor de exceso de acido (default 1.05; 1.0 = exacto)"},
                    "water_volume_l": {"type": "number", "description": "Agua de lavado, L (default 2 L/kg)"},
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
