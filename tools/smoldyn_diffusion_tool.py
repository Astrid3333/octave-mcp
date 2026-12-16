"""
smoldyn_diffusion_tool.py

Puente hacia el submotor Smoldyn (~/octave-mcp/submotors/smoldyn): simulador
particulado de difusion y reacciones en volumen, compilado desde el codigo
fuente oficial (github.com/ssandrews/Smoldyn, tag v2.76). El binario hace todo
el trabajo numerico; esta tool arma el archivo de configuracion .txt, invoca
el binario y parsea las salidas (molcount para series temporales y
molcountspace para perfiles).

Modelos:
- 'diffusion': paquete de moleculas liberadas en un punto dentro de una caja
  con paredes reflectantes. El segundo momento de la distribucion debe seguir
  <x^2> = 2 D t en cada eje (difusion libre, siempre que sigma << L).
- 'reaction': difusion + decaimiento unimolecular A -> B con constante kr.
  El numero medio de A debe seguir A(t) = A0 exp(-kr t).

Validacion (modo 'validate'): incluye un control negativo explicito -- se
comprueba que el detector de varianza RECHAZA un modelo defectuoso (D
declarado el doble del D realmente simulado), de modo que un check que solo
pasa con el caso bueno queda expuesto.

Instalacion del submotor: ver submotors/smoldyn/README.md (cmake sobre el
codigo fuente oficial). Sin dependencias de Python: el venv principal no se
contamina.
"""
import math
import os
import shutil
import subprocess
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
_BINARY = os.path.join(_REPO, "submotors", "smoldyn", "bin", "smoldyn")

_BUILD_HINT = (
    "binario no encontrado en "
    f"{_BINARY}. Compilar el submotor con submotors/smoldyn/build.sh "
    "(cmake sobre el codigo fuente oficial v2.76) o seguir las instrucciones "
    "de submotors/smoldyn/README.md."
)


def _require_binary():
    if not os.path.isfile(_BINARY):
        raise FileNotFoundError(_BUILD_HINT)


def _config_text(params, seed, counts_file, profile_file):
    """Arma el archivo de configuracion de Smoldyn."""
    dim = int(params.get("dim", 3))
    length = float(params.get("length", 10.0))
    D = float(params.get("diffusion_coefficient", 1.0))
    n_mol = int(params.get("n_molecules", 10000))
    t_stop = float(params.get("time_stop", 1.0))
    dt = float(params.get("time_step", 0.001))
    bins = int(params.get("profile_bins", 40))
    center = length / 2.0

    lines = [
        f"random_seed {int(seed)}",
        f"dim {dim}",
    ]
    for axis in range(dim):
        lines.append(f"boundaries {axis} 0 {length}")
    reaction = params.get("reaction")
    product = "B"
    if reaction:
        rate = float(reaction.get("rate", 0.0))
        product = str(reaction.get("product", "B"))
        lines.append(f"species A {product}")
        lines.append(f"reaction rxn A -> {product} {rate}")
    else:
        lines.append("species A")

    lines.append(f"difc A {D}")

    lines.extend(
        [
            "time_start 0",
            f"time_stop {t_stop}",
            f"time_step {dt}",
        ]
    )
    pos = " ".join([str(center)] * dim)
    lines.append(f"mol {n_mol} A {pos}")
    lines.append(f"cmd e molcount {counts_file}")
    if dim == 1:
        profile_cmd = f"molcountspace A(all) x 0 {length} {bins} 0 {profile_file}"
    elif dim == 2:
        profile_cmd = (
            f"molcountspace A(all) x 0 {length} {bins} 0 {length} 0 {profile_file}"
        )
    else:
        profile_cmd = (
            f"molcountspace A(all) x 0 {length} {bins} "
            f"0 {length} 0 {length} 0 {profile_file}"
        )
    lines.append(f"cmd @ {t_stop} {profile_cmd}")
    lines.append(f"output_files {counts_file} {profile_file}")
    lines.append("end_file")
    return "\n".join(lines) + "\n", dim, length, bins


