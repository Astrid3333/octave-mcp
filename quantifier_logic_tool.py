"""quantifier_logic_tool.py

Logica proposicional y cuantificacion sobre dominios finitos.

Cubre lo que el catalogo no tenia: cuantificadores universal y existencial
sobre dominios finitos explicitos, tablas de verdad, satisfacibilidad,
entailment y equivalencia. Todo es finito y exacto: no hay heuristicas.

Sintaxis de las formulas:

    forall x in {1,2,3}: x > 0
    exists x in [1..10]: x*x > 20
    forall x in {1,2}: exists y in {3,4}: x < y
    (P and Q) -> not P
    not (forall x in {1,2}: P(x))

Operadores: forall, exists, in, and, or, not, implies (->), parentesis.
Comparaciones: = == != <> < <= > >=. Terminos aritmeticos: numeros,
variables, + - * / % ^ y parentesis.
"""
import itertools
import json
import math
import re

TOOL_NAME = "quantifier_logic_tool"

MAX_ATOMS = 10
MAX_DOMAIN_SIZE = 256
MAX_ROWS = 512
MAX_FORMULA_LEN = 2000

_TOKEN_RE = re.compile(
    r"""
    (?P<space>\s+)
    |(?P<arrow>->)
    |(?P<dots>\.\.)
    |(?P<op><=|>=|==|!=)
    |(?P<number>\d+(?:\.\d+)?)
    |(?P<name>[A-Za-z_][A-Za-z_0-9]*)
    |(?P<punct>[(){}\[\]:,])
    |(?P<symbol>[<>=+\-*/^%])
    """,
    re.VERBOSE,
)

_COMPARISON_OPS = {"<", ">", "<=", ">=", "==", "!=", "="}


class FormulaError(ValueError):
    """Error de sintaxis o de dominio en una formula."""


def _tokenize(text):
    tokens = []
    position = 0
    length = len(text)
    while position < length:
        match = _TOKEN_RE.match(text, position)
        if match is None:
            raise FormulaError(
                f"caracter invalido {text[position]!r} en la posicion {position}"
            )
        position = match.end()
        if match.lastgroup == "space":
            continue
        tokens.append(match.group())
    return tokens


def _is_name(token):
    return bool(token) and (token[0].isalpha() or token[0] == "_")


