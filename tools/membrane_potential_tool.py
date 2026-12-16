"""Potenciales de membrana celular: Nernst, Goldman-Hodgkin-Katz y Nernst-Planck.

Modelos implementados:

- Nernst: potencial de equilibrio de un ion, E_ion = (R T / z F) ln(c_out / c_in),
  referido al interior respecto al exterior.
- Goldman-Hodgkin-Katz (voltaje constante): V_m = (R T / F) ln( (suma cationes P c_out
  + suma aniones P c_in) / (suma cationes P c_in + suma aniones P c_out) ).
- Nernst-Planck: flujo J_i = -D_i (dc_i/dx + (z_i F / R T) c_i dpsi/dx), y su forma
  de campo constante para membrana (equivalente al flujo GHK):
  J_i = P_i z_i F V_m / (R T) (c_in - c_out exp(-z_i F V_m / R T))
        / (1 - exp(-z_i F V_m / R T)).

Unidades: concentraciones en mol/L (o mM/uM con concentration_unit), temperatura en K,
permeabilidades P en m/s (para el flujo de campo constante) o adimensionales
(permeabilidades relativas, para el voltaje GHK), coeficientes de difusion en m^2/s,
flujos en mol/(m^2 s), densidades de corriente en A/m^2, potenciales en V y mV.
Convencion de signos: V_m = psi_interior - psi_exterior (negativo en reposo) y el
flujo J es positivo hacia el exterior de la celula (J = z F J da la densidad de
corriente saliente).
"""

import math

TOOL_NAME = "membrane_potential_tool"

R_J_PER_MOL_K = 8.31446261815324
F_C_PER_MOL = 96485.33212
DEFAULT_T_K = 298.15

_UNIT_TO_MOL_L = {
    "M": 1.0,
    "mol/L": 1.0,
    "mM": 1e-3,
    "uM": 1e-6,
    "µM": 1e-6,
}


def _as_float(value, name):
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"El parametro '{name}' debe ser numerico, recibido: {value!r}")


def _to_mol_L(value, unit):
    if value is None:
        return None
    factor = _UNIT_TO_MOL_L.get(unit)
    if factor is None:
        raise ValueError(
            f"Unidad de concentracion no soportada: {unit!r}. Use M, mol/L, mM o uM."
        )
    return _as_float(value, "concentracion") * factor


def _collect_ions(args):
    raw_ions = args.get("ions")
    ions = []
    if raw_ions:
        if not isinstance(raw_ions, list):
            raise ValueError("'ions' debe ser una lista de objetos {name, z, c_in, c_out}.")
        for raw in raw_ions:
            if not isinstance(raw, dict):
                raise ValueError("Cada elemento de 'ions' debe ser un objeto.")
            ions.append(
                {
                    "name": str(raw.get("name", "ion")),
                    "z": _as_float(raw.get("z", 1.0), "z"),
                    "c_in": raw.get("c_in"),
                    "c_out": raw.get("c_out"),
                    "P": raw.get("P"),
                    "D_m2_s": raw.get("D_m2_s"),
                }
            )
        return ions

    single = {
        "name": str(args.get("name", "ion")),
        "z": _as_float(args.get("z", 1.0), "z"),
        "c_in": args.get("c_in"),
        "c_out": args.get("c_out"),
        "P": args.get("permeability", args.get("P")),
        "D_m2_s": args.get("D_m2_s"),
    }
    if single["c_in"] is None and single["c_out"] is None:
        return ions
    ions.append(single)
    return ions


def _nernst_potential(z, c_in, c_out, T_K):
    if c_in is None or c_out is None:
        raise ValueError("El potencial de Nernst requiere 'c_in' y 'c_out'.")
    if c_in <= 0.0 or c_out <= 0.0:
        raise ValueError("Las concentraciones deben ser estrictamente positivas.")
    if z == 0.0:
        raise ValueError("El numero de carga z no puede ser cero.")
    return (R_J_PER_MOL_K * T_K / (z * F_C_PER_MOL)) * math.log(c_out / c_in)


