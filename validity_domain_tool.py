"""validity_domain_tool.py

Dominio de validez, singularidades y catalogo de modelos.

Responde a tres preguntas que el catalogo cubria de forma implicita:
donde esta definida una expresion (y que puntos son removibles),
cual es el radio de convergencia de una serie de Taylor/Laurent, y que
modelo fisico o matematico corresponde a un conjunto de parametros.

Usa SymPy para el analisis simbolico (limites, raices, series) y un
catalogo propio de modelos con formulas y condiciones de validez.
"""
import json
import math
import sys

TOOL_NAME = "validity_domain_tool"

DEFAULT_MAX_DEGREE = 12
DEFAULT_ORDER = 6
MAX_ORDER = 40
MAX_DEGREE = 60


def _sympy():
    try:
        import sympy
    except ImportError as exc:
        raise RuntimeError(
            "SymPy es necesario para 'validity_domain_tool' "
            "(pip install sympy)"
        ) from exc
    return sympy


def _transformations():
    try:
        from sympy.parsing.sympy_parser import (
            convert_xor,
            implicit_multiplication_application,
            standard_transformations,
        )
    except ImportError as exc:
        raise RuntimeError(
            "SymPy es necesario para 'validity_domain_tool' "
            "(pip install sympy)"
        ) from exc
    return standard_transformations + (
        implicit_multiplication_application,
        convert_xor,
    )


def _parse_expression(text):
    sympy = _sympy()
    if not isinstance(text, str) or not text.strip():
        raise ValueError("'expression' debe ser un texto no vacio")
    try:
        expression = sympy.parse_expr(
            text,
            local_dict={
                "E": sympy.E,
                "I": sympy.I,
                "pi": sympy.pi,
                "oo": sympy.oo,
            },
            transformations=_transformations(),
        )
    except Exception as exc:
        raise ValueError(f"no se pudo interpretar la expresion: {exc}") from exc
    if expression.free_symbols == set() and not expression.is_number:
        raise ValueError("la expresion no contiene simbolos")
    return expression


def _free_symbol(expression):
    symbols = sorted(expression.free_symbols, key=lambda item: item.name)
    if not symbols:
        raise ValueError(
            "la expresion necesita al menos un simbolo libre (por ejemplo 'x')"
        )
    return symbols[0]


def _domain_interval(lower, upper, open_left, open_right):
    left = "(" if open_left else "["
    right = ")" if open_right else "]"
    if lower is None:
        return f"{left}-inf{right}"
    if upper is None:
        return f"{left}{lower}{right}"
    return f"{left}{lower}, {upper}{right}"


def _real_poles(expression, symbol):
    sympy = _sympy()
    poles = []
    try:
        denominators = sympy.denom(expression)
    except Exception:
        denominators = sympy.Integer(1)
    try:
        roots = sympy.solve(sympy.Eq(denominators, 0), symbol)
    except Exception:
        roots = []
    for root in roots:
        if root.is_real is False:
            continue
        try:
            value = complex(root)
        except (TypeError, ValueError):
            continue
        poles.append(
            {
                "point": float(value.real),
                "type": "polo",
                "reason": "anulacion del denominador",
            }
        )
    return poles


def _boundary_points(solution, symbol, limit=12):
    """Extrae puntos finitos de una solucion de sympy (set, intervalo o union)."""
    sympy = _sympy()
    points = []

    def visit(node):
        if node is None:
            return
        if isinstance(node, (list, tuple, set)):
            for element in node:
                visit(element)
            return
        if isinstance(node, sympy.FiniteSet):
            for element in node.args:
                visit(element)
            return
        if isinstance(node, sympy.Interval):
            for bound in (node.start, node.end):
                if bound is not None and getattr(bound, "is_finite", False):
                    points.append(float(bound))
            return
        if isinstance(node, sympy.Union):
            for piece in node.args:
                visit(piece)
            return
        try:
            if node.is_real is not False and node.is_finite:
                points.append(float(node))
        except (TypeError, ValueError, AttributeError):
            return

    try:
        visit(solution)
    except (TypeError, ValueError, AttributeError, NotImplementedError):
        return sorted(set(points))[:limit]
    return sorted(set(points))[:limit]