class _Parser:
    """Parser descendente recursivo para el subconjunto de FOL soportado."""

    def __init__(self, text):
        self.tokens = _tokenize(text)
        self.position = 0

    def peek(self, offset=0):
        index = self.position + offset
        if index < len(self.tokens):
            return self.tokens[index]
        return None

    def take(self):
        token = self.peek()
        if token is None:
            raise FormulaError("formula incompleta")
        self.position += 1
        return token

    def accept(self, *tokens):
        if self.peek() in tokens:
            return self.take()
        return None

    def expect(self, token):
        found = self.accept(token)
        if found is None:
            raise FormulaError(
                f"se esperaba {token!r} y se encontro {self.peek()!r}"
            )
        return found

    def parse(self):
        node = self.parse_implication()
        if self.peek() is not None:
            raise FormulaError(f"token inesperado {self.peek()!r}")
        return node

    def parse_implication(self):
        left = self.parse_disjunction()
        if self.accept("->", "implies"):
            return ("imp", left, self.parse_implication())
        return left

    def parse_disjunction(self):
        left = self.parse_conjunction()
        while self.accept("or"):
            left = ("or", left, self.parse_conjunction())
        return left

    def parse_conjunction(self):
        left = self.parse_unary()
        while self.accept("and"):
            left = ("and", left, self.parse_unary())
        return left

    def parse_unary(self):
        if self.accept("not"):
            return ("not", self.parse_unary())
        return self.parse_primary()

    def parse_primary(self):
        token = self.peek()
        if token is None:
            raise FormulaError("formula incompleta")
        if token == "(":
            self.take()
            node = self.parse_implication()
            self.expect(")")
            return node
        if token in ("forall", "exists"):
            self.take()
            variable = self.take()
            if not _is_name(variable):
                raise FormulaError(f"variable de cuantificador invalida {variable!r}")
            self.expect("in")
            domain = self.parse_set()
            self.expect(":")
            body = self.parse_implication()
            return (token, variable, domain, body)
        return self.parse_atom()

    def parse_atom(self):
        left = self.parse_term()
        token = self.peek()
        if token in _COMPARISON_OPS:
            self.take()
            right = self.parse_term()
            operator = "==" if token == "=" else token
            return ("cmp", operator, left, right)
        if left[0] == "name":
            return ("atom", left[1])
        return ("truth", left)

    def parse_set(self):
        token = self.peek()
        if token in ("{", "["):
            closing = "}" if token == "{" else "]"
            self.take()
            items = []
            if self.peek() != closing:
                while True:
                    items.extend(self.parse_set_item())
                    if self.accept(","):
                        continue
                    break
            self.expect(closing)
            return ("set", items)
        return ("set", self.parse_set_item())

    def parse_set_item(self):
        first = self.parse_term()
        if self.accept(".."):
            return [("range", first, self.parse_term())]
        return [first]

    def parse_term(self):
        return self.parse_additive()

    def parse_additive(self):
        left = self.parse_multiplicative()
        while self.peek() in ("+", "-"):
            operator = self.take()
            left = ("arith", operator, left, self.parse_multiplicative())
        return left

    def parse_multiplicative(self):
        left = self.parse_unary_term()
        while self.peek() in ("*", "/", "%"):
            operator = self.take()
            left = ("arith", operator, left, self.parse_unary_term())
        return left

    def parse_unary_term(self):
        if self.accept("-"):
            return ("neg", self.parse_unary_term())
        if self.accept("+"):
            return self.parse_unary_term()
        return self.parse_power()

    def parse_power(self):
        base = self.parse_primary_term()
        if self.accept("^"):
            return ("arith", "^", base, self.parse_unary_term())
        return base

    def parse_primary_term(self):
        token = self.take()
        if token == "(":
            node = self.parse_term()
            self.expect(")")
            return node
        if re.fullmatch(r"\d+(\.\d+)?", token):
            return ("num", float(token))
        if _is_name(token):
            return ("name", token)
        raise FormulaError(f"termino invalido {token!r}")


def _parse_formula(text):
    if not isinstance(text, str) or not text.strip():
        raise FormulaError("la formula debe ser un texto no vacio")
    if len(text) > MAX_FORMULA_LEN:
        raise FormulaError(
            f"la formula excede {MAX_FORMULA_LEN} caracteres"
        )
    return _Parser(text).parse()


def _eval_term(node, environment):
    kind = node[0]
    if kind == "num":
        return float(node[1])
    if kind == "name":
        name = node[1]
        if name not in environment:
            raise FormulaError(f"variable numerica libre {name!r}: falta su dominio")
        return float(environment[name])
    if kind == "neg":
        return -_eval_term(node[1], environment)
    if kind == "arith":
        operator = node[1]
        left = _eval_term(node[2], environment)
        right = _eval_term(node[3], environment)
        if operator == "+":
            return left + right
        if operator == "-":
            return left - right
        if operator == "*":
            return left * right
        if operator == "/":
            if right == 0.0:
                raise FormulaError("division por cero dentro de la formula")
            return left / right
        if operator == "%":
            if right == 0.0:
                raise FormulaError("modulo por cero dentro de la formula")
            return math.fmod(left, right)
        if operator == "^":
            try:
                return float(left ** right)
            except (ValueError, OverflowError) as exc:
                raise FormulaError(f"potencia invalida: {exc}") from exc
    raise FormulaError(f"termino desconocido {kind!r}")


