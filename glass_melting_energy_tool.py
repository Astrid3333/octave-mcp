"""
glass_melting_energy_tool.py

Balance energetico y de CO2 del horno de fusion de vidrio: calor de
descomposicion de los carbonatos de la carga, calentamiento de la carga
hasta la temperatura de fusion, perdidas del horno, y consumo de
combustible (enlace con heating_value_tool para el CV del combustible).

Modelo (ingenieria, por tonelada de vidrio):
    Q_descomposicion = suma(n_i * dH_i)   [MJ]
        Na2CO3 -> Na2O + CO2 : dH = +321.1 kJ/mol
            (de Hf: Na2CO3 -1130.7, Na2O -416.1, CO2 -393.5 kJ/mol)
        CaCO3  -> CaO  + CO2 : dH = +178.0 kJ/mol
        dolomita: se aproxima por 178 kJ por mol de CO2 (el paso MgCO3
            real ~101 kJ/mol; error tipico < 10% en el total)
    Q_calentamiento = m_carga * cp * (T_fusion - T_amb)
        cp default 1.0 kJ/kg/K (carga de vidrio, orden de magnitud)
    Q_util = Q_descomposicion + Q_calentamiento
    Q_entrada = Q_util / (1 - perdida_fraccion)   [default perdida 0.40]
    Combustible: m_fuel = Q_entrada_MJ / CV_MJ_kg  (para el CV use
        heating_value_tool; aca se pasa hv_mj_kg directamente)
    CO2_combustion = m_fuel * intensidad (default 3.0 kg CO2/kg fuel)

El calcin (calcine_fraction de glass_batch_tool) viene ya descarbonatado:
su fraccion no genera CO2 de proceso ni calor de descomposicion, asi que
subir calcin baja energia y CO2 en paralelo.

Modos:
  - energy : balance completo para una receta
  - validate: self-tests

Referencia tipica: horno de vidrio sosa-calcico ~4-6 GJ/t; la receta
default da ~5.1 GJ/t con perdidas 40%.

data_confidence: media -- estequiometria exacta en descomposicion;
perdidas y cp son parametros de ingenieria.
"""

from typing import Dict, Optional

from glass_batch_tool import _calc_batch

# Entalpias de descomposicion (kJ/mol de carbonato / por mol de CO2)
DH_NA2CO3 = 321.1  # kJ/mol Na2CO3 (1 mol CO2)
DH_CACO3 = 178.0   # kJ/mol CaCO3  (1 mol CO2)
DH_DOLO_PER_CO2 = 178.0  # approx: 178 kJ por mol CO2 de dolomita

M_CO2 = 44.009  # g/mol


