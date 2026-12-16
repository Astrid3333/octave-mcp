"""qutip_tool.py — Mecánica cuántica de sistemas abiertos (QuTiP) para octave-mcp.

Complementa a openems-mcp (resonadores CPW): la frecuencia del resonador sale de
openEMS y aquí se estudia la dinámica qubit-resonador, transmon y decoherencia.

Unidades en TODOS los modos:
  frecuencias  -> GHz cíclicos (f, NO angulares; internamente se usa 2*pi*f)
  tiempos      -> ns
  tasas        -> 1/ns (kappa, gamma)

Modos: rabi, jaynes_cummings, transmon, relaxation, validate
"""
import math

import numpy as np

TOOL_NAME = "qutip_tool"
TWO_PI = 2.0 * math.pi
MAX_POINTS = 5000
_OPTS = {"atol": 1e-10, "rtol": 1e-9}  # tolerancias del solver (default de QuTiP: 1e-8/1e-6)


# ----------------------------------------------------------------- helpers
def _qt():
    import qutip as qt
    return qt


def _f(params, key, default=None, positive=False, required=False):
    if key not in params or params[key] is None:
        if required:
            raise ValueError(f"falta el parametro '{key}'")
        return default
    try:
        v = float(params[key])
    except (TypeError, ValueError):
        raise ValueError(f"'{key}' debe ser numerico, recibido: {params[key]!r}")
    if positive and v <= 0:
        raise ValueError(f"'{key}' debe ser > 0, recibido: {v}")
    return v


def _npts(params, default=201):
    n = int(params.get("n_points", default))
    if n < 3 or n > MAX_POINTS:
        raise ValueError(f"'n_points' debe estar entre 3 y {MAX_POINTS}")
    return n


def _lst(a):
    return [float(x) for x in np.asarray(a).ravel()]


def _two_level(qt):
    g = qt.basis(2, 0)
    e = qt.basis(2, 1)
    return g, e, e * e.dag() - g * g.dag(), g * e.dag()  # g, e, sz(e=+1), sigma_minus


def _fit_decay(t, y):
    """Ajuste log-lineal y = A*exp(-t/T); devuelve T (ns)."""
    t = np.asarray(t)
    y = np.asarray(y)
    m = y > 1e-6
    if m.sum() < 3:
        return float("nan")
    slope = np.polyfit(t[m], np.log(y[m]), 1)[0]
    return float(-1.0 / slope) if slope < 0 else float("inf")


# ------------------------------------------------------------------ rabi
def compute_rabi(params):
    qt = _qt()
    omega = _f(params, "rabi_freq_GHz", 0.05, positive=True)
    delta = _f(params, "detuning_GHz", 0.0)
    T1 = _f(params, "T1_ns", None, positive=True)
    Tphi = _f(params, "Tphi_ns", None, positive=True)
    omega_eff = math.hypot(omega, delta)
    t_end = _f(params, "t_end_ns", 2.0 / omega_eff, positive=True)
    n = _npts(params)
    t = np.linspace(0.0, t_end, n)

    g, e, sz, sm = _two_level(qt)
    sx = e * g.dag() + g * e.dag()
    H = TWO_PI * (0.5 * delta * sz + 0.5 * omega * sx)
    c_ops = []
    if T1:
        c_ops.append(math.sqrt(1.0 / T1) * sm)
    if Tphi:
        c_ops.append(math.sqrt(0.5 / Tphi) * sz)
    pe_op = e * e.dag()
    if c_ops:
        res = qt.mesolve(H, g, t, c_ops, e_ops=[pe_op], options=_OPTS)
    else:
        res = qt.sesolve(H, g, t, e_ops=[pe_op], options=_OPTS)
    pe = np.real(np.asarray(res.expect[0]))

    out = {
        "mode": "rabi",
        "units": {"time": "ns", "freq": "GHz (ciclico)"},
        "rabi_freq_GHz": omega,
        "detuning_GHz": delta,
        "generalized_rabi_freq_GHz": omega_eff,
        "rabi_period_ns": 1.0 / omega_eff,
        "max_excited_population": float(pe.max()),
        "analytic_max_population": omega ** 2 / omega_eff ** 2,
        "with_decay": bool(c_ops),
    }
    if not c_ops:
        analytic = (omega ** 2 / omega_eff ** 2) * np.sin(math.pi * omega_eff * t) ** 2
        out["max_abs_error_vs_analytic"] = float(np.max(np.abs(pe - analytic)))
    if params.get("return_series", True):
        out["t_ns"] = _lst(t)
        out["P_excited"] = _lst(pe)
    return out