def _set_values(domain, environment):
    values = []
    for item in domain[1]:
        if item[0] == "range":
            start = _eval_term(item[1], environment)
            end = _eval_term(item[2], environment)
            if start != int(start) or end != int(end):
                raise FormulaError("los rangos deben tener extremos enteros")
            if end < start:
                raise FormulaError("rango invertido: el inicio supera al final")
            if end - start + 1 > MAX_DOMAIN_SIZE:
                raise FormulaError(
                    f"el rango supera el maximo de {MAX_DOMAIN_SIZE} elementos"
                )
            values.extend(float(value) for value in range(int(start), int(end) + 1))
            continue
        value = _eval_term(item, environment)
        if value != int(value):
            raise FormulaError("los dominios deben contener valores enteros")
        values.append(value)
    if not values:
        raise FormulaError("dominio vacio")
    if len(values) > MAX_DOMAIN_SIZE:
        raise FormulaError(
            f"el dominio supera el maximo de {MAX_DOMAIN_SIZE} elementos"
        )
    return values


def _compare(operator, left, right):
    if operator == "==":
        return left == right
    if operator == "!=":
        return left != right
    if operator == "<":
        return left < right
    if operator == "<=":
        return left <= right
    if operator == ">":
        return left > right
    if operator == ">=":
        return left >= right
    raise FormulaError(f"operador de comparacion desconocido {operator!r}")


def _eval_formula(node, numbers, atoms):
    kind = node[0]
    if kind == "and":
        return _eval_formula(node[1], numbers, atoms) and _eval_formula(
            node[2], numbers, atoms
        )
    if kind == "or":
        return _eval_formula(node[1], numbers, atoms) or _eval_formula(
            node[2], numbers, atoms
        )
    if kind == "not":
        return not _eval_formula(node[1], numbers, atoms)
    if kind == "imp":
        return (not _eval_formula(node[1], numbers, atoms)) or _eval_formula(
            node[2], numbers, atoms
        )
    if kind == "cmp":
        return _compare(
            node[1],
            _eval_term(node[2], numbers),
            _eval_term(node[3], numbers),
        )
    if kind == "atom":
        name = node[1]
        if name in atoms:
            return bool(atoms[name])
        if name in numbers:
            return bool(numbers[name])
        raise FormulaError(f"atomo proposicional libre {name!r}: falta asignacion")
    if kind == "truth":
        return bool(_eval_term(node[1], numbers))
    if kind in ("forall", "exists"):
        variable, domain, body = node[1], node[2], node[3]
        values = _set_values(domain, numbers)
        if kind == "forall":
            return all(
                _eval_formula(body, {**numbers, variable: value}, atoms)
                for value in values
            )
        return any(
            _eval_formula(body, {**numbers, variable: value}, atoms)
            for value in values
        )
    raise FormulaError(f"nodo de formula desconocido {kind!r}")


def _eval_detailed(node, numbers, atoms):
    """Evalua devolviendo ademas testigos y contraejemplos."""
    kind = node[0]
    info = {"witnesses": [], "counterexamples": []}
    if kind == "and":
        left, left_info = _eval_detailed(node[1], numbers, atoms)
        right, right_info = _eval_detailed(node[2], numbers, atoms)
        info["witnesses"] = left_info["witnesses"] + right_info["witnesses"]
        info["counterexamples"] = (
            left_info["counterexamples"] + right_info["counterexamples"]
        )
        return (left and right), info
    if kind == "or":
        left, left_info = _eval_detailed(node[1], numbers, atoms)
        right, right_info = _eval_detailed(node[2], numbers, atoms)
        info["witnesses"] = left_info["witnesses"] + right_info["witnesses"]
        info["counterexamples"] = (
            left_info["counterexamples"] + right_info["counterexamples"]
        )
        return (left or right), info
    if kind == "not":
        truth, inner = _eval_detailed(node[1], numbers, atoms)
        return (not truth), inner
    if kind == "imp":
        left, left_info = _eval_detailed(node[1], numbers, atoms)
        right, right_info = _eval_detailed(node[2], numbers, atoms)
        info["witnesses"] = right_info["witnesses"]
        info["counterexamples"] = (
            left_info["witnesses"] + right_info["counterexamples"]
        )
        return ((not left) or right), info
    if kind == "cmp":
        value = _eval_formula(node, numbers, atoms)
        return value, info
    if kind == "atom":
        return _eval_formula(node, numbers, atoms), info
    if kind == "truth":
        return _eval_formula(node, numbers, atoms), info
    if kind == "forall":
        variable, domain, body = node[1], node[2], node[3]
        values = _set_values(domain, numbers)
        truth = True
        for value in values:
            environment = {**numbers, variable: value}
            sub_truth, sub_info = _eval_detailed(body, environment, atoms)
            info["witnesses"].extend(sub_info["witnesses"])
            if not sub_truth:
                truth = False
                info["counterexamples"].append(
                    {
                        "variable": variable,
                        "value": value,
                        "bindings": dict(environment),
                        "inner": sub_info["counterexamples"][:4],
                    }
                )
        return truth, info
    if kind == "exists":
        variable, domain, body = node[1], node[2], node[3]
        values = _set_values(domain, numbers)
        truth = False
        for value in values:
            environment = {**numbers, variable: value}
            sub_truth, sub_info = _eval_detailed(body, environment, atoms)
            info["counterexamples"].extend(sub_info["counterexamples"])
            if sub_truth:
                truth = True
                info["witnesses"].append(
                    {
                        "variable": variable,
                        "value": value,
                        "bindings": dict(environment),
                        "inner": sub_info["witnesses"][:4],
                    }
                )
        return truth, info
    raise FormulaError(f"nodo de formula desconocido {kind!r}")


