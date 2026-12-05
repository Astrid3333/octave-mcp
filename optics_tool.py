"""
optics_tool.py

Optica geometrica paraxial para diseno de lentes (octave-mcp).

Modos:
  sellmeier   -> n(lambda) de un vidrio (catalogo chico o coeficientes propios),
                 mas nd, nF, nC y numero de Abbe Vd.
  lensmaker   -> lente grueso: focal efectiva, BFD/FFD, planos principales.
  abcd_matrix -> sistema en cadena (superficies, espacios, lentes delgados)
                 con matriz de sistema, focal efectiva y distancias focales.
  validate    -> self-tests contra formulas cerradas y valores de catalogo.

Convenciones:
  - Longitudes en cualquier unidad, pero la MISMA en todos los parametros
    (el resultado sale en esa unidad). Excepcion: wavelength_um va en micras.
  - Radios con signo: R > 0 si el centro de curvatura esta a la derecha de la
    superficie (la luz viaja de izquierda a derecha). Plano: R = null (o 0).
  - Se usa la convencion de rayos reducidos (y, n*theta): det(M) = 1 siempre.

data_confidence del catalogo de vidrios: coeficientes de Sellmeier tal como
se publican en catalogos (Schott / Malitson). Fueron escritos de memoria y
verificados solo contra nd/Vd nominales (validate). Para diseno real, confirmar
contra la hoja de datos del fabricante.
"""

import math
import sys

# Sellmeier: n^2 = 1 + sum B_i l^2 / (l^2 - C_i), l en micras
GLASSES = {
    "N-BK7": {
        "B": (1.03961212, 0.231792344, 1.01046945),
        "C": (0.00600069867, 0.0200179144, 103.560653),
        "nd_nominal": 1.5168, "vd_nominal": 64.17,
    },
    "F2": {
        "B": (1.34533359, 0.209073176, 0.937357162),
        "C": (0.00997743871, 0.0470450767, 111.886764),
        "nd_nominal": 1.62004, "vd_nominal": 36.37,
    },
    "SF11": {
        "B": (1.73759695, 0.313747346, 1.89878101),
        "C": (0.013188707, 0.0623068142, 155.23629),
        "nd_nominal": 1.78472, "vd_nominal": 25.68,
    },
    "fused_silica": {
        "B": (0.6961663, 0.4079426, 0.8974794),
        "C": (0.0684043 ** 2, 0.1162414 ** 2, 9.896161 ** 2),
        "nd_nominal": 1.45846, "vd_nominal": 67.82,
    },
}

# Lineas espectrales estandar (micras)
LAMBDA_D = 0.5875618   # He d
LAMBDA_F = 0.4861327   # H F
LAMBDA_C = 0.6562725   # H C


def _sellmeier_n(B, C, lam_um):
    l2 = lam_um ** 2
    n2 = 1.0 + sum(b * l2 / (l2 - c) for b, c in zip(B, C))
    if n2 <= 0:
        raise ValueError("n^2 <= 0: longitud de onda fuera del rango del modelo")
    return math.sqrt(n2)


def _coeffs(params):
    if "glass" in params and params["glass"] is not None:
        g = params["glass"]
        if g not in GLASSES:
            raise ValueError(f"vidrio '{g}' no esta en el catalogo. Validos: {sorted(GLASSES)}")
        return GLASSES[g]["B"], GLASSES[g]["C"], g
    if "B" in params and "C" in params:
        B, C = tuple(params["B"]), tuple(params["C"])
        if len(B) != len(C):
            raise ValueError("B y C deben tener la misma longitud")
        return B, C, "custom"
    raise ValueError("indicar 'glass' o los coeficientes 'B' y 'C'")


def compute_sellmeier(params):
    B, C, name = _coeffs(params)
    lam = float(params.get("wavelength_um", LAMBDA_D))
    n = _sellmeier_n(B, C, lam)
    nd = _sellmeier_n(B, C, LAMBDA_D)
    nF = _sellmeier_n(B, C, LAMBDA_F)
    nC = _sellmeier_n(B, C, LAMBDA_C)
    vd = (nd - 1.0) / (nF - nC)
    out = {"glass": name, "wavelength_um": lam, "n": n,
           "nd": nd, "nF": nF, "nC": nC, "abbe_vd": vd,
           "glass_type": "crown" if vd > 50 else "flint",
           "data_confidence": "catalogo escrito de memoria; verificar vs hoja de datos" if name != "custom" else "coeficientes del usuario"}
    return out


def _index(params):
    if "n" in params and params["n"] is not None:
        return float(params["n"]), None
    if params.get("glass") is not None or "B" in params:
        B, C, name = _coeffs(params)
        lam = float(params.get("wavelength_um", LAMBDA_D))
        return _sellmeier_n(B, C, lam), name
    raise ValueError("indicar 'n' o 'glass' (+ 'wavelength_um')")


def _inv(R):
    """1/R con plano (None/0/inf) -> 0."""
    if R is None:
        return 0.0
    R = float(R)
    if R == 0 or math.isinf(R):
        return 0.0
    return 1.0 / R