# ------------------------------------------------------- jaynes_cummings
def compute_jaynes_cummings(params):
    qt = _qt()
    wc = _f(params, "wc_GHz", required=True, positive=True)
    wq = _f(params, "wq_GHz", required=True, positive=True)
    gc = _f(params, "g_GHz", required=True, positive=True)
    N = int(params.get("N", 8))
    if N < 3:
        raise ValueError("'N' (truncacion de Fock) debe ser >= 3")
    kappa = _f(params, "kappa_per_ns", 0.0)
    gamma = _f(params, "gamma_per_ns", 0.0)
    if kappa < 0 or gamma < 0:
        raise ValueError("kappa_per_ns y gamma_per_ns deben ser >= 0")
    n = _npts(params)

    g, e, _, sm1 = _two_level(qt)
    a = qt.tensor(qt.destroy(N), qt.qeye(2))
    sm = qt.tensor(qt.qeye(N), sm1)
    sp = sm.dag()
    H = wc * a.dag() * a + wq * sp * sm + gc * (a * sp + a.dag() * sm)  # GHz ciclicos

    # H conserva el numero de excitaciones: bloque exacto {|1,g>, |0,e>}
    s1g = qt.tensor(qt.basis(N, 1), g)
    s0e = qt.tensor(qt.basis(N, 0), e)
    def _me(bra, op, ket):
        return complex(bra.dag() * op * ket)

    M = np.array([[_me(s1g, H, s1g), _me(s1g, H, s0e)],
                  [_me(s0e, H, s1g), _me(s0e, H, s0e)]])
    M = np.real_if_close(M)
    ev = np.sort(np.linalg.eigvalsh(M.real))
    e_minus, e_plus = float(ev[0]), float(ev[1])

    d = wq - wc
    root = math.sqrt(gc ** 2 + d ** 2 / 4.0)
    out = {
        "mode": "jaynes_cummings",
        "units": {"time": "ns", "freq": "GHz (ciclico)", "rates": "1/ns"},
        "E_minus_GHz": e_minus,
        "E_plus_GHz": e_plus,
        "splitting_GHz": e_plus - e_minus,
        "analytic_E_minus_GHz": (wc + wq) / 2.0 - root,
        "analytic_E_plus_GHz": (wc + wq) / 2.0 + root,
        "detuning_qubit_minus_resonator_GHz": d,
        "vacuum_rabi_splitting_resonant_GHz": 2.0 * gc,
        "dispersive_shift_chi_GHz": (gc ** 2 / d) if abs(d) > 1e-12 else None,
        "regime": "dispersivo" if abs(d) > 10 * gc else ("resonante" if abs(d) < gc else "intermedio"),
    }

    # Dinamica: qubit excitado + vacio en el resonador
    t_end = _f(params, "t_end_ns", 1.0 / gc, positive=True)
    t = np.linspace(0.0, t_end, n)
    c_ops = []
    if kappa > 0:
        c_ops.append(math.sqrt(kappa) * a)
    if gamma > 0:
        c_ops.append(math.sqrt(gamma) * sm)
    Hd = TWO_PI * H
    e_ops = [sp * sm, a.dag() * a]
    if c_ops:
        res = qt.mesolve(Hd, s0e, t, c_ops, e_ops=e_ops, options=_OPTS)
    else:
        res = qt.sesolve(Hd, s0e, t, e_ops=e_ops, options=_OPTS)
    pq = np.real(np.asarray(res.expect[0]))
    nph = np.real(np.asarray(res.expect[1]))
    out["with_loss"] = bool(c_ops)
    out["vacuum_rabi_period_ns"] = 1.0 / (2.0 * root) if root > 0 else None
    if params.get("return_series", True):
        out["t_ns"] = _lst(t)
        out["P_qubit_excited"] = _lst(pq)
        out["photon_number"] = _lst(nph)
    return out


# ---------------------------------------------------------------- transmon
def _transmon_levels(EJ, EC, ng, ncut, nlev):
    dim = 2 * ncut + 1
    nvals = np.arange(-ncut, ncut + 1, dtype=float)
    H = np.diag(4.0 * EC * (nvals - ng) ** 2)
    cosphi = 0.5 * (np.eye(dim, k=1) + np.eye(dim, k=-1))
    H = H - EJ * cosphi
    ev = np.linalg.eigvalsh(H)[:nlev]
    return ev - ev[0]