def _collect(node, bound=None):
    """Devuelve (atomos proposicionales libres, variables numericas libres)."""
    if bound is None:
        bound = frozenset()
    kind = node[0]
    if kind in ("and", "or", "imp"):
        left_atoms, left_numeric = _collect(node[1], bound)
        right_atoms, right_numeric = _collect(node[2], bound)
        return left_atoms | right_atoms, left_numeric | right_numeric
    if kind == "not":
        return _collect(node[1], bound)
    if kind in ("forall", "exists"):
        variable, domain, body = node[1], node[2], node[3]
        inner_bound = bound | {variable}
        body_atoms, body_numeric = _collect(body, inner_bound)
        domain_atoms, domain_numeric = _collect(domain, inner_bound)
        return body_atoms | domain_atoms, body_numeric | domain_numeric
    if kind == "cmp":
        _, numeric = _collect_term(node[2], bound)
        _, other = _collect_term(node[3], bound)
        return frozenset(), numeric | other
    if kind == "atom":
        name = node[1]
        if name in bound:
            return frozenset(), frozenset()
        return frozenset({name}), frozenset()
    if kind == "truth":
        _, numeric = _collect_term(node[1], bound)
        return frozenset(), numeric
    if kind == "set":
        atoms = frozenset()
        numeric = frozenset()
        for item in node[1]:
            if item[0] == "range":
                pieces = (item[1], item[2])
            else:
                pieces = (item,)
            for piece in pieces:
                piece_atoms, piece_numeric = _collect_term(piece, bound)
                atoms |= piece_atoms
                numeric |= piece_numeric
        return atoms, numeric
    raise FormulaError(f"nodo de formula desconocido {kind!r}")


def _collect_term(node, bound):
    kind = node[0]
    if kind == "num":
        return frozenset(), frozenset()
    if kind == "name":
        if node[1] in bound:
            return frozenset(), frozenset()
        return frozenset(), frozenset({node[1]})
    if kind == "neg":
        return _collect_term(node[1], bound)
    if kind == "arith":
        left_atoms, left_numeric = _collect_term(node[2], bound)
        right_atoms, right_numeric = _collect_term(node[3], bound)
        return left_atoms | right_atoms, left_numeric | right_numeric
    raise FormulaError(f"termino desconocido {kind!r}")


def _has_quantifier(node):
    kind = node[0]
    if kind in ("forall", "exists"):
        return True
    if kind in ("and", "or", "imp"):
        return _has_quantifier(node[1]) or _has_quantifier(node[2])
    if kind == "not":
        return _has_quantifier(node[1])
    return False


def _atom_names(node):
    return sorted(_collect(node)[0])


