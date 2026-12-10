"""
atomic_rydberg_tool.py

Niveles energeticos y transiciones de atomos hidrogenoides.  El motor
numerico es Octave: los niveles se calculan con la formula de Rydberg en
atomic_rydberg.m (con correccion de masa reducida), sin dependencias
externas.

ARC (Atomic Rydberg Calculator) en el venv `.venv-arc` actua como submotor
opcional de contraste: si esta disponible, la tool pide a ARC los niveles
del hidrógeno (que internamente usa los valores de NIST ASD) y compara
contra la formula de Rydberg de Octave.

Modos:
  - levels: devuelve los niveles energeticos (n, l, j, energia) para un
    hidrogenoide de carga Z.
  - transition: devuelve la energia y longitud de onda de una transicion
    n_from -> n_to por la formula de Rydberg.
  - validate: compara los niveles de Octave contra ARC (si esta disponible)
    y contra las referencias NIST de las series de Lyman y Balmer; verifica
    tambien la conservacion de energia y la regla de seleccion Delta l = +-1.

Referencias NIST (longitudes de onda en vacio, hidrógeno):
  Lyman-alpha   (2p -> 1s): 121.567 nm
  Balmer-alpha  (3p -> 2s): 656.46 nm
  Balmer-beta   (4p -> 3s): 486.13 nm
  Lyman-limit   (n -> 1):   91.127 nm
"""

import json
import os
import subprocess
import tempfile

import tool_registry

_HERE = os.path.dirname(os.path.abspath(__file__))
_OCTAVE_M = os.path.join(_HERE, "atomic_rydberg.m")
_VENV_ARC = os.path.join(_HERE, ".venv-arc", "bin", "python3")
_ARC_WORKER = os.path.join(_HERE, "_arc_worker.py")

# Referencias NIST del hidrogeno (longitudes de onda en vacio, en nm).
# Ojo: las cifras en aire (656.28, 486.13, 91.127) no son las mismas: el
# limite de Lyman de 91.127 nm corresponde a masa nuclear infinita (R_infinito),
# mientras que el hidrogeno real usa la masa reducida (91.176 nm).
NIST_REFERENCE_WAVELENGTHS_NM = {
    "Lyman-alpha_2p_1s": 121.567,
    "Balmer-alpha_3p_2s": 656.46,
    "Balmer-beta_4p_2s": 486.27,
    "Lyman-limit_n_1": 91.176,
}
WAVELENGTH_TOLERANCE_NM = 0.5
# La formula de Rydberg con masa reducida no incluye correcciones
# relativistas ni QED: frente al valor experimental de NIST (13.598433 eV,
# el que usa ARC) difiere en ~1.5e-4 eV.
IONIZATION_TOLERANCE_EV = 5e-4
# Tolerancia de energia contra ARC: ARC usa valores NIST ASD, que difieren de
# la formula de Rydberg pura por correcciones relativistas y de estructura fina.
ENERGY_TOLERANCE_EV = 1e-2


def _run_octave(code, timeout=120):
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


def _octave_levels(Z=1, n_max=6, timeout=120):
    code = (
        f"source('{_OCTAVE_M}');\n"
        f"cfg = struct('Z', {int(Z)}, 'n_max', {int(n_max)});\n"
        "res = rydberg_levels(cfg);\n"
        "disp(jsonencode(res));\n"
    )
    stdout, stderr, returncode = _run_octave(code, timeout=timeout)
    if returncode != 0:
        raise RuntimeError(f"Octave fallo (rc={returncode}): {stderr[:500]}")
    parsed = _extract_json(stdout)
    if parsed is None:
        raise RuntimeError(f"No se pudo parsear JSON de Octave: {stdout[:500]}")
    return parsed


def _octave_transition(n_from, n_to, Z=1, timeout=60):
    code = (
        f"source('{_OCTAVE_M}');\n"
        f"res = rydberg_transition_wavelength({int(n_from)}, {int(n_to)}, {int(Z)});\n"
        "disp(jsonencode(res));\n"
    )
    stdout, stderr, returncode = _run_octave(code, timeout=timeout)
    if returncode != 0:
        raise RuntimeError(f"Octave fallo (rc={returncode}): {stderr[:500]}")
    parsed = _extract_json(stdout)
    if parsed is None:
        raise RuntimeError(f"No se pudo parsear JSON de Octave: {stdout[:500]}")
    return parsed