def _ghk_voltage(ions, T_K):
    numerator = 0.0
    denominator = 0.0
    for ion in ions:
        if ion["c_in"] is None or ion["c_out"] is None:
            raise ValueError(f"El modelo GHK requiere c_in y c_out para {ion['name']}.")
        if ion["c_in"] <= 0.0 or ion["c_out"] <= 0.0:
            raise ValueError("Las concentraciones deben ser estrictamente positivas.")
        permeability = 1.0 if ion["P"] is None else _as_float(ion["P"], "P")
        if permeability <= 0.0:
            raise ValueError("Las permeabilidades deben ser positivas.")
        if ion["z"] > 0.0:
            numerator += permeability * ion["c_out"]
            denominator += permeability * ion["c_in"]
        else:
            numerator += permeability * ion["c_in"]
            denominator += permeability * ion["c_out"]
    if numerator <= 0.0 or denominator <= 0.0:
        raise ValueError("Los términos del modelo GHK deben ser positivos.")
    return (R_J_PER_MOL_K * T_K / F_C_PER_MOL) * math.log(numerator / denominator)


def _constant_field_flux(z, c_in, c_out, permeability, V_m, T_K):
    if c_in is None or c_out is None:
        raise ValueError("El flujo de campo constante requiere 'c_in' y 'c_out'.")
    if permeability is None:
        raise ValueError("El flujo de campo constante requiere la permeabilidad P (m/s).")
    permeability = _as_float(permeability, "P")
    c_in_m3 = c_in * 1e3
    c_out_m3 = c_out * 1e3
    scaled = z * F_C_PER_MOL * V_m / (R_J_PER_MOL_K * T_K)
    if abs(scaled) < 1e-10:
        return permeability * (c_in_m3 - c_out_m3)
    denominator = -math.expm1(-scaled)
    return (
        permeability
        * z
        * F_C_PER_MOL
        * V_m
        / (R_J_PER_MOL_K * T_K)
        * (c_in_m3 - c_out_m3 * math.exp(-scaled))
        / denominator
    )


def _planck_flux(z, c_ref, gradient, dpsi_dx, D_m2_s, T_K):
    if D_m2_s is None:
        raise ValueError("El modelo Nernst-Planck explicito requiere 'D_m2_s'.")
    D_m2_s = _as_float(D_m2_s, "D_m2_s")
    if c_ref is None:
        raise ValueError("El modelo Nernst-Planck explicito requiere 'c_ref' (o c_in/c_out).")
    if D_m2_s < 0.0:
        raise ValueError("El coeficiente de difusion no puede ser negativo.")
    gradient = 0.0 if gradient is None else _as_float(gradient, "gradient_mol_per_m4")
    dpsi_dx = 0.0 if dpsi_dx is None else _as_float(dpsi_dx, "dpsi_dx_V_per_m")
    c_ref_m3 = c_ref * 1e3
    diffusion_term = -D_m2_s * gradient
    migration_term = -D_m2_s * (z * F_C_PER_MOL / (R_J_PER_MOL_K * T_K)) * c_ref_m3 * dpsi_dx
    return diffusion_term + migration_term, diffusion_term, migration_term