def _numeric_names(node):
    return sorted(_collect(node)[1])


def _domains(params):
    raw = params.get("domains") or {}
    if not isinstance(raw, dict):
        raise FormulaError("'domains' debe ser un diccionario variable -> lista")
    domains = {}
    for name, values in raw.items():
        if not isinstance(values, (list, tuple)):
            raise FormulaError(
                f"el dominio de {name!r} debe ser una lista de valores"
            )
        if len(values) > MAX_DOMAIN_SIZE:
            raise FormulaError(
                f"el dominio de {name!r} supera {MAX_DOMAIN_SIZE} elementos"
            )
        converted = []
        for value in values:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise FormulaError(
                    f"el dominio de {name!r} solo admite valores numericos"
                )
            converted.append(float(value))
        if not converted:
            raise FormulaError(f"el dominio de {name!r} esta vacio")
        domains[name] = converted
    return domains


def _atom_assignment(params):
    raw = params.get("atom_assignment") or {}
    if not isinstance(raw, dict):
        raise FormulaError("'atom_assignment' debe ser un diccionario")
    return {str(name): bool(value) for name, value in raw.items()}


def _enumeration(free_atoms, free_numeric, domains, fixed_atoms):
    """Genera el espacio de asignaciones (atomos proposicionales y variables)."""
    atom_names = sorted(free_atoms)
    numeric_names = sorted(free_numeric)
    if len(atom_names) > MAX_ATOMS:
        raise FormulaError(
            f"se permiten como maximo {MAX_ATOMS} atomos proposicionales libres"
        )
    atom_choices = []
    for name in atom_names:
        if name in fixed_atoms:
            atom_choices.append([bool(fixed_atoms[name])])
        else:
            atom_choices.append([False, True])
    numeric_choices = []
    for name in numeric_names:
        if name not in domains:
            raise FormulaError(
                f"la variable numerica libre {name!r} necesita un dominio en 'domains'"
            )
        numeric_choices.append(list(domains[name]))
    slots = atom_choices + numeric_choices
    if not slots:
        return [({}, {})]
    assignments = []
    for combination in itertools.product(*slots):
        atoms = dict(zip(atom_names, combination[: len(atom_names)]))
        numbers = dict(
            zip(numeric_names, combination[len(atom_names):])
        )
        assignments.append((atoms, numbers))
    return assignments


def _format_value(value):
    if isinstance(value, float) and value == int(value):
        return int(value)
    return value


def _truth_table(params):
    formula_text = params.get("formula")
    node = _parse_formula(formula_text)
    if _has_quantifier(node):
        raise FormulaError(
            "el modo 'truth_table' es proposicional: usa 'evaluate' para cuantificadores"
        )
    atoms, numeric = _collect(node)
    if numeric:
        raise FormulaError(
            "el modo 'truth_table' no admite variables numericas libres: "
            + ", ".join(numeric)
        )
    names = sorted(atoms)
    if len(names) > MAX_ATOMS:
        raise FormulaError(
            f"se permiten como maximo {MAX_ATOMS} atomos proposicionales"
        )
    rows = []
    models = []
    if not names:
        value = _eval_formula(node, {}, {})
        rows.append({"valuation": {}, "value": value})
        if value:
            models.append({})
    else:
        for combination in itertools.product([False, True], repeat=len(names)):
            valuation = dict(zip(names, combination))
            value = _eval_formula(node, {}, valuation)
            rows.append({"valuation": valuation, "value": value})
            if value:
                models.append(valuation)
    truth_values = [row["value"] for row in rows]
    return {
        "formula": formula_text,
        "atoms": names,
        "n_rows": len(rows),
        "rows": rows,
        "tautology": bool(truth_values) and all(truth_values),
        "contradiction": bool(truth_values) and not any(truth_values),
        "satisfiable": bool(models),
        "n_models": len(models),
        "models": models[:MAX_ROWS],
    }