def _calc_energy(
    composition: Optional[Dict] = None,
    glass_kg: float = 1000.0,
    purities: Optional[Dict] = None,
    sulfate_pct: float = 0.5,
    calcine_fraction: float = 0.0,
    melt_temp_c: float = 1500.0,
    ambient_c: float = 20.0,
    cp_kj_kg_k: float = 1.0,
    loss_fraction: float = 0.40,
    hv_mj_kg: Optional[float] = None,
    fuel_co2_kg_per_kg: float = 3.0,
) -> Dict:
    if not 0.0 <= loss_fraction < 1.0:
        return {"error": f"loss_fraction debe estar en [0, 1), dio {loss_fraction}"}
    if melt_temp_c <= ambient_c:
        return {"error": "melt_temp_c debe ser mayor que ambient_c"}
    if cp_kj_kg_k <= 0:
        return {"error": "cp_kj_kg_k debe ser > 0"}
    if hv_mj_kg is not None and hv_mj_kg <= 0:
        return {"error": "hv_mj_kg debe ser > 0"}

    batch = _calc_batch(
        composition=composition,
        glass_kg=glass_kg,
        purities=purities,
        sulfate_pct=sulfate_pct,
        calcine_fraction=calcine_fraction,
    )
    if "error" in batch:
        return batch

    # --- Q descomposicion desde el CO2 por fuente (1 mol CO2 por carbonato)
    gases = batch["gases_kg"]
    kmol_na = gases["co2_na2co3_kg"] / M_CO2
    kmol_ca = gases["co2_caco3_kg"] / M_CO2
    kmol_dolo = gases["co2_dolomite_kg"] / M_CO2
    q_na = kmol_na * DH_NA2CO3
    q_ca = kmol_ca * DH_CACO3
    q_dolo = kmol_dolo * DH_DOLO_PER_CO2
    q_decomp = q_na + q_ca + q_dolo  # MJ por batch

    # --- Q calentamiento de la carga (entra fria, sale todo caliente;
    #     los gases calientes quedan en las perdidas)
    raw_in = batch["mass_balance"]["raw_in_kg"]
    q_load = raw_in * cp_kj_kg_k * (melt_temp_c - ambient_c) / 1000.0  # MJ

    q_useful = q_decomp + q_load
    q_input = q_useful / (1.0 - loss_fraction)

    scale = 1000.0 / glass_kg  # -> por tonelada de vidrio
    result = {
        "mode": "energy",
        "glass_kg": glass_kg,
        "calcine_fraction": calcine_fraction,
        "melt_temp_c": melt_temp_c,
        "ambient_c": ambient_c,
        "loss_fraction": loss_fraction,
        "per_tonne": {
            "q_decomp_mj": round(q_decomp * scale, 1),
            "q_decomp_na2co3_mj": round(q_na * scale, 1),
            "q_decomp_caco3_mj": round(q_ca * scale, 1),
            "q_decomp_dolomite_mj": round(q_dolo * scale, 1),
            "q_load_mj": round(q_load * scale, 1),
            "q_useful_mj": round(q_useful * scale, 1),
            "q_input_mj": round(q_input * scale, 1),
            "q_input_gj": round(q_input * scale / 1000.0, 3),
        },
        "co2_process_kg_per_t": gases["co2_per_t_glass_kg"],
        "batch_raw_in_kg_per_t": round(raw_in * scale, 1),
        "data_confidence": "media",
        "notes": [
            "Q_descomposicion estequiometrico; dolomita approximada a "
            "178 kJ/mol CO2 (paso MgCO3 real ~101 kJ/mol).",
            "Q_calentamiento usa cp parametrico (default 1.0 kJ/kg/K); "
            "no incluye calor sensible de los gases calientes (queda en "
            "perdidas).",
            "El vidrio amorfo no tiene calor latente de fusion.",
            "Para el CV del combustible use heating_value_tool; aca solo "
            "se divide Q_entrada entre hv_mj_kg.",
        ],
    }

    if hv_mj_kg is not None:
        fuel_kg = q_input * scale / hv_mj_kg
        result["fuel"] = {
            "hv_mj_kg": hv_mj_kg,
            "fuel_kg_per_t": round(fuel_kg, 2),
            "fuel_co2_kg_per_t": round(fuel_kg * fuel_co2_kg_per_kg, 2),
            "total_co2_kg_per_t": round(
                fuel_kg * fuel_co2_kg_per_kg + gases["co2_per_t_glass_kg"], 2
            ),
            "note": (
                "intensidad de combustion default 3.0 kg CO2/kg; "
                "ajustela al combustible real (GN ~2.75, diesel ~3.17)"
            ),
        }

    return result


# ============================================================================
# DISPATCHER Y MODO VALIDATE
# ============================================================================

TOOL_NAME = "glass_melting_energy_tool"
TOOL_MODES = ["energy", "validate"]