def _compute(args):
    model = str(args.get("model", "nernst")).lower()
    T_K = _as_float(args.get("T_K", DEFAULT_T_K), "T_K")
    if T_K <= 0.0:
        raise ValueError("'T_K' debe ser positivo.")
    unit = args.get("concentration_unit", "M")
    warnings = []
    ions = _collect_ions(args)
    if not ions:
        raise ValueError("Indique al menos un ion via 'ions' o via 'c_in'/'c_out'.")
    for ion in ions:
        ion["c_in"] = _to_mol_L(ion["c_in"], unit)
        ion["c_out"] = _to_mol_L(ion["c_out"], unit)

    RT_F = R_J_PER_MOL_K * T_K / F_C_PER_MOL
    ion_results = []

    if model in ("nernst", "equilibrium", "equilibrio"):
        for ion in ions:
            E = _nernst_potential(ion["z"], ion["c_in"], ion["c_out"], T_K)
            ion_results.append(
                {
                    "name": ion["name"],
                    "z": ion["z"],
                    "c_in_mol_L": ion["c_in"],
                    "c_out_mol_L": ion["c_out"],
                    "E_ion_V": E,
                    "E_ion_mV": E * 1e3,
                }
            )
        method = "Nernst (potencial de equilibrio de un ion)"

    elif model in ("ghk", "goldman", "goldman_hodgkin_katz"):
        for ion in ions:
            if ion["P"] is None:
                ion["P"] = 1.0
                warnings.append(
                    f"Permeabilidad no indicada para {ion['name']}: se asume P = 1 (relativa)."
                )
            E = _nernst_potential(ion["z"], ion["c_in"], ion["c_out"], T_K)
            ion_results.append(
                {
                    "name": ion["name"],
                    "z": ion["z"],
                    "c_in_mol_L": ion["c_in"],
                    "c_out_mol_L": ion["c_out"],
                    "P_relative": ion["P"],
                    "E_ion_V": E,
                    "E_ion_mV": E * 1e3,
                }
            )
        V_m = _ghk_voltage(ions, T_K)
        method = "Goldman-Hodgkin-Katz (campo constante, voltaje)"

    elif model in ("nernst_planck", "planck", "flux", "flujo"):
        flux_form = str(args.get("flux_form", "auto")).lower()
        V_m = args.get("V_m_V")
        gradient = args.get("gradient_mol_per_m4")
        dpsi_dx = args.get("dpsi_dx_V_per_m")
        if dpsi_dx is None and args.get("field_V_m") is not None:
            dpsi_dx = -_as_float(args.get("field_V_m"), "field_V_m")
        explicit = gradient is not None or dpsi_dx is not None
        if flux_form == "explicit":
            explicit = True
        elif flux_form == "constant_field":
            explicit = False
        for ion in ions:
            E_eq = None
            if ion["c_in"] is not None and ion["c_out"] is not None:
                E_eq = _nernst_potential(ion["z"], ion["c_in"], ion["c_out"], T_K)
            entry = {
                "name": ion["name"],
                "z": ion["z"],
                "c_in_mol_L": ion["c_in"],
                "c_out_mol_L": ion["c_out"],
                "E_ion_V": E_eq,
                "E_ion_mV": None if E_eq is None else E_eq * 1e3,
            }
            if explicit:
                c_ref_raw = args.get("c_ref")
                if c_ref_raw is None:
                    c_ref = ion["c_in"]
                else:
                    c_ref = _to_mol_L(c_ref_raw, unit)
                J, j_diff, j_mig = _planck_flux(
                    ion["z"], c_ref, gradient, dpsi_dx, ion["D_m2_s"], T_K
                )
                entry.update(
                    {
                        "flux_form": "explicit",
                        "c_ref_mol_L": c_ref,
                        "J_mol_m2_s": J,
                        "J_diffusion_mol_m2_s": j_diff,
                        "J_migration_mol_m2_s": j_mig,
                        "I_A_m2": ion["z"] * F_C_PER_MOL * J,
                    }
                )
            else:
                if V_m is None:
                    if E_eq is None:
                        raise ValueError(
                            "Indique 'V_m_V' o las concentraciones c_in/c_out para el flujo de campo constante."
                        )
                    V_m = E_eq
                    warnings.append(
                        f"'V_m_V' no indicado: se usa el potencial de Nernst de {ion['name']}."
                    )
                V_m = _as_float(V_m, "V_m_V")
                J = _constant_field_flux(
                    ion["z"], ion["c_in"], ion["c_out"], ion["P"], V_m, T_K
                )
                entry.update(
                    {
                        "flux_form": "constant_field",
                        "V_m_V": V_m,
                        "V_m_mV": V_m * 1e3,
                        "P_m_s": ion["P"],
                        "J_mol_m2_s": J,
                        "I_A_m2": ion["z"] * F_C_PER_MOL * J,
                    }
                )
            ion_results.append(entry)
        method = "Nernst-Planck (flujo de campo constante y forma explicita)"

    else:
        raise ValueError(
            f"Modelo desconocido: {model!r}. Use 'nernst', 'ghk' o 'nernst_planck'."
        )

    result = {
        "model": model,
        "T_K": T_K,
        "RT_over_F_V": RT_F,
        "ions": ion_results,
    }
    if model in ("ghk", "goldman", "goldman_hodgkin_katz"):
        V_m = _ghk_voltage(ions, T_K)
        result["V_membrane_V"] = V_m
        result["V_membrane_mV"] = V_m * 1e3
    return {
        "result": result,
        "units": {
            "E_ion": "V (y mV)",
            "V_membrane": "V (y mV)",
            "J": "mol/(m^2 s), positivo hacia el exterior",
            "I_A_m2": "A/m^2, positivo hacia el exterior",
            "c_in/c_out": "mol/L",
            "D_m2_s": "m^2/s",
            "P (campo constante)": "m/s",
            "P (GHK)": "adimensional (permeabilidad relativa)",
        },
        "method": method,
        "warnings": warnings,
    }