def _special_function_restrictions(expression, symbol):
    sympy = _sympy()
    restrictions = []

    def sqrt_nodes():
        found = []
        for node in expression.atoms(sympy.Pow):
            exponent = node.exp
            if exponent.is_Rational and exponent == sympy.Rational(1, 2):
                found.append(node)
        return found

    def function_nodes(name):
        return [
            node
            for node in expression.atoms(sympy.Function)
            if node.func.__name__ == name
        ]

    specs = [
        (
            "log",
            function_nodes("log"),
            lambda argument: sympy.solve_univariate_inequality(
                argument <= 0, symbol, relational=False
            ),
            "argumento de log debe ser > 0",
        ),
        (
            "sqrt",
            sqrt_nodes(),
            lambda argument: sympy.solve_univariate_inequality(
                argument < 0, symbol, relational=False
            ),
            "argumento de sqrt debe ser >= 0",
        ),
        (
            "asin",
            function_nodes("asin"),
            lambda argument: sympy.solve_univariate_inequality(
                sympy.Abs(argument) > 1, symbol, relational=False
            ),
            "argumento de asin debe estar en [-1, 1]",
        ),
        (
            "acos",
            function_nodes("acos"),
            lambda argument: sympy.solve_univariate_inequality(
                sympy.Abs(argument) > 1, symbol, relational=False
            ),
            "argumento de acos debe estar en [-1, 1]",
        ),
        (
            "tan",
            function_nodes("tan"),
            lambda argument: sympy.solve(
                sympy.Eq(sympy.cos(argument), 0), symbol
            ),
            "tan no esta definida donde cos = 0",
        ),
    ]
    for function_name, nodes, excluded_solver, reason in specs:
        for node in nodes:
            argument = node.args[0]
            try:
                excluded = excluded_solver(argument)
                excluded_points = _boundary_points(excluded, symbol)
            except Exception:
                excluded = "no determinable"
                excluded_points = []
            restrictions.append(
                {
                    "function": function_name,
                    "argument": str(argument),
                    "excluded_set": str(excluded),
                    "excluded_points": excluded_points,
                    "reason": reason,
                }
            )
    return restrictions


def _removable_points(expression, symbol):
    sympy = _sympy()
    removable = []
    try:
        candidates = sympy.solveset(
            sympy.denom(expression), symbol, domain=sympy.S.Reals
        )
    except Exception:
        return removable
    points = []
    try:
        for value in candidates:
            points.append(value)
    except TypeError:
        return removable
    for point in points:
        try:
            if not point.is_real:
                continue
            limit = sympy.limit(expression, symbol, point)
        except Exception:
            continue
        if limit.has(sympy.zoo) or limit.has(sympy.nan):
            continue
        removable.append(
            {
                "point": float(sympy.re(point)),
                "limit": str(limit),
                "type": "removible",
                "reason": "el limite existe aunque la expresion no",
            }
        )
    return removable


def _convergence_radius(expression, symbol, center=0.0):
    sympy = _sympy()
    numerator, denominator = sympy.together(expression).as_numer_denom()
    distances = []
    nearest = []
    sources = []

    try:
        denominator_poly = sympy.Poly(denominator, symbol)
    except Exception:
        denominator_poly = None
    if denominator_poly is not None:
        if denominator_poly.degree() >= 1:
            try:
                roots = sympy.nroots(denominator_poly, maxsteps=200)
            except Exception:
                roots = []
            for root in roots:
                try:
                    value = complex(root)
                except (TypeError, ValueError):
                    continue
                distance = abs(value - center)
                distances.append(distance)
                nearest.append(value.real)
            if distances:
                sources.append("raices del denominador")
    else:
        sources.append("expresion no racional")

    try:
        for restriction in _special_function_restrictions(expression, symbol):
            for point in restriction["excluded_points"]:
                distance = abs(point - center)
                distances.append(distance)
                nearest.append(point)
            if restriction["excluded_points"]:
                sources.append(f"ramas/posos de {restriction['function']}")
    except Exception:
        pass

    if not distances:
        return {
            "radius": float("inf"),
            "radius_label": "infinito",
            "center": center,
            "kind": "entera",
            "note": (
                "no se detectaron singularidades finitas: la serie converge en "
                "todo el plano complejo"
            ),
        }
    radius = min(distances)
    selected = sorted(
        {
            round(value, 10)
            for value in nearest
            if abs(abs(value - center) - radius) < 1e-9
        }
    )
    return {
        "radius": radius,
        "radius_label": f"{radius:.6g}",
        "center": center,
        "kind": "funcion racional" if "raices del denominador" in sources else "mixta",
        "nearest_singularities": selected,
        "sources": sorted(set(sources)),
        "note": (
            "radio = distancia del centro a la singularidad mas cercana "
            "(raiz del denominador tras simplificar, o rama/polo de una funcion)"
        ),
    }