def compute_transmon(params):
    EJ = _f(params, "EJ_GHz", required=True, positive=True)
    EC = _f(params, "EC_GHz", required=True, positive=True)
    ng = _f(params, "ng", 0.0)
    ncut = int(params.get("ncut", 25))
    nlev = int(params.get("n_levels", 5))
    if ncut < 5:
        raise ValueError("'ncut' debe ser >= 5")
    if nlev < 3 or nlev > 2 * ncut:
        raise ValueError("'n_levels' debe estar entre 3 y 2*ncut")

    lv = _transmon_levels(EJ, EC, ng, ncut, nlev)
    f01 = float(lv[1] - lv[0])
    f12 = float(lv[2] - lv[1])
    lv0 = _transmon_levels(EJ, EC, 0.0, ncut, 2)
    lvh = _transmon_levels(EJ, EC, 0.5, ncut, 2)
    disp = float(abs((lvh[1] - lvh[0]) - (lv0[1] - lv0[0])))
    approx = math.sqrt(8.0 * EJ * EC) - EC
    return {
        "mode": "transmon",
        "units": {"freq": "GHz (ciclico)"},
        "EJ_over_EC": EJ / EC,
        "levels_GHz": _lst(lv),
        "f01_GHz": f01,
        "f12_GHz": f12,
        "anharmonicity_GHz": f12 - f01,
        "f01_approx_sqrt8EJEC_minus_EC_GHz": approx,
        "f01_rel_diff_vs_approx": abs(f01 - approx) / f01,
        "charge_dispersion_f01_GHz": disp,
        "regime": "transmon (EJ/EC>=50)" if EJ / EC >= 50 else "cpb/intermedio (sensible a carga)",
    }


# -------------------------------------------------------------- relaxation
def compute_relaxation(params):
    qt = _qt()
    T1 = _f(params, "T1_ns", required=True, positive=True)
    Tphi = _f(params, "Tphi_ns", None, positive=True)
    delta = _f(params, "detuning_GHz", 0.01)
    gamma_phi = (1.0 / Tphi) if Tphi else 0.0
    T2_expected = 1.0 / (0.5 / T1 + gamma_phi)
    t_end = _f(params, "t_end_ns", 5.0 * max(T1, T2_expected), positive=True)
    n = _npts(params, 400)
    t = np.linspace(0.0, t_end, n)

    g, e, sz, sm = _two_level(qt)
    sx = e * g.dag() + g * e.dag()
    sy = -1j * e * g.dag() + 1j * g * e.dag()
    c_ops = [math.sqrt(1.0 / T1) * sm]
    if Tphi:
        c_ops.append(math.sqrt(0.5 * gamma_phi) * sz)

    # T1: decaimiento desde |e>
    r1 = qt.mesolve(0 * sz, e, t, c_ops, e_ops=[e * e.dag()], options=_OPTS)
    pe = np.real(np.asarray(r1.expect[0]))
    T1_fit = _fit_decay(t, pe)

    # T2 (Ramsey libre): |coherencia| = sqrt(<sx>^2+<sy>^2) = exp(-t/T2)
    plus = (g + e).unit()
    H = TWO_PI * 0.5 * delta * sz
    r2 = qt.mesolve(H, plus, t, c_ops, e_ops=[sx, sy], options=_OPTS)
    cx = np.real(np.asarray(r2.expect[0]))
    cy = np.real(np.asarray(r2.expect[1]))
    coh = np.sqrt(cx ** 2 + cy ** 2)
    T2_fit = _fit_decay(t, coh)

    out = {
        "mode": "relaxation",
        "units": {"time": "ns", "freq": "GHz (ciclico)"},
        "T1_input_ns": T1,
        "T1_fit_ns": T1_fit,
        "T1_rel_error": abs(T1_fit - T1) / T1,
        "Tphi_input_ns": Tphi,
        "T2_expected_ns": T2_expected,
        "T2_fit_ns": T2_fit,
        "T2_rel_error": abs(T2_fit - T2_expected) / T2_expected,
        "note": "1/T2 = 1/(2*T1) + 1/Tphi; sin Tphi, T2 = 2*T1 (limite por T1)",
    }
    if params.get("return_series", True):
        out["t_ns"] = _lst(t)
        out["P_excited"] = _lst(pe)
        out["ramsey_sx"] = _lst(cx)
        out["ramsey_coherence"] = _lst(coh)
    return out