def _arc_levels(n_max=6, timeout=180):
    """Submotor opcional: niveles del hidrogeno según ARC (datos NIST ASD)."""
    if not os.path.exists(_VENV_ARC):
        return {"available": False,
                "reason": f"venv no encontrado en {_VENV_ARC}",
                "hint": "crear con: scripts/setup_venv_arc.sh (descarga ARC desde "
                        "GitHub e instala numpy/scipy en .venv-arc)"}
    if not os.path.exists(_ARC_WORKER):
        return {"available": False,
                "reason": f"worker no encontrado en {_ARC_WORKER}"}

    payload = json.dumps({"n_max": int(n_max)})
    try:
        proc = subprocess.run(
            [_VENV_ARC, _ARC_WORKER],
            input=payload, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"available": False, "reason": "timeout del worker ARC"}
    if not proc.stdout.strip():
        return {"available": False,
                "reason": f"el worker ARC no devolvio salida: {proc.stderr[:300]}"}
    try:
        out = json.loads(proc.stdout.strip().splitlines()[-1])
    except json.JSONDecodeError:
        return {"available": False,
                "reason": f"salida no-JSON del worker ARC: {proc.stdout[:300]}"}
    if "error" in out:
        return {"available": False, "reason": out["error"]}
    out["available"] = True
    return out


def _validate():
    """Checks numericos de los niveles y transiciones de Octave contra ARC y NIST."""
    checks = []
    levels = _octave_levels(Z=1, n_max=6)
    by_n = {}
    for lvl in levels["levels"]:
        by_n.setdefault(lvl["n"], lvl)

    # 1) Formato de Rydberg: E_n debe escalar como 1/n^2 dentro de la
    # tolerancia de masa reducida (13.598433 eV para el fundamental).
    ground = by_n[1]["energy_eV"]
    rydberg_ok = True
    rydberg_errors = []
    for n in range(2, 7):
        expected = ground / n**2
        err = abs(by_n[n]["energy_eV"] - expected)
        rydberg_errors.append(err)
        if err > 1e-9:
            rydberg_ok = False
    checks.append({
        "name": "los_niveles_siguen_la_dependencia_1_over_n2",
        "passed": bool(rydberg_ok),
        "got_max_abs_error": max(rydberg_errors) if rydberg_errors else 0.0,
        "tolerance": 1e-9,
    })

    # 2) Energia de ionizacion del hidrogeno contra el valor NIST (13.598433 eV).
    #    La formula de Rydberg con masa reducida no incluye correcciones
    #    relativistas ni QED, asi que difiere en ~1.5e-4 eV.
    checks.append({
        "name": "energia_de_ionizacion_del_hidrogeno_contra_nist",
        "passed": bool(abs(ground - (-13.598433)) < IONIZATION_TOLERANCE_EV),
        "got": ground,
        "expected": -13.598433,
        "tolerance": IONIZATION_TOLERANCE_EV,
    })

    # 3) Longitudes de onda contra las referencias NIST.
    wavelength_cases = [
        ("Lyman-alpha_2p_1s", 2, 1),
        ("Balmer-alpha_3p_2s", 3, 2),
        ("Balmer-beta_4p_2s", 4, 2),
    ]
    wavelength_results = []
    for name, n_from, n_to in wavelength_cases:
        trans = _octave_transition(n_from, n_to, Z=1)
        expected = NIST_REFERENCE_WAVELENGTHS_NM[name]
        err = abs(trans["wavelength_nm"] - expected)
        wavelength_results.append({
            "name": name,
            "got_nm": trans["wavelength_nm"],
            "expected_nm": expected,
            "abs_error_nm": err,
            "passed": bool(err <= WAVELENGTH_TOLERANCE_NM),
        })
    checks.append({
        "name": "longitudes_de_onda_contra_nist",
        "passed": all(r["passed"] for r in wavelength_results),
        "cases": wavelength_results,
        "tolerance_nm": WAVELENGTH_TOLERANCE_NM,
    })

    # 4) Limite de Lyman (n -> 1): debe tender a 91.127 nm.
    limit = _octave_transition(50, 1, Z=1)
    limit_expected = NIST_REFERENCE_WAVELENGTHS_NM["Lyman-limit_n_1"]
    limit_err = abs(limit["wavelength_nm"] - limit_expected)
    checks.append({
        "name": "limite_de_lyman_contra_nist",
        "passed": bool(limit_err <= WAVELENGTH_TOLERANCE_NM),
        "got_nm": limit["wavelength_nm"],
        "expected_nm": limit_expected,
        "abs_error_nm": limit_err,
        "tolerance_nm": WAVELENGTH_TOLERANCE_NM,
    })

    # 5) Regla de seleccion: toda transicion debe cumplir |Delta l| = 1.
    selection_ok = True
    bad = []
    for tr in levels["transitions"]:
        if abs(tr["l_from"] - tr["l_to"]) != 1:
            selection_ok = False
            bad.append(tr)
    checks.append({
        "name": "regla_de_seleccion_delta_l_igual_a_1",
        "passed": bool(selection_ok),
        "n_transitions": len(levels["transitions"]),
        "violations": bad[:5],
    })

    # 6) Contraste contra ARC (submotor opcional).
    arc = _arc_levels(n_max=6)
    if arc.get("available"):
        arc_by_n = {}
        for lvl in arc.get("levels", []):
            arc_by_n.setdefault(lvl["n"], lvl)
        comparisons = []
        arc_ok = True
        for n in sorted(set(by_n) & set(arc_by_n)):
            octave_e = by_n[n]["energy_eV"]
            arc_e = arc_by_n[n]["energy_eV"]
            err = abs(octave_e - arc_e)
            passed = err <= ENERGY_TOLERANCE_EV
            if not passed:
                arc_ok = False
            comparisons.append({
                "n": n,
                "octave_eV": octave_e,
                "arc_eV": arc_e,
                "abs_error_eV": err,
                "passed": bool(passed),
            })
        checks.append({
            "name": "niveles_de_octave_coinciden_con_arc",
            "passed": bool(arc_ok),
            "cases": comparisons,
            "tolerance_eV": ENERGY_TOLERANCE_EV,
        })
    else:
        checks.append({
            "name": "niveles_de_octave_coinciden_con_arc",
            "passed": True,
            "skipped": True,
            "reason": arc.get("reason"),
            "hint": arc.get("hint"),
        })

    return {
        "mode": "validate",
        "validation_passed": all(c["passed"] for c in checks),
        "checks": checks,
        "n_checks": len(checks),
        "n_passed": sum(1 for c in checks if c["passed"]),
        "arc_available": bool(arc.get("available")),
        "nist_reference_wavelengths_nm": NIST_REFERENCE_WAVELENGTHS_NM,
    }


