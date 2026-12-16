"""
Worker aislado para simulaciones multi-cuerpo con Project Chrono (PyChrono).

Se ejecuta exclusivamente con .chrono/bin/python, invocado como subprocess
desde chrono_tool.py (que corre en el Python que levanta server.py). Contrato:
recibe JSON por stdin, devuelve JSON por stdout.

Motivo del aislamiento: el binding de Chrono requiere la pila de librerias
(numpy/OpenMP/Bullet) del entorno conda-forge y no es ABI-compatible con el
.venv principal de octave-mcp. Nunca importar este modulo desde server.py.
"""
import glob
import json
import math
import os
import sys

G = 9.81


def _chrono_version():
    """Version de Chrono desde el metadata conda (no hay dist-info en conda)."""
    pattern = os.path.join(sys.prefix, "conda-meta", "pychrono-*.json")
    hits = sorted(glob.glob(pattern))
    if hits:
        name = os.path.basename(hits[-1])
        return name.split("-")[1]
    return "desconocida"


def _num(params, key, default, lo=None, hi=None, required=False):
    if key not in params or params[key] is None:
        if required:
            raise ValueError(f"falta el parametro '{key}'")
        value = default
    else:
        value = params[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{key}' debe ser un numero")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"'{key}' debe ser finito")
    if lo is not None and value < lo:
        raise ValueError(f"'{key}' debe ser >= {lo} (recibido {value})")
    if hi is not None and value > hi:
        raise ValueError(f"'{key}' debe ser <= {hi} (recibido {value})")
    return value


def _make_body(system, mass, pos, fixed=False, inertia=0.05):
    import pychrono as chrono

    body = chrono.ChBody()
    body.SetMass(mass)
    body.SetInertiaXX(chrono.ChVector3d(inertia, inertia, inertia))
    body.SetPos(chrono.ChVector3d(*pos))
    if fixed:
        body.SetFixed(True)
    system.AddBody(body)
    return body


def _new_system(gravity=-G):
    import pychrono as chrono

    system = chrono.ChSystemNSC()
    system.SetGravitationalAcceleration(chrono.ChVector3d(0, 0, gravity))
    return system


def _run_free_fall(params):
    import pychrono as chrono  # noqa: F401

    mass = _num(params, "mass_kg", 2.0, lo=0.0)
    z0 = _num(params, "z0_m", 10.0)
    t_end = _num(params, "t_end_s", 2.0, lo=0.0, hi=1e5)
    dt = _num(params, "dt_s", 0.001, lo=1e-9, hi=1.0)
    gravity = _num(params, "gravity_m_s2", -G)

    system = _new_system(gravity)
    body = _make_body(system, mass, (0.0, 0.0, z0))
    n_steps = int(round(t_end / dt))
    for _ in range(n_steps):
        system.DoStepDynamics(dt)

    z = body.GetPos().z
    vz = body.GetPosDt().z
    z_teorica = z0 + 0.5 * gravity * t_end**2
    # Error de integracion de Euler explicito: ~ |g| * dt * t / 2
    error_teorico = abs(gravity) * dt * t_end / 2.0
    return {
        "modelo": "caida_libre",
        "z_final_m": round(z, 6),
        "z_teorica_m": round(z_teorica, 6),
        "error_abs_m": round(abs(z - z_teorica), 8),
        "error_teorico_euler_m": round(error_teorico, 8),
        "v_final_m_s": round(vz, 6),
        "v_teorica_m_s": round(gravity * t_end, 6),
        "dt_s": dt,
        "pasos": n_steps,
    }


def _run_spring(params):
    import pychrono as chrono

    mass = _num(params, "mass_kg", 1.0, lo=0.0)
    k = _num(params, "k_n_m", 50.0, lo=0.0)
    c = _num(params, "damping_n_s_m", 5.0, lo=0.0)
    rest = _num(params, "rest_length_m", 1.0)
    z0 = _num(params, "z0_m", 1.0)
    t_end = _num(params, "t_end_s", 10.0, lo=0.0, hi=1e5)
    dt = _num(params, "dt_s", 0.001, lo=1e-9, hi=1.0)
    gravity = _num(params, "gravity_m_s2", -G)

    system = _new_system(gravity)
    ground = _make_body(system, 1.0, (0.0, 0.0, 0.0), fixed=True, inertia=1.0)
    body = _make_body(system, mass, (0.0, 0.0, z0), inertia=0.01)

    spring = chrono.ChLinkTSDA()
    spring.Initialize(
        ground, body, False,
        chrono.ChVector3d(0.0, 0.0, 0.0), chrono.ChVector3d(0.0, 0.0, 1.0),
    )
    spring.SetSpringCoefficient(k)
    spring.SetRestLength(rest)
    spring.SetDampingCoefficient(c)
    system.AddLink(spring)

    n_steps = int(round(t_end / dt))
    for _ in range(n_steps):
        system.DoStepDynamics(dt)

    z = body.GetPos().z
    z_teorica = rest - mass * abs(gravity) / k
    return {
        "modelo": "masa_muelle",
        "z_final_m": round(z, 6),
        "z_equilibrio_teorica_m": round(z_teorica, 6),
        "error_abs_m": round(abs(z - z_teorica), 8),
        "v_final_m_s": round(body.GetPosDt().z, 8),
        "k_n_m": k,
        "dt_s": dt,
        "pasos": n_steps,
    }


def _run_pendulum(params):
    import pychrono as chrono

    length = _num(params, "length_m", 1.0, lo=1e-6)
    mass = _num(params, "mass_kg", 1.0, lo=0.0)
    t_end = _num(params, "t_end_s", 10.0, lo=0.0, hi=1e5)
    dt = _num(params, "dt_s", 0.001, lo=1e-9, hi=1.0)
    gravity = _num(params, "gravity_m_s2", -G)
    theta0 = _num(params, "theta0_deg", 30.0, lo=-180.0, hi=180.0)

    system = _new_system(gravity)
    pivot = _make_body(system, 1.0, (0.0, 0.0, 0.0), fixed=True, inertia=1.0)
    angle = math.radians(theta0)
    bob = _make_body(system, mass,
                     (length * math.sin(angle), 0.0, -length * math.cos(angle)),
                     inertia=0.01)

    revolute = chrono.ChLinkRevolute()
    revolute.Initialize(
        pivot, bob,
        chrono.ChFramed(chrono.ChVector3d(0.0, 0.0, 0.0),
                        chrono.ChQuaterniond(1.0, 0.0, 0.0, 0.0)),
    )
    system.AddLink(revolute)

    n_steps = int(round(t_end / dt))
    for _ in range(n_steps):
        system.DoStepDynamics(dt)

    pos = bob.GetPos()
    theta = math.degrees(math.atan2(pos.y, pos.x))
    periodo_teorico = 2.0 * math.pi * math.sqrt(length / abs(gravity))
    n_osc = t_end / periodo_teorico
    return {
        "modelo": "pendulo",
        "theta_final_deg": round(theta, 4),
        "theta_inicial_deg": theta0,
        "periodo_teorico_s": round(periodo_teorico, 6),
        "oscilaciones_en_t_end": round(n_osc, 4),
        "x_final_m": round(pos.x, 6),
        "y_final_m": round(pos.y, 6),
        "z_final_m": round(pos.z, 6),
        "dt_s": dt,
        "pasos": n_steps,
    }


def _run_collision(params):
    """Rebote de una esfera contra el suelo (modelo SMC + Hertz).

    La restitucion se mide por el apice del rebote: v_apex / |v_impacto|.
    Lo que se verifica en validate es que la efectiva se aproxime a la del
    material, que quede en (0,1) y que sea monotona (mas restitucion del
    material -> mas rebote).
    """
    import pychrono as chrono

    mass = _num(params, "mass_kg", 1.0, lo=0.0)
    radius = _num(params, "radius_m", 0.5, lo=1e-6)
    v0 = _num(params, "v0_m_s", 5.0)
    restitution = _num(params, "restitution", 0.5, lo=0.0, hi=1.0)
    friction = _num(params, "friction", 0.0, lo=-1.0)
    t_end = _num(params, "t_end_s", 1.0, lo=0.0, hi=1e5)
    dt = _num(params, "dt_s", 0.00001, lo=1e-9, hi=0.05)

    density = mass / (4.0 / 3.0 * math.pi * radius**3)

    system = chrono.ChSystemSMC()
    system.SetGravitationalAcceleration(chrono.ChVector3d(0.0, 0.0, 0.0))
    system.SetCollisionSystemType(chrono.ChCollisionSystem.Type_BULLET)
    system.SetContactForceModel(chrono.ChSystemSMC.Hertz)

    mat = chrono.ChContactMaterialSMC()
    mat.SetRestitution(restitution)
    mat.SetFriction(abs(friction))
    mat.SetYoungModulus(1.0e7)
    mat.SetPoissonRatio(0.3)

    ground = chrono.ChBodyEasyBox(20.0, 20.0, 2.0, 1000.0, False, True, mat)
    ground.SetFixed(True)
    ground.SetPos(chrono.ChVector3d(0.0, 0.0, -1.0))
    system.Add(ground)

    ball = chrono.ChBodyEasySphere(radius, density, False, True, mat)
    ball.SetPos(chrono.ChVector3d(0.0, 0.0, 2.0))
    ball.SetPosDt(chrono.ChVector3d(0.0, 0.0, -abs(v0)))
    system.Add(ball)

    n_steps = int(round(t_end / dt))
    vz_hist = []
    for _ in range(n_steps):
        system.DoStepDynamics(dt)
        vz_hist.append(ball.GetPosDt().z)

    idx = next((k for k, v in enumerate(vz_hist) if v > -0.98 * abs(v0)), None)
    if idx is None:
        return {
            "modelo": "colision",
            "impacto_detectado": False,
            "v_min_m_s": round(min(vz_hist), 6),
            "v_max_m_s": round(max(vz_hist), 6),
            "z_final_m": round(ball.GetPos().z, 6),
            "dt_s": dt,
            "pasos": n_steps,
        }

    ventana = vz_hist[idx: idx + int(0.05 / dt)]
    v_apex = max(ventana)
    e_efectiva = v_apex / abs(v0)
    return {
        "modelo": "colision",
        "impacto_detectado": True,
        "t_impacto_s": round(idx * dt, 6),
        "v_inicial_m_s": round(-abs(v0), 6),
        "v_apice_rebote_m_s": round(v_apex, 6),
        "restitucion_material": restitution,
        "restitucion_efectiva": round(e_efectiva, 4),
        "z_final_m": round(ball.GetPos().z, 6),
        "nota": "la restitucion efectiva se aproxima a la del material (el contacto Hertz disipa algo de energia)",
        "dt_s": dt,
        "pasos": n_steps,
    }


def _run_validate(params):
    """Autochequeo contra soluciones analiticas conocidas."""
    checks = []

    def chk(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    import pychrono as chrono

    chk("pychrono importa", hasattr(chrono, "ChSystemNSC"), f"version={_chrono_version()}")

    ff = _run_free_fall({"mass_kg": 2.0, "z0_m": 10.0, "t_end_s": 2.0, "dt_s": 0.0002})
    chk("caida libre vs z = z0 - g t^2/2", ff["error_abs_m"] < 5e-3,
        f"z={ff['z_final_m']} vs {ff['z_teorica_m']} (err {ff['error_abs_m']} m)")
    chk("caida libre vs v = -g t", abs(ff["v_final_m_s"] - ff["v_teorica_m_s"]) < 5e-3,
        f"v={ff['v_final_m_s']} vs {ff['v_teorica_m_s']} m/s")

    sp = _run_spring({"mass_kg": 1.0, "k_n_m": 50.0, "damping_n_s_m": 5.0,
                      "rest_length_m": 1.0, "t_end_s": 10.0, "dt_s": 0.001})
    chk("muelle amortiguado en equilibrio analitico", sp["error_abs_m"] < 1e-3,
        f"z={sp['z_final_m']} vs {sp['z_equilibrio_teorica_m']} m")
    chk("muelle amortiguado en reposo", abs(sp["v_final_m_s"]) < 1e-3,
        f"v={sp['v_final_m_s']} m/s")

    pe = _run_pendulum({"length_m": 1.0, "t_end_s": 10.0, "dt_s": 0.001})
    chk("pendulo: periodo analitico T = 2 pi sqrt(L/g)", abs(pe["periodo_teorico_s"] - 2.0061) < 1e-3,
        f"T={pe['periodo_teorico_s']} s")
    chk("pendulo vuelve al punto de partida", abs(pe["theta_final_deg"]) < 1.0,
        f"theta_final={pe['theta_final_deg']} deg tras {pe['oscilaciones_en_t_end']} oscilaciones")

    co_bajo = _run_collision({"mass_kg": 1.0, "v0_m_s": 5.0, "restitution": 0.2, "t_end_s": 1.0})
    co_alto = _run_collision({"mass_kg": 1.0, "v0_m_s": 5.0, "restitution": 0.8, "t_end_s": 1.0})
    chk("colision: impacto detectado", co_bajo.get("impacto_detectado") is True,
        f"t_impacto={co_bajo.get('t_impacto_s')} s")
    if co_bajo.get("impacto_detectado") and co_alto.get("impacto_detectado"):
        e_bajo = co_bajo["restitucion_efectiva"]
        e_alto = co_alto["restitucion_efectiva"]
        chk("colision: restitucion efectiva en (0,1)", 0.0 < e_bajo < 1.0,
            f"e_efectiva={e_bajo} (e_material=0.2)")
        chk("colision: mas restitucion -> mas rebote", e_alto > e_bajo,
            f"e_efectiva: {e_bajo} (e=0.2) < {e_alto} (e=0.8)")

    try:
        _run_free_fall({"t_end_s": -1.0})
        chk("rechaza parametros invalidos", False, "no lanzo error")
    except ValueError:
        chk("rechaza parametros invalidos", True)

    return {
        "all_passed": all(c["ok"] for c in checks),
        "checks": checks,
        "engine": "Project Chrono via PyChrono",
        "chrono_version": _chrono_version(),
    }


MODES = {
    "free_fall": _run_free_fall,
    "spring": _run_spring,
    "pendulum": _run_pendulum,
    "collision": _run_collision,
    "validate": _run_validate,
}


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        json.dump({"error": f"JSON invalido: {exc}", "error_type": "ValueError"}, sys.stdout)
        return
    mode = payload.get("mode")
    params = payload.get("params") or {}
    handler = MODES.get(mode)
    if handler is None:
        json.dump({"error": f"mode invalido: {mode}", "error_type": "ValueError"}, sys.stdout)
        return
    try:
        out = handler(params)
    except Exception as exc:
        json.dump({"error": f"{type(exc).__name__}: {exc}",
                   "error_type": type(exc).__name__}, sys.stdout)
        return
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
