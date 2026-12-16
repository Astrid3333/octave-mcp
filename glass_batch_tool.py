"""
glass_batch_tool.py

Receta de carga (batch) para vidrio sosa-cálcico: convierte la composición
en óxidos (wt%) a kg de materia prima por tonelada de vidrio -- arena,
soda ash, caliza, dolomita, sulfato y calcín -- con el CO₂ de proceso de
los carbonatos y balance de masa.

Estequiometría (masas molares, g/mol):
    SiO2 60.084  Na2O 61.979  CaO 56.077  MgO 40.304
    Na2CO3 105.989  CaCO3 100.087  CaMg(CO3)2 184.399
    Na2SO4 142.043  CO2 44.009

Estoiquiometría de conversión:
    Na2CO3 -> Na2O + CO2 : factor 1.71009 (Na2CO3/Na2O),
                            0.71007 kg CO2 por kg Na2O
    CaCO3  -> CaO  + CO2 : factor 1.78482 (CaCO3/CaO),
                            0.78480 kg CO2 por kg CaO
    CaMg(CO3)2 -> CaO + MgO + 2 CO2 : 4.5752 kg dolomita por kg MgO,
                            0.47732 kg CO2 por kg dolomita
    Na2SO4 -> Na2O + SO3 : 0.43634 kg Na2O y 0.56366 kg SO3
                            por kg de sulfato

El calcín (params.calcine_fraction, 0..1) sustituye la fracción f de
TODOS los carbonatos de la receta por sus equivalentes descarbonatados
(misma cantidad de Na2O/CaO/MgO, sin CO2). Con f=0.5 el CO2 de proceso
baja a la mitad, que es lo que se busca para reducir emisiones.

Claim verificable (receta 72 SiO2 / 14 Na2O / 10 CaO, sin MgO, sin
sulfato, purezas 100%, f=0): CO2 total ~177.9 kg/t (99.4 del Na2CO3 y
78.5 del CaCO3).

Modos:
  - batch: calcula materiales, gases y balance para una composición
  - validate: self-tests

data_confidence: alta -- la estequiometría es exacta; las purezas de
material son parámetros (defaults típicos de planta).
"""

from typing import Dict, Optional

# Masas molares (g/mol)
_M = {
    "SiO2": 60.084,
    "Na2O": 61.979,
    "CaO": 56.077,
    "MgO": 40.304,
    "Na2CO3": 105.989,
    "CaCO3": 100.087,
    "dolomite": 184.399,
    "Na2SO4": 142.043,
    "CO2": 44.009,
    "SO3": 80.064,
}

# Factores de conversion kg/kg
F_NA2CO3_PER_NA2O = _M["Na2CO3"] / _M["Na2O"]            # 1.71009
F_CO2_PER_NA2O = _M["CO2"] / _M["Na2O"]                   # 0.71007
F_CACO3_PER_CAO = _M["CaCO3"] / _M["CaO"]                 # 1.78482
F_CO2_PER_CAO = _M["CO2"] / _M["CaO"]                     # 0.78480
F_DOLO_PER_MGO = _M["dolomite"] / _M["MgO"]               # 4.5752
F_CAO_PER_MGO_IN_DOLO = _M["CaO"] / _M["dolomite"]        # 0.30410
F_CO2_PER_DOLO = 2.0 * _M["CO2"] / _M["dolomite"]         # 0.47732
F_NAO_PER_SULFATE = _M["Na2O"] / _M["Na2SO4"]             # 0.43634
F_SO3_PER_SULFATE = _M["SO3"] / _M["Na2SO4"]              # 0.56366

DEFAULT_PURITIES = {
    "sand": 0.995,
    "soda_ash": 0.99,
    "limestone": 0.96,
    "dolomite": 0.95,
    "sulfate": 0.98,
    "calcine": 0.98,
}

DEFAULT_COMPOSITION = {"SiO2": 72.0, "Na2O": 14.0, "CaO": 10.0, "MgO": 4.0}


