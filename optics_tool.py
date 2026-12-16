"""
optics_tool.py

Optica geometrica paraxial + herramientas de taller de vidrio (octave-mcp).

Modos de diseno optico:
  sellmeier        n(lambda), nd/nF/nC, numero de Abbe Vd.
  lensmaker        lente grueso: f, BFD/FFD, planos principales.
  abcd_matrix      cadena de superficies/espacios/lentes delgados.
  achromat_doublet doblete delgado crown+flint (cancela cromatica axial).
  ray_trace        trazado exacto (Snell) meridional por superficies esfericas.
  thin_film        reflectancia/transmitancia de capas finas (AR), incidencia normal.
Modos de taller / fabricacion:
  grinding_tilt    angulo de inclinacion de la fresa de copa para un radio dado.
  sagitta          sagita, radio desde sagita, espesor de borde de un lente.
  newton_rings     franjas -> error de superficie / error de radio; radios de anillos.
  centering        cuna y descentrado: desviacion, angulo de cuna, diferencia de borde.
  annealing        velocidad maxima de enfriamiento para una birrefringencia admisible.
Otros:
  prism            desviacion de un prisma (minima, o para un angulo de incidencia).
  interface_angles Brewster, angulo critico, Fresnel Rs/Rp.
  validate         self-tests.

Convenciones:
  - Longitudes en una unidad consistente (el resultado sale en esa unidad),
    salvo wavelength_um (micras) y donde el parametro lo indique.
  - Radios con signo: R > 0 si el centro de curvatura esta a la derecha de la
    superficie (la luz va de izquierda a derecha). Plano: R = null (o 0).
  - Rayos reducidos (y, n*theta): det(M) = 1.

data_confidence:
  - Catalogo de vidrios: coeficientes de Sellmeier escritos de memoria y
    verificados solo contra nd/Vd nominales. Confirmar con la hoja del fabricante.
  - annealing: modelo de placa infinita en regimen elastico con constantes tipicas
    de BK7. Es una COTA de orden de magnitud; el programa real de recocido lo
    define el fabricante del vidrio.
"""

import math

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

LAMBDA_D = 0.5875618   # He d
LAMBDA_F = 0.4861327   # H F
LAMBDA_C = 0.6562725   # H C


# ----------------------------------------------------------------------------
# Indice de refraccion
# ----------------------------------------------------------------------------
def _sellmeier_n(B, C, lam_um):
    l2 = lam_um ** 2
    n2 = 1.0 + sum(b * l2 / (l2 - c) for b, c in zip(B, C))
    if n2 <= 0:
        raise ValueError("n^2 <= 0: longitud de onda fuera del rango del modelo")
    return math.sqrt(n2)


def _coeffs(params):
    if params.get("glass") is not None:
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


def _glass_n(name, lam_um=LAMBDA_D):
    return _sellmeier_n(*_coeffs({"glass": name})[:2], lam_um)


def _glass_vd(name):
    B, C, _ = _coeffs({"glass": name})
    return (_sellmeier_n(B, C, LAMBDA_D) - 1.0) / (_sellmeier_n(B, C, LAMBDA_F) - _sellmeier_n(B, C, LAMBDA_C))


def _index(params):
    if params.get("n") is not None:
        return float(params["n"]), None
    if params.get("glass") is not None or "B" in params:
        B, C, name = _coeffs(params)
        lam = float(params.get("wavelength_um", LAMBDA_D))
        return _sellmeier_n(B, C, lam), name
    raise ValueError("indicar 'n' o 'glass' (+ 'wavelength_um')")


def compute_sellmeier(params):
    B, C, name = _coeffs(params)
    lam = float(params.get("wavelength_um", LAMBDA_D))
    n = _sellmeier_n(B, C, lam)
    nd = _sellmeier_n(B, C, LAMBDA_D)
    nF = _sellmeier_n(B, C, LAMBDA_F)
    nC = _sellmeier_n(B, C, LAMBDA_C)
    vd = (nd - 1.0) / (nF - nC)
    return {"glass": name, "wavelength_um": lam, "n": n,
            "nd": nd, "nF": nF, "nC": nC, "abbe_vd": vd,
            "glass_type": "crown" if vd > 50 else "flint",
            "data_confidence": "catalogo escrito de memoria; verificar vs hoja de datos" if name != "custom" else "coeficientes del usuario"}


# ----------------------------------------------------------------------------
# Lente grueso y ABCD
# ----------------------------------------------------------------------------
def _inv(R):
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
        return {"n": n, "glass": name, "power": 0.0, "f": None, "note": "potencia nula (afocal)"}
    f = 1.0 / power
    bfd = f * (1.0 - (n - 1.0) * d * c1 / n)
    ffd = -f * (1.0 + (n - 1.0) * d * c2 / n)
    h1 = -f * (n - 1.0) * d * c2 / n
    h2 = -f * (n - 1.0) * d * c1 / n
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
        M = _mat_mul(_element_matrix(el), M)
    (A, B), (C, D) = M
    out = {"matrix": M, "det": A * D - B * C, "power": -C}
    if abs(C) < 1e-15:
        out["afocal"] = True
        return out
    out.update({"f_effective": 1.0 / (-C), "bfd": -A / C * n_out, "ffd": D / C * n_in, "afocal": False})
    return out