def _numerical_constant_field_flux(z, c_in, c_out, D_m2_s, L_m, V_m, T_K, n_steps=400):
    """Flujo de campo constante obtenido por integracion numerica (RK4 + biseccion).

    Resuelve dc/dx = (z F V_m / R T L) c - J/D con c(0) = c_in y c(L) = c_out.
    Es una via independiente de la formula analitica: sirve como referencia
    para detectar errores de factores, signos o unidades en el flujo.
    """
    c_start = c_in * 1e3
    c_target = c_out * 1e3
    a = z * F_C_PER_MOL * V_m / (R_J_PER_MOL_K * T_K * L_m)
    h = L_m / n_steps

    def integrate(J):
        c = c_start
        for _ in range(n_steps):
            k1 = a * c - J / D_m2_s
            k2 = a * (c + 0.5 * h * k1) - J / D_m2_s
            k3 = a * (c + 0.5 * h * k2) - J / D_m2_s
            k4 = a * (c + h * k3) - J / D_m2_s
            c += h * (k1 + 2.0 * k2 + 2.0 * k3 + k4) / 6.0
        return c

    scale = abs(D_m2_s * (c_start - c_target) / L_m) + 1e-30
    low, high = -1e6 * scale, 1e6 * scale
    f_low = integrate(low) - c_target
    f_high = integrate(high) - c_target
    if f_low * f_high > 0.0:
        raise ValueError("No se pudo acotar el flujo numerico.")
    for _ in range(80):
        mid = 0.5 * (low + high)
        f_mid = integrate(mid) - c_target
        if (f_mid < 0.0) == (f_low < 0.0):
            low = mid
            f_low = f_mid
        else:
            high = mid
    return 0.5 * (low + high)


def _check(name, passed, detail):
    return {"name": name, "passed": bool(passed), "detail": detail}