def _parse_counts(path):
    times = []
    counts = []
    with open(path) as handle:
        for line in handle:
            parts = line.split()
            if len(parts) < 2:
                continue
            times.append(float(parts[0]))
            counts.append(float(parts[1]))
    return times, counts


def _parse_profile(path, length, bins):
    with open(path) as handle:
        lines = [ln.strip() for ln in handle if ln.strip()]
    if not lines:
        raise RuntimeError("Smoldyn no genero el archivo de perfil.")
    values = [float(v) for v in lines[-1].replace(",", " ").split()]
    time = values[0]
    counts = values[1:]
    if len(counts) != bins:
        raise RuntimeError(
            f"perfil con {len(counts)} bines, se esperaban {bins}."
        )
    width = length / bins
    centers = [width * (i + 0.5) for i in range(bins)]
    total = sum(counts)
    if total <= 0:
        raise RuntimeError("perfil vacio (ninguna molecula contabilizada).")
    mean = sum(c * x for c, x in zip(counts, centers)) / total
    variance = sum(c * (x - mean) ** 2 for c, x in zip(counts, centers)) / total
    bin_variance = width * width / 12.0
    return {
        "time": time,
        "bin_centers": centers,
        "counts": counts,
        "n_counted": total,
        "mean": mean,
        "variance_measured": variance,
        "variance_bin_corrected": variance - bin_variance,
        "bin_width": width,
    }


def _run_simulation(params, seed=None, workdir=None):
    """Corre Smoldyn y devuelve counts + perfil."""
    _require_binary()
    if seed is None:
        seed = int(params.get("seed", 20260909))
    temp_dir = workdir or tempfile.mkdtemp(prefix="smoldyn_run_")
    created = workdir is None
    try:
        config_path = os.path.join(temp_dir, "sim.txt")
        counts_name = "counts.txt"
        profile_name = "profile.txt"
        config, dim, length, bins = _config_text(
            params, seed, counts_name, profile_name
        )
        with open(config_path, "w") as handle:
            handle.write(config)
        proc = subprocess.run(
            [_BINARY, "sim.txt"],
            cwd=temp_dir,
            capture_output=True,
            text=True,
            timeout=float(params.get("timeout_s", 600)),
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"submotor smoldyn fallo (rc={proc.returncode}): "
                f"{proc.stderr.strip()[:500]} {proc.stdout.strip()[:300]}"
            )
        counts_path = os.path.join(temp_dir, counts_name)
        profile_path = os.path.join(temp_dir, profile_name)
        if not (os.path.isfile(counts_path) and os.path.isfile(profile_path)):
            raise RuntimeError(
                "Smoldyn no genero los archivos de salida (la simulacion se "
                "puede haber saltado por un error de sintaxis del archivo de "
                f"configuracion): {proc.stdout.strip()[-400:]}"
            )
        times, counts = _parse_counts(counts_path)
        profile = _parse_profile(profile_path, length, bins)
        return {
            "times": times,
            "counts": counts,
            "profile": profile,
            "dim": dim,
            "length": length,
            "seed": seed,
            "smoldyn_stdout_tail": proc.stdout.strip().splitlines()[-3:],
        }
    finally:
        if created:
            shutil.rmtree(temp_dir, ignore_errors=True)


def _variance_matches(measured, expected, rel_tol):
    if expected == 0:
        return abs(measured) <= rel_tol
    return abs(measured - expected) / abs(expected) < rel_tol


def _decay_matches(observed, expected, n0, tol_sigma=4.0):
    """Compara el conteo final con la media exponencial usando el sigma binomial."""
    p = 0.0 if n0 <= 0 else max(0.0, min(1.0, expected / n0))
    sigma = math.sqrt(max(n0 * p * (1.0 - p), 1e-12))
    return abs(observed - expected) <= tol_sigma * sigma