# ----------------------------------------------------------------------------
# Doblete acromatico delgado
# ----------------------------------------------------------------------------
def compute_achromat_doublet(params):
    f = float(params["f"])
    g1 = params.get("glass_crown", "N-BK7")
    g2 = params.get("glass_flint", "F2")
    n1, n2 = _glass_n(g1), _glass_n(g2)
    V1, V2 = _glass_vd(g1), _glass_vd(g2)
    if not V1 > V2:
        raise ValueError(f"el primer vidrio debe ser el crown (Vd mayor): Vd({g1})={V1:.2f} <= Vd({g2})={V2:.2f}")
    phi = 1.0 / f
    phi1 = phi * V1 / (V1 - V2)
    phi2 = -phi * V2 / (V1 - V2)
    if params.get("R1") is not None:
        R1 = float(params["R1"])
        c2 = 1.0 / R1 - phi1 / (n1 - 1.0)
    else:
        R1 = 2.0 * (n1 - 1.0) / phi1          # crown equiconvexo
        c2 = -1.0 / R1
    R2 = 1.0 / c2 if c2 != 0 else None          # cara cementada
    c3 = c2 - phi2 / (n2 - 1.0)
    R3 = 1.0 / c3 if c3 != 0 else None

    def f_at(lam):
        na, nb = _glass_n(g1, lam), _glass_n(g2, lam)
        p = (na - 1.0) * (1.0 / R1 - c2) + (nb - 1.0) * (c2 - c3)
        return 1.0 / p
    fd, fF, fC = f_at(LAMBDA_D), f_at(LAMBDA_F), f_at(LAMBDA_C)
    return {"f_target": f, "glass_crown": g1, "glass_flint": g2,
            "Vd_crown": V1, "Vd_flint": V2,
            "power_crown": phi1, "power_flint": phi2,
            "f_crown": 1.0 / phi1, "f_flint": 1.0 / phi2,
            "R1": R1, "R2_cemented": R2, "R3": R3,
            "f_d": fd, "f_F": fF, "f_C": fC,
            "axial_chromatic_FC": fF - fC,
            "note": "modelo de lentes delgados en contacto (espesor 0); la aberracion esferica y el espesor real se evaluan con ray_trace"}


# ----------------------------------------------------------------------------
# Trazado de rayos meridional exacto
# ----------------------------------------------------------------------------
def _refract(u, N, n1, n2):
    """Snell vectorial. u unitario, N unitario normal. Devuelve dir o None (TIR)."""
    if N[0] * u[0] + N[1] * u[1] > 0:
        N = (-N[0], -N[1])
    cosi = -(N[0] * u[0] + N[1] * u[1])
    mu = n1 / n2
    k = 1.0 - mu * mu * (1.0 - cosi * cosi)
    if k < 0:
        return None
    a = mu * cosi - math.sqrt(k)
    return (mu * u[0] + a * N[0], mu * u[1] + a * N[1])


def _trace(surfaces, n0, y0, theta):
    zs, z = [], 0.0
    for s in surfaces:
        zs.append(z)
        z += float(s.get("d", 0.0))
    scale = max([1.0, abs(y0)] + [abs(float(s["R"])) for s in surfaces if s.get("R")] + [abs(float(s.get("d", 0.0))) for s in surfaces])
    M = 10.0 * scale
    u = (math.cos(theta), math.sin(theta))
    p = (-M, y0 - M * math.tan(theta))
    n_prev = n0
    for s, zv in zip(surfaces, zs):
        n_new = float(s["n"])
        R = s.get("R")
        if R is None or float(R) == 0:
            t = (zv - p[0]) / u[0]
            hit = (p[0] + t * u[0], p[1] + t * u[1])
            N = (-1.0, 0.0)
        else:
            R = float(R)
            c = (zv + R, 0.0)
            w = (p[0] - c[0], p[1] - c[1])
            b = u[0] * w[0] + u[1] * w[1]
            disc = b * b - (w[0] ** 2 + w[1] ** 2 - R * R)
            if disc < 0:
                return {"status": "miss", "z": zv}
            sq = math.sqrt(disc)
            cands = [t for t in (-b - sq, -b + sq) if t > 0]
            if not cands:
                return {"status": "miss", "z": zv}
            t = min(cands, key=lambda tt: abs(p[0] + tt * u[0] - zv))
            hit = (p[0] + t * u[0], p[1] + t * u[1])
            N = ((hit[0] - c[0]) / abs(R), (hit[1] - c[1]) / abs(R))
        u2 = _refract(u, N, n_prev, n_new)
        if u2 is None:
            return {"status": "TIR", "z": zv}
        u, p, n_prev = u2, hit, n_new
    return {"status": "ok", "p": p, "u": u, "z_last": zs[-1]}