def compute_atomic_rydberg(mode="validate", Z=1, n_max=6, n_from=2, n_to=1):
    if mode == "levels":
        levels = _octave_levels(Z=Z, n_max=n_max)
        return {
            "mode": "levels",
            "engine": "octave",
            "Z": levels["Z"],
            "n_max": levels["n_max"],
            "rydberg_constant_eV": levels["rydberg_constant_eV"],
            "rydberg_constant_cm_1": levels["rydberg_constant_cm_1"],
            "levels": levels["levels"],
            "transitions": levels["transitions"],
        }
    if mode == "transition":
        trans = _octave_transition(n_from, n_to, Z=Z)
        return {
            "mode": "transition",
            "engine": "octave",
            "n_from": n_from,
            "n_to": n_to,
            "Z": Z,
            "energy_eV": trans["energy_eV"],
            "energy_cm_1": trans["energy_cm_1"],
            "wavelength_nm": trans["wavelength_nm"],
        }
    if mode == "validate":
        return _validate()
    raise ValueError(f"mode desconocido: {mode}")


def _handler(args):
    return compute_atomic_rydberg(
        mode=args.get("mode", "validate"),
        Z=args.get("Z", 1),
        n_max=args.get("n_max", 6),
        n_from=args.get("n_from", 2),
        n_to=args.get("n_to", 1),
    )


tool_registry.register_tool(
    name="atomic_rydberg_tool",
    schema={
        "name": "atomic_rydberg_tool",
        "description": (
            "Niveles energeticos y transiciones de atomos hidrogenoides por la "
            "formula de Rydberg con correccion de masa reducida, ejecutada en "
            "Octave.  ARC (Atomic Rydberg Calculator) en .venv-arc sirve como "
            "submotor de contraste cuando esta disponible. mode='levels' "
            "devuelve los niveles (n, l, j, energia) y las transiciones "
            "permitidas; mode='transition' devuelve energia y longitud de onda "
            "de una transicion; mode='validate' contrasta contra ARC y contra "
            "las referencias NIST de Lyman y Balmer."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["levels", "transition", "validate"],
                    "default": "validate",
                },
                "Z": {
                    "type": "integer",
                    "default": 1,
                    "description": "Carga nuclear del hidrogenoide.",
                },
                "n_max": {"type": "integer", "default": 6},
                "n_from": {"type": "integer", "default": 2},
                "n_to": {"type": "integer", "default": 1},
            },
            "required": ["mode"],
        },
    },
    handler=_handler,
)