def _evaluate(params):
    formula_text = params.get("formula")
    node = _parse_formula(formula_text)
    domains = _domains(params)
    fixed_atoms = _atom_assignment(params)
    free_atoms, free_numeric = _collect(node)
    numeric_missing = [name for name in free_numeric if name not in domains]
    atoms_missing = [
        name for name in free_atoms if name not in fixed_atoms
    ]
    if numeric_missing:
        raise FormulaError(
            "faltan dominios para: " + ", ".join(numeric_missing)
        )
    atoms = {name: bool(fixed_atoms.get(name, False)) for name in free_atoms}
    numbers = {}
    for name in free_numeric:
        numbers[name] = float(domains[name][0])
    truth, info = _eval_detailed(node, numbers, atoms)
    return {
        "formula": formula_text,
        "truth": truth,
        "free_atoms": sorted(free_atoms),
        "free_numeric_variables": sorted(free_numeric),
        "atoms_used": atoms,
        "witnesses": info["witnesses"][:MAX_ROWS],
        "counterexamples": info["counterexamples"][:MAX_ROWS],
        "n_witnesses": len(info["witnesses"]),
        "n_counterexamples": len(info["counterexamples"]),
        "unbound_atoms": sorted(atoms_missing),
    }


def _satisfiability(params):
    formula_text = params.get("formula")
    node = _parse_formula(formula_text)
    domains = _domains(params)
    fixed_atoms = _atom_assignment(params)
    free_atoms, free_numeric = _collect(node)
    assignments = _enumeration(free_atoms, free_numeric, domains, fixed_atoms)
    models = []
    for atoms, numbers in assignments:
        if _eval_formula(node, numbers, atoms):
            models.append({"atoms": atoms, "numbers": numbers})
    return {
        "formula": formula_text,
        "satisfiable": bool(models),
        "n_models": len(models),
        "n_assignments": len(assignments),
        "models": models[:MAX_ROWS],
        "free_atoms": sorted(free_atoms),
        "free_numeric_variables": sorted(free_numeric),
    }


def _entailment(params):
    first_text = params.get("formula")
    second_text = params.get("second_formula")
    if not second_text:
        raise FormulaError("'second_formula' es obligatorio para 'entailment'")
    first = _parse_formula(first_text)
    second = _parse_formula(second_text)
    domains = _domains(params)
    fixed_atoms = _atom_assignment(params)
    atoms_first, numeric_first = _collect(first)
    atoms_second, numeric_second = _collect(second)
    free_atoms = atoms_first | atoms_second
    free_numeric = numeric_first | numeric_second
    assignments = _enumeration(free_atoms, free_numeric, domains, fixed_atoms)
    counterexample = None
    counterexample_detail = []
    for atoms, numbers in assignments:
        # A implica B: el contraejemplo es una asignacion con A verdadera
        # y B falsa (no "A falsa y B verdadera", que es la negacion).
        first_true = _eval_formula(first, numbers, atoms)
        second_true = _eval_formula(second, numbers, atoms)
        if first_true and not second_true:
            counterexample = {"atoms": atoms, "numbers": numbers}
            _, detail = _eval_detailed(second, numbers, atoms)
            counterexample_detail = detail["counterexamples"][:4]
            break
    return {
        "formula": first_text,
        "second_formula": second_text,
        "entailed": counterexample is None,
        "counterexample": counterexample,
        "counterexample_detail": counterexample_detail,
        "n_assignments": len(assignments),
        "free_atoms": sorted(free_atoms),
        "free_numeric_variables": sorted(free_numeric),
    }


def _equivalence(params):
    first_text = params.get("formula")
    second_text = params.get("second_formula")
    if not second_text:
        raise FormulaError("'second_formula' es obligatorio para 'equivalence'")
    first = _parse_formula(first_text)
    second = _parse_formula(second_text)
    domains = _domains(params)
    fixed_atoms = _atom_assignment(params)
    atoms_first, numeric_first = _collect(first)
    atoms_second, numeric_second = _collect(second)
    free_atoms = atoms_first | atoms_second
    free_numeric = numeric_first | numeric_second
    assignments = _enumeration(free_atoms, free_numeric, domains, fixed_atoms)
    differences = []
    for atoms, numbers in assignments:
        left = _eval_formula(first, numbers, atoms)
        right = _eval_formula(second, numbers, atoms)
        if left != right:
            differences.append(
                {
                    "atoms": atoms,
                    "numbers": numbers,
                    "left": left,
                    "right": right,
                }
            )
    return {
        "formula": first_text,
        "second_formula": second_text,
        "equivalent": not differences,
        "n_differences": len(differences),
        "differences": differences[:MAX_ROWS],
        "n_assignments": len(assignments),
    }