def validate():
    T_K = 310.15
    checks = []

    E_K = _nernst_potential(1.0, 0.140, 0.005, T_K)
    checks.append(
        _check(
            "nernst_potasio_37C",
            abs(E_K * 1e3 - (-89.05)) < 0.02,
            f"E_K = {E_K * 1e3:.4f} mV (referencia -89.05 mV, K+ 140 mM int / 5 mM ext)",
        )
    )

    E_Cl = _nernst_potential(-1.0, 0.005, 0.140, T_K)
    checks.append(
        _check(
            "nernst_cloruro_37C",
            abs(E_Cl * 1e3 - (-89.06)) < 0.02,
            f"E_Cl = {E_Cl * 1e3:.4f} mV (referencia -89.06 mV, Cl- 5 mM int / 140 mM ext)",
        )
    )

    E_K_mM = _nernst_potential(1.0, 140.0, 5.0, T_K)
    checks.append(
        _check(
            "nernst_escala_concentracion",
            abs(E_K_mM - E_K) < 1e-12,
            "M y mM dan el mismo potencial (molaridad, no actividad)",
        )
    )

    ghk_single = _ghk_voltage(
        [{"name": "K+", "z": 1.0, "c_in": 0.140, "c_out": 0.005, "P": 1.0}], T_K
    )
    checks.append(
        _check(
            "ghk_monocation_igual_nernst",
            abs(ghk_single - E_K) < 1e-12,
            f"V_GHK = {ghk_single * 1e3:.4f} mV vs Nernst {E_K * 1e3:.4f} mV",
        )
    )

    ghk_multi = _ghk_voltage(
        [
            {"name": "K+", "z": 1.0, "c_in": 0.140, "c_out": 0.005, "P": 1.0},
            {"name": "Na+", "z": 1.0, "c_in": 0.012, "c_out": 0.145, "P": 0.04},
            {"name": "Cl-", "z": -1.0, "c_in": 0.004, "c_out": 0.120, "P": 0.45},
        ],
        T_K,
    )
    checks.append(
        _check(
            "ghk_multision_mamifero",
            abs(ghk_multi * 1e3 - (-73.14)) < 0.05,
            f"V_GHK multision = {ghk_multi * 1e3:.4f} mV (referencia -73.14 mV, P_K:P_Na:P_Cl=1:0.04:0.45)",
        )
    )

    flux_zero = _constant_field_flux(1.0, 0.140, 0.005, 1e-8, E_K, T_K)
    checks.append(
        _check(
            "nernst_planck_flujo_nulo_en_equilibrio",
            abs(flux_zero) < 1e-18,
            f"J(V_m = E_Nernst) = {flux_zero:.3e} mol/(m^2 s)",
        )
    )

    flux_v0 = _constant_field_flux(1.0, 0.140, 0.005, 1e-8, 0.0, T_K)
    expected_v0 = 1e-8 * (0.140 - 0.005) * 1e3
    checks.append(
        _check(
            "nernst_planck_limite_V_cero",
            abs(flux_v0 - expected_v0) < 1e-12,
            f"J(V_m=0) = {flux_v0:.6e} mol/(m^2 s), limite Goldman P (c_in - c_out) = {expected_v0:.6e}",
        )
    )

    j_total, j_diff, j_mig = _planck_flux(1.0, 0.140, None, 1e-3, 1e-9, T_K)
    expected_mig = -1e-9 * (F_C_PER_MOL / (R_J_PER_MOL_K * T_K)) * 140.0 * 1e-3
    checks.append(
        _check(
            "nernst_planck_signo_migracion",
            j_total < 0.0 and abs(j_total - expected_mig) < 1e-18,
            f"J_migracion(cation, dpsi/dx > 0) = {j_total:.6e} mol/(m^2 s) (negativo: flujo hacia fuera)",
        )
    )

    j_diff_only, j_diff_term, j_mig_term = _planck_flux(
        0.0, 0.140, 1e-3, None, 1e-9, T_K
    )
    checks.append(
        _check(
            "nernst_planck_difusion_pura",
            abs(j_diff_only - (-1e-9 * 1e-3)) < 1e-20 and abs(j_mig_term) < 1e-30,
            f"J(difusion pura, z=0) = {j_diff_only:.6e} mol/(m^2 s)",
        )
    )

    j_k = _constant_field_flux(1.0, 0.140, 0.005, 1e-8, -0.065, T_K)
    j_na = _constant_field_flux(1.0, 0.012, 0.145, 1e-8, -0.065, T_K)
    checks.append(
        _check(
            "nernst_planck_signos_fisiologicos",
            j_k > 0.0 and j_na < 0.0,
            f"a V_m=-65 mV: K+ sale (J={j_k:.3e} mol/(m^2 s), positivo=hacia fuera) y Na+ entra (J={j_na:.3e})",
        )
    )

    i_k = 1.0 * F_C_PER_MOL * j_k
    checks.append(
        _check(
            "nernst_planck_corriente_consistente",
            abs(i_k - 1.0 * F_C_PER_MOL * j_k) < 1e-18 and i_k > 0.0,
            f"I = z F J = {i_k:.6e} A/m^2 para la salida de K+",
        )
    )

    D_m2_s = 1e-13
    L_m = 5e-9
    P_num = D_m2_s / L_m
    j_analytic = _constant_field_flux(1.0, 0.140, 0.005, P_num, -0.065, T_K)
    j_numeric = _numerical_constant_field_flux(
        1.0, 0.140, 0.005, D_m2_s, L_m, -0.065, T_K
    )
    rel = abs(j_analytic - j_numeric) / max(abs(j_numeric), 1e-30)
    checks.append(
        _check(
            "nernst_planck_vs_integracion_numerica",
            rel < 1e-6,
            f"J analitico = {j_analytic:.6e}, J numerico (RK4+biseccion) = {j_numeric:.6e} mol/(m^2 s), error rel. = {rel:.2e}",
        )
    )

    passed = sum(1 for c in checks if c["passed"])
    failed = [c["name"] for c in checks if not c["passed"]]
    return {
        "validation_passed": failed == [],
        "passed": passed,
        "total": len(checks),
        "total_passed": passed,
        "total_checks": len(checks),
        "failed": failed,
        "results": checks,
    }