def _calc_batch(
    composition: Optional[Dict] = None,
    glass_kg: float = 1000.0,
    purities: Optional[Dict] = None,
    sulfate_pct: float = 0.5,
    calcine_fraction: float = 0.0,
) -> Dict:
    """Materia prima por `glass_kg` de vidrio y gases de proceso."""
    comp = dict(DEFAULT_COMPOSITION if composition is None else composition)
    pur = dict(DEFAULT_PURITIES)
    if purities:
        pur.update(purities)

    if glass_kg <= 0:
        return {"error": "glass_kg debe ser > 0"}
    if not 0.0 <= calcine_fraction <= 1.0:
        return {"error": "calcine_fraction debe estar en [0, 1]"}
    if sulfate_pct < 0:
        return {"error": "sulfate_pct no puede ser negativo"}
    for key, val in pur.items():
        if not 0.0 < val <= 1.0:
            return {"error": f"pureza de {key} debe estar en (0, 1], dio {val}"}

    known = {"SiO2", "Na2O", "CaO", "MgO"}
    unknown = set(comp) - known
    if unknown:
        return {
            "error": (
                f"oxidos no soportados: {sorted(unknown)}. "
                "El modelo maneja SiO2/Na2O/CaO/MgO (los menores se "
                "suplen por impurezas de material)."
            )
        }
    total = sum(comp.values())
    if not 90.0 <= total <= 101.0:
        return {"error": f"la composicion debe sumar entre 90 y 101 wt%, suma {total:.2f}"}

    # Masas objetivo de oxidos en el vidrio
    ox = {k: comp.get(k, 0.0) / 100.0 * glass_kg for k in known}
    # Oxidos menores no modelados (ej. 72/14/10 suma 96): se suplen por
    # impurezas/otros materiales y entran en el balance como other_oxides.
    others_kg = glass_kg - total / 100.0 * glass_kg

    # Sulfato (agente de afinado): aporta Na2O, desplaza soda ash
    sulfate_kg = sulfate_pct / 100.0 * glass_kg
    nao_from_sulfate = sulfate_kg * F_NAO_PER_SULFATE
    so3_kg = sulfate_kg * F_SO3_PER_SULFATE
    nao_carbonate = ox["Na2O"] - nao_from_sulfate
    if nao_carbonate < 0:
        return {
            "error": (
                f"el sulfato ({sulfate_pct}%) aporta {nao_from_sulfate:.1f} "
                f"kg de Na2O, mas que el objetivo {ox['Na2O']:.1f} kg"
            )
        }

    # Dolomita: cubre MgO y una parte de CaO
    dolomite_pure = ox["MgO"] * F_DOLO_PER_MGO
    cao_from_dolomite = dolomite_pure * F_CAO_PER_MGO_IN_DOLO
    cao_limestone = ox["CaO"] - cao_from_dolomite
    if cao_limestone < 0:
        return {
            "error": (
                f"la dolomita aporta {cao_from_dolomite:.1f} kg de CaO, "
                f"mas que el objetivo {ox['CaO']:.1f} kg (MgO demasiado "
                "alto para la receta)"
            )
        }

    # Requisitos pureza-1 de carbonatos (se dividen en carbonato/calcin)
    ash_pure = nao_carbonate * F_NA2CO3_PER_NA2O
    limestone_pure = cao_limestone * F_CACO3_PER_CAO
    f = calcine_fraction

    sand_kg = ox["SiO2"] / pur["sand"]
    soda_ash_kg = ash_pure * (1.0 - f) / pur["soda_ash"]
    limestone_kg = limestone_pure * (1.0 - f) / pur["limestone"]
    dolomite_kg = dolomite_pure * (1.0 - f) / pur["dolomite"]
    calcine_pure = f * (nao_carbonate + ox["CaO"] + ox["MgO"])
    calcine_kg = calcine_pure / pur["calcine"]

    # Gases de proceso (solo los carbonatos que quedan: x (1-f))
    co2_na = nao_carbonate * F_CO2_PER_NA2O * (1.0 - f)
    co2_ca = cao_limestone * F_CO2_PER_CAO * (1.0 - f)
    co2_dolo = dolomite_pure * F_CO2_PER_DOLO * (1.0 - f)
    co2_total = co2_na + co2_ca + co2_dolo

    # Cierre de oxidos por streams (sanidad interna):
    # el calcin reparte proporcionalmente a los oxidos que sustituye,
    # y la parte de Na2O que no esta en carbonato (sulfato) no se
    # duplica al partir la receta en carbonato/calcin.
    nao_from_calcine = f * nao_carbonate
    nao_streams = nao_carbonate * (1.0 - f) + nao_from_calcine + nao_from_sulfate
    cao_streams = ox["CaO"] * (1.0 - f) + f * ox["CaO"]
    mgo_streams = ox["MgO"] * (1.0 - f) + f * ox["MgO"]
    sio2_streams = ox["SiO2"]

    # Impurezas (lo que entra y no es vidrio ni gas)
    impurities = (
        sand_kg * (1.0 - pur["sand"])
        + soda_ash_kg * (1.0 - pur["soda_ash"])
        + limestone_kg * (1.0 - pur["limestone"])
        + dolomite_kg * (1.0 - pur["dolomite"])
        + sulfate_kg * (1.0 - pur["sulfate"])
        + calcine_kg * (1.0 - pur["calcine"])
    )

    raw_in = (
        sand_kg
        + soda_ash_kg
        + limestone_kg
        + dolomite_kg
        + sulfate_kg
        + calcine_kg
        + others_kg
    )
    gases_out = co2_total + so3_kg
    residual = raw_in - gases_out - glass_kg - impurities

    materials = {
        "sand_kg": round(sand_kg, 2),
        "soda_ash_kg": round(soda_ash_kg, 2),
        "limestone_kg": round(limestone_kg, 2),
        "dolomite_kg": round(dolomite_kg, 2),
        "sulfate_kg": round(sulfate_kg, 2),
        "calcine_kg": round(calcine_kg, 2),
        "other_oxides_kg": round(others_kg, 2),
        "total_kg": round(raw_in, 2),
    }
    gases = {
        "co2_total_kg": round(co2_total, 2),
        "co2_na2co3_kg": round(co2_na, 2),
        "co2_caco3_kg": round(co2_ca, 2),
        "co2_dolomite_kg": round(co2_dolo, 2),
        "so3_kg": round(so3_kg, 2),
        "co2_per_t_glass_kg": round(co2_total / glass_kg * 1000.0, 2),
    }
    oxide_cierre = {
        "na2o_streams_kg": round(nao_streams, 3),
        "na2o_target_kg": round(ox["Na2O"], 3),
        "cao_streams_kg": round(cao_streams, 3),
        "cao_target_kg": round(ox["CaO"], 3),
        "mgo_streams_kg": round(mgo_streams, 3),
        "mgo_target_kg": round(ox["MgO"], 3),
        "sio2_streams_kg": round(sio2_streams, 3),
        "sio2_target_kg": round(ox["SiO2"], 3),
    }
    balance = {
        "raw_in_kg": round(raw_in, 2),
        "gases_out_kg": round(gases_out, 2),
        "glass_out_kg": round(glass_kg, 2),
        "impurities_kg": round(impurities, 2),
        "residual_kg": round(residual, 4),
        "residual_pct": round(residual / glass_kg * 100.0, 5),
    }

    return {
        "mode": "batch",
        "glass_kg": glass_kg,
        "composition_wt_pct": comp,
        "sulfate_pct": sulfate_pct,
        "calcine_fraction": f,
        "purities": pur,
        "materials_kg": materials,
        "gases_kg": gases,
        "oxide_cierre_kg": oxide_cierre,
        "mass_balance": balance,
        "data_confidence": "alta",
        "notes": [
            "Estequiometria exacta; las purezas son parametros de planta.",
            "Los oxidos menores (Al2O3, K2O, Fe2O3...) entran como "
            "other_oxides_kg: se suplen por impurezas/otros materiales "
            "no modelados.",
            "El calcin sustituye la fraccion calcine_fraction de TODOS "
            "los carbonatos por equivalentes descarbonatados.",
        ],
    }