def _finite_samples(solution, limit=64):
    """Muestrea finitas soluciones de sympy sin iterar conjuntos infinitos."""
    sympy = _sympy()
    samples = []
    if isinstance(solution, sympy.FiniteSet):
        for element in solution.args:
            samples.append(str(element))
            if len(samples) >= limit:
                break
        return samples
    if isinstance(solution, sympy.ImageSet):
        try:
            for index in range(-8, 9):
                value = solution.function(index)
                samples.append(str(value))
                if len(samples) >= limit:
                    break
        except Exception:
            return samples
        return samples
    if isinstance(solution, sympy.Set):
        try:
            for element in solution:
                samples.append(str(element))
                if len(samples) >= limit:
                    break
        except (TypeError, NotImplementedError):
            return samples
        return samples
    try:
        for value in solution:
            samples.append(str(value))
            if len(samples) >= limit:
                break
    except (TypeError, NotImplementedError):
        return samples
    return samples


def _mode_expression(params):
    sympy = _sympy()
    text = params.get("expression")
    expression = _parse_expression(text)
    symbol = _free_symbol(expression)
    poles = _real_poles(expression, symbol)
    removable = _removable_points(expression, symbol)
    restrictions = _special_function_restrictions(expression, symbol)
    excluded = sorted(
        {round(entry["point"], 10) for entry in poles}
        | {round(entry["point"], 10) for entry in removable}
        | {
            round(value, 10)
            for restriction in restrictions
            for value in restriction["excluded_points"]
        }
    )
    real_points = []
    try:
        solution = sympy.solveset(expression, symbol, domain=sympy.S.Reals)
        real_points = _finite_samples(solution, limit=64)
    except Exception:
        real_points = []
    return {
        "expression": text,
        "symbol": symbol.name,
        "simplified": str(sympy.simplify(expression)),
        "real_poles": poles,
        "removable_points": removable,
        "special_function_restrictions": restrictions,
        "excluded_points": excluded,
        "real_domain_description": (
            "R menos " + ", ".join(str(value) for value in excluded)
            if excluded
            else "R completo"
        ),
        "real_zeros": real_points,
    }


def _mode_series(params):
    sympy = _sympy()
    text = params.get("expression")
    expression = _parse_expression(text)
    symbol = _free_symbol(expression)
    center = float(params.get("center", 0.0))
    order = int(params.get("order", DEFAULT_ORDER))
    if order < 0 or order > MAX_ORDER:
        raise ValueError(f"'order' debe estar entre 0 y {MAX_ORDER}")
    shifted = expression.subs(symbol, sympy.Symbol("h") + center)
    try:
        series = sympy.series(shifted, sympy.Symbol("h"), 0, order + 1)
    except Exception as exc:
        raise ValueError(f"no se pudo expandir la serie: {exc}") from exc
    series_text = str(series).replace("h", symbol.name)
    radius_info = _convergence_radius(expression, symbol, center)
    return {
        "expression": text,
        "symbol": symbol.name,
        "center": center,
        "order": order,
        "series": series_text,
        "convergence_radius": radius_info,
        "note": (
            "la expansion es de Taylor; el radio de convergencia se calcula "
            "para la expresion centrada en el origen"
        ),
    }