def compute_ray_trace(params):
    surfaces = params.get("surfaces")
    if not surfaces:
        raise ValueError("'surfaces' es obligatorio: lista de {R, d, n} (n = indice DESPUES de la superficie, d = distancia a la siguiente)")
    n0 = float(params.get("n0", 1.0))
    theta = math.radians(float(params.get("field_angle_deg", 0.0)))
    if params.get("heights") is not None:
        heights = [float(h) for h in params["heights"]]
    else:
        a = float(params["semi_aperture"])
        k = int(params.get("n_rays", 5))
        heights = [a * (i + 1) / k for i in range(k)]
    els, n_prev = [], n0
    for i, s in enumerate(surfaces):
        els.append({"type": "surface", "R": s.get("R"), "n1": n_prev, "n2": float(s["n"])})
        if i < len(surfaces) - 1:
            els.append({"type": "space", "d": float(s.get("d", 0.0)), "n": float(s["n"])})
        n_prev = float(s["n"])
    ab = compute_abcd({"elements": els, "n_in": n0, "n_out": n_prev})
    bfd = ab.get("bfd")
    rays, sq = [], []
    for h in heights:
        r = _trace(surfaces, n0, h, theta)
        if r["status"] != "ok":
            rays.append({"y_in": h, "status": r["status"]})
            continue
        (pz, py), (uz, uy) = r["p"], r["u"]
        row = {"y_in": h, "status": "ok", "exit_angle_deg": math.degrees(math.atan2(uy, uz))}
        if abs(uy) > 1e-14:
            row["axis_crossing_from_last_vertex"] = -py * uz / uy + (pz - r["z_last"])
            if bfd is not None:
                row["LSA"] = row["axis_crossing_from_last_vertex"] - bfd
        if bfd is not None:
            t = (r["z_last"] + bfd - pz) / uz
            y_img = py + t * uy
            row["y_at_paraxial_focus"] = y_img
            sq.append(y_img ** 2)
        rays.append(row)
    out = {"paraxial_bfd": bfd, "paraxial_f": ab.get("f_effective"), "rays": rays}
    if sq:
        out["rms_spot_meridional"] = math.sqrt(sum(sq) / len(sq))
    return out


# ----------------------------------------------------------------------------
# Capas finas
# ----------------------------------------------------------------------------
def _film_R_T(lam_um, n0, ns, layers):
    """layers: lista de (n, espesor_um). Incidencia normal, capas sin perdidas."""
    B, C = 1.0 + 0j, complex(ns)
    for n, d in reversed(layers):
        dl = 2.0 * math.pi * n * d / lam_um
        c, s = math.cos(dl), math.sin(dl)
        B, C = c * B + 1j * s / n * C, 1j * n * s * B + c * C
    r = (n0 * B - C) / (n0 * B + C)
    R = abs(r) ** 2
    return R, 1.0 - R


def compute_thin_film(params):
    lam = float(params.get("wavelength_um", 0.55))
    lam0 = float(params.get("design_wavelength_um", lam))
    n0 = float(params.get("n0", 1.0))
    sub_glass = params.get("glass")
    ns_fixed = float(params["n_sub"]) if params.get("n_sub") is not None else None
    if ns_fixed is None and sub_glass is None:
        raise ValueError("indicar 'n_sub' o 'glass' para el sustrato")

    def ns_at(lam_um):
        return ns_fixed if ns_fixed is not None else _glass_n(sub_glass, lam_um)

    layers = []
    for L in params.get("layers", []):
        n = float(L["n"])
        if L.get("quarter_wave"):
            d = lam0 / (4.0 * n)
        elif L.get("half_wave"):
            d = lam0 / (2.0 * n)
        else:
            d = float(L["thickness_um"])
        layers.append((n, d))
    R, T = _film_R_T(lam, n0, ns_at(lam), layers)
    R0 = ((n0 - ns_at(lam)) / (n0 + ns_at(lam))) ** 2
    out = {"wavelength_um": lam, "R": R, "T": T, "R_uncoated": R0,
           "layers_um": [{"n": n, "thickness_um": d} for n, d in layers],
           "ideal_single_layer_index": math.sqrt(n0 * ns_at(lam))}
    if params.get("wavelengths_um"):
        out["spectrum"] = [{"wavelength_um": float(wl), "R": _film_R_T(float(wl), n0, ns_at(float(wl)), layers)[0]}
                           for wl in params["wavelengths_um"]]
    return out


# ----------------------------------------------------------------------------
# Taller de vidrio
# ----------------------------------------------------------------------------
def _sag(R, h):
    if R is None or float(R) == 0:
        return 0.0
    R = float(R)
    if abs(h) > abs(R):
        raise ValueError(f"semi-diametro {h} mayor que |R|={abs(R)}")
    return R - math.copysign(math.sqrt(R * R - h * h), R)


def compute_grinding_tilt(params):
    if params.get("r_mean") is not None:
        r = float(params["r_mean"])
    elif params.get("r_outer") is not None and params.get("r_inner") is not None:
        r = 0.5 * (float(params["r_outer"]) + float(params["r_inner"]))
    else:
        raise ValueError("indicar 'r_mean' (radio medio del borde de la fresa) o 'r_outer' y 'r_inner'")
    if params.get("R") is not None:
        R = abs(float(params["R"]))
        if r > R:
            raise ValueError(f"fresa demasiado grande: r={r} > R={R} (no puede generar esa curvatura)")
        alpha = math.degrees(math.asin(r / R))
        return {"R": R, "r_mean": r, "tilt_deg": alpha,
                "depth_at_tool_edge": R - math.sqrt(R * R - r * r),
                "note": "alpha = angulo entre el eje de la fresa y el eje de la pieza; R = r/sin(alpha). Es el mismo angulo para superficie convexa o concava (cambia de que lado de la pieza se ubica la fresa)."}
    if params.get("tilt_deg") is not None:
        alpha = float(params["tilt_deg"])
        if not 0 < alpha <= 90:
            raise ValueError("tilt_deg debe estar en (0, 90]")
        return {"r_mean": r, "tilt_deg": alpha, "R": r / math.sin(math.radians(alpha))}
    raise ValueError("indicar 'R' (radio deseado) o 'tilt_deg'")