def _dispatch(mode: str, params: Dict) -> Dict:
    if mode == "energy":
        return _calc_energy(
            composition=params.get("composition"),
            glass_kg=params.get("glass_kg", 1000.0),
            purities=params.get("purities"),
            sulfate_pct=params.get("sulfate_pct", 0.5),
            calcine_fraction=params.get("calcine_fraction", 0.0),
            melt_temp_c=params.get("melt_temp_c", 1500.0),
            ambient_c=params.get("ambient_c", 20.0),
            cp_kj_kg_k=params.get("cp_kj_kg_k", 1.0),
            loss_fraction=params.get("loss_fraction", 0.40),
            hv_mj_kg=params.get("hv_mj_kg"),
            fuel_co2_kg_per_kg=params.get("fuel_co2_kg_per_kg", 3.0),
        )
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

    # Test 1: Q_descomposicion receta default ~1208 MJ/t (Na 714 + Ca 141 + dolo 353)
    def t1():
        r = _calc_energy()
        assert "error" not in r, r.get("error")
        q = r["per_tonne"]["q_decomp_mj"]
        assert 1148.0 <= q <= 1268.0, f"Q_decomp {q} MJ/t, esperado ~1208 +/-5%"

    check("q_descomposicion_default", t1)

    # Test 2: Q_calentamiento ~1839 MJ/t (1242.8 kg * 1.0 * 1480 K)
    def t2():
        r = _calc_energy()
        q = r["per_tonne"]["q_load_mj"]
        assert 1747.0 <= q <= 1931.0, f"Q_load {q} MJ/t, esperado ~1839 +/-5%"

    check("q_calentamiento_default", t2)

    # Test 3: total en rango industrial 2-8 GJ/t
    def t3():
        r = _calc_energy()
        gj = r["per_tonne"]["q_input_gj"]
        assert 2.0 <= gj <= 8.0, f"Q_input {gj} GJ/t fuera de rango 2-8"

    check("total_rango_industrial", t3)

    # Test 4: 50% calcin baja Q_descomposicion a la mitad
    def t4():
        base = _calc_energy(calcine_fraction=0.0)
        half = _calc_energy(calcine_fraction=0.5)
        ratio = half["per_tonne"]["q_decomp_mj"] / base["per_tonne"]["q_decomp_mj"]
        assert abs(ratio - 0.5) <= 0.01, f"ratio Q_decomp con f=0.5: {ratio:.4f}"

    check("calcina_50pct_baja_Q_decomp_a_la_mitad", t4)

    # Test 5: mas calcin -> menor Q_total (monotonia)
    def t5():
        qs = [
            _calc_energy(calcine_fraction=f)["per_tonne"]["q_input_mj"]
            for f in (0.0, 0.3, 0.6, 0.9)
        ]
        assert all(a > b for a, b in zip(qs, qs[1:])), f"no monotonico: {qs}"

    check("Q_total_monotonico_en_calcin", t5)

    # Test 6: combustible = Q/CV (HV 50 MJ/kg -> ~101.6 kg/t)
    def t6():
        r = _calc_energy(hv_mj_kg=50.0)
        fuel = r["fuel"]["fuel_kg_per_t"]
        q_mj = r["per_tonne"]["q_input_mj"]
        assert abs(fuel - q_mj / 50.0) < 0.5, f"fuel {fuel} != Q/50 = {q_mj / 50.0}"

    check("combustible_Q_sobre_CV", t6)

    # Test 7: CO2 de proceso coincide con glass_batch_tool (cross-check)
    def t7():
        from glass_batch_tool import _calc_batch

        r_e = _calc_energy()
        r_b = _calc_batch()
        assert "error" not in r_b, r_b.get("error")
        a = r_e["co2_process_kg_per_t"]
        b = r_b["gases_kg"]["co2_per_t_glass_kg"]
        assert abs(a - b) < 0.05, f"CO2 energy {a} != batch {b}"

    check("co2_consistente_con_glass_batch", t7)

    # Test 8: guardas de entrada
    def t8():
        assert "error" in _calc_energy(loss_fraction=1.0)
        assert "error" in _calc_energy(melt_temp_c=10.0, ambient_c=20.0)
        assert "error" in _calc_energy(hv_mj_kg=-1.0)

    check("guardas_entrada", t8)

    return {
        "tool": TOOL_NAME,
        "mode": "validate",
        "validation_passed": checks_passed == checks_total,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "checks": [
            "q_descomposicion_default",
            "q_calentamiento_default",
            "total_rango_industrial",
            "calcina_50pct_baja_Q_decomp_a_la_mitad",
            "Q_total_monotonico_en_calcin",
            "combustible_Q_sobre_CV",
            "co2_consistente_con_glass_batch",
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
        "Balance del horno de fusion: calor de descomposicion de "
        "carbonatos (Na2CO3 321, CaCO3 178 kJ/mol), calentamiento de la "
        "carga hasta ~1500 C y perdidas -> GJ por tonelada; calcula cuanto "
        "baja la energia y el CO2 al subir el porcentaje de calcin, y el "
        "combustible via hv_mj_kg (para el CV use heating_value_tool)."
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
                        "description": "Oxidos wt% (default 72/14/10/4)",
                        "additionalProperties": {"type": "number"},
                    },
                    "glass_kg": {"type": "number", "description": "Masa de vidrio, kg (default 1000)"},
                    "purities": {
                        "type": "object",
                        "description": "Purezas de material (ver glass_batch_tool)",
                        "additionalProperties": {"type": "number"},
                    },
                    "sulfate_pct": {"type": "number", "description": "Na2SO4 % (default 0.5)"},
                    "calcine_fraction": {"type": "number", "description": "Fraccion 0..1 de calcin (default 0)"},
                    "melt_temp_c": {"type": "number", "description": "Temperatura de fusion, C (default 1500)"},
                    "ambient_c": {"type": "number", "description": "Temperatura ambiente, C (default 20)"},
                    "cp_kj_kg_k": {"type": "number", "description": "Calor especifico de la carga, kJ/kg/K (default 1.0)"},
                    "loss_fraction": {"type": "number", "description": "Fraccion de perdidas del horno 0..1 (default 0.40)"},
                    "hv_mj_kg": {"type": "number", "description": "Calor de combustion del combustible, MJ/kg (opcional; use heating_value_tool)"},
                    "fuel_co2_kg_per_kg": {"type": "number", "description": "Intensidad CO2 del combustible, kg/kg (default 3.0)"},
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