def _validate(params):
    checks = []
    results = {}

    universal = _evaluate({"formula": "forall x in {1,2,3}: x > 0"})
    checks.append(
        {
            "name": "forall_positivo_es_verdadero",
            "passed": universal["truth"] is True,
        }
    )
    results["forall_positivo"] = universal["truth"]

    universal_false = _evaluate({"formula": "forall x in {1,2,3}: x > 2"})
    checks.append(
        {
            "name": "forall_con_contraejemplo_es_falso",
            "passed": universal_false["truth"] is False
            and universal_false["n_counterexamples"] == 2,
        }
    )
    results["contraejemplos"] = universal_false["n_counterexamples"]

    existential = _evaluate({"formula": "exists x in {1,2,3}: x > 2"})
    witness_values = [entry["value"] for entry in existential["witnesses"]]
    checks.append(
        {
            "name": "exists_con_testigo_3",
            "passed": existential["truth"] is True and 3.0 in witness_values,
        }
    )
    results["testigos"] = witness_values

    square = _evaluate({"formula": "exists x in {1,2,3}: x*x = 4"})
    checks.append(
        {
            "name": "exists_cuadrado_2",
            "passed": square["truth"] is True
            and 2.0 in [entry["value"] for entry in square["witnesses"]],
        }
    )

    negated = _evaluate(
        {
            "formula": "not (exists x in {1,2}: x > 5)",
            "atom_assignment": {"P": True},
        }
    )
    checks.append(
        {
            "name": "negacion_de_existencia",
            "passed": negated["truth"] is True,
        }
    )

    implicacion = _truth_table({"formula": "(P and Q) -> not P"})
    falsas = [row for row in implicacion["rows"] if not row["value"]]
    checks.append(
        {
            "name": "implicacion_falsa_solo_con_P_y_Q_verdaderos",
            "passed": len(falsas) == 1
            and falsas[0]["valuation"] == {"P": True, "Q": True}
            and implicacion["tautology"] is False,
        }
    )
    results["contradiccion"] = implicacion["contradiction"]

    excluded_middle = _truth_table({"formula": "P or not P"})
    checks.append(
        {
            "name": "tercio_excluido_es_tautologia",
            "passed": excluded_middle["tautology"] is True,
        }
    )

    modus_ponens = _truth_table({"formula": "(P and (P -> Q)) -> Q"})
    checks.append(
        {
            "name": "modus_ponens_es_tautologia",
            "passed": modus_ponens["tautology"] is True,
        }
    )

    demorgan = _equivalence(
        {
            "formula": "not (P and Q)",
            "second_formula": "(not P) or (not Q)",
        }
    )
    checks.append(
        {
            "name": "de_morgan_equivalente",
            "passed": demorgan["equivalent"] is True,
        }
    )

    quantifier_negation = _equivalence(
        {
            "formula": "not (forall x in {1,2,3}: P)",
            "second_formula": "exists x in {1,2,3}: not P",
        }
    )
    checks.append(
        {
            "name": "negacion_de_cuantificador_equivalente",
            "passed": quantifier_negation["equivalent"] is True,
        }
    )

    entailment = _entailment(
        {
            "formula": "forall x in {1,2,3}: x > 0",
            "second_formula": "exists x in {1,2,3}: x > 0",
        }
    )
    checks.append(
        {
            "name": "universal_implica_existencial",
            "passed": entailment["entailed"] is True,
        }
    )

    counterexample = _entailment(
        {
            "formula": "forall x in {1,2,3}: x > 0",
            "second_formula": "forall x in {1,2,3}: x > 1",
        }
    )
    checks.append(
        {
            "name": "entailment_falso_tiene_contraejemplo",
            "passed": counterexample["entailed"] is False
            and counterexample["counterexample"] is not None,
        }
    )

    vacuity = _entailment(
        {
            "formula": "forall x in {1,2,3}: x > 2",
            "second_formula": "forall x in {1,2,3}: x > 0",
        }
    )
    checks.append(
        {
            "name": "antecedente_falso_implica_vacuamente",
            "passed": vacuity["entailed"] is True,
        }
    )

    satisfiable = _satisfiability({"formula": "P and (P -> Q)"})
    checks.append(
        {
            "name": "satisfacibilidad_con_modelos",
            "passed": satisfiable["satisfiable"] is True
            and satisfiable["n_models"] == 1
            and satisfiable["models"][0]["atoms"] == {"P": True, "Q": True},
        }
    )
    results["modelos"] = satisfiable["n_models"]

    unsatisfiable = _satisfiability({"formula": "P and not P"})
    checks.append(
        {
            "name": "insatisfacibilidad_detectada",
            "passed": unsatisfiable["satisfiable"] is False
            and unsatisfiable["n_models"] == 0,
        }
    )

    error_handled = False
    try:
        _parse_formula("forall x in {1,2}: x >")
    except FormulaError:
        error_handled = True
    checks.append(
        {
            "name": "error_de_sintaxis_reportado",
            "passed": error_handled,
        }
    )

    return {
        "checks": checks,
        "results": results,
        "validation_passed": bool(all(check["passed"] for check in checks)),
    }