def compute_sagitta(params):
    out = {}
    if params.get("R") is not None and params.get("D") is not None:
        out["sagitta"] = _sag(params["R"], float(params["D"]) / 2.0)
    if params.get("sagitta") is not None and params.get("D") is not None:
        s, h = float(params["sagitta"]), float(params["D"]) / 2.0
        if s <= 0:
            raise ValueError("sagitta debe ser > 0")
        out["R_from_sagitta"] = (s * s + h * h) / (2.0 * s)
    if params.get("R1") is not None or params.get("R2") is not None:
        if params.get("D") is None or params.get("center_thickness") is None:
            raise ValueError("para espesor de borde indicar D y center_thickness (y R1, R2)")
        h = float(params["D"]) / 2.0
        tc = float(params["center_thickness"])
        s1, s2 = _sag(params.get("R1"), h), _sag(params.get("R2"), h)
        out["sag_front"], out["sag_back"] = s1, s2
        out["edge_thickness"] = tc + s2 - s1
    if not out:
        raise ValueError("indicar (R, D), (sagitta, D) o (R1, R2, D, center_thickness)")
    return out


def compute_newton_rings(params):
    lam_um = float(params.get("wavelength_um", 0.5461))
    out = {}
    if params.get("fringes") is not None:
        N = float(params["fringes"])
        h_um = N * lam_um / 2.0
        out["surface_error_um"] = h_um
        out["surface_error_waves"] = N / 2.0
        if params.get("R") is not None and params.get("semi_aperture") is not None:
            R, a = float(params["R"]), float(params["semi_aperture"])
            out["radius_error_abs"] = R * R * N * (lam_um * 1e-3) / (a * a)  # en mm si R y a en mm
            out["radius_error_note"] = "Delta R = R^2 N lambda / a^2 con R, a en mm; signo segun si el patron es cupula o depresion"
    if params.get("R") is not None and params.get("n_rings") is not None:
        R_mm = float(params["R"])
        k = int(params["n_rings"])
        out["dark_ring_radii_mm"] = [math.sqrt(m * (lam_um * 1e-3) * R_mm) for m in range(1, k + 1)]
    if not out:
        raise ValueError("indicar 'fringes' (con R y semi_aperture opcionales) o R + n_rings")
    return out


def compute_centering(params):
    n = float(params["n"]) if params.get("n") is not None else _index(params)[0]
    out = {}
    if params.get("deviation_arcmin") is not None:
        dev = float(params["deviation_arcmin"])
        out["wedge_arcmin"] = dev / (n - 1.0)
    elif params.get("wedge_arcmin") is not None:
        out["wedge_arcmin"] = float(params["wedge_arcmin"])
        out["deviation_arcmin"] = (n - 1.0) * out["wedge_arcmin"]
    elif params.get("decenter") is not None and params.get("f") is not None:
        dev_rad = float(params["decenter"]) / float(params["f"])
        out["deviation_arcmin"] = math.degrees(dev_rad) * 60.0
        out["wedge_arcmin"] = out["deviation_arcmin"] / (n - 1.0)
    else:
        raise ValueError("indicar deviation_arcmin, wedge_arcmin o (decenter y f)")
    out["n"] = n
    w_rad = math.radians(out["wedge_arcmin"] / 60.0)
    if params.get("D") is not None:
        out["edge_thickness_difference"] = float(params["D"]) * math.tan(w_rad)
    if params.get("f") is not None:
        out["equivalent_decenter"] = math.radians(out.get("deviation_arcmin", (n - 1.0) * out["wedge_arcmin"]) / 60.0) * float(params["f"])
    return out


# BK7 tipico (valores nominales redondeados)
_ANNEAL_DEFAULT = {"E_GPa": 82.0, "alpha_1e6": 7.1, "nu": 0.206,
                   "kappa_m2s": 5.17e-7, "stress_optic_TPa": 2.77}


def _anneal_consts(p):
    c = dict(_ANNEAL_DEFAULT)
    for k in c:
        if p.get(k) is not None:
            c[k] = float(p[k])
    return c


def compute_annealing(params):
    c = _anneal_consts(params)
    a = float(params["thickness_mm"]) * 1e-3 / 2.0       # semi-espesor (enfriamiento por ambas caras)
    E, al, nu = c["E_GPa"] * 1e9, c["alpha_1e6"] * 1e-6, c["nu"]
    kap, C = c["kappa_m2s"], c["stress_optic_TPa"] * 1e-12
    if params.get("spec_nm_per_cm") is not None or params.get("cooling_rate_K_per_h") is None:
        spec = float(params.get("spec_nm_per_cm", 10.0)) * 1e-9 / 1e-2   # m de retardo por m de camino
        sigma = spec / C
        dT = 3.0 * (1.0 - nu) * sigma / (E * al)
        q = 2.0 * kap * dT / (a * a)
        return {"thickness_mm": a * 2e3, "spec_nm_per_cm": float(params.get("spec_nm_per_cm", 10.0)),
                "allowed_stress_MPa": sigma / 1e6, "allowed_center_surface_dT_K": dT,
                "max_cooling_rate_K_per_h": q * 3600.0, "constants": c,
                "data_confidence": "cota de orden de magnitud (placa infinita, regimen elastico, constantes tipicas BK7). El programa de recocido real lo define el fabricante."}
    q = float(params["cooling_rate_K_per_h"]) / 3600.0
    dT = q * a * a / (2.0 * kap)
    sigma = E * al * dT / (3.0 * (1.0 - nu))
    retard = C * sigma * 1e-2 * 1e9          # nm por cm de camino
    return {"thickness_mm": a * 2e3, "cooling_rate_K_per_h": q * 3600.0,
            "center_surface_dT_K": dT, "stress_MPa": sigma / 1e6,
            "retardation_nm_per_cm": retard, "constants": c}