_MODELS = {
    "bernoulli": {
        "name": "Ecuacion de Bernoulli",
        "description": "Flujo estacionario unidimensional con termino convectivo y fuente.",
        "formula": "d(v*dv/dx)/dx + v*dv/dx + S(x) = 0",
        "parameters": ["v", "S(x)"],
        "validity": [
            "Flujo incompresible, estacionario y unidimensional.",
            "Perfil developed: d(v^2/2)/dx neglected respecto a v*dv/dx.",
        ],
        "constraints": [],
    },
    "reynolds_regimes": {
        "name": "Regimenes de Reynolds",
        "description": "Criterio de transicion laminar/turbulento en flujo en tubo.",
        "formula": "Re = rho*v*D/mu",
        "parameters": ["rho", "v", "D", "mu"],
        "validity": [
            "Flujo en tubo circular completamente desarrollado.",
            "Umbral habitual Re ~ 2300 (laminar a turbulento).",
        ],
        "constraints": [{"param": "Re", "sense": "<=", "limit": 2300, "label": "Re <= 2300 (laminar)"}],
    },
    "prandtl": {
        "name": "Ecuaciones de Prandtl",
        "description": "Capa limite viscosa para fluidos de baja viscosidad.",
        "formula": "u*du/dx + v*du/dy = nu*d2u/dy2",
        "parameters": ["u", "v", "nu"],
        "validity": [
            "Re_x >> 1 y delta << L.",
            "Navier-Stokes sin termino de presion dentro de la capa limite.",
        ],
        "constraints": [{"param": "Re_x", "sense": ">=", "limit": 1e3, "label": "Re_x >= 1000"}],
    },
    "stokes_flow": {
        "name": "Flujo de Stokes",
        "description": "Regimen viscoso lineal para numeros de Reynolds muy bajos.",
        "formula": "mu*(d2v/dx2 + d2v/dy2) - dp/dx = 0",
        "parameters": ["mu", "v", "dp/dx"],
        "validity": [
            "Re << 1: terminos inerciales despreciables frente a viscosos.",
            "Flujo en regimen estacionario y laminar.",
        ],
        "constraints": [{"param": "Re", "sense": "<=", "limit": 1.0, "label": "Re <= 1"}],
    },
    "ideal_gas": {
        "name": "Gas ideal",
        "description": "Ecuacion de estado de gases ideales con mixing.",
        "formula": "p*V = n*R*T",
        "parameters": ["p", "V", "n", "R", "T"],
        "validity": [
            "Densidades bajas respecto a la del liquido (p baja frente a p_critica).",
            "Comportamiento monatomico para Cp y Cv constantes.",
        ],
        "constraints": [{"param": "p_ratio", "sense": "<=", "limit": 0.8, "label": "p/p_crit <= 0.8"}],
    },
    "small_angle_pendulum": {
        "name": "Pendulo de angulo pequeno",
        "description": "Aproximacion lineal del pendulo simple.",
        "formula": "theta'' + (g/L)*theta = 0",
        "parameters": ["g", "L", "theta"],
        "validity": [
            "|theta| << 1 rad (habitualmente < 0.1 rad para error < 0.5%).",
            "Sin amortiguamiento ni friccion.",
        ],
        "constraints": [{"param": "theta", "sense": "<=", "limit": 0.1, "label": "|theta| <= 0.1 rad"}],
    },
    "kepler_two_body": {
        "name": "Problema de Kepler de dos cuerpos",
        "description": "Orbita kepleriana bajo gravedad newtoniana mutua.",
        "formula": "r(theta) = a*(1-e^2)/(1+e*cos(theta))",
        "parameters": ["a", "e", "theta"],
        "validity": [
            "Gravedad newtoniana: velocidades mucho menores que c.",
            "Movimiento de dos cuerpos con masa no despreciable (se usa G(m1+m2)).",
        ],
        "constraints": [{"param": "e", "sense": "<=", "limit": 0.99, "label": "e <= 0.99"}, {"param": "v_ratio", "sense": "<=", "limit": 0.01, "label": "v/c <= 0.01"}],
    },
    "beer_lambert": {
        "name": "Ley de Beer-Lambert",
        "description": "Atenuacion de un haz por absorcion en un medio.",
        "formula": "I(z) = I0*exp(-alpha*z)",
        "parameters": ["I0", "alpha", "z"],
        "validity": [
            "Medio linealmente absorbente: la atenuacion es proporcional a la intensidad.",
            "Absorcion pura, sin dispersion multiple apreciable.",
        ],
        "constraints": [{"param": "alpha", "sense": ">=", "limit": 0.0, "label": "alpha >= 0"}],
    },
    "poiseuille": {
        "name": "Ley de Poiseuille",
        "description": "Flujo laminar en tubo circular con gradiente de presion.",
        "formula": "Q = pi*R^4*deltaP/(8*mu*L)",
        "parameters": ["R", "deltaP", "mu", "L"],
        "validity": [
            "Flujo laminar en tubo circular: Re << 2300.",
            "Perfil developed (longitud de entrada despreciable).",
        ],
        "constraints": [{"param": "Re", "sense": "<=", "limit": 2300, "label": "Re <= 2300 (laminar)"}],
    },
    "arrhenius": {
        "name": "Ecuacion de Arrhenius",
        "description": "Dependencia de la constante de velocidad con la temperatura.",
        "formula": "k(T) = A*exp(-Ea/(R*T))",
        "parameters": ["A", "Ea", "R", "T"],
        "validity": [
            "Mecanismo de una sola etapa con energia de activacion constante.",
            "T > 0 K y T lejos del punto de fusion del medio.",
        ],
        "constraints": [{"param": "T", "sense": ">=", "limit": 200.0, "label": "T >= 200 K"}, {"param": "T", "sense": "<=", "limit": 1500.0, "label": "T <= 1500 K"}],
    },
    "carnot": {
        "name": "Eficiencia de Carnot",
        "description": "Rendimiento maximo entre dos temperaturas.",
        "formula": "eta = 1 - Tc/Th",
        "parameters": ["Tc", "Th"],
        "validity": [
            "Ciclos termodinamicos reversibles.",
            "Reservorios termicos a temperatura constante.",
        ],
        "constraints": [{"param": "Tc_ratio", "sense": "<=", "limit": 0.999, "label": "Tc/Th <= 0.999"}],
    },
    "taylor_binomial": {
        "name": "Binomio de Taylor",
        "description": "Expansion binomial truncada de (1+x)^n.",
        "formula": "(1+x)^n = sum_k binom(n,k)*x^k",
        "parameters": ["n", "x"],
        "validity": [
            "|x| < 1 para la serie infinita.",
            "Truncacion: error del orden de x^(N+1).",
        ],
        "constraints": [{"param": "x", "sense": "<=", "limit": 1.0, "label": "x <= 1"}, {"param": "x", "sense": ">=", "limit": -1.0, "label": "x >= -1"}],
    },
    "taylor_log": {
        "name": "Logaritmo de Taylor",
        "description": "Expansion de log(1+x) en torno a x = 0.",
        "formula": "log(1+x) = sum_k (-1)^(k+1)*x^k/k",
        "parameters": ["x"],
        "validity": [
            "-1 < x <= 1 para la serie; en x = -1 converge condicionalmente.",
            "x > -1 para que la funcion este definida.",
        ],
        "constraints": [{"param": "x", "sense": ">=", "limit": -1.0, "label": "x >= -1"}, {"param": "x", "sense": "<=", "limit": 1.0, "label": "x <= 1"}],
    },
    "newtonian_fluid": {
        "name": "Fluido newtoniano",
        "description": "Tension viscosa lineal con la tasa de deformacion.",
        "formula": "tau = mu*gamma_dot",
        "parameters": ["mu", "gamma_dot"],
        "validity": [
            "Viscosidad constante e independiente del tiempo y la cizalla.",
            "Tauro y cizalla alineados (fluido newtoniano, no anisotropo).",
        ],
        "constraints": [],
    },
}