def _validate():
    """Bateria de checks con valores de referencia y control negativo."""
    base = {
        "dim": 3,
        "length": 10.0,
        "diffusion_coefficient": 1.0,
        "n_molecules": 10000,
        "time_stop": 1.0,
        "time_step": 0.001,
        "profile_bins": 40,
        "seed": 20260909,
    }
    sim = _run_simulation(base)
    profile = sim["profile"]
    D = base["diffusion_coefficient"]
    t = profile["time"]
    var_teorica = 2.0 * D * t
    var_medida = profile["variance_bin_corrected"]
    rel = abs(var_medida - var_teorica) / var_teorica

    checks = [
        {
            "name": "difusion_variacion_2Dt",
            "passed": bool(rel < 0.05),
            "detail": {
                "variance_medida": var_medida,
                "variance_teorica_2Dt": var_teorica,
                "error_relativo": rel,
                "tolerancia": 0.05,
            },
        },
        {
            "name": "difusion_conserva_numero_moleculas",
            "passed": bool(
                len(sim["counts"]) > 1
                and sim["counts"][0] == base["n_molecules"]
                and sim["counts"][-1] == base["n_molecules"]
            ),
            "detail": {
                "n_inicial": sim["counts"][0] if sim["counts"] else None,
                "n_final": sim["counts"][-1] if sim["counts"] else None,
            },
        },
        {
            "name": "difusion_perfil_centrado",
            "passed": bool(abs(profile["mean"] - base["length"] / 2.0) < 0.05),
            "detail": {
                "media": profile["mean"],
                "centro_caja": base["length"] / 2.0,
            },
        },
    ]

    reac = dict(base)
    reac["reaction"] = {"rate": 0.5, "product": "B"}
    sim_reac = _run_simulation(reac)
    n0 = base["n_molecules"]
    esperado = n0 * math.exp(-0.5 * base["time_stop"])
    observado = sim_reac["counts"][-1] if sim_reac["counts"] else 0.0
    p = esperado / n0
    sigma = math.sqrt(max(n0 * p * (1.0 - p), 1e-12))
    checks.append(
        {
            "name": "reaccion_decaimiento_exponencial",
            "passed": bool(_decay_matches(observado, esperado, n0)),
            "detail": {
                "n_observado": observado,
                "n_esperado_A0_exp(-kT)": esperado,
                "sigma_binomial": sigma,
                "desviacion_en_sigma": abs(observado - esperado) / sigma,
            },
        }
    )

    defectuoso = dict(base)
    defectuoso["diffusion_coefficient"] = 2.0 * D
    sim_defectuoso = _run_simulation(defectuoso)
    var_defectuosa = sim_defectuoso["profile"]["variance_bin_corrected"]
    detectado = not _variance_matches(var_defectuosa, var_teorica, 0.05)
    checks.append(
        {
            "name": "control_negativo_detecta_modelo_defectuoso",
            "passed": bool(detectado),
            "detail": {
                "descripcion": (
                    "Se simulo con D = 2D pero se comparo contra 2 D t; el "
                    "detector debe RECHAZAR el resultado."
                ),
                "variance_de_defectuoso": var_defectuosa,
                "variance_esperada_del_detector": var_teorica,
                "detector_rechaza": bool(detectado),
            },
        }
    )

    all_passed = all(c["passed"] for c in checks)
    return {
        "validation_passed": all_passed,
        "checks_passed": sum(1 for c in checks if c["passed"]),
        "checks_total": len(checks),
        "checks": checks,
    }


