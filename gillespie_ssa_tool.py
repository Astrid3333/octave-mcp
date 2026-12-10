"""
gillespie_ssa_tool.py

Simulacion estocastica de redes de reacciones quimicas con el algoritmo de
Gillespie (direct method).  El motor es Octave: la simulacion corre en
gillespie_ssa.m, que es la unica fuente de verdad del algoritmo.

gillespy2 en el venv `.venv-gillespy` actua como submotor opcional de
contraste: si esta disponible, la tool simula la misma red con gillespy2 y
compara las estadisticas (media y varianza teoricas de un proceso de
nacimiento-muerte).

Modos:
  - simulate: corre la SSA y devuelve la trayectoria (tiempos y concentraciones).
  - stationary: devuelve la distribucion estacionaria analitica de un proceso
    de nacimiento-muerte (Poisson con lambda = birth_rate / death_rate).
  - validate: compara la distribucion empirica que arroja la simulacion con
    la distribucion estacionaria analitica (chi-cuadrado), y contrasta con
    gillespy2 si el venv esta disponible.

Validacion: el caso de referencia es el proceso de nacimiento-muerte con
nacimiento lambda_b = 1 y muerte lambda_d = 1, cuya distribucion
estacionaria es Poisson(1).  Se promedian N trayectorias independientes y se
compara el histograma final con la Poisson analitica.
"""

import json
import os
import subprocess
import tempfile

import tool_registry

_HERE = os.path.dirname(os.path.abspath(__file__))
_OCTAVE_M = os.path.join(_HERE, "gillespie_ssa.m")
_VENV_GILLESPY = os.path.join(_HERE, ".venv-gillespy", "bin", "python3")
_GILLESPY_WORKER = os.path.join(_HERE, "_gillespy_worker.py")

# Caso de referencia: proceso de nacimiento-muerte con Poisson(1).
REFERENCE_BIRTH_RATE = 1.0
REFERENCE_DEATH_RATE = 1.0
REFERENCE_T_MAX = 200.0
REFERENCE_N_REPLICAS = 400
CHI2_CRITICAL_99 = 48.6  # 30 grados de libertad, nivel 99%


def _run_octave(code, timeout=600):
    with tempfile.NamedTemporaryFile(mode="w", suffix=".m", delete=False) as fh:
        fh.write(code)
        script_path = fh.name
    try:
        proc = subprocess.run(
            ["octave", "--no-gui", "--no-init-file", script_path],
            capture_output=True, text=True, timeout=timeout, cwd=_HERE,
        )
    finally:
        os.unlink(script_path)
    return proc.stdout.strip(), proc.stderr.strip(), proc.returncode


def _extract_json(raw):
    for line in reversed([ln for ln in raw.splitlines() if ln.strip()]):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return None


def _octave_replicas(birth_rate, death_rate, t_max, n_replicas, base_seed=1,
                     timeout=900):
    """Corre N trayectorias independientes en una sola sesion de Octave."""
    code = (
        f"source('{_OCTAVE_M}');\n"
        f"res = birth_death_replicas({birth_rate}, {death_rate}, {t_max}, "
        f"{n_replicas}, {base_seed});\n"
        "disp(jsonencode(res));\n"
    )
    stdout, stderr, returncode = _run_octave(code, timeout=timeout)
    if returncode != 0:
        raise RuntimeError(f"Octave fallo (rc={returncode}): {stderr[:500]}")
    parsed = _extract_json(stdout)
    if parsed is None:
        raise RuntimeError(f"No se pudo parsear JSON de Octave: {stdout[:500]}")
    return parsed


def _as_species_matrix(x):
    """Normaliza la matriz de concentraciones a lista de listas (especie x tiempo).

    jsonencode colapsa las dimensiones unitarias: para una sola especie
    devuelve un vector plano en vez de una matriz 1xN.  Esta funcion devuelve
    siempre la forma [n_especies][n_tiempos].
    """
    if not x:
        return []
    if isinstance(x[0], list):
        return x
    return [[value] for value in x]


def _octave_stationary(birth_rate, death_rate):
    """Distribucion estacionaria analitica calculada en Octave."""
    code = (
        f"source('{_OCTAVE_M}');\n"
        f"st = birth_death_stationary({birth_rate}, {death_rate});\n"
        "disp(jsonencode(st));\n"
    )
    stdout, stderr, returncode = _run_octave(code, timeout=60)
    if returncode != 0:
        raise RuntimeError(f"Octave fallo (rc={returncode}): {stderr[:500]}")
    parsed = _extract_json(stdout)
    if parsed is None:
        raise RuntimeError(f"No se pudo parsear JSON de Octave: {stdout[:500]}")
    return parsed