# ---------------------------------------------------------------- validate
def validate():
    checks = []

    def add(name, ok, detail):
        checks.append({"name": name, "passed": bool(ok), "detail": detail})

    # 1-2) Rabi vs analitico (resonante y detuned)
    r = compute_rabi({"rabi_freq_GHz": 0.05, "detuning_GHz": 0.0, "n_points": 201})
    add("rabi_resonant_matches_analytic", r["max_abs_error_vs_analytic"] < 1e-6,
        f"err={r['max_abs_error_vs_analytic']:.2e}, Pmax={r['max_excited_population']:.6f}")
    r = compute_rabi({"rabi_freq_GHz": 0.05, "detuning_GHz": 0.03, "n_points": 201})
    add("rabi_detuned_matches_analytic",
        r["max_abs_error_vs_analytic"] < 1e-6
        and abs(r["max_excited_population"] - r["analytic_max_population"]) < 1e-3,
        f"err={r['max_abs_error_vs_analytic']:.2e}, Pmax={r['max_excited_population']:.4f} "
        f"vs {r['analytic_max_population']:.4f}")
    r = compute_rabi({"rabi_freq_GHz": 0.05, "T1_ns": 40.0, "Tphi_ns": 60.0,
                      "t_end_ns": 100.0, "n_points": 101})
    add("rabi_with_decay_bounded", 0.0 <= r["max_excited_population"] < 1.0 - 1e-3,
        f"Pmax={r['max_excited_population']:.4f}")

    # 3) JC: splitting resonante = 2g y dinamica cos^2(2*pi*g*t)
    j = compute_jaynes_cummings({"wc_GHz": 7.0, "wq_GHz": 7.0, "g_GHz": 0.1, "N": 8, "n_points": 101})
    t = np.asarray(j["t_ns"])
    cos2 = np.cos(TWO_PI * 0.1 * t) ** 2
    add("jc_resonant_splitting_2g", abs(j["splitting_GHz"] - 0.2) < 1e-9,
        f"splitting={j['splitting_GHz']:.12f}")
    add("jc_vacuum_rabi_dynamics",
        float(np.max(np.abs(np.asarray(j["P_qubit_excited"]) - cos2))) < 1e-5,
        f"err={float(np.max(np.abs(np.asarray(j['P_qubit_excited']) - cos2))):.2e}")
    j = compute_jaynes_cummings({"wc_GHz": 7.0, "wq_GHz": 6.2, "g_GHz": 0.1, "N": 8, "n_points": 21})
    add("jc_detuned_matches_analytic",
        abs(j["E_minus_GHz"] - j["analytic_E_minus_GHz"]) < 1e-9
        and abs(j["E_plus_GHz"] - j["analytic_E_plus_GHz"]) < 1e-9,
        f"E-={j['E_minus_GHz']:.9f}, E+={j['E_plus_GHz']:.9f}")
    j = compute_jaynes_cummings({"wc_GHz": 7.0, "wq_GHz": 7.0, "g_GHz": 0.1, "N": 8,
                                 "kappa_per_ns": 0.05, "gamma_per_ns": 0.01, "n_points": 101})
    add("jc_loss_decays_excitation", j["P_qubit_excited"][-1] < 1.0 and max(j["photon_number"]) <= 1.0 + 1e-6,
        f"P_end={j['P_qubit_excited'][-1]:.4f}")

    # 4) Transmon
    tm = compute_transmon({"EJ_GHz": 20.0, "EC_GHz": 0.2})
    add("transmon_f01_vs_sqrt8EJEC", tm["f01_rel_diff_vs_approx"] < 0.02,
        f"f01={tm['f01_GHz']:.4f}, rel_diff={tm['f01_rel_diff_vs_approx']:.4f}")
    add("transmon_anharmonicity_approx_minus_EC",
        abs(tm["anharmonicity_GHz"] + 0.2) / 0.2 < 0.10,
        f"alpha={tm['anharmonicity_GHz']:.4f} (esperado ~-0.2)")
    add("transmon_charge_dispersion_small", tm["charge_dispersion_f01_GHz"] < 1e-3,
        f"disp={tm['charge_dispersion_f01_GHz']:.2e} GHz")
    cpb = compute_transmon({"EJ_GHz": 0.2, "EC_GHz": 0.2})
    add("cpb_charge_dispersion_large", cpb["charge_dispersion_f01_GHz"] > 0.1,
        f"disp={cpb['charge_dispersion_f01_GHz']:.3f} GHz (EJ/EC=1)")
    t_lo = compute_transmon({"EJ_GHz": 20.0, "EC_GHz": 0.2, "ncut": 15})
    t_hi = compute_transmon({"EJ_GHz": 20.0, "EC_GHz": 0.2, "ncut": 40})
    add("transmon_ncut_converged", abs(t_lo["f01_GHz"] - t_hi["f01_GHz"]) < 1e-9,
        f"diff={abs(t_lo['f01_GHz'] - t_hi['f01_GHz']):.2e}")

    # 5) Relajacion T1/T2
    rl = compute_relaxation({"T1_ns": 50.0, "Tphi_ns": 80.0, "n_points": 400, "return_series": False})
    add("relaxation_T1_fit", rl["T1_rel_error"] < 0.01,
        f"T1_fit={rl['T1_fit_ns']:.3f} ns (input 50)")
    add("relaxation_T2_fit", rl["T2_rel_error"] < 0.01,
        f"T2_fit={rl['T2_fit_ns']:.3f} ns (esperado {rl['T2_expected_ns']:.3f})")

    npass = sum(1 for c in checks if c["passed"])
    return {
        "mode": "validate",
        "validation_passed": bool(npass == len(checks)),
        "n_checks": len(checks),
        "n_passed": npass,
        "checks": checks,
    }