def compute_smoldyn(mode, params=None):
    params = params or {}
    if mode == "validate":
        return _validate()
    if mode not in ("diffusion", "reaction"):
        raise ValueError(
            f"mode desconocido: '{mode}'. Valores validos: diffusion | reaction | validate"
        )
    if mode == "reaction" and not params.get("reaction"):
        params = dict(params)
        params["reaction"] = {"rate": 0.5, "product": "B"}

    sim = _run_simulation(params)
    profile = sim["profile"]
    D = float(params.get("diffusion_coefficient", 1.0))
    t = profile["time"]
    result = {
        "mode": mode,
        "dim": sim["dim"],
        "length": sim["length"],
        "seed": sim["seed"],
        "n_molecules": int(params.get("n_molecules", 10000)),
        "time_stop": t,
        "diffusion_coefficient": D,
        "n_final": sim["counts"][-1] if sim["counts"] else None,
        "variance_measured": profile["variance_bin_corrected"],
        "variance_teorica_2Dt": 2.0 * D * t,
        "error_relativo_variance": (
            abs(profile["variance_bin_corrected"] - 2.0 * D * t) / (2.0 * D * t)
            if D > 0 and t > 0
            else None
        ),
        "profile_bin_centers": profile["bin_centers"],
        "profile_counts": profile["counts"],
        "counts_series": list(zip(sim["times"], sim["counts"])),
    }
    reaction = params.get("reaction")
    if reaction:
        rate = float(reaction.get("rate", 0.0))
        n0 = result["n_molecules"]
        esperado = n0 * math.exp(-rate * t)
        p = esperado / n0 if n0 else 0.0
        sigma = math.sqrt(max(n0 * p * (1.0 - p), 1e-12))
        result["reaction"] = {
            "rate": rate,
            "product": reaction.get("product", "B"),
            "n_observado": result["n_final"],
            "n_esperado_A0_exp(-kT)": esperado,
            "sigma_binomial": sigma,
            "desviacion_en_sigma": (
                abs(result["n_final"] - esperado) / sigma if sigma else None
            ),
        }
    return result


SMOLDYN_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {
            "type": "string",
            "enum": ["diffusion", "reaction", "validate"],
            "default": "diffusion",
        },
        "dim": {"type": "integer", "enum": [1, 2, 3], "default": 3},
        "length": {
            "type": "number",
            "default": 10.0,
            "description": "Lado de la caja cubica (mismo sistema de unidades que D).",
        },
        "diffusion_coefficient": {
            "type": "number",
            "default": 1.0,
            "description": "Coeficiente de difusion D (unidades^2/tiempo).",
        },
        "n_molecules": {"type": "integer", "default": 10000},
        "time_stop": {"type": "number", "default": 1.0},
        "time_step": {"type": "number", "default": 0.001},
        "profile_bins": {"type": "integer", "default": 40},
        "seed": {"type": "integer", "default": 20260909},
        "reaction": {
            "type": "object",
            "description": "Reaccion unimolecular A -> B (modo 'reaction').",
            "properties": {
                "rate": {"type": "number", "default": 0.5},
                "product": {"type": "string", "default": "B"},
            },
        },
        "timeout_s": {"type": "integer", "default": 600},
    },
    "required": ["mode"],
}


try:
    from tool_registry import register_tool

    register_tool(
        name="smoldyn_diffusion_tool",
        schema={
            "name": "smoldyn_diffusion_tool",
            "description": (
                "Simulacion particulada de difusion y reacciones con Smoldyn "
                "(submotor compilado desde el codigo fuente oficial v2.76, "
                "subprocess + archivo de configuracion). Modo 'diffusion': "
                "paquete de moleculas con paredes reflectantes, verifica "
                "<x^2> = 2 D t; modo 'reaction': decaimiento unimolecular A -> B "
                "con A(t) = A0 exp(-k t); modo 'validate': bateria de checks con "
                "control negativo (detecta un modelo con D mal declarado)."
            ),
            "inputSchema": SMOLDYN_TOOL_SCHEMA,
        },
        handler=lambda args: compute_smoldyn(args.get("mode"), args),
    )
except ImportError:
    pass