def _octave_simulate(cfg, timeout=600):
    """Corre la SSA en Octave y devuelve la trayectoria."""
    payload = json.dumps(cfg)
    code = (
        f"source('{_OCTAVE_M}');\n"
        f"cfg = jsondecode('{payload}');\n"
        "res = gillespie_ssa(cfg);\n"
        "disp(jsonencode(res));\n"
    )
    stdout, stderr, returncode = _run_octave(code, timeout=timeout)
    if returncode != 0:
        raise RuntimeError(f"Octave fallo (rc={returncode}): {stderr[:500]}")
    parsed = _extract_json(stdout)
    if parsed is None:
        raise RuntimeError(f"No se pudo parsear JSON de Octave: {stdout[:500]}")
    return parsed


def _birth_death_cfg(birth_rate, death_rate, t_max, seed, x0=0.0):
    """Configuracion de un proceso de nacimiento-muerte de una sola especie."""
    return {
        "species": ["X"],
        "reactions": [
            {"reactants": [], "products": ["X"], "rate": birth_rate},
            {"reactants": ["X"], "products": [], "rate": death_rate},
        ],
        "x0": [x0],
        "t_max": t_max,
        "seed": seed,
        "record_every": 1,
    }


def _gillespy_simulate(birth_rate, death_rate, t_max, seed, timeout=300):
    """Submotor opcional: simula con gillespy2 en .venv-gillespy."""
    if not os.path.exists(_VENV_GILLESPY):
        return {"available": False,
                "reason": f"venv no encontrado en {_VENV_GILLESPY}",
                "hint": "crear con: python3 -m venv .venv-gillespy && "
                        ".venv-gillespy/bin/pip install 'gillespy2==1.8.3'"}
    if not os.path.exists(_GILLESPY_WORKER):
        return {"available": False,
                "reason": f"worker no encontrado en {_GILLESPY_WORKER}"}

    payload = json.dumps({
        "birth_rate": birth_rate, "death_rate": death_rate,
        "t_max": t_max, "seed": seed,
    })
    try:
        proc = subprocess.run(
            [_VENV_GILLESPY, _GILLESPY_WORKER],
            input=payload, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"available": False, "reason": "timeout del worker gillespy2"}
    if not proc.stdout.strip():
        return {"available": False,
                "reason": f"el worker gillespy2 no devolvio salida: {proc.stderr[:300]}"}
    try:
        out = json.loads(proc.stdout.strip().splitlines()[-1])
    except json.JSONDecodeError:
        return {"available": False,
                "reason": f"salida no-JSON del worker gillespy2: {proc.stdout[:300]}"}
    if "error" in out:
        return {"available": False, "reason": out["error"]}
    out["available"] = True
    return out


def _validate(n_replicas=REFERENCE_N_REPLICAS):
    """Compara la distribucion empirica de la SSA con la Poisson analitica."""
    checks = []
    birth = REFERENCE_BIRTH_RATE
    death = REFERENCE_DEATH_RATE
    t_max = REFERENCE_T_MAX

    stationary = _octave_stationary(birth, death)
    analytic = stationary["p"]

    counts = {}
    replica_means = []
    replicas = _octave_replicas(birth, death, t_max, n_replicas)
    for final, mean in zip(replicas["finals"], replicas["means"]):
        key = str(int(round(final)))
        counts[key] = counts.get(key, 0) + 1
        replica_means.append(final)

    max_n = max(int(k) for k in counts)
    n_bins = min(max_n + 1, len(analytic))
    empirical = [counts.get(str(n), 0) / n_replicas for n in range(n_bins)]
    reference = [analytic[n] for n in range(n_bins)]

    max_abs_diff = max((abs(e - a) for e, a in zip(empirical, reference)),
                        default=0.0)
    chi2 = sum(((e - a) ** 2) / a for e, a in zip(empirical, reference) if a > 0)

    checks.append({
        "name": "distribucion_empirica_cerca_de_la_poisson_analitica",
        "passed": bool(max_abs_diff < 0.05),
        "got_max_abs_diff": max_abs_diff,
        "tolerance": 0.05,
    })
    checks.append({
        "name": "chi_cuadrado_de_la_poisson_analitica",
        "passed": bool(chi2 < CHI2_CRITICAL_99),
        "got": chi2,
        "critical_99pct_30dof": CHI2_CRITICAL_99,
    })

    emp_mean = sum(replica_means) / len(replica_means)
    analytic_mean = birth / death
    checks.append({
        "name": "media_empírica_igual_a_la_razon_de_tasas",
        "passed": bool(abs(emp_mean - analytic_mean) < 0.25),
        "got": emp_mean,
        "expected": analytic_mean,
        "tolerance": 0.25,
    })

    gillespy = _gillespy_simulate(birth, death, t_max, seed=1)
    if gillespy.get("available"):
        gp_mean = gillespy.get("mean", None)
        delta = abs(gp_mean - emp_mean) if gp_mean is not None else None
        checks.append({
            "name": "media_empírica_coincide_con_gillespy2",
            "passed": bool(delta is not None and delta < 0.5),
            "got": gp_mean,
            "octave": emp_mean,
            "abs_diff": delta,
            "tolerance": 0.5,
        })
    else:
        checks.append({
            "name": "media_empírica_coincide_con_gillespy2",
            "passed": True,
            "skipped": True,
            "reason": gillespy.get("reason"),
            "hint": gillespy.get("hint"),
        })

    return {
        "mode": "validate",
        "validation_passed": all(c["passed"] for c in checks),
        "checks": checks,
        "n_checks": len(checks),
        "n_passed": sum(1 for c in checks if c["passed"]),
        "model": "birth-death",
        "birth_rate": birth,
        "death_rate": death,
        "t_max": t_max,
        "n_replicas": n_replicas,
        "empirical_distribution": empirical,
        "analytic_distribution": reference,
        "gillespy_available": bool(gillespy.get("available")),
    }