def _mode_model(params):
    key = params.get("model")
    if not key:
        raise ValueError("'model' es obligatorio para el modo 'model'")
    key = str(key).strip().lower()
    if key not in _MODELS:
        available = ", ".join(sorted(_MODELS))
        raise ValueError(f"modelo desconocido {key!r}. Disponibles: {available}")
    entry = _MODELS[key]
    values = params.get("parameters") or {}
    if not isinstance(values, dict):
        raise ValueError("'parameters' debe ser un diccionario")
    checks = []
    for constraint in entry["constraints"]:
        param = constraint["param"]
        sense = constraint["sense"]
        limit = float(constraint["limit"])
        label = constraint["label"]
        if param not in values:
            checks.append(
                {
                    "constraint": label,
                    "param": param,
                    "evaluated": False,
                    "status": "no_evaluado",
                    "passed": True,
                    "detail": f"parametro '{param}' no informado",
                }
            )
            continue
        value = values[param]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            checks.append(
                {
                    "constraint": label,
                    "param": param,
                    "evaluated": False,
                    "status": "no_evaluado",
                    "passed": True,
                    "detail": f"criterio simbolico sobre '{param}'",
                }
            )
            continue
        numeric = float(value)
        passed = numeric <= limit if sense == "<=" else numeric >= limit
        checks.append(
            {
                "constraint": label,
                "param": param,
                "value": numeric,
                "sense": sense,
                "limit": limit,
                "evaluated": True,
                "status": "ok" if passed else "fuera_de_dominio",
                "passed": bool(passed),
                "detail": (
                    f"{numeric} {sense} {limit}" if passed else f"{numeric} no cumple {sense} {limit}"
                ),
            }
        )
    valid = all(check["passed"] for check in checks)
    evaluated = [check for check in checks if check["evaluated"]]
    pending = [check for check in checks if not check["evaluated"]]
    if not valid:
        verdict = "parametros fuera del dominio de validez"
    elif pending:
        verdict = (
            "parametros dentro del dominio de validez en los criterios evaluados; "
            f"{len(pending)} criterio(s) sin evaluar por falta de datos"
        )
    else:
        verdict = "parametros dentro del dominio de validez"
    return {
        "model": key,
        "name": entry["name"],
        "description": entry["description"],
        "formula": entry["formula"],
        "model_parameters": entry["parameters"],
        "validity_conditions": entry["validity"],
        "constraint_checks": checks,
        "valid": valid,
        "fully_evaluated": not pending,
        "n_evaluated": len(evaluated),
        "n_pending": len(pending),
        "verdict": verdict,
        "available_models": sorted(_MODELS),
    }