def compute_lensmaker(params):
    n, name = _index(params)
    R1, R2 = params.get("R1"), params.get("R2")
    d = float(params.get("thickness", 0.0))
    c1, c2 = _inv(R1), _inv(R2)
    power = (n - 1.0) * (c1 - c2 + (n - 1.0) * d * c1 * c2 / n)
    if abs(power) < 1e-15:
        return {"n": n, "glass": name, "power": 0.0, "f": None,
                "note": "potencia nula (afocal)"}
    f = 1.0 / power
    bfd = f * (1.0 - (n - 1.0) * d * c1 / n)
    ffd = -f * (1.0 + (n - 1.0) * d * c2 / n)
    h1 = -f * (n - 1.0) * d * c2 / n   # plano principal objeto, desde vertice 1
    h2 = -f * (n - 1.0) * d * c1 / n   # plano principal imagen, desde vertice 2
    return {"n": n, "glass": name, "R1": R1, "R2": R2, "thickness": d,
            "power": power, "f": f, "bfd": bfd, "ffd": ffd,
            "principal_plane_object_from_V1": h1,
            "principal_plane_image_from_V2": h2,
            "converging": f > 0}


def _mat_mul(A, B):
    return [[A[0][0] * B[0][0] + A[0][1] * B[1][0], A[0][0] * B[0][1] + A[0][1] * B[1][1]],
            [A[1][0] * B[0][0] + A[1][1] * B[1][0], A[1][0] * B[0][1] + A[1][1] * B[1][1]]]


def _element_matrix(el):
    t = el.get("type")
    if t == "surface":
        n1, n2 = float(el["n1"]), float(el["n2"])
        return [[1.0, 0.0], [-(n2 - n1) * _inv(el.get("R")), 1.0]]
    if t == "space":
        d, n = float(el["d"]), float(el.get("n", 1.0))
        return [[1.0, d / n], [0.0, 1.0]]
    if t == "thin_lens":
        f = float(el["f"])
        if f == 0:
            raise ValueError("thin_lens con f=0")
        return [[1.0, 0.0], [-1.0 / f, 1.0]]
    raise ValueError(f"tipo de elemento no reconocido: {t!r} (validos: surface, space, thin_lens)")


def compute_abcd(params):
    elements = params.get("elements")
    if not elements:
        raise ValueError("'elements' (lista en orden de propagacion) es obligatorio")
    n_in = float(params.get("n_in", 1.0))
    n_out = float(params.get("n_out", 1.0))
    M = [[1.0, 0.0], [0.0, 1.0]]
    for el in elements:
        M = _mat_mul(_element_matrix(el), M)   # el primero actua primero
    (A, B), (C, D) = M
    out = {"matrix": M, "det": A * D - B * C, "power": -C}
    if abs(C) < 1e-15:
        out["afocal"] = True
        return out
    f_eff = 1.0 / (-C)
    out.update({"f_effective": f_eff,
                "bfd": -A / C * n_out,
                "ffd": D / C * n_in,
                "afocal": False})
    return out