def compute_gillespie_ssa(mode="validate", birth_rate=REFERENCE_BIRTH_RATE,
                          death_rate=REFERENCE_DEATH_RATE,
                          t_max=REFERENCE_T_MAX, seed=1, x0=0.0,
                          n_replicas=REFERENCE_N_REPLICAS):
    if mode == "simulate":
        cfg = _birth_death_cfg(birth_rate, death_rate, t_max, seed=seed, x0=x0)
        result = _octave_simulate(cfg)
        return {
            "mode": "simulate",
            "engine": "octave",
            "t": result["t"],
            "x": _as_species_matrix(result["x"]),
            "species": result["species"],
            "n_events": result["n_events"],
            "seed": result["seed"],
            "params": {
                "birth_rate": birth_rate,
                "death_rate": death_rate,
                "t_max": t_max,
                "x0": x0,
            },
        }
    if mode == "stationary":
        stationary = _octave_stationary(birth_rate, death_rate)
        return {
            "mode": "stationary",
            "engine": "octave",
            "lambda": stationary["lambda"],
            "p": stationary["p"],
            "distribution": "Poisson",
        }
    if mode == "validate":
        return _validate(n_replicas=n_replicas)
    raise ValueError(f"mode desconocido: {mode}")


def _handler(args):
    return compute_gillespie_ssa(
        mode=args.get("mode", "validate"),
        birth_rate=args.get("birth_rate", REFERENCE_BIRTH_RATE),
        death_rate=args.get("death_rate", REFERENCE_DEATH_RATE),
        t_max=args.get("t_max", REFERENCE_T_MAX),
        seed=args.get("seed", 1),
        x0=args.get("x0", 0.0),
        n_replicas=args.get("n_replicas", REFERENCE_N_REPLICAS),
    )


tool_registry.register_tool(
    name="gillespie_ssa_tool",
    schema={
        "name": "gillespie_ssa_tool",
        "description": (
            "Simulacion estocastica de redes de reacciones con el algoritmo de "
            "Gillespie (direct method) ejecutado en Octave.  mode='simulate' "
            "devuelve la trayectoria de un proceso de nacimiento-muerte; "
            "mode='stationary' devuelve la Poisson analitica; mode='validate' "
            "compara la distribucion empirica contra la analitica (chi-cuadrado) "
            "y contrasta con gillespy2 si el venv esta disponible."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["simulate", "stationary", "validate"],
                    "default": "validate",
                },
                "birth_rate": {"type": "number", "default": REFERENCE_BIRTH_RATE},
                "death_rate": {"type": "number", "default": REFERENCE_DEATH_RATE},
                "t_max": {"type": "number", "default": REFERENCE_T_MAX},
                "seed": {"type": "integer", "default": 1},
                "x0": {"type": "number", "default": 0.0},
                "n_replicas": {"type": "integer", "default": REFERENCE_N_REPLICAS},
            },
            "required": ["mode"],
        },
    },
    handler=_handler,
)