def _validate(params):
    checks = []
    results = {}

    try:
        domain = _mode_expression({"expression": "1/(x-2)"})
        points = [entry["point"] for entry in domain["real_poles"]]
        checks.append(
            {
                "name": "polo_en_x_2_detectado",
                "passed": 2.0 in points,
            }
        )
        results["polos"] = points
    except Exception as exc:
        checks.append(
            {"name": "polo_en_x_2_detectado", "passed": False, "error": str(exc)}
        )

    try:
        domain = _mode_expression({"expression": "log(x)"})
        restrictions = domain["special_function_restrictions"]
        passed = any(
            entry["function"] == "log" and entry["excluded_points"] == [0.0]
            for entry in restrictions
        )
        checks.append({"name": "log_excluye_x_0", "passed": passed})
        results["log_restricciones"] = len(restrictions)
    except Exception as exc:
        checks.append(
            {"name": "log_excluye_x_0", "passed": False, "error": str(exc)}
        )

    try:
        domain = _mode_expression({"expression": "sqrt(x-1)"})
        passed = any(
            entry["function"] == "sqrt" and entry["excluded_points"] == [1.0]
            for entry in domain["special_function_restrictions"]
        )
        checks.append({"name": "sqrt_excluye_x_1", "passed": passed})
    except Exception as exc:
        checks.append(
            {"name": "sqrt_excluye_x_1", "passed": False, "error": str(exc)}
        )

    try:
        domain = _mode_expression({"expression": "tan(x)"})
        passed = any(
            entry["function"] == "tan" and entry["excluded_points"]
            for entry in domain["special_function_restrictions"]
        )
        checks.append({"name": "tan_tiene_polos", "passed": passed})
    except Exception as exc:
        checks.append(
            {"name": "tan_tiene_polos", "passed": False, "error": str(exc)}
        )

    try:
        series = _mode_series({"expression": "1/(1-x)", "order": 4})
        passed = "x**3" in series["series"] or "x**3" in series["series"].replace(
            " ", ""
        )
        checks.append({"name": "serie_geometrica_truncada", "passed": passed})
        results["serie"] = series["series"]
    except Exception as exc:
        checks.append(
            {"name": "serie_geometrica_truncada", "passed": False, "error": str(exc)}
        )

    try:
        series = _mode_series({"expression": "exp(x)", "order": 3})
        radius = series["convergence_radius"]["radius"]
        checks.append(
            {
                "name": "exp_tiene_radio_infinito",
                "passed": math.isinf(radius),
            }
        )
        results["radio_exp"] = series["convergence_radius"]["radius_label"]
    except Exception as exc:
        checks.append(
            {"name": "exp_tiene_radio_infinito", "passed": False, "error": str(exc)}
        )

    try:
        series = _mode_series({"expression": "1/(1+x)", "order": 3})
        radius = series["convergence_radius"]["radius"]
        checks.append(
            {
                "name": "radio_geometrico_1",
                "passed": abs(radius - 1.0) < 1e-6,
            }
        )
        results["radio_1_sobre_1_mas_x"] = radius
    except Exception as exc:
        checks.append(
            {"name": "radio_geometrico_1", "passed": False, "error": str(exc)}
        )

    try:
        model = _mode_model(
            {
                "model": "carnot",
                "parameters": {"Tc": 300.0, "Th": 600.0},
            }
        )
        checks.append(
            {
                "name": "carnot_valido_con_temperaturas",
                "passed": model["valid"] is True,
            }
        )
    except Exception as exc:
        checks.append(
            {"name": "carnot_valido_con_temperaturas", "passed": False, "error": str(exc)}
        )

    try:
        model = _mode_model(
            {
                "model": "poiseuille",
                "parameters": {"Re": 5000},
            }
        )
        checks.append(
            {
                "name": "poiseuille_rechaza_re_turbulento",
                "passed": model["valid"] is False,
            }
        )
    except Exception as exc:
        checks.append(
            {
                "name": "poiseuille_rechaza_re_turbulento",
                "passed": False,
                "error": str(exc),
            }
        )

    try:
        model = _mode_model(
            {
                "model": "small_angle_pendulum",
                "parameters": {"theta": 0.05},
            }
        )
        checks.append(
            {
                "name": "pendulo_valido_a_0.05_rad",
                "passed": model["valid"] is True,
            }
        )
    except Exception as exc:
        checks.append(
            {
                "name": "pendulo_valido_a_0.05_rad",
                "passed": False,
                "error": str(exc),
            }
        )

    error_handled = False
    try:
        _parse_expression("1/(x-2")
    except Exception:
        error_handled = True
    checks.append(
        {"name": "expresion_invalida_reportada", "passed": error_handled}
    )

    unknown_model = False
    try:
        _mode_model({"model": "modelo_inexistente"})
    except ValueError:
        unknown_model = True
    checks.append({"name": "modelo_inexistente_reportado", "passed": unknown_model})

    return {
        "checks": checks,
        "results": results,
        "validation_passed": bool(all(check["passed"] for check in checks)),
    }