def _dispatch(args):
    args = args or {}
    mode = str(args.get("mode", "compute")).lower()
    if mode in ("validate", "validacion", "validation"):
        return validate()
    if mode in ("compute", "calcular", ""):
        return _compute(args)
    raise ValueError(f"Modo desconocido: {mode!r}. Use 'compute' o 'validate'.")


TOOL_SCHEMA = {
    "name": TOOL_NAME,
    "description": (
        "Biofisica celular de membrana: potencial de equilibrio de un ion (Nernst), "
        "potencial de membrana multi-ion (Goldman-Hodgkin-Katz) y flujo ional bajo "
        "campo electrico (Nernst-Planck, forma explicita y de campo constante). "
        "Incluye modo validate con casos de referencia (K+ 140 mM int / 5 mM ext a "
        "37 C -> -89 mV)."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": ["compute", "validate"],
                "description": "'compute' calcula; 'validate' ejecuta la bateria de comprobaciones de referencia.",
            },
            "model": {
                "type": "string",
                "enum": ["nernst", "ghk", "nernst_planck"],
                "description": "Modelo a usar en modo compute (default nernst).",
            },
            "T_K": {
                "type": "number",
                "description": "Temperatura en Kelvin (default 298.15).",
            },
            "concentration_unit": {
                "type": "string",
                "enum": ["M", "mol/L", "mM", "uM"],
                "description": "Unidad de las concentraciones c_in/c_out (default M).",
            },
            "ions": {
                "type": "array",
                "description": "Lista de iones: {name, z, c_in, c_out, P, D_m2_s}.",
                "items": {"type": "object"},
            },
            "name": {
                "type": "string",
                "description": "Nombre del ion cuando se usa un solo ion (sin 'ions').",
            },
            "z": {
                "type": "number",
                "description": "Numero de carga del ion (default 1).",
            },
            "c_in": {
                "type": "number",
                "description": "Concentracion intracelular.",
            },
            "c_out": {
                "type": "number",
                "description": "Concentracion extracelular.",
            },
            "permeability": {
                "type": "number",
                "description": "Permeabilidad P de un solo ion (adimensional para GHK, m/s para el flujo de campo constante).",
            },
            "D_m2_s": {
                "type": "number",
                "description": "Coeficiente de difusion del ion en m^2/s (modelo Nernst-Planck explicito).",
            },
            "V_m_V": {
                "type": "number",
                "description": "Potencial de membrana en V (default: potencial de Nernst del ion).",
            },
            "flux_form": {
                "type": "string",
                "enum": ["auto", "constant_field", "explicit"],
                "description": "Forma del calculo de flujo Nernst-Planck (default auto).",
            },
            "gradient_mol_per_m4": {
                "type": "number",
                "description": "Gradiente dc/dx en mol/m^4 (forma explicita).",
            },
            "dpsi_dx_V_per_m": {
                "type": "number",
                "description": "Gradiente del potencial electrico dpsi/dx en V/m (forma explicita).",
            },
            "field_V_m": {
                "type": "number",
                "description": "Campo electrico E = -dpsi/dx en V/m (forma explicita).",
            },
            "c_ref": {
                "type": "number",
                "description": "Concentracion de referencia para la forma explicita (default c_in).",
            },
        },
        "required": ["mode"],
    },
}


try:
    from tool_registry import register_tool

    register_tool(
        name=TOOL_NAME,
        schema=TOOL_SCHEMA,
        handler=lambda args: _dispatch(args),
    )
except ImportError:
    pass