# ----------------------------------------------------------- schema + run
MODES = ["rabi", "jaynes_cummings", "transmon", "relaxation", "validate"]

SCHEMA = {
    "name": TOOL_NAME,
    "description": (
        "Mecanica cuantica de sistemas abiertos con QuTiP (qubit/resonador, transmon, decoherencia). "
        "Unidades: frecuencias en GHz ciclicos, tiempos en ns, tasas en 1/ns. "
        "Claves de 'params' por modo -> "
        "rabi: rabi_freq_GHz, detuning_GHz, T1_ns, Tphi_ns, t_end_ns, n_points. "
        "jaynes_cummings: wc_GHz, wq_GHz, g_GHz (requeridos), N, kappa_per_ns, gamma_per_ns, t_end_ns, n_points. "
        "transmon: EJ_GHz, EC_GHz (requeridos), ng, ncut, n_levels. "
        "relaxation: T1_ns (requerido), Tphi_ns, detuning_GHz, t_end_ns, n_points. "
        "Todos aceptan return_series=false para omitir las series temporales. "
        "validate: sin params, autotest contra soluciones analiticas."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {"type": "string", "enum": MODES, "description": "Modo de calculo"},
            "params": {"type": "object", "description": "Parametros del modo (ver descripcion de la tool)"},
        },
        "required": ["mode"],
    },
}

_DISPATCH = {
    "rabi": compute_rabi,
    "jaynes_cummings": compute_jaynes_cummings,
    "transmon": compute_transmon,
    "relaxation": compute_relaxation,
}


def run(arguments=None, **kwargs):
    args = dict(arguments or {})
    args.update(kwargs)
    mode = args.pop("mode", "validate")
    params = args.pop("params", None)
    if params is None:
        params = args  # parametros planos al nivel superior
    if mode == "validate":
        return validate()
    if mode not in _DISPATCH:
        raise ValueError(f"modo invalido '{mode}' (validos: {', '.join(MODES)})")
    return _DISPATCH[mode](params)


run.SCHEMA = SCHEMA

# ------------------------------------------------- auto-registro (tool_registry)
# Intenta las firmas mas comunes de register_tool; si ninguna calza, no rompe el import.
try:
    from tool_registry import register_tool as _register_tool  # type: ignore
except Exception:  # corriendo suelto o sin registry
    _register_tool = None

if _register_tool is not None:
    for _call in (
        lambda: _register_tool(TOOL_NAME, SCHEMA, run),
        lambda: _register_tool(name=TOOL_NAME, schema=SCHEMA, handler=run),
        lambda: _register_tool(SCHEMA, run),
        lambda: _register_tool(run),
    ):
        try:
            _call()
            break
        except TypeError:
            continue


if __name__ == "__main__":
    import json
    print(json.dumps(validate(), indent=2, ensure_ascii=False))