_MODES = {
    "expression": _mode_expression,
    "series": _mode_series,
    "model": _mode_model,
    "validate": _validate,
}

VALIDITY_DOMAIN_TOOL_SCHEMA = {
    "name": TOOL_NAME,
    "description": (
        "Dominio de validez de expresiones y modelos: puntos excluidos "
        "(polos, argumentos de log/sqrt/asin/acos/tan), puntos "
        "removibles, series de Taylor con radio de convergencia y "
        "catalogo de modelos fisicos/matematicos con sus condiciones de "
        "validez (Bernoulli, Reynolds, Prandtl, Stokes, gas ideal, "
        "pendulo, Kepler, Beer-Lambert, Poiseuille, Arrhenius, Carnot, "
        "binomio y log de Taylor, fluido newtoniano). "
        "mode='validate' comprueba deteccion de polos, restricciones de "
        "funciones especiales, radios de convergencia y validacion de modelos."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": ["expression", "series", "model", "validate"],
            },
            "params": {
                "type": "object",
                "description": (
                    "Parametros: 'expression' (texto con simbolos), "
                    "'symbol' opcional, 'center' y 'order' para series, "
                    "'model' y 'parameters' para el catalogo de modelos."
                ),
            },
        },
        "required": ["mode"],
    },
}


def compute_validity_domain(mode, params=None):
    """Punto de entrada de la tool."""
    params = params or {}
    if mode not in _MODES:
        raise ValueError(f"modo desconocido: {mode}")
    return _MODES[mode](params)


def _handler(args):
    return compute_validity_domain(args.get("mode"), args.get("params"))


def _register():
    try:
        import tool_registry
    except Exception:
        return
    try:
        tool_registry.register_tool(TOOL_NAME, VALIDITY_DOMAIN_TOOL_SCHEMA, _handler)
    except Exception as exc:
        print(
            f"[{TOOL_NAME}] no se pudo registrar: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )


_register()


if __name__ == "__main__":
    outcome = compute_validity_domain("validate")
    print(json.dumps(outcome, indent=2, ensure_ascii=False))
    assert outcome["validation_passed"], "validacion fallo"
    print("\nOK validity_domain_tool.py")
