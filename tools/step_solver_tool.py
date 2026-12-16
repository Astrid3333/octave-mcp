#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
step_solver_tool.py  --  Resolución paso a paso con verificación inmediata.

Cada modo devuelve TRES cosas:
  1. "pasos"         lista de pasos (regla aplicada, expresión, explicación en español)
  2. "resultado"     la respuesta final
  3. "verificacion"  comprobación independiente del resultado (sustitución,
                     derivada numérica por mpmath, residuo A·x-b, cuadratura numérica)

Modos:
  solve_equation       ecuaciones en una variable (lineal, cuadrática, factorizable, otras)
  differentiate        derivadas (suma, producto, cociente, cadena, potencia, elementales)
  integrate            integrales indefinidas y definidas (linealidad, potencia, sustitución lineal)
  solve_linear_system  Gauss-Jordan con cada operación de fila
  verify               corrige la respuesta de un estudiante (ecuación / derivada / integral)
  validate             autotest del propio tool

Dependencias: sympy, mpmath (ya vienen con sympy). Sin Octave: es puro Python.

IMPORTANTE (stdio MCP): nunca imprimir a stdout; los avisos van a stderr.
"""

import json
import math
import random
import signal
import sys
from contextlib import contextmanager

import sympy as sp
import mpmath as mp
from sympy.parsing.sympy_parser import (
    parse_expr,
    standard_transformations,
    implicit_multiplication_application,
    convert_xor,
)

TOOL_NAME = "step_solver_tool"
MODES = ["solve_equation", "differentiate", "integrate",
         "solve_linear_system", "verify", "validate"]
MAX_STEPS = 60
TIMEOUT_S = 20
MAX_EXPR_LEN = 300

# ----------------------------------------------------------------------
# Ayuda por modo (el contrato de parámetros, que antes no estaba documentado)
# ----------------------------------------------------------------------
_HELP = {
    "solve_equation": {
        "requeridos": {"equation": "texto, ej. 'x^2 - 5x + 6 = 0' (si no hay '=', se asume '= 0')"},
        "opcionales": {"variable": "ej. 'x' (se detecta sola si hay una)",
                       "dominio": "'real' (default) o 'complejo'"},
    },
    "differentiate": {
        "requeridos": {"expression": "texto, ej. 'x^2*sin(x)'"},
        "opcionales": {"variable": "ej. 'x'", "order": "1 a 3 (default 1)"},
    },
    "integrate": {
        "requeridos": {"expression": "texto, ej. '3x^2 + 2x'"},
        "opcionales": {"variable": "ej. 'x'",
                       "lower": "límite inferior (para integral definida), ej. '0'",
                       "upper": "límite superior, ej. '1', 'pi', 'oo'"},
    },
    "solve_linear_system": {
        "requeridos": {"matrix": "lista de filas, ej. [[2,1],[1,-1]]",
                       "rhs": "lista del lado derecho, ej. [5,1]"},
        "opcionales": {"variables": "nombres, ej. ['x','y']"},
    },
    "verify": {
        "requeridos": {"kind": "'equation' | 'derivative' | 'integral'",
                       "answer": "la respuesta del estudiante (texto; para ecuaciones puede ser "
                                 "lista o 'x=2, x=3')"},
        "segun_kind": {"equation": {"equation": "texto"},
                       "derivative": {"expression": "texto", "order": "opcional"},
                       "integral": {"expression": "texto", "lower/upper": "opcionales"}},
        "opcionales": {"variable": "ej. 'x'", "mostrar_solucion": "bool, default true"},
    },
    "validate": {"requeridos": {}, "opcionales": {}},
}

# ----------------------------------------------------------------------
# Parseo seguro
# ----------------------------------------------------------------------
_TRANSFORMS = standard_transformations + (implicit_multiplication_application, convert_xor)
_LOCAL = {c: sp.Symbol(c) for c in "abcdfghijklmnopqrstuvwxyzABCDFGHJKLMNOPQRSTUVWXYZ"}
_LOCAL["e"] = sp.E
_LOCAL["ln"] = sp.log
_BAD = ("__", "import", "exec", "eval", "open(", "lambda", "getattr")


def _parse(text, what="expresión"):
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        text = repr(text)
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{what}: falta o está vacía (debe ser texto, ej. 'x^2 - 5x + 6')")
    if len(text) > MAX_EXPR_LEN:
        raise ValueError(f"{what}: demasiado larga ({len(text)} > {MAX_EXPR_LEN} caracteres)")
    low = text.lower()
    for bad in _BAD:
        if bad in low:
            raise ValueError(f"{what}: contiene '{bad}', no permitido")
    t = text.replace("²", "^2").replace("³", "^3")
    try:
        return parse_expr(t, local_dict=dict(_LOCAL), transformations=_TRANSFORMS)
    except Exception as exc:
        raise ValueError(f"{what}: no pude interpretar '{text}' ({type(exc).__name__}: {exc}). "
                         f"Usá '*' o espacios entre variables, '^' para potencias.")


def _pick_var(expr, var_name):
    if var_name:
        return sp.Symbol(str(var_name))
    fs = sorted(expr.free_symbols, key=lambda s: s.name)
    if not fs:
        return sp.Symbol("x")
    if len(fs) == 1:
        return fs[0]
    if sp.Symbol("x") in fs:
        return sp.Symbol("x")
    raise ValueError(f"hay varias variables {[s.name for s in fs]}: indicá cuál con 'variable'")


# ----------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------
def _tex(e):
    try:
        return sp.latex(e) if isinstance(e, sp.Basic) else str(e)
    except Exception:
        return str(e)


class _Steps:
    def __init__(self):
        self.items = []
        self.truncated = False
        self.cas_fallback = False

    def add(self, regla, expr, porque):
        if len(self.items) >= MAX_STEPS:
            self.truncated = True
            return
        self.items.append({"n": len(self.items) + 1, "regla": regla,
                           "expresion": str(expr), "latex": _tex(expr),
                           "explicacion": porque})


@contextmanager
def _limit(seconds=TIMEOUT_S):
    armed = False
    old = None
    if hasattr(signal, "SIGALRM"):
        try:
            def _h(signum, frame):
                raise TimeoutError(f"se superó el límite de {seconds}s (expresión demasiado costosa)")
            old = signal.signal(signal.SIGALRM, _h)
            signal.alarm(seconds)
            armed = True
        except ValueError:      # no es el hilo principal
            armed = False
    try:
        yield
    finally:
        if armed:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)


def _clean(o):
    """Todo a tipos JSON nativos (evita el bug de bool/numpy no serializable)."""
    if isinstance(o, bool):
        return bool(o)
    if o is None or isinstance(o, (int, str)):
        return o
    if isinstance(o, float):
        return o if math.isfinite(o) else str(o)
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [_clean(v) for v in o]
    if isinstance(o, sp.Basic):
        return str(o)
    try:
        import numpy as np
        if isinstance(o, np.generic):
            return _clean(o.item())
    except Exception:
        pass
    return str(o)


def _rand_subs(symbols, rng, lo=0.6, hi=2.6):
    return {s: sp.Float(rng.uniform(lo, hi), 20) for s in symbols}


def _finite_complex(v):
    try:
        c = complex(v)
        return c if (math.isfinite(c.real) and math.isfinite(c.imag)) else None
    except Exception:
        return None


# ----------------------------------------------------------------------
# Verificaciones numéricas independientes (mpmath)
# ----------------------------------------------------------------------
def _numeric_derivative_match(orig, claimed, x, order=1, npts=6, seed=7):
    """¿claimed == d^order(orig)/dx^order ?  Derivada numérica con mpmath.diff,
    independiente de las reglas simbólicas usadas para obtener 'claimed'."""
    mp.mp.dps = 30
    others = [s for s in (orig.free_symbols | claimed.free_symbols) if s != x]
    rng = random.Random(seed)
    try:
        f = sp.lambdify([x] + others, orig, "mpmath")
        g = sp.lambdify([x] + others, claimed, "mpmath")
    except Exception as exc:
        return {"metodo": "derivada numérica (mpmath.diff)", "puntos_validos": 0,
                "passed": False, "nota": f"no pude evaluar: {exc}"}
    ok_pts, worst = 0, 0.0
    for _ in range(npts * 4):
        x0 = rng.uniform(0.35, 2.65)
        extra = [rng.uniform(0.6, 2.6) for _ in others]
        try:
            num = mp.diff(lambda t: f(t, *extra), x0, order)
            val = g(x0, *extra)
            if isinstance(num, mp.mpc) or isinstance(val, mp.mpc):
                num, val = complex(num), complex(val)
                if not (math.isfinite(abs(num)) and math.isfinite(abs(val))):
                    continue
            err = abs(num - val) / max(1.0, abs(num))
        except Exception:
            continue
        if not math.isfinite(float(abs(err))):
            continue
        ok_pts += 1
        worst = max(worst, float(abs(err)))
        if ok_pts >= npts:
            break
    passed = ok_pts >= 3 and worst < 1e-8
    return {"metodo": "derivada numérica (mpmath.diff) en puntos al azar",
            "puntos_validos": ok_pts, "error_relativo_max": worst, "passed": bool(passed)}


def _nice(e):
    """Forma legible: polinomios expandidos; racionales factorizados; el resto simplificado."""
    try:
        if e.is_polynomial():
            return sp.expand(e)
    except Exception:
        pass
    cands = [sp.simplify(e)]
    try:
        cands.append(sp.factor(sp.cancel(sp.together(e))))
    except Exception:
        pass
    return min(cands, key=lambda c: sp.count_ops(c))


def _symbolic_zero(expr):
    try:
        return bool(sp.simplify(expr) == 0)
    except Exception:
        return False


# ======================================================================
#  MODO 1: ecuaciones
# ======================================================================
def _split_equation(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("equation: falta (ej. 'x^2 - 5x + 6 = 0')")
    if text.count("=") > 1:
        raise ValueError("equation: hay más de un '='")
    if "=" in text:
        l, r = text.split("=")
        return _parse(l, "lado izquierdo"), _parse(r, "lado derecho")
    return _parse(text, "equation"), sp.Integer(0)


def _solve_quadratic(a, b, c, x, st):
    st.add("Identificar coeficientes", f"a = {a},  b = {b},  c = {c}",
           f"La ecuación tiene la forma a·{x}² + b·{x} + c = 0.")
    D = sp.expand(b ** 2 - 4 * a * c)
    st.add("Discriminante", f"Δ = b² − 4ac = ({b})² − 4·({a})·({c}) = {D}",
           "El signo de Δ dice cuántas raíces reales hay.")
    if D.is_number:
        if D > 0:
            st.add("Interpretar Δ", f"Δ = {D} > 0", "Dos raíces reales distintas.")
        elif D == 0:
            st.add("Interpretar Δ", "Δ = 0", "Una raíz real doble.")
        else:
            st.add("Interpretar Δ", f"Δ = {D} < 0", "No hay raíces reales; hay dos complejas conjugadas.")
    sq = sp.sqrt(D)
    r1 = sp.simplify((-b + sq) / (2 * a))
    r2 = sp.simplify((-b - sq) / (2 * a))
    st.add("Fórmula cuadrática", f"{x} = (−b ± √Δ) / (2a) = (−({b}) ± √({D})) / (2·{a})",
           "Se reemplazan los coeficientes en la fórmula general.")
    if r1 == r2:
        st.add("Raíz", f"{x} = {r1}", "Raíz doble.")
        return [r1, r1]
    st.add("Raíces", f"{x}₁ = {r1},   {x}₂ = {r2}", "Se calculan las dos raíces (+ y −).")
    return [r1, r2]


def _solve_core(lhs, rhs, x, st, dominio="real"):
    """Devuelve dict con soluciones y metadatos. Registra pasos en st."""
    f0 = lhs - rhs
    st.add("Ecuación original", f"{lhs} = {rhs}", "Punto de partida.")
    if rhs != 0:
        st.add("Pasar todo a un lado", f"{f0} = 0", "Restamos el lado derecho para igualar a cero.")
    f = sp.expand(f0)
    if f != f0:
        st.add("Expandir y reducir", f"{f} = 0", "Desarrollamos productos y sumamos términos semejantes.")

    roots_all = None      # lista con multiplicidad, todas las raíces complejas
    grado = None
    try:
        poly = sp.Poly(f, x)
        if any(g != x and g.has(x) for g in poly.gens):
            poly = None
    except sp.PolynomialError:
        poly = None

    if poly is not None:
        grado = poly.degree()
        if grado <= 0:
            if f == 0:
                st.add("Identidad", "0 = 0", "Se cumple para todo valor: infinitas soluciones.")
                return {"tipo": "identidad", "soluciones": [], "complejas_no_reales": [],
                        "grado": 0, "multiplicidad_total": None}
            st.add("Contradicción", f"{f} = 0", "Es imposible: la ecuación no tiene solución.")
            return {"tipo": "sin_solucion", "soluciones": [], "complejas_no_reales": [],
                    "grado": 0, "multiplicidad_total": 0}
        if grado == 1:
            a, b = poly.all_coeffs()
            st.add("Ecuación lineal", f"({a})·{x} + ({b}) = 0", f"Es de primer grado en {x}.")
            r = sp.simplify(-b / a)
            st.add("Despejar", f"{x} = −({b}) / ({a}) = {r}", "Pasamos el término independiente y dividimos por el coeficiente.")
            roots_all = [r]
        elif grado == 2:
            a, b, c = poly.all_coeffs()
            roots_all = _solve_quadratic(a, b, c, x, st)
            fac = sp.factor(f)
            if fac != f and sp.Mul(*[t for t in fac.args]) is not None:
                st.add("Forma factorizada (comprobación cruzada)", f"{fac} = 0",
                       "Las mismas raíces salen de igualar cada factor a cero.")
        else:
            cf, flist = sp.factor_list(f)
            if len(flist) > 1 or flist[0][1] > 1:
                st.add("Factorizar", f"{sp.factor(f)} = 0",
                       "Descomponemos el polinomio en factores irreducibles sobre los racionales.")
                st.add("Producto cero", "A·B·… = 0  ⇒  algún factor es 0",
                       "Un producto es cero solo si alguno de sus factores lo es.")
            roots_all = []
            for fac, mult in flist:
                fp = sp.Poly(fac, x)
                d = fp.degree()
                if d == 0:
                    continue
                if d == 1:
                    a, b = fp.all_coeffs()
                    r = sp.simplify(-b / a)
                    st.add("Factor lineal", f"{fac} = 0  ⇒  {x} = {r}", f"(multiplicidad {mult})")
                    rr = [r]
                elif d == 2:
                    a, b, c = fp.all_coeffs()
                    st.add("Factor cuadrático", f"{fac} = 0", f"(multiplicidad {mult}) se resuelve con la fórmula general.")
                    rr = _solve_quadratic(a, b, c, x, st)
                else:
                    dd = sp.roots(fp, x)
                    if sum(dd.values()) == d:
                        rr = [r for r, m in dd.items() for _ in range(m)]
                        st.add("Factor de grado %d" % d, f"{fac} = 0  ⇒  {list(dd.keys())}",
                               "Raíces exactas obtenidas por el CAS (sin radicales paso a paso).")
                    else:
                        rr = [sp.N(r, 15) for r in fp.nroots(n=15, maxsteps=200)]
                        st.add("Factor de grado %d" % d, f"{fac} = 0  ⇒  raíces numéricas {rr}",
                               "No hay fórmula con radicales: se aproximan numéricamente.")
                        st.cas_fallback = True
                    st.cas_fallback = True
                roots_all.extend(rr * mult if mult > 1 and d <= 2 and False else rr)
                if mult > 1 and d <= 2:
                    # la multiplicidad del factor eleva la de cada raíz
                    roots_all.extend(rr * (mult - 1))
    else:
        st.cas_fallback = True
        st.add("Ecuación no polinómica", f"{f} = 0",
               "No es un polinomio en la variable: la resuelve el CAS y cada solución se verifica "
               "por sustitución (se descartan las extrañas).")
        try:
            sols = sp.solve(f, x)
        except Exception as exc:
            raise ValueError(f"no pude resolver la ecuación: {exc}")
        roots_all = list(sols)
        st.add("Candidatas", str(roots_all), "Se comprobará cada una en la ecuación original.")

    # verificar cada candidata en la ecuación ORIGINAL (descarta extrañas)
    validas, extranas = [], []
    seen = []
    for r in roots_all:
        key = sp.nsimplify(r) if r.is_number else r
        res = (lhs.subs(x, r) - rhs.subs(x, r))
        c = _finite_complex(sp.N(res, 30)) if res.is_number else None
        if c is None or abs(c) > 1e-9:
            if res.is_number and (sp.simplify(res) == 0):
                pass
            else:
                extranas.append(r)
                continue
        validas.append(r)
    # multiplicidades
    uniq, mults = [], []
    for r in validas:
        for i, u in enumerate(uniq):
            if sp.simplify(u - r) == 0:
                mults[i] += 1
                break
        else:
            uniq.append(r)
            mults.append(1)
    reales = [r for r in uniq if (sp.im(sp.N(r, 30)) == 0 if r.is_number else True)]
    complejas = [r for r in uniq if r not in reales]
    return {"tipo": "finita", "todas": uniq, "multiplicidades": mults,
            "soluciones": reales if dominio == "real" else uniq,
            "complejas_no_reales": complejas, "extranas": extranas,
            "grado": grado, "multiplicidad_total": sum(mults)}


def _mode_solve_equation(p):
    lhs, rhs = _split_equation(p.get("equation"))
    x = _pick_var(lhs - rhs, p.get("variable"))
    dom = str(p.get("dominio", "real")).lower()
    if dom not in ("real", "complejo"):
        raise ValueError("dominio: debe ser 'real' o 'complejo'")
    st = _Steps()
    core = _solve_core(lhs, rhs, x, st, dom)
    if core["tipo"] == "identidad":
        res, res_txt = "toda la recta real (identidad)", "toda la recta real (identidad)"
        ver = {"metodo": "la diferencia simplifica a 0", "passed": True}
    elif core["tipo"] == "sin_solucion":
        res, res_txt = [], "sin solución"
        ver = {"metodo": "la diferencia es una constante distinta de 0", "passed": True}
    else:
        sols = core["soluciones"]
        res = [str(s) for s in sols]
        res_txt = "{" + ", ".join(res) + "}" if res else "sin soluciones en el dominio elegido"
        if core["complejas_no_reales"] and dom == "real":
            st.add("Soluciones complejas", str(core["complejas_no_reales"]),
                   "Existen pero no son reales; usá dominio='complejo' para incluirlas.")
        st.add("Resultado", f"{x} ∈ {res_txt}", "Soluciones finales.")
        detalle = []
        ok_all = True
        for s in core["todas"]:
            r = lhs.subs(x, s) - rhs.subs(x, s)
            rn = _finite_complex(sp.N(r, 30)) if r.is_number else None
            resid = abs(rn) if rn is not None else None
            good = (resid is not None and resid < 1e-9) or bool(r.is_number and sp.simplify(r) == 0)
            ok_all = ok_all and good
            detalle.append({"solucion": str(s), "residuo": (float(resid) if resid is not None else None),
                            "cumple": bool(good)})
        completo = True
        if core["grado"] is not None and core["multiplicidad_total"] is not None:
            completo = (core["multiplicidad_total"] == core["grado"])
        ver = {"metodo": "sustitución en la ecuación original (|lado izq − lado der| < 1e-9)",
               "detalle": detalle,
               "completitud": ("el número de raíces (con multiplicidad) coincide con el grado "
                               f"{core['grado']}" if completo else
                               "ATENCIÓN: faltan raíces respecto del grado"),
               "soluciones_extranas_descartadas": [str(e) for e in core.get("extranas", [])],
               "passed": bool(ok_all and completo)}
    return {"problema": f"{lhs} = {rhs}", "variable": str(x), "dominio": dom,
            "pasos": st, "resultado": res, "resultado_texto": res_txt,
            "complejas_no_reales": [str(c) for c in core.get("complejas_no_reales", [])],
            "verificacion": ver}


# ======================================================================
#  MODO 2: derivadas
# ======================================================================
_ELEM = {
    sp.sin: (lambda u: sp.cos(u), "(sen u)' = cos u"),
    sp.cos: (lambda u: -sp.sin(u), "(cos u)' = −sen u"),
    sp.tan: (lambda u: 1 / sp.cos(u) ** 2, "(tan u)' = 1/cos² u"),
    sp.exp: (lambda u: sp.exp(u), "(eᵘ)' = eᵘ"),
    sp.log: (lambda u: 1 / u, "(ln u)' = 1/u"),
    sp.asin: (lambda u: 1 / sp.sqrt(1 - u ** 2), "(arcsen u)' = 1/√(1−u²)"),
    sp.acos: (lambda u: -1 / sp.sqrt(1 - u ** 2), "(arccos u)' = −1/√(1−u²)"),
    sp.atan: (lambda u: 1 / (1 + u ** 2), "(arctan u)' = 1/(1+u²)"),
    sp.sinh: (lambda u: sp.cosh(u), "(senh u)' = cosh u"),
    sp.cosh: (lambda u: sp.sinh(u), "(cosh u)' = senh u"),
    sp.tanh: (lambda u: 1 / sp.cosh(u) ** 2, "(tanh u)' = 1/cosh² u"),
}


def _d(e, x, st):
    if not e.has(x):
        st.add("Constante", f"d/d{x}({e}) = 0", "La derivada de una constante es 0.")
        return sp.Integer(0)
    if e == x:
        st.add("Variable", f"d/d{x}({x}) = 1", "La derivada de la variable respecto de sí misma es 1.")
        return sp.Integer(1)
    if e.is_Add:
        st.add("Linealidad (suma)", f"d/d{x}({e}) = " + " + ".join(f"d/d{x}({t})" for t in e.args),
               "La derivada de una suma es la suma de las derivadas.")
        return sp.Add(*[_d(t, x, st) for t in e.args])
    if e.is_Mul:
        num, den = sp.fraction(e)
        if den != 1 and den.has(x):
            u, v = num, den
            st.add("Regla del cociente", f"d/d{x}(({u})/({v})) = (u'·v − u·v') / v²   con u = {u}, v = {v}",
                   "Se deriva numerador y denominador por separado y se combinan.")
            du = _d(u, x, st)
            dv = _d(v, x, st)
            st.add("Armar el cociente", f"(({du})·({v}) − ({u})·({dv})) / ({v})²", "Se reemplazan u, v, u', v'.")
            return (du * v - u * dv) / v ** 2
        consts = [t for t in e.args if not t.has(x)]
        rest = [t for t in e.args if t.has(x)]
        if consts:
            c, r = sp.Mul(*consts), sp.Mul(*rest)
            st.add("Constante por función", f"d/d{x}({c}·{r}) = {c}·d/d{x}({r})",
                   "Las constantes salen fuera de la derivada.")
            return c * _d(r, x, st)
        u, v = rest[0], sp.Mul(*rest[1:])
        st.add("Regla del producto", f"d/d{x}(({u})·({v})) = u'·v + u·v'   con u = {u}, v = {v}",
               "Se deriva un factor a la vez dejando el otro igual.")
        du = _d(u, x, st)
        dv = _d(v, x, st)
        return du * v + u * dv
    if e.is_Pow:
        b, n = e.as_base_exp()
        if not n.has(x):
            if b == x:
                st.add("Regla de la potencia", f"d/d{x}({x}^({n})) = ({n})·{x}^({n}−1)",
                       "Se baja el exponente y se resta 1.")
                return n * x ** (n - 1)
            st.add("Cadena + potencia", f"d/d{x}(({b})^({n})) = ({n})·({b})^({n}−1)·d/d{x}({b})",
                   "Derivada de la potencia por la derivada de la base (regla de la cadena).")
            return n * b ** (n - 1) * _d(b, x, st)
        if not b.has(x):
            st.add("Exponencial de base constante", f"d/d{x}(({b})^({n})) = ({b})^({n})·ln({b})·d/d{x}({n})",
                   "(aᵘ)' = aᵘ·ln a·u'.")
            return b ** n * sp.log(b) * _d(n, x, st)
        st.add("Derivación logarítmica", f"d/d{x}(({b})^({n})) = ({b})^({n})·(({n})'·ln({b}) + ({n})·({b})'/({b}))",
               "Base y exponente dependen de la variable: se deriva ln(uᵛ) = v·ln u.")
        return e * (_d(n, x, st) * sp.log(b) + n * _d(b, x, st) / b)
    if len(e.args) == 1 and e.func in _ELEM:
        u = e.args[0]
        fp, nombre = _ELEM[e.func]
        if u == x:
            st.add("Derivada elemental", f"d/d{x}({e}) = {fp(u)}", nombre)
            return fp(x)
        st.add("Regla de la cadena", f"d/d{x}({e}) = [{fp(u)}]·d/d{x}({u})",
               f"Derivada de la función externa ({nombre}) por la derivada de lo de adentro.")
        return fp(u) * _d(u, x, st)
    r = sp.diff(e, x)
    st.cas_fallback = True
    st.add("Derivada por CAS", f"d/d{x}({e}) = {r}",
           "Este tipo de expresión no está en la tabla de reglas; lo resolvió sympy sin detalle.")
    return r


def _derive(expr, x, order, st):
    cur = expr
    for k in range(order):
        if order > 1:
            st.add(f"Derivada de orden {k + 1}", cur, f"Se deriva el resultado anterior respecto de {x}.")
        raw = _d(cur, x, st)
        simp = _nice(raw)
        if str(simp) != str(raw):
            st.add("Simplificar", simp, "Se reducen y combinan términos.")
        cur = simp
    return cur


def _mode_differentiate(p):
    expr = _parse(p.get("expression"), "expression")
    x = _pick_var(expr, p.get("variable"))
    try:
        order = int(p.get("order", 1))
    except (TypeError, ValueError):
        raise ValueError("order: debe ser un entero entre 1 y 3")
    if not 1 <= order <= 3:
        raise ValueError("order: debe estar entre 1 y 3")
    st = _Steps()
    st.add("Función", f"f({x}) = {expr}", "Partimos de la función dada.")
    res = _derive(expr, x, order, st)
    sym_ok = _symbolic_zero(res - sp.diff(expr, x, order))
    num = _numeric_derivative_match(expr, res, x, order)
    ver = {"metodo": "doble: (a) diferencia simbólica contra sympy.diff y (b) derivada numérica independiente",
           "simbolica": {"diferencia_es_cero": bool(sym_ok)}, "numerica": num,
           "passed": bool(sym_ok and num["passed"])}
    return {"problema": f"d^{order}/d{x}^{order} [ {expr} ]", "variable": str(x),
            "pasos": st, "resultado": str(res), "resultado_latex": _tex(res), "verificacion": ver}


# ======================================================================
#  MODO 3: integrales
# ======================================================================
def _lin(u, x):
    """Si u = a·x + b devuelve (a, b); si no, None."""
    try:
        pl = sp.Poly(u, x)
    except sp.PolynomialError:
        return None
    if pl.degree() != 1:
        return None
    a, b = pl.all_coeffs()
    if a.has(x) or b.has(x):
        return None
    return a, b


_ANTI = {
    sp.sin: (lambda u: -sp.cos(u), "∫sen u du = −cos u"),
    sp.cos: (lambda u: sp.sin(u), "∫cos u du = sen u"),
    sp.exp: (lambda u: sp.exp(u), "∫eᵘ du = eᵘ"),
    sp.sinh: (lambda u: sp.cosh(u), "∫senh u du = cosh u"),
    sp.cosh: (lambda u: sp.sinh(u), "∫cosh u du = senh u"),
    sp.tan: (lambda u: -sp.log(sp.cos(u)), "∫tan u du = −ln|cos u|"),
}


def _i_fallback(e, x, st):
    st.cas_fallback = True
    r = None
    try:
        from sympy.integrals.manualintegrate import manualintegrate
        r = manualintegrate(e, x)
    except Exception:
        r = None
    if r is None or r.has(sp.Integral):
        r = sp.integrate(e, x)
    if r.has(sp.Integral):
        raise ValueError(f"no encontré una antiderivada elemental de {e}")
    st.add("Antiderivada por CAS", f"∫ {e} d{x} = {r}",
           "No hay regla simple en la tabla para este término; lo resolvió sympy sin detalle.")
    return r


def _i(e, x, st):
    if not e.has(x):
        st.add("Integral de una constante", f"∫ {e} d{x} = {e}·{x}", "∫k dx = k·x.")
        return e * x
    if e.is_Add:
        st.add("Linealidad (suma)", f"∫ ({e}) d{x} = " + " + ".join(f"∫ ({t}) d{x}" for t in e.args),
               "La integral de una suma es la suma de las integrales.")
        return sp.Add(*[_i(t, x, st) for t in e.args])
    if e.is_Mul:
        consts = [t for t in e.args if not t.has(x)]
        rest = [t for t in e.args if t.has(x)]
        if consts:
            c, r = sp.Mul(*consts), sp.Mul(*rest)
            st.add("Constante por función", f"∫ {c}·({r}) d{x} = {c}·∫ ({r}) d{x}", "Las constantes salen de la integral.")
            return c * _i(r, x, st)
        return _i_fallback(e, x, st)
    if e == x:
        st.add("Regla de la potencia", f"∫ {x} d{x} = {x}²/2", "∫xⁿ dx = xⁿ⁺¹/(n+1).")
        return x ** 2 / 2
    if e.is_Pow:
        b, n = e.as_base_exp()
        if not n.has(x):
            lb = _lin(b, x)
            if lb is not None:
                a, c = lb
                if b == x:
                    if n == -1:
                        st.add("Caso 1/x", f"∫ {x}^(−1) d{x} = ln|{x}|", "∫(1/x) dx = ln|x|.")
                        return sp.log(sp.Abs(x))
                    st.add("Regla de la potencia", f"∫ {x}^({n}) d{x} = {x}^({n}+1)/({n}+1)",
                           "Se suma 1 al exponente y se divide por el nuevo exponente.")
                    return x ** (n + 1) / (n + 1)
                st.add("Sustitución lineal", f"u = {b},  du = {a} d{x}  ⇒  ∫ u^({n}) du / {a}",
                       "Cuando adentro hay a·x+b, se sustituye u y se divide por a.")
                if n == -1:
                    return sp.log(sp.Abs(b)) / a
                return b ** (n + 1) / ((n + 1) * a)
            if b.func in (sp.cos, sp.sin) and n in (-2,):
                lu = _lin(b.args[0], x)
                if lu is not None:
                    a, _ = lu
                    if b.func == sp.cos:
                        st.add("Tabla: sec²", f"∫ 1/cos²(u) du = tan u", "Con u lineal se divide por a.")
                        return sp.tan(b.args[0]) / a
                    st.add("Tabla: csc²", f"∫ 1/sen²(u) du = −cot u", "Con u lineal se divide por a.")
                    return -sp.cot(b.args[0]) / a
        elif not b.has(x):
            ln = _lin(n, x)
            if ln is not None:
                a, _ = ln
                st.add("Exponencial de base constante", f"∫ ({b})^({n}) d{x} = ({b})^({n}) / ({a}·ln({b}))",
                       "∫aᵘ du = aᵘ/ln a; con u = a₁x+b se divide además por a₁.")
                return b ** n / (a * sp.log(b))
        return _i_fallback(e, x, st)
    if len(e.args) == 1 and e.func in _ANTI:
        u = e.args[0]
        lu = _lin(u, x)
        F, nombre = _ANTI[e.func]
        if lu is not None:
            a, _ = lu
            if u == x:
                st.add("Integral elemental", f"∫ {e} d{x} = {F(u)}", nombre)
                return F(x)
            st.add("Sustitución lineal", f"u = {u},  du = {a} d{x}  ⇒  ({nombre}) / {a}",
                   f"{nombre}; como u = {u} es lineal, se divide por a = {a}.")
            return F(u) / a
    return _i_fallback(e, x, st)


def _parse_bound(v, name):
    if v is None:
        return None
    if isinstance(v, str) and v.strip().lower() in ("oo", "inf", "+inf", "infinity", "∞"):
        return sp.oo
    if isinstance(v, str) and v.strip().lower() in ("-oo", "-inf", "-infinity", "-∞"):
        return -sp.oo
    return _parse(v, name)


def _mode_integrate(p):
    expr = _parse(p.get("expression"), "expression")
    x = _pick_var(expr, p.get("variable"))
    lo = _parse_bound(p.get("lower"), "lower")
    hi = _parse_bound(p.get("upper"), "upper")
    if (lo is None) != (hi is None):
        raise ValueError("para una integral definida hacen falta 'lower' y 'upper' juntos")
    st = _Steps()
    st.add("Integral", f"∫ {expr} d{x}", "Buscamos una antiderivada F con F' = integrando.")
    F = _i(expr, x, st)
    Fs = _nice(F)
    if str(Fs) != str(F):
        st.add("Simplificar", Fs, "Se reducen términos.")
    num = _numeric_derivative_match(F, expr, x, 1)   # d/dx F == integrando (derivada NUMÉRICA de F)
    sym_ok = _symbolic_zero(sp.diff(F, x) - expr)
    if lo is None:
        st.add("Constante de integración", f"{Fs} + C", "Toda antiderivada se define salvo una constante.")
        ver = {"metodo": "se deriva F de forma simbólica y numérica y debe reproducir el integrando",
               "simbolica": {"dF_menos_integrando_es_cero": bool(sym_ok)}, "numerica": num,
               "passed": bool(sym_ok and num["passed"])}
        return {"problema": f"∫ {expr} d{x}", "variable": str(x), "pasos": st,
                "resultado": f"{Fs} + C", "resultado_latex": _tex(Fs) + " + C", "verificacion": ver}
    # definida
    def at(v):
        if v in (sp.oo, -sp.oo):
            return sp.limit(F, x, v)
        return F.subs(x, v)
    val = sp.simplify(at(hi) - at(lo))
    st.add("Teorema fundamental del cálculo", f"∫[{lo},{hi}] = F({hi}) − F({lo}) = {val}",
           "Se evalúa la antiderivada en los límites y se resta.")
    ver_num = {"metodo": "cuadratura numérica (mpmath.quad)", "passed": False}
    try:
        mp.mp.dps = 25
        g = sp.lambdify(x, expr, "mpmath")
        a_ = mp.inf if hi == sp.oo else (-mp.inf if hi == -sp.oo else mp.mpf(sp.N(hi, 25)))
        b_ = mp.inf if lo == sp.oo else (-mp.inf if lo == -sp.oo else mp.mpf(sp.N(lo, 25)))
        q = mp.quad(g, [b_, a_])
        vv = complex(sp.N(val, 25))
        err = abs(complex(q) - vv) / max(1.0, abs(vv))
        ver_num = {"metodo": "cuadratura numérica (mpmath.quad)", "valor_numerico": float(q.real if hasattr(q, 'real') else q),
                   "error_relativo": float(err), "passed": bool(err < 1e-8)}
    except Exception as exc:
        ver_num["nota"] = f"no pude cuadrar numéricamente: {type(exc).__name__}: {exc}"
    ver = {"metodo": "antiderivada verificada por derivación + valor verificado por cuadratura numérica",
           "antiderivada_simbolica_ok": bool(sym_ok), "antiderivada_numerica": num,
           "valor": ver_num, "passed": bool(sym_ok and num["passed"] and ver_num["passed"])}
    return {"problema": f"∫[{lo},{hi}] {expr} d{x}", "variable": str(x), "pasos": st,
            "resultado": str(val), "resultado_numerico": float(sp.N(val, 15)) if val.is_number and val.is_finite else None,
            "resultado_latex": _tex(val), "verificacion": ver}


# ======================================================================
#  MODO 4: sistema lineal (Gauss-Jordan)
# ======================================================================
def _to_rat(v, where):
    e = _parse(v, where) if isinstance(v, str) else sp.nsimplify(v, rational=True)
    e = sp.nsimplify(e, rational=True)
    if not (e.is_Rational):
        raise ValueError(f"{where}: solo se aceptan coeficientes racionales (recibí {v!r})")
    return e


def _mat_txt(M):
    return [[str(M[i, j]) for j in range(M.cols)] for i in range(M.rows)]


def _mode_linear_system(p):
    A, b = p.get("matrix"), p.get("rhs")
    if not (isinstance(A, list) and A and all(isinstance(r, list) and r for r in A)):
        raise ValueError("matrix: lista de filas, ej. [[2,1],[1,-1]]")
    if not isinstance(b, list) or len(b) != len(A):
        raise ValueError("rhs: lista con un valor por fila de 'matrix'")
    n = len(A[0])
    if any(len(r) != n for r in A):
        raise ValueError("matrix: todas las filas deben tener la misma cantidad de columnas")
    if len(A) > 6 or n > 6:
        raise ValueError("matrix: máximo 6x6 (para que los pasos sean legibles)")
    names = p.get("variables") or [f"x{j + 1}" if n > 3 else "xyz"[j] for j in range(n)]
    if len(names) != n:
        raise ValueError(f"variables: hay {n} columnas pero {len(names)} nombres")
    Am = sp.Matrix([[_to_rat(v, f"matrix[{i}][{j}]") for j, v in enumerate(r)] for i, r in enumerate(A)])
    bm = sp.Matrix([_to_rat(v, f"rhs[{i}]") for i, v in enumerate(b)])
    M = Am.row_join(bm)
    st = _Steps()
    st.add("Matriz aumentada [A | b]", M, "Cada fila es una ecuación; la última columna es el lado derecho.")
    steps_mat = [{"paso": 0, "matriz": _mat_txt(M)}]
    r = 0
    pivots = []
    for c in range(n):
        if r >= M.rows:
            break
        piv = next((i for i in range(r, M.rows) if M[i, c] != 0), None)
        if piv is None:
            continue
        if piv != r:
            M.row_swap(piv, r)
            st.add("Intercambiar filas", f"F{r + 1} ↔ F{piv + 1}\n{M}", f"La columna {c + 1} necesita un pivote no nulo en la fila {r + 1}.")
            steps_mat.append({"paso": len(st.items), "matriz": _mat_txt(M)})
        pv = M[r, c]
        if pv != 1:
            M[r, :] = M[r, :] / pv
            st.add("Normalizar pivote", f"F{r + 1} ← F{r + 1} / ({pv})\n{M}", "Se divide la fila para que el pivote valga 1.")
            steps_mat.append({"paso": len(st.items), "matriz": _mat_txt(M)})
        for i in range(M.rows):
            if i != r and M[i, c] != 0:
                m = M[i, c]
                M[i, :] = M[i, :] - m * M[r, :]
                st.add("Eliminar", f"F{i + 1} ← F{i + 1} − ({m})·F{r + 1}\n{M}", f"Se anula la columna {c + 1} fuera del pivote.")
                steps_mat.append({"paso": len(st.items), "matriz": _mat_txt(M)})
        pivots.append(c)
        r += 1
    rank = len(pivots)
    inconsistent = any(all(M[i, j] == 0 for j in range(n)) and M[i, n] != 0 for i in range(M.rows))
    syms = [sp.Symbol(nm) for nm in names]
    if inconsistent:
        st.add("Sistema incompatible", "0 = c  con c ≠ 0", "Una fila dice 0 = algo distinto de 0: no hay solución.")
        return {"problema": f"A·x = b  ({len(A)}x{n})", "pasos": st, "matrices": steps_mat,
                "tipo": "incompatible", "resultado": "sin solución",
                "verificacion": {"metodo": "fila [0 … 0 | c≠0] en la forma escalonada reducida", "passed": True}}
    free = [j for j in range(n) if j not in pivots]
    sol = {}
    for k, c in enumerate(pivots):
        expr = M[k, n] - sum((M[k, j] * syms[j] for j in free), sp.Integer(0))
        sol[syms[c]] = sp.simplify(expr)
    for j in free:
        sol[syms[j]] = syms[j]
    xvec = sp.Matrix([sol[s] for s in syms])
    resid = sp.simplify(Am * xvec - bm)
    zero = bool(all(v == 0 for v in resid))
    if free:
        st.add("Sistema indeterminado", f"variables libres: {[names[j] for j in free]}",
               "Hay menos pivotes que incógnitas: infinitas soluciones, expresadas con parámetros.")
    st.add("Solución", ", ".join(f"{s} = {sol[s]}" for s in syms), "Se lee directamente de la forma escalonada reducida.")
    return {"problema": f"A·x = b  ({len(A)}x{n})", "pasos": st, "matrices": steps_mat,
            "tipo": "unica" if not free else "infinitas", "rango": rank,
            "resultado": {str(s): str(sol[s]) for s in syms},
            "verificacion": {"metodo": "se reemplaza la solución en A·x − b y debe dar el vector cero (aritmética exacta)",
                             "residuo": [str(v) for v in resid], "passed": zero}}


# ======================================================================
#  MODO 5: verificar la respuesta de un estudiante
# ======================================================================
def _split_answers(ans):
    if isinstance(ans, (list, tuple)):
        items = [str(a) for a in ans]
    else:
        txt = str(ans).replace(" o ", ",").replace(" y ", ",").replace(";", ",")
        items = [t for t in txt.split(",") if t.strip()]
    out = []
    for it in items:
        if "=" in it:
            it = it.split("=", 1)[1]
        out.append(_parse(it, "answer"))
    if not out:
        raise ValueError("answer: vacía")
    return out


def _mode_verify(p):
    kind = p.get("kind")
    if kind not in ("equation", "derivative", "integral"):
        raise ValueError("kind: debe ser 'equation', 'derivative' o 'integral'")
    if p.get("answer") in (None, "", []):
        raise ValueError("answer: falta la respuesta a corregir")
    show = p.get("mostrar_solucion", True)
    if kind == "equation":
        lhs, rhs = _split_equation(p.get("equation"))
        x = _pick_var(lhs - rhs, p.get("variable"))
        claimed = _split_answers(p["answer"])
        st = _Steps()
        core = _solve_core(lhs, rhs, x, st, p.get("dominio", "real"))
        true_set = core.get("soluciones", [])
        detalle, sobran = [], []
        for c in claimed:
            r = lhs.subs(x, c) - rhs.subs(x, c)
            rn = _finite_complex(sp.N(r, 30)) if r.is_number else None
            good = (rn is not None and abs(rn) < 1e-9) or bool(r.is_number and sp.simplify(r) == 0)
            detalle.append({"respuesta": str(c), "residuo": (float(abs(rn)) if rn is not None else None),
                            "cumple": bool(good)})
            if not good:
                sobran.append(str(c))
        faltan = [str(t) for t in true_set
                  if not any(sp.simplify(t - c) == 0 for c in claimed)]
        correcta = (not sobran) and (not faltan) and core["tipo"] == "finita"
        msg = ("Correcto: todas las raíces están y cumplen la ecuación." if correcta else
               "Incorrecto o incompleto: " + ("no cumplen: %s. " % sobran if sobran else "") +
               ("faltan: %s." % faltan if faltan else ""))
        out = {"problema": f"{lhs} = {rhs}", "correcta": bool(correcta), "mensaje": msg,
               "detalle": detalle, "no_cumplen": sobran, "faltan": faltan}
        if show and not correcta:
            out["solucion_correcta"] = [str(t) for t in true_set]
            out["pasos"] = st
        return out
    expr = _parse(p.get("expression"), "expression")
    x = _pick_var(expr, p.get("variable"))
    claimed = _parse(p["answer"] if isinstance(p["answer"], str) else str(p["answer"]), "answer")
    if kind == "derivative":
        order = int(p.get("order", 1))
        diff = sp.diff(expr, x, order)
        sym_ok = _symbolic_zero(claimed - diff)
        num = _numeric_derivative_match(expr, claimed, x, order)
        correcta = bool(sym_ok and num["passed"])
        out = {"problema": f"d^{order}/d{x}^{order} [ {expr} ]", "correcta": correcta,
               "mensaje": "Correcto." if correcta else "Incorrecto: su derivada no coincide con la de la función.",
               "verificacion": {"simbolica": bool(sym_ok), "numerica": num}}
        if show and not correcta:
            st = _Steps()
            st.add("Función", f"f({x}) = {expr}", "Partimos de la función dada.")
            res = _derive(expr, x, order, st)
            out["solucion_correcta"] = str(res)
            out["pasos"] = st
        return out
    # integral
    lo, hi = _parse_bound(p.get("lower"), "lower"), _parse_bound(p.get("upper"), "upper")
    if lo is None:
        sym_ok = _symbolic_zero(sp.diff(claimed, x) - expr)
        num = _numeric_derivative_match(claimed, expr, x, 1)
        correcta = bool(sym_ok and num["passed"])
        out = {"problema": f"∫ {expr} d{x}", "correcta": correcta,
               "mensaje": ("Correcto (una antiderivada válida; la constante C no cambia nada)." if correcta else
                           "Incorrecto: al derivar su respuesta no se recupera el integrando."),
               "verificacion": {"simbolica": bool(sym_ok), "numerica": num}}
    else:
        r = _mode_integrate({"expression": str(expr), "variable": str(x), "lower": str(lo), "upper": str(hi)})
        true_val = sp.sympify(r["resultado"])
        diff = sp.N(claimed - true_val, 30)
        correcta = bool(abs(complex(diff)) < 1e-9)
        out = {"problema": r["problema"], "correcta": correcta,
               "mensaje": "Correcto." if correcta else "Incorrecto: el valor no coincide con la integral definida.",
               "verificacion": {"valor_esperado_numerico": float(sp.N(true_val, 15))}}
        if show and not correcta:
            out["solucion_correcta"] = r["resultado"]
            out["pasos"] = r["pasos"]
        return out
    if show and not correcta:
        st = _Steps()
        st.add("Integral", f"∫ {expr} d{x}", "Buscamos una antiderivada.")
        res = _nice(_i(expr, x, st))
        out["solucion_correcta"] = f"{res} + C"
        out["pasos"] = st
    return out


# ======================================================================
#  VALIDATE (autotest)
# ======================================================================
def validate():
    checks = []

    def chk(name, cond, detail=""):
        checks.append({"check": name, "passed": bool(cond), "detail": str(detail)})

    def run_mode(mode, **kw):
        return run(dict(mode=mode, **kw))

    r = run_mode("solve_equation", equation="x^2 - 5x + 6 = 0")
    chk("cuadratica_raices_2_y_3", sorted(r["resultado"]) == ["2", "3"] and r["verificacion"]["passed"], r["resultado"])
    r = run_mode("solve_equation", equation="x^2 + 1 = 0")
    chk("cuadratica_sin_raices_reales_pero_complejas", r["resultado"] == [] and len(r["complejas_no_reales"]) == 2,
        r["complejas_no_reales"])
    r = run_mode("solve_equation", equation="3x + 6 = 0")
    chk("lineal_x_igual_menos_2", r["resultado"] == ["-2"] and r["verificacion"]["passed"], r["resultado"])
    r = run_mode("solve_equation", equation="x^3 - 6x^2 + 11x - 6 = 0")
    chk("cubica_factorizable_1_2_3", sorted(r["resultado"]) == ["1", "2", "3"] and r["verificacion"]["passed"], r["resultado"])
    r = run_mode("solve_equation", equation="x/(x-1) = 1/(x-1)")
    chk("racional_descarta_solucion_extrana", r["resultado"] == [] , r["resultado"])
    r = run_mode("differentiate", expression="x^2*sin(x)")
    chk("producto_x2_sinx", r["verificacion"]["passed"] and any(s["regla"] == "Regla del producto" for s in r["pasos"]), r["resultado"])
    r = run_mode("differentiate", expression="(x^2+1)/(x-1)")
    chk("cociente", r["verificacion"]["passed"] and any(s["regla"] == "Regla del cociente" for s in r["pasos"]), r["resultado"])
    r = run_mode("differentiate", expression="sin(x^2)")
    chk("cadena_sin_x2_da_2x_cos_x2", r["verificacion"]["passed"] and any(s["regla"] == "Regla de la cadena" for s in r["pasos"]), r["resultado"])
    r = run_mode("differentiate", expression="x^x")
    chk("derivacion_logaritmica_x_a_la_x", r["verificacion"]["passed"], r["resultado"])
    r = run_mode("differentiate", expression="x^4", order=2)
    chk("segunda_derivada_x4_es_12x2", r["resultado"] == "12*x**2" and r["verificacion"]["passed"], r["resultado"])
    r = run_mode("integrate", expression="3x^2 + 2x")
    chk("integral_indefinida_polinomio", r["verificacion"]["passed"] and r["resultado"].startswith("x**3 + x**2"), r["resultado"])
    r = run_mode("integrate", expression="sin(3x)")
    chk("integral_sustitucion_lineal", r["verificacion"]["passed"], r["resultado"])
    r = run_mode("integrate", expression="x^2", lower="0", upper="1")
    chk("integral_definida_1_tercio", r["resultado"] == "1/3" and r["verificacion"]["passed"], r["resultado"])
    r = run_mode("integrate", expression="exp(-x)", lower="0", upper="oo")
    chk("integral_impropia_exp_menos_x_da_1", r["resultado"] == "1" and r["verificacion"]["passed"], r["resultado"])
    r = run_mode("solve_linear_system", matrix=[[2, 1], [1, -1]], rhs=[5, 1])
    chk("sistema_2x2_unico_x2_y1", r["resultado"] == {"x": "2", "y": "1"} and r["verificacion"]["passed"], r["resultado"])
    r = run_mode("solve_linear_system", matrix=[[1, 1], [2, 2]], rhs=[1, 3])
    chk("sistema_incompatible_detectado", r["tipo"] == "incompatible", r["tipo"])
    r = run_mode("solve_linear_system", matrix=[[1, 1], [2, 2]], rhs=[1, 2])
    chk("sistema_indeterminado_con_parametro", r["tipo"] == "infinitas" and r["verificacion"]["passed"], r["resultado"])
    r = run_mode("verify", kind="derivative", expression="x^3", answer="2x^2")
    chk("verify_detecta_derivada_incorrecta", r["correcta"] is False and r.get("solucion_correcta") == "3*x**2", r.get("solucion_correcta"))
    r = run_mode("verify", kind="derivative", expression="x^3", answer="3x^2")
    chk("verify_acepta_derivada_correcta", r["correcta"] is True)
    r = run_mode("verify", kind="equation", equation="x^2 - 5x + 6 = 0", answer="x=2")
    chk("verify_detecta_raiz_faltante", r["correcta"] is False and r["faltan"] == ["3"], r["faltan"])
    r = run_mode("verify", kind="integral", expression="2x", answer="x^2 + 7")
    chk("verify_acepta_integral_con_otra_constante", r["correcta"] is True)
    r = run_mode("solve_equation", equation="x^2 = ")
    chk("error_claro_en_vez_de_excepcion", r.get("ok") is False and "error" in r, r.get("error"))
    try:
        json.dumps(run_mode("differentiate", expression="x^2*sin(x)"))
        chk("salida_serializable_a_json", True)
    except Exception as exc:
        chk("salida_serializable_a_json", False, exc)
    return {"validation_passed": bool(all(c["passed"] for c in checks)),
            "n_checks": len(checks), "n_passed": sum(1 for c in checks if c["passed"]),
            "checks": checks}


# ======================================================================
#  Dispatcher
# ======================================================================
_DISPATCH = {
    "solve_equation": _mode_solve_equation,
    "differentiate": _mode_differentiate,
    "integrate": _mode_integrate,
    "solve_linear_system": _mode_linear_system,
    "verify": _mode_verify,
}


def _finalize(mode, out):
    st = out.get("pasos")
    if isinstance(st, _Steps):
        out["pasos_detallados"] = not st.cas_fallback
        out["pasos_truncados"] = st.truncated
        out["pasos"] = st.items
    for k in ("pasos",):
        if isinstance(out.get(k), _Steps):
            out[k] = out[k].items
    out["ok"] = True
    out["mode"] = mode
    return out


def run(params=None, **kw):
    p = dict(params or {})
    p.update(kw)
    mode = p.get("mode")
    if mode not in MODES:
        return {"ok": False, "mode": mode, "error": f"mode inválido {mode!r}. Válidos: {MODES}",
                "ayuda": _HELP}
    if mode == "validate":
        return _clean(validate())
    try:
        with _limit():
            out = _DISPATCH[mode](p)
        return _clean(_finalize(mode, out))
    except (ValueError, TimeoutError) as exc:
        # Se devuelve como resultado (no como excepción) para que el mensaje llegue al cliente
        # aunque server.py envuelva las excepciones como error de protocolo.
        return _clean({"ok": False, "mode": mode, "error": str(exc), "ayuda": _HELP.get(mode)})
    except Exception as exc:  # error inesperado: se informa igual, sin tumbar el server
        return _clean({"ok": False, "mode": mode, "error": f"{type(exc).__name__}: {exc}",
                       "ayuda": _HELP.get(mode)})


SCHEMA = {
    "name": TOOL_NAME,
    "description": (
        "Resuelve paso a paso y VERIFICA de inmediato el resultado. "
        "Cada respuesta trae 'pasos' (regla + explicación), 'resultado' y 'verificacion' "
        "(comprobación independiente). Parámetros por modo: "
        "solve_equation{equation,[variable],[dominio=real|complejo]}; "
        "differentiate{expression,[variable],[order=1..3]}; "
        "integrate{expression,[variable],[lower,upper]}; "
        "solve_linear_system{matrix=[[..]],rhs=[..],[variables]}; "
        "verify{kind=equation|derivative|integral,answer,+ equation|expression,[mostrar_solucion]}; "
        "validate{}. Sintaxis: '^' para potencias, 'x^2 - 5x + 6 = 0', 'sin(x)', 'exp(x)', 'oo' = infinito."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {"type": "string", "enum": MODES,
                     "description": "solve_equation | differentiate | integrate | solve_linear_system | verify | validate"},
            "equation": {"type": "string", "description": "solve_equation/verify(equation): ej. 'x^2 - 5x + 6 = 0'"},
            "expression": {"type": "string", "description": "differentiate/integrate/verify: ej. 'x^2*sin(x)'"},
            "variable": {"type": "string", "description": "variable respecto de la cual operar (se detecta si es única)"},
            "dominio": {"type": "string", "enum": ["real", "complejo"], "description": "solve_equation"},
            "order": {"type": "integer", "minimum": 1, "maximum": 3, "description": "differentiate/verify(derivative)"},
            "lower": {"type": "string", "description": "integrate: límite inferior (ej. '0', '-oo')"},
            "upper": {"type": "string", "description": "integrate: límite superior (ej. '1', 'pi', 'oo')"},
            "matrix": {"type": "array", "items": {"type": "array", "items": {}},
                       "description": "solve_linear_system: filas de A, ej. [[2,1],[1,-1]]"},
            "rhs": {"type": "array", "items": {}, "description": "solve_linear_system: lado derecho, ej. [5,1]"},
            "variables": {"type": "array", "items": {"type": "string"}, "description": "nombres de las incógnitas"},
            "kind": {"type": "string", "enum": ["equation", "derivative", "integral"], "description": "verify"},
            "answer": {"description": "verify: respuesta del estudiante (texto o lista)"},
            "mostrar_solucion": {"type": "boolean", "description": "verify: mostrar la solución si está mal (default true)"},
        },
        "required": ["mode"],
    },
}


def _register():
    """Auto-registro con tool_registry. Si la firma de register_tool es distinta a
    register_tool(name, schema, handler), igualá esta línea a la de otra tool de tools/."""
    try:
        from tool_registry import register_tool
    except Exception:
        return
    try:
        register_tool(TOOL_NAME, SCHEMA, run)
    except Exception as exc:
        print(f"[{TOOL_NAME}] no se pudo registrar: {type(exc).__name__}: {exc}", file=sys.stderr)


_register()

if __name__ == "__main__":
    print(json.dumps(validate(), ensure_ascii=False, indent=2))