# ----------------------------------------------------------------------------
# Prismas y angulos
# ----------------------------------------------------------------------------
def _prism_dev(A, n, th1):
    s2 = math.sin(th1) / n
    th2 = math.asin(s2)
    th3 = A - th2
    s4 = n * math.sin(th3)
    if abs(s4) > 1:
        return None
    return th1 + math.asin(s4) - A


def compute_prism(params):
    A = math.radians(float(params["apex_deg"]))
    out = {"apex_deg": math.degrees(A)}
    if params.get("min_deviation_deg") is not None and params.get("n") is None and params.get("glass") is None:
        dm = math.radians(float(params["min_deviation_deg"]))
        out["n"] = math.sin((A + dm) / 2.0) / math.sin(A / 2.0)
        return out
    n, name = _index(params)
    out["n"], out["glass"] = n, name
    arg = n * math.sin(A / 2.0)
    out["min_deviation_deg"] = math.degrees(2.0 * math.asin(arg) - A) if arg <= 1 else None
    if arg > 1:
        out["note"] = "n sin(A/2) > 1: no hay desviacion minima (reflexion total interna)"
    if params.get("incidence_deg") is not None:
        d = _prism_dev(A, n, math.radians(float(params["incidence_deg"])))
        out["deviation_deg"] = None if d is None else math.degrees(d)
        if d is None:
            out["note"] = "reflexion total interna en la segunda cara"
    return out


def compute_interface_angles(params):
    n1, n2 = float(params["n1"]), float(params["n2"])
    out = {"brewster_deg": math.degrees(math.atan2(n2, n1)),
           "critical_deg": math.degrees(math.asin(n2 / n1)) if n1 > n2 else None}
    if params.get("incidence_deg") is not None:
        t1 = math.radians(float(params["incidence_deg"]))
        s2 = n1 * math.sin(t1) / n2
        if s2 > 1:
            out.update({"Rs": 1.0, "Rp": 1.0, "note": "reflexion total interna"})
        else:
            t2 = math.asin(s2)
            c1, c2 = math.cos(t1), math.cos(t2)
            rs = (n1 * c1 - n2 * c2) / (n1 * c1 + n2 * c2)
            rp = (n2 * c1 - n1 * c2) / (n2 * c1 + n1 * c2)
            out.update({"theta_t_deg": math.degrees(t2), "Rs": rs * rs, "Rp": rp * rp, "R_unpolarized": 0.5 * (rs * rs + rp * rp)})
    return out