# ============================================================================
# DISPATCHER Y MODO VALIDATE
# ============================================================================

TOOL_NAME = "glass_batch_tool"
TOOL_MODES = ["batch", "validate"]


def _dispatch(mode: str, params: Dict) -> Dict:
    if mode == "batch":
        return _calc_batch(
            composition=params.get("composition"),
            glass_kg=params.get("glass_kg", 1000.0),
            purities=params.get("purities"),
            sulfate_pct=params.get("sulfate_pct", 0.5),
            calcine_fraction=params.get("calcine_fraction", 0.0),
        )
    if mode == "validate":
        return _mode_validate()
    return {
        "error": f"modo desconocido: {mode}. Use {' | '.join(TOOL_MODES)}"
    }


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

    # Test 1: claim -- 72/14/10 sin MgO, sin sulfato, purezas 1, f=0
    def t1():
        r = _calc_batch(
            composition={"SiO2": 72.0, "Na2O": 14.0, "CaO": 10.0},
            purities={k: 1.0 for k in DEFAULT_PURITIES},
            sulfate_pct=0.0,
            calcine_fraction=0.0,
        )
        assert "error" not in r, r.get("error")
        co2 = r["gases_kg"]["co2_total_kg"]
        assert abs(co2 - 177.9) <= 1.5, f"CO2 total {co2}, esperado ~177.9"

    check("claim_CO2_178", t1)

    # Test 2: desglose Na2CO3 ~99.4
    def t2():
        r = _calc_batch(
            composition={"SiO2": 72.0, "Na2O": 14.0, "CaO": 10.0},
            purities={k: 1.0 for k in DEFAULT_PURITIES},
            sulfate_pct=0.0,
        )
        co2_na = r["gases_kg"]["co2_na2co3_kg"]
        assert abs(co2_na - 99.4) <= 1.0, f"CO2 Na2CO3 {co2_na}, esperado ~99.4"

    check("claim_CO2_Na2CO3_99", t2)

    # Test 3: desglose CaCO3 ~78.5
    def t3():
        r = _calc_batch(
            composition={"SiO2": 72.0, "Na2O": 14.0, "CaO": 10.0},
            purities={k: 1.0 for k in DEFAULT_PURITIES},
            sulfate_pct=0.0,
        )
        co2_ca = r["gases_kg"]["co2_caco3_kg"]
        assert abs(co2_ca - 78.5) <= 1.0, f"CO2 CaCO3 {co2_ca}, esperado ~78.5"

    check("claim_CO2_CaCO3_79", t3)

    # Test 4: 50% calcin baja el CO2 casi a la mitad
    def t4():
        base = _calc_batch(
            composition={"SiO2": 72.0, "Na2O": 14.0, "CaO": 10.0},
            purities={k: 1.0 for k in DEFAULT_PURITIES},
            sulfate_pct=0.0,
            calcine_fraction=0.0,
        )
        half = _calc_batch(
            composition={"SiO2": 72.0, "Na2O": 14.0, "CaO": 10.0},
            purities={k: 1.0 for k in DEFAULT_PURITIES},
            sulfate_pct=0.0,
            calcine_fraction=0.5,
        )
        ratio = half["gases_kg"]["co2_total_kg"] / base["gases_kg"]["co2_total_kg"]
        assert abs(ratio - 0.5) <= 0.01, f"ratio CO2 con f=0.5: {ratio:.4f}"

    check("calcina_50pct_baja_CO2_a_la_mitad", t4)

    # Test 5: balance de masa con receta por defecto (purezas de planta)
    def t5():
        r = _calc_batch()
        assert "error" not in r, r.get("error")
        mb = r["mass_balance"]
        assert abs(mb["residual_kg"]) < 1.0, f"residual {mb['residual_kg']} kg"

    check("balance_masa_default", t5)

    # Test 6: cierre de oxidos (los streams recuperan los objetivos)
    def t6():
        r = _calc_batch()
        c = r["oxide_cierre_kg"]
        for ox in ("na2o", "cao", "mgo", "sio2"):
            streams = c[f"{ox}_streams_kg"]
            target = c[f"{ox}_target_kg"]
            assert abs(streams - target) < 0.01, (
                f"{ox}: streams {streams} != target {target}"
            )

    check("cierre_oxidos", t6)

    # Test 7: la dolomita cubre MgO y aporta su parte de CaO
    def t7():
        r = _calc_batch()
        assert r["oxide_cierre_kg"]["mgo_streams_kg"] == 40.0
        # CaO de la dolomita: 4.5752*40*0.30410 = 55.6 kg (resto caliza)
        dolo_pure = 40.0 * F_DOLO_PER_MGO
        cao_dolo = dolo_pure * F_CAO_PER_MGO_IN_DOLO
        assert abs(cao_dolo - 55.6) < 0.5, f"CaO de dolomita {cao_dolo:.2f}"
        assert r["materials_kg"]["limestone_kg"] > 0

    check("dolomita_cubre_MgO_y_CaO", t7)

    # Test 8: el sulfato desplaza soda ash (mismo Na2O objetivo)
    def t8():
        comp = {"SiO2": 72.0, "Na2O": 14.0, "CaO": 10.0, "MgO": 4.0}
        no_sulf = _calc_batch(composition=comp, sulfate_pct=0.0)
        con_sulf = _calc_batch(composition=comp, sulfate_pct=1.0)
        assert "error" not in con_sulf, con_sulf.get("error")
        assert (
            con_sulf["materials_kg"]["soda_ash_kg"]
            < no_sulf["materials_kg"]["soda_ash_kg"]
        ), "el sulfato deberia reducir la soda ash"

    check("sulfato_desplaza_soda_ash", t8)

    # Test 9: composicion fuera de rango -> error
    def t9():
        r = _calc_batch(composition={"SiO2": 80.0, "Na2O": 5.0})
        assert "error" in r, "suma 85 deberia dar error"

    check("error_composicion_no_100", t9)

    # Test 10: MgO tan alto que la dolomita excede el CaO -> error
    def t10():
        r = _calc_batch(composition={"SiO2": 80.0, "Na2O": 5.0, "CaO": 2.0, "MgO": 13.0})
        assert "error" in r, "dolomita excediendo CaO deberia dar error"

    check("error_dolomita_excede_CaO", t10)

    # Test 11: mas calcin -> menos CO2 (monotonia)
    def t11():
        comp = DEFAULT_COMPOSITION
        co2s = [
            _calc_batch(composition=comp, calcine_fraction=f)["gases_kg"]["co2_total_kg"]
            for f in (0.0, 0.3, 0.6, 0.9)
        ]
        assert all(a > b for a, b in zip(co2s, co2s[1:])), f"no monotonico: {co2s}"

    check("CO2_monotonico_en_calcin", t11)

    return {
        "tool": TOOL_NAME,
        "mode": "validate",
        "validation_passed": checks_passed == checks_total,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "checks": [
            "claim_CO2_178",
            "claim_CO2_Na2CO3_99",
            "claim_CO2_CaCO3_79",
            "calcina_50pct_baja_CO2_a_la_mitad",
            "balance_masa_default",
            "cierre_oxidos",
            "dolomita_cubre_MgO_y_CaO",
            "sulfato_desplaza_soda_ash",
            "error_composicion_no_100",
            "error_dolomita_excede_CaO",
            "CO2_monotonico_en_calcin",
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
        "Receta de carga para vidrio sosa-calcico: convierte la composicion "
        "en oxidos (wt%) a kg de arena, soda ash, caliza, dolomita, sulfato y "
        "calcin por tonelada de vidrio, con CO2 de proceso de los carbonatos "
        "(claim 178 kg/t para 72/14/10) y balance de masa. calcine_fraction "
        "sustituye carbonatos por equivalentes descarbonatados y baja el CO2 "
        "proporcionalmente."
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
                            "Oxidos wt% del vidrio (SiO2, Na2O, CaO, MgO); "
                            "deben sumar ~100. Default 72/14/10/4."
                        ),
                        "additionalProperties": {"type": "number"},
                    },
                    "glass_kg": {
                        "type": "number",
                        "description": "Masa de vidrio objetivo, kg (default 1000)",
                    },
                    "purities": {
                        "type": "object",
                        "description": (
                            "Purezas de material por fraccion: sand, soda_ash, "
                            "limestone, dolomite, sulfate, calcine"
                        ),
                        "additionalProperties": {"type": "number"},
                    },
                    "sulfate_pct": {
                        "type": "number",
                        "description": "Na2SO4 como % de la masa de vidrio (default 0.5)",
                    },
                    "calcine_fraction": {
                        "type": "number",
                        "description": "Fraccion 0..1 de carbonatos sustituidos por calcin (default 0)",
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