_MODES = {
    "truth_table": _truth_table,
    "evaluate": _evaluate,
    "satisfiability": _satisfiability,
    "entailment": _entailment,
    "equivalence": _equivalence,
    "validate": _validate,
}

QUANTIFIER_LOGIC_TOOL_SCHEMA = {
    "name": TOOL_NAME,
    "description": (
        "Logica proposicional y cuantificacion sobre dominios finitos: "
        "tablas de verdad, verdad de formulas con forall/exists, "
        "satisfacibilidad, entailment y equivalencia. Sintaxis: "
        "'forall x in {1,2,3}: x > 0', 'exists x in [1..10]: x*x > 20', "
        "'(P and Q) -> not P'. Dominios finitos explicitos, resultado exacto. "
        "mode='validate' comprueba tautologias clasicas, De Morgan, negacion "
        "de cuantificadores y deteccion de contraejemplos."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": [
                    "truth_table",
                    "evaluate",
                    "satisfiability",
                    "entailment",
                    "equivalence",
                    "validate",
                ],
            },
            "params": {
                "type": "object",
                "description": (
                    "Parametros: 'formula' (texto), 'second_formula' (para "
                    "entailment/equivalence), 'domains' (variable -> lista de "
                    "valores para variables numericas libres), "
                    "'atom_assignment' (atomo -> booleano)."
                ),
            },
        },
        "required": ["mode"],
    },
}


def compute_quantifier_logic(mode, params=None):
    """Punto de entrada de la tool."""
    params = params or {}
    if mode not in _MODES:
        raise ValueError(f"modo desconocido: {mode}")
    return _MODES[mode](params)


def _handler(args):
    return compute_quantifier_logic(args.get("mode"), args.get("params"))


def _register():
    try:
        import tool_registry
    except Exception:
        return
    try:
        tool_registry.register_tool(TOOL_NAME, QUANTIFIER_LOGIC_TOOL_SCHEMA, _handler)
    except Exception as exc:
        import sys

        print(
            f"[{TOOL_NAME}] no se pudo registrar: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )


_register()


if __name__ == "__main__":
    outcome = compute_quantifier_logic("validate")
    print(json.dumps(outcome, indent=2, ensure_ascii=False))
    assert outcome["validation_passed"], "validacion fallo"
    print("\nOK quantifier_logic_tool.py")