# ----------------------------------------------------------------------------
# validate
# ----------------------------------------------------------------------------
def validate():
    checks = []

    def chk(name, ok, detail=""):
        checks.append({"name": name, "passed": bool(ok), "detail": detail})

    def close(a, b, tol=1e-9):
        return abs(a - b) <= tol * max(1.0, abs(b))

    # --- vidrio
    for g, d in GLASSES.items():
        r = compute_sellmeier({"glass": g})
        chk(f"sellmeier_{g}_nd", abs(r["nd"] - d["nd_nominal"]) < 3e-4, f"nd={r['nd']:.5f} nominal={d['nd_nominal']}")
        chk(f"sellmeier_{g}_vd", abs(r["abbe_vd"] - d["vd_nominal"]) < 0.4, f"Vd={r['abbe_vd']:.2f} nominal={d['vd_nominal']}")
    nb = compute_sellmeier({"glass": "N-BK7", "wavelength_um": 0.45})["n"]
    nr = compute_sellmeier({"glass": "N-BK7", "wavelength_um": 0.65})["n"]
    chk("dispersion_normal_bk7", nb > nr, f"n(450)={nb:.5f} n(650)={nr:.5f}")

    # --- lentes
    r = compute_lensmaker({"n": 1.5, "R1": 100, "R2": -100, "thickness": 0})
    chk("thin_biconvex_f", close(r["f"], 100.0), f"f={r['f']}")
    r = compute_lensmaker({"n": 1.5168, "R1": 51.68, "R2": None, "thickness": 0})
    chk("plano_convex_f", close(r["f"], 51.68 / 0.5168), f"f={r['f']}")
    n, R = 1.5, 10.0
    r = compute_lensmaker({"n": n, "R1": R, "R2": -R, "thickness": 2 * R})
    efl = n * 2 * R / (4 * (n - 1))
    chk("ball_lens_efl", close(r["f"], efl), f"f={r['f']} esperado={efl}")
    chk("ball_lens_bfd", close(r["bfd"], efl - R), f"bfd={r['bfd']} esperado={efl - R}")
    n, R1, R2, d = 1.6, 40.0, -60.0, 8.0
    lm = compute_lensmaker({"n": n, "R1": R1, "R2": R2, "thickness": d})
    ab = compute_abcd({"elements": [{"type": "surface", "R": R1, "n1": 1.0, "n2": n},
                                    {"type": "space", "d": d, "n": n},
                                    {"type": "surface", "R": R2, "n1": n, "n2": 1.0}]})
    chk("abcd_matches_lensmaker_f", close(ab["f_effective"], lm["f"]), f"{ab['f_effective']} vs {lm['f']}")
    chk("abcd_matches_lensmaker_bfd", close(ab["bfd"], lm["bfd"]), f"{ab['bfd']} vs {lm['bfd']}")
    chk("abcd_det_is_one", close(ab["det"], 1.0, 1e-12), f"det={ab['det']}")
    f1, f2, dd = 100.0, 50.0, 30.0
    ab = compute_abcd({"elements": [{"type": "thin_lens", "f": f1}, {"type": "space", "d": dd}, {"type": "thin_lens", "f": f2}]})
    chk("two_thin_lenses_gullstrand", close(ab["f_effective"], 1.0 / (1 / f1 + 1 / f2 - dd / (f1 * f2))), f"{ab['f_effective']}")
    lm = compute_lensmaker({"n": 1.5, "R1": 30, "R2": -30, "thickness": 5})
    chk("symmetric_ffd_bfd", close(abs(lm["ffd"]), lm["bfd"]), f"ffd={lm['ffd']} bfd={lm['bfd']}")

    # --- doblete acromatico
    ad = compute_achromat_doublet({"f": 200.0})
    chk("achromat_f_d_is_target", close(ad["f_d"], 200.0, 1e-9), f"f_d={ad['f_d']}")
    chk("achromat_cancels_FC", abs(ad["f_F"] - ad["f_C"]) < 1e-7 * 200.0, f"fF-fC={ad['axial_chromatic_FC']:.3e}")
    chk("achromat_powers_sum", close(ad["power_crown"] + ad["power_flint"], 1 / 200.0), f"{ad['power_crown'] + ad['power_flint']}")
    chk("achromat_crown_positive_flint_negative", ad["power_crown"] > 0 > ad["power_flint"], "")
    try:
        compute_achromat_doublet({"f": 100.0, "glass_crown": "F2", "glass_flint": "N-BK7"})
        chk("achromat_rejects_swapped_glasses", False, "no lanzo")
    except ValueError as e:
        chk("achromat_rejects_swapped_glasses", "crown" in str(e), str(e))
    ad2 = compute_achromat_doublet({"f": 200.0, "R1": 150.0})
    chk("achromat_custom_R1_still_achromat", abs(ad2["f_F"] - ad2["f_C"]) < 1e-7 * 200.0 and close(ad2["f_d"], 200.0), f"fF-fC={ad2['axial_chromatic_FC']:.2e}")

    # --- ray trace
    t = _trace([{"R": None, "d": 0, "n": 1.5}], 1.0, 0.0, math.radians(30))
    ang = math.atan2(t["u"][1], t["u"][0])
    chk("trace_snell_plane", close(math.sin(ang), math.sin(math.radians(30)) / 1.5, 1e-12), f"sin={math.sin(ang):.6f}")
    t = _trace([{"R": None, "d": 5, "n": 1.5}, {"R": None, "d": 0, "n": 1.0}], 1.0, 0.0, math.radians(20))
    ang = math.degrees(math.atan2(t["u"][1], t["u"][0]))
    chk("trace_parallel_plate_keeps_direction", close(ang, 20.0, 1e-10), f"{ang}")
    rt = compute_ray_trace({"surfaces": [{"R": 50.0, "d": 0, "n": 1.5}], "heights": [1e-4]})
    z = rt["rays"][0]["axis_crossing_from_last_vertex"]
    chk("trace_single_surface_paraxial_image", close(z, 1.5 * 50.0 / 0.5, 1e-6), f"z={z} esperado=150")
    lens = [{"R": 100.0, "d": 5.0, "n": 1.5168}, {"R": -100.0, "d": 0.0, "n": 1.0}]
    rt = compute_ray_trace({"surfaces": lens, "heights": [1e-4, 10.0]})
    chk("trace_paraxial_matches_abcd", abs(rt["rays"][0]["LSA"]) < 1e-5, f"LSA(par)={rt['rays'][0]['LSA']:.2e}")
    chk("trace_spherical_aberration_undercorrected", rt["rays"][1]["LSA"] < 0, f"LSA(marg)={rt['rays'][1]['LSA']:.4f}")
    rt = compute_ray_trace({"surfaces": [{"R": 5.0, "d": 0, "n": 1.0 + 1e-9}], "heights": [4.9], "n0": 1.5})
    chk("trace_flags_TIR_or_ok_without_crash", rt["rays"][0]["status"] in ("ok", "TIR", "miss"), rt["rays"][0]["status"])

    # --- capas finas
    ns, nf = 1.52, 1.38
    r0 = compute_thin_film({"n_sub": ns, "layers": []})
    chk("film_bare_fresnel", close(r0["R"], ((1 - ns) / (1 + ns)) ** 2, 1e-12), f"R={r0['R']:.5f}")
    r1 = compute_thin_film({"wavelength_um": 0.55, "n_sub": ns, "layers": [{"n": nf, "quarter_wave": True}]})
    ana = ((ns - nf ** 2) / (ns + nf ** 2)) ** 2
    chk("film_quarter_wave_analytic", close(r1["R"], ana, 1e-10), f"R={r1['R']:.5f} analitico={ana:.5f}")
    r2 = compute_thin_film({"wavelength_um": 0.55, "n_sub": ns, "layers": [{"n": nf, "half_wave": True}]})
    chk("film_half_wave_is_absent", close(r2["R"], r0["R"], 1e-10), f"R={r2['R']:.5f}")
    chk("film_energy_conservation", close(r1["R"] + r1["T"], 1.0, 1e-12), "")
    chk("film_mgf2_reduces_reflection", r1["R"] < r0["R"] / 2, f"{r1['R']:.4f} vs {r0['R']:.4f}")

    # --- taller
    g = compute_grinding_tilt({"R": 100.0, "r_mean": 40.0})
    chk("grinding_tilt_value", close(g["tilt_deg"], math.degrees(math.asin(0.4)), 1e-12), f"{g['tilt_deg']:.4f} deg")
    g2 = compute_grinding_tilt({"tilt_deg": g["tilt_deg"], "r_mean": 40.0})
    chk("grinding_tilt_roundtrip", close(g2["R"], 100.0, 1e-12), f"R={g2['R']}")
    g3 = compute_grinding_tilt({"R": 40.0, "r_outer": 45.0, "r_inner": 35.0})
    chk("grinding_tilt_r_equals_R_is_90deg", close(g3["tilt_deg"], 90.0, 1e-9), f"{g3['tilt_deg']}")
    try:
        compute_grinding_tilt({"R": 30.0, "r_mean": 40.0})
        chk("grinding_tilt_rejects_big_tool", False, "no lanzo")
    except ValueError as e:
        chk("grinding_tilt_rejects_big_tool", "demasiado grande" in str(e), str(e))
    s = compute_sagitta({"R": 100.0, "D": 40.0})["sagitta"]
    chk("sagitta_value", close(s, 100 - math.sqrt(10000 - 400), 1e-12), f"s={s:.5f}")
    chk("sagitta_inverse", close(compute_sagitta({"sagitta": s, "D": 40.0})["R_from_sagitta"], 100.0, 1e-10), "")
    e = compute_sagitta({"R1": 100.0, "R2": -100.0, "D": 40.0, "center_thickness": 5.0})
    chk("edge_thickness_biconvex", close(e["edge_thickness"], 5.0 - 2 * s, 1e-12), f"{e['edge_thickness']:.4f}")
    e2 = compute_sagitta({"R1": 100.0, "R2": 100.0, "D": 40.0, "center_thickness": 5.0})
    chk("edge_thickness_meniscus_equal_radii", close(e2["edge_thickness"], 5.0, 1e-12), f"{e2['edge_thickness']}")

    N, lam, Rm, a = 2.0, 0.5461, 1000.0, 20.0
    nr_ = compute_newton_rings({"fringes": N, "wavelength_um": lam, "R": Rm, "semi_aperture": a, "n_rings": 3})
    exact = abs(_sag(Rm + nr_["radius_error_abs"], a) - _sag(Rm, a))
    chk("newton_radius_error_matches_sag_diff", close(exact, N * lam * 1e-3 / 2.0, 1e-3), f"dS={exact:.3e} esperado={N * lam * 1e-3 / 2:.3e} mm")
    chk("newton_error_waves", close(nr_["surface_error_waves"], 1.0, 1e-12), "")
    chk("newton_ring_radii", close(nr_["dark_ring_radii_mm"][3 - 1], math.sqrt(3 * lam * 1e-3 * Rm), 1e-12), "")

    cw = compute_centering({"n": 1.5, "deviation_arcmin": 3.0, "D": 25.0, "f": 100.0})
    chk("centering_wedge_from_deviation", close(cw["wedge_arcmin"], 6.0, 1e-12), f"{cw['wedge_arcmin']}")
    chk("centering_edge_difference", close(cw["edge_thickness_difference"], 25.0 * math.tan(math.radians(6.0 / 60.0)), 1e-12), f"{cw['edge_thickness_difference']:.5f}")
    cd = compute_centering({"n": 1.5, "decenter": 0.1, "f": 100.0})
    chk("centering_decenter_to_deviation", close(cd["deviation_arcmin"], math.degrees(0.001) * 60, 1e-12), f"{cd['deviation_arcmin']:.4f}'")

    an1 = compute_annealing({"thickness_mm": 10.0, "spec_nm_per_cm": 10.0})
    an2 = compute_annealing({"thickness_mm": 20.0, "spec_nm_per_cm": 10.0})
    chk("annealing_rate_scales_inverse_square", close(an1["max_cooling_rate_K_per_h"] / an2["max_cooling_rate_K_per_h"], 4.0, 1e-9), f"{an1['max_cooling_rate_K_per_h']:.1f} / {an2['max_cooling_rate_K_per_h']:.1f}")
    back = compute_annealing({"thickness_mm": 10.0, "cooling_rate_K_per_h": an1["max_cooling_rate_K_per_h"]})
    chk("annealing_roundtrip_retardation", close(back["retardation_nm_per_cm"], 10.0, 1e-9), f"{back['retardation_nm_per_cm']:.4f} nm/cm")

    # --- prisma / angulos
    pr = compute_prism({"apex_deg": 60.0, "n": 1.5})
    chk("prism_min_deviation", close(pr["min_deviation_deg"], 2 * math.degrees(math.asin(0.75)) - 60.0, 1e-12), f"{pr['min_deviation_deg']:.4f}")
    inv = compute_prism({"apex_deg": 60.0, "min_deviation_deg": pr["min_deviation_deg"]})
    chk("prism_index_from_min_deviation", close(inv["n"], 1.5, 1e-12), f"n={inv['n']}")
    # el angulo de incidencia de desviacion minima es simetrico; barrido numerico confirma que es el minimo
    th_sym = math.degrees(math.asin(1.5 * math.sin(math.radians(30.0))))
    dmin_sym = compute_prism({"apex_deg": 60.0, "n": 1.5, "incidence_deg": th_sym})["deviation_deg"]
    scan = [compute_prism({"apex_deg": 60.0, "n": 1.5, "incidence_deg": x})["deviation_deg"] for x in (th_sym - 5, th_sym + 5)]
    chk("prism_trace_hits_min_at_symmetric_incidence", close(dmin_sym, pr["min_deviation_deg"], 1e-10) and all(s_ > dmin_sym for s_ in scan), f"{dmin_sym:.4f}")
    ia = compute_interface_angles({"n1": 1.0, "n2": 1.5, "incidence_deg": 0.0})
    chk("fresnel_normal_incidence_4pct", close(ia["Rs"], 0.04, 1e-12) and close(ia["Rp"], 0.04, 1e-12), f"Rs={ia['Rs']:.5f}")
    ia = compute_interface_angles({"n1": 1.0, "n2": 1.5, "incidence_deg": math.degrees(math.atan(1.5))})
    chk("brewster_zero_Rp", ia["Rp"] < 1e-20 and close(ia["brewster_deg"], 56.3099324740202, 1e-9), f"Rp={ia['Rp']:.2e}")
    ic = compute_interface_angles({"n1": 1.5, "n2": 1.0})
    chk("critical_angle", close(ic["critical_deg"], 41.8103148957786, 1e-9), f"{ic['critical_deg']:.4f}")

    # --- errores
    try:
        compute_sellmeier({"glass": "no_existe"})
        chk("error_unknown_glass", False, "no lanzo")
    except ValueError as e:
        chk("error_unknown_glass", "no esta en el catalogo" in str(e), str(e))

    return {"validation_passed": all(c["passed"] for c in checks),
            "checks_passed": sum(c["passed"] for c in checks),
            "checks_total": len(checks), "checks": checks}


