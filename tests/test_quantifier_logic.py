"""Pruebas de regresion del tool quantifier_logic_tool (logica proposicional
y cuantificacion sobre dominios finitos)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import quantifier_logic_tool  # noqa: E402


class TruthTableTests(unittest.TestCase):
    def test_implicacion_conjuntiva_no_es_contradiccion(self):
        # (P and Q) -> not P  no es una contradiccion: es falsa solo en un
        # modelo (P=T, Q=T) y verdadera en los otros tres.
        result = quantifier_logic_tool.compute_quantifier_logic(
            "truth_table", {"formula": "(P and Q) -> not P"}
        )
        self.assertEqual(result["n_rows"], 4)
        self.assertFalse(result["tautology"])
        self.assertFalse(result["contradiction"])
        self.assertTrue(result["satisfiable"])
        self.assertEqual(result["n_models"], 3)

    def test_contradiccion_detectada(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "truth_table", {"formula": "P and not P"}
        )
        self.assertTrue(result["contradiction"])
        self.assertFalse(result["satisfiable"])
        self.assertEqual(result["n_models"], 0)

    def test_tautologia_detectada(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "truth_table", {"formula": "P or not P"}
        )
        self.assertTrue(result["tautology"])
        self.assertFalse(result["contradiction"])

    def test_tabla_de_verdad_exclusiva(self):
        # La gramatica de la tool no incluye 'xor': se expresa con la
        # equivalente (P and not Q) or (not P and Q).
        result = quantifier_logic_tool.compute_quantifier_logic(
            "truth_table", {"formula": "(P and not Q) or (not P and Q)"}
        )
        self.assertEqual(result["n_rows"], 4)
        self.assertEqual(result["n_models"], 2)


class QuantifierTests(unittest.TestCase):
    def test_forall_verdadero(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "evaluate", {"formula": "forall x in {1,2,3}: x > 0"}
        )
        self.assertTrue(result["truth"])
        self.assertEqual(result["n_counterexamples"], 0)

    def test_forall_falso_reporta_contraejemplo(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "evaluate", {"formula": "forall x in {1,2,3}: x > 1"}
        )
        self.assertFalse(result["truth"])
        self.assertEqual(result["n_counterexamples"], 1)
        self.assertEqual(result["counterexamples"][0]["value"], 1.0)

    def test_exists_reporta_testigos(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "evaluate", {"formula": "exists x in [1..10]: x*x > 20"}
        )
        self.assertTrue(result["truth"])
        self.assertGreater(result["n_witnesses"], 0)
        valores = {w["value"] for w in result["witnesses"]}
        self.assertTrue(all(v > 20 ** 0.5 for v in valores))
        self.assertTrue(all(v <= 10 for v in valores))

    def test_exists_falso(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "evaluate", {"formula": "exists x in {1,2,3}: x > 10"}
        )
        self.assertFalse(result["truth"])
        self.assertEqual(result["n_witnesses"], 0)

    def test_cuantificadores_anidados(self):
        # forall x in {1,2}: exists y in {3,4}: x < y  -> verdadero
        result = quantifier_logic_tool.compute_quantifier_logic(
            "evaluate", {"formula": "forall x in {1,2}: exists y in {3,4}: x < y"}
        )
        self.assertTrue(result["truth"])

    def test_cuantificadores_anidados_falsos(self):
        # forall x in {1,2}: exists y in {3,4}: x > y  -> falso (x=2 no tiene y)
        result = quantifier_logic_tool.compute_quantifier_logic(
            "evaluate", {"formula": "forall x in {1,2}: exists y in {3,4}: x > y"}
        )
        self.assertFalse(result["truth"])
        self.assertGreaterEqual(result["n_counterexamples"], 1)

    def test_negacion_de_cuantificador(self):
        # not (forall x in {1,2}: x > 0) es falso
        result = quantifier_logic_tool.compute_quantifier_logic(
            "evaluate", {"formula": "not (forall x in {1,2}: x > 0)"}
        )
        self.assertFalse(result["truth"])

    def test_dominio_rango_exclusivo(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "evaluate", {"formula": "forall x in [1..5]: x < 5"}
        )
        self.assertFalse(result["truth"])


class SatisfiabilityTests(unittest.TestCase):
    def test_satisfacible_con_modelo(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "satisfiability", {"formula": "P and Q"}
        )
        self.assertTrue(result["satisfiable"])
        self.assertEqual(result["n_models"], 1)
        self.assertEqual(result["models"][0]["atoms"], {"P": True, "Q": True})

    def test_no_satisfacible(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "satisfiability", {"formula": "P and not P"}
        )
        self.assertFalse(result["satisfiable"])
        self.assertEqual(result["n_models"], 0)

    def test_formula_con_cuantificador_es_satisfacible(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "satisfiability", {"formula": "forall x in {1,2}: x > 0"}
        )
        self.assertTrue(result["satisfiable"])


class EntailmentTests(unittest.TestCase):
    def test_entailment_valido(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "entailment", {"formula": "P", "second_formula": "P or Q"}
        )
        self.assertTrue(result["entailed"])
        self.assertIsNone(result["counterexample"])

    def test_entailment_con_contraejemplo(self):
        # P no implica Q: contraejemplo P=T, Q=F.
        result = quantifier_logic_tool.compute_quantifier_logic(
            "entailment", {"formula": "P", "second_formula": "Q"}
        )
        self.assertFalse(result["entailed"])
        self.assertEqual(
            result["counterexample"]["atoms"], {"P": True, "Q": False}
        )

    def test_entailment_no_confunde_negacion(self):
        # P si implica P or Q (implicacion logica, no disyuncion exclusiva).
        result = quantifier_logic_tool.compute_quantifier_logic(
            "entailment", {"formula": "P", "second_formula": "P or Q"}
        )
        self.assertTrue(result["entailed"])

    def test_antecedente_falso_implica_vacuamente(self):
        # forall x>2 es falsa en {1,2,3}: implica cualquier cosa.
        result = quantifier_logic_tool.compute_quantifier_logic(
            "entailment",
            {
                "formula": "forall x in {1,2,3}: x > 2",
                "second_formula": "forall x in {1,2,3}: x > 0",
            },
        )
        self.assertTrue(result["entailed"])

    def test_entailment_entre_cuantificadores(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "entailment",
            {
                "formula": "forall x in {1,2,3}: x > 0",
                "second_formula": "forall x in {1,2,3}: x >= 0",
            },
        )
        self.assertTrue(result["entailed"])

    def test_equivalencia_por_de_morgan(self):
        result = quantifier_logic_tool.compute_quantifier_logic(
            "equivalence",
            {
                "formula": "not (P and Q)",
                "second_formula": "(not P) or (not Q)",
            },
        )
        self.assertTrue(result["equivalent"])


class ErrorTests(unittest.TestCase):
    def test_formula_invalida_reporta_error(self):
        with self.assertRaises(ValueError):
            quantifier_logic_tool.compute_quantifier_logic(
                "evaluate", {"formula": "forall x in {1,2: x > 0"}
            )

    def test_modo_desconocido_reporta_error(self):
        with self.assertRaises(ValueError):
            quantifier_logic_tool.compute_quantifier_logic("modo_inventado", {})

    def test_dominio_demasiado_grande_rechazado(self):
        with self.assertRaises(ValueError):
            quantifier_logic_tool.compute_quantifier_logic(
                "evaluate", {"formula": "forall x in [1..1000]: x > 0"}
            )


class RegistrationTests(unittest.TestCase):
    def test_validate_passes(self):
        result = quantifier_logic_tool.compute_quantifier_logic("validate", {})
        failed = [check["name"] for check in result["checks"] if not check["passed"]]
        self.assertEqual(failed, [])
        self.assertTrue(result["validation_passed"])

    def test_tool_is_registered(self):
        import tool_registry

        self.assertIn("quantifier_logic_tool", tool_registry.get_names())
        schema = tool_registry.get_schema("quantifier_logic_tool")
        self.assertEqual(schema["name"], "quantifier_logic_tool")
        modes = schema["inputSchema"]["properties"]["mode"]["enum"]
        for modo in ("truth_table", "evaluate", "satisfiability", "entailment"):
            self.assertIn(modo, modes)


if __name__ == "__main__":
    unittest.main()