# ----------------------------------------------------------------------------
def validate():
    checks = []

    def chk(name, ok, detail=""):
        checks.append({"name": name, "passed": bool(ok), "detail": detail})

    # 1-4: catalogo vs nd/Vd nominales
    for g, d in GLASSES.items():
        r = compute_sellmeier({"glass": g})
        chk(f"sellmeier_{g}_nd", abs(r["nd"] - d["nd_nominal"]) < 3e-4,
            f"nd={r['nd']:.5f} nominal={d['nd_nominal']}")
        chk(f"sellmeier_{g}_vd", abs(r["abbe_vd"] - d["vd_nominal"]) < 0.4,
            f"Vd={r['abbe_vd']:.2f} nominal={d['vd_nominal']}")

    # 5: dispersion normal (n decrece con lambda) en BK7
    n_blue = compute_sellmeier({"glass": "N-BK7", "wavelength_um": 0.45})["n"]
    n_red = compute_sellmeier({"glass": "N-BK7", "wavelength_um": 0.65})["n"]
    chk("dispersion_normal_bk7", n_blue > n_red, f"n(450)={n_blue:.5f} n(650)={n_red:.5f}")

    # 6: lente delgado simetrico: f = R/(2(n-1)) ... con R1=100,R2=-100,n=1.5 -> 100
    r = compute_lensmaker({"n": 1.5, "R1": 100, "R2": -100, "thickness": 0})
    chk("thin_biconvex_f", abs(r["f"] - 100.0) < 1e-9, f"f={r['f']}")

    # 7: plano-convexo f = R/(n-1)
    r = compute_lensmaker({"n": 1.5168, "R1": 51.68, "R2": None, "thickness": 0})
    chk("plano_convex_f", abs(r["f"] - 51.68 / 0.5168) < 1e-9, f"f={r['f']}")

    # 8-9: esfera (ball lens): EFL = nD/(4(n-1)), BFD = EFL - R
    n, R = 1.5, 10.0
    r = compute_lensmaker({"n": n, "R1": R, "R2": -R, "thickness": 2 * R})
    efl = n * (2 * R) / (4 * (n - 1))
    chk("ball_lens_efl", abs(r["f"] - efl) < 1e-9, f"f={r['f']} esperado={efl}")
    chk("ball_lens_bfd", abs(r["bfd"] - (efl - R)) < 1e-9, f"bfd={r['bfd']} esperado={efl - R}")

    # 10-12: ABCD (2 superficies + espacio) == lensmaker grueso
    n, R1, R2, d = 1.6, 40.0, -60.0, 8.0
    lm = compute_lensmaker({"n": n, "R1": R1, "R2": R2, "thickness": d})
    ab = compute_abcd({"elements": [
        {"type": "surface", "R": R1, "n1": 1.0, "n2": n},
        {"type": "space", "d": d, "n": n},
        {"type": "surface", "R": R2, "n1": n, "n2": 1.0}]})
    chk("abcd_matches_lensmaker_f", abs(ab["f_effective"] - lm["f"]) < 1e-9,
        f"abcd={ab['f_effective']} lensmaker={lm['f']}")
    chk("abcd_matches_lensmaker_bfd", abs(ab["bfd"] - lm["bfd"]) < 1e-9,
        f"abcd={ab['bfd']} lensmaker={lm['bfd']}")
    chk("abcd_det_is_one", abs(ab["det"] - 1.0) < 1e-12, f"det={ab['det']}")

    # 13: dos lentes delgados f1,f2 separados d: 1/f = 1/f1+1/f2-d/(f1 f2)
    f1, f2, dd = 100.0, 50.0, 30.0
    ab = compute_abcd({"elements": [{"type": "thin_lens", "f": f1},
                                    {"type": "space", "d": dd},
                                    {"type": "thin_lens", "f": f2}]})
    exp = 1.0 / (1 / f1 + 1 / f2 - dd / (f1 * f2))
    chk("two_thin_lenses_gullstrand", abs(ab["f_effective"] - exp) < 1e-9,
        f"abcd={ab['f_effective']} esperado={exp}")

    # 14: ffd por simetria: lente simetrico -> |ffd| == bfd
    lm = compute_lensmaker({"n": 1.5, "R1": 30, "R2": -30, "thickness": 5})
    chk("symmetric_ffd_bfd", abs(abs(lm["ffd"]) - lm["bfd"]) < 1e-9,
        f"ffd={lm['ffd']} bfd={lm['bfd']}")

    # 15: errores descriptivos
    try:
        compute_sellmeier({"glass": "no_existe"})
        chk("error_unknown_glass", False, "no lanzo excepcion")
    except ValueError as e:
        chk("error_unknown_glass", "no esta en el catalogo" in str(e), str(e))

    passed = all(c["passed"] for c in checks)
    return {"validation_passed": passed,
            "checks_passed": sum(c["passed"] for c in checks),
            "checks_total": len(checks), "checks": checks}


def run(mode="validate", params=None, **kwargs):
    params = params or {}
    if mode == "validate":
        return validate()
    if mode == "sellmeier":
        return compute_sellmeier(params)
    if mode == "lensmaker":
        return compute_lensmaker(params)
    if mode == "abcd_matrix":
        return compute_abcd(params)
    raise ValueError(f"mode '{mode}' no reconocido. Validos: sellmeier, lensmaker, abcd_matrix, validate")


TOOL_SCHEMA = {
    "name": "optics_tool",
    "description": (
        "Optica geometrica paraxial para diseno de lentes. Modos: "
        "sellmeier (n(lambda), nd/nF/nC, numero de Abbe; vidrios N-BK7, F2, SF11, fused_silica o coeficientes B/C propios; params: glass | B,C, wavelength_um), "
        "lensmaker (lente grueso; params: n | glass, R1, R2, thickness; R>0 si el centro de curvatura esta a la derecha, null=plano; devuelve f, bfd, ffd, planos principales), "
        "abcd_matrix (params: elements=[{type:'surface',R,n1,n2}|{type:'space',d,n}|{type:'thin_lens',f}] en orden de propagacion, n_in, n_out), "
        "validate. Longitudes en una unidad consistente."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {"type": "string",
                     "enum": ["sellmeier", "lensmaker", "abcd_matrix", "validate"],
                     "default": "validate"},
            "params": {"type": "object"},
        },
        "required": [],
    },
}

def _register():
    """Auto-registro estilo octave-mcp: register_tool(name, schema, handler)."""
    try:
        import tool_registry
        def _handler(args):
            return run(args.get("mode", "validate"), args.get("params"))
        tool_registry.register_tool(TOOL_SCHEMA["name"], TOOL_SCHEMA, _handler)
    except ImportError:
        pass


_register()

if __name__ == "__main__":
    import json
    print(json.dumps(validate(), indent=2, ensure_ascii=False))