_MODES = {
    "sellmeier": compute_sellmeier, "lensmaker": compute_lensmaker, "abcd_matrix": compute_abcd,
    "achromat_doublet": compute_achromat_doublet, "ray_trace": compute_ray_trace, "thin_film": compute_thin_film,
    "grinding_tilt": compute_grinding_tilt, "sagitta": compute_sagitta, "newton_rings": compute_newton_rings,
    "centering": compute_centering, "annealing": compute_annealing,
    "prism": compute_prism, "interface_angles": compute_interface_angles,
}


def run(mode="validate", params=None, **kwargs):
    params = params or {}
    if mode == "validate":
        return validate()
    if mode in _MODES:
        return _MODES[mode](params)
    raise ValueError(f"mode '{mode}' no reconocido. Validos: {', '.join(list(_MODES) + ['validate'])}")


TOOL_SCHEMA = {
    "name": "optics_tool",
    "description": (
        "Optica geometrica paraxial y herramientas de taller de vidrio. Todos los parametros van en params. "
        "DISENO: sellmeier(glass|B,C, wavelength_um) -> n, nd/nF/nC, Abbe; "
        "lensmaker(n|glass, R1, R2, thickness) -> f, bfd, ffd, planos principales (R>0 centro a la derecha, null=plano); "
        "abcd_matrix(elements=[{type:'surface',R,n1,n2}|{type:'space',d,n}|{type:'thin_lens',f}], n_in, n_out); "
        "achromat_doublet(f, glass_crown, glass_flint, R1 opcional) -> radios y focales en d/F/C; "
        "ray_trace(surfaces=[{R,d,n}], heights|semi_aperture+n_rays, field_angle_deg, n0) -> LSA y spot; "
        "thin_film(n_sub|glass, layers=[{n, quarter_wave|half_wave|thickness_um}], wavelength_um, design_wavelength_um, wavelengths_um) -> R, T. "
        "TALLER: grinding_tilt(R, r_mean|r_outer+r_inner) o (tilt_deg, r_mean); "
        "sagitta(R,D) | (sagitta,D) | (R1,R2,D,center_thickness)->espesor de borde; "
        "newton_rings(fringes, wavelength_um, R, semi_aperture, n_rings); "
        "centering(n, deviation_arcmin|wedge_arcmin|decenter+f, D, f); "
        "annealing(thickness_mm, spec_nm_per_cm | cooling_rate_K_per_h, constantes opcionales; cota de orden de magnitud). "
        "OTROS: prism(apex_deg, n|glass, incidence_deg | min_deviation_deg); "
        "interface_angles(n1, n2, incidence_deg) -> Brewster, critico, Rs/Rp. "
        "validate. Longitudes en una unidad consistente (wavelength_um en micras; newton_rings radios en mm)."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {"type": "string",
                     "enum": ["sellmeier", "lensmaker", "abcd_matrix", "achromat_doublet", "ray_trace", "thin_film",
                              "grinding_tilt", "sagitta", "newton_rings", "centering", "annealing",
                              "prism", "interface_angles", "validate"],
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
    res = validate()
    print(json.dumps({k: res[k] for k in ("validation_passed", "checks_passed", "checks_total")}, indent=2))
    for c in res["checks"]:
        if not c["passed"]:
            print("FALLO:", c["name"], c["detail"])
