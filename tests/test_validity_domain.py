"""Pruebas de regresion del tool validity-domain-tool (dominio de validez,
singularidades, radio de convergencia y catalogo de modelos)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import validity_domain_tool  # noqa: E402


class DomainTests(unittest.TestCase):
    def test_polo_en_x_2(self):
        result = validity_domain_tool.compute_validity_domain(
            "expression", {"expression": "1/(x-2)"}
        )
        puntos = [entry["point"] for entry in result["real_poles"]]
        self.assertIn(2.0, puntos)
        self.assertIn(2.0, result["excluded_points"])

    def test_log_excluye_x_0(self):
        result = validity_domain_tool.compute_validity_domain(
            "expression", {"expression": "log(x)"}
        )
        self.assertIn(0.0, result["excluded_points"])
        funciones = [r["function"] for r in result["special_function_restrictions"]]
        self.assertIn("log", funciones)

    def test_sqrt_excluye_x_1(self):
        result = validity_domain_tool.compute_validity_domain(
            "expression", {"expression": "sqrt(x-1)"}
        )
        self.assertIn(1.0, result["excluded_points"])

    def test_tan_reporta_polos_en_pi_2(self):
        result = validity_domain_tool.compute_validity_domain(
            "expression", {"expression": "tan(x)"}
        )
        self.assertAlmostEqual(result["excluded_points"][0], 1.5707963268, places=6)

    def test_asin_excluye_intervalo_cerrado(self):
        result = validity_domain_tool.compute_validity_domain(
            "expression", {"expression": "asin(x)"}
        )
        self.assertIn(-1.0, result["excluded_points"])
        self.assertIn(1.0, result["excluded_points"])

    def test_log_y_sqrt_combinados(self):
        result = validity_domain_tool.compute_validity_domain(
            "expression", {"expression": "log(x)/sqrt(x-1)"}
        )
        self.assertIn(0.0, result["excluded_points"])
        self.assertIn(1.0, result["excluded_points"])

    def test_zeros_de_sin_en_multiplos_de_pi(self):
        result = validity_domain_tool.compute_validity_domain(
            "expression", {"expression": "sin(x)"}
        )
        zeros = result["real_zeros"]
        self.assertIn("0", zeros)
        self.assertIn("pi", zeros)

    def test_expresion_invalida_reporta_error(self):
        with self.assertRaises(ValueError):
            validity_domain_tool.compute_validity_domain(
                "expression", {"expression": "1/(x-"}
            )

    def test_simbolo_explicito_se_respeta(self):
        result = validity_domain_tool.compute_validity_domain(
            "expression", {"expression": "1/(t-3)", "symbol": "t"}
        )
        self.assertEqual(result["symbol"], "t")
        self.assertIn(3.0, result["excluded_points"])


class SeriesTests(unittest.TestCase):
    def test_serie_geometrica(self):
        result = validity_domain_tool.compute_validity_domain(
            "series", {"expression": "1/(1-x)", "order": 4}
        )
        self.assertIn("1 + x + x**2 + x**3 + x**4", result["series"])
        self.assertEqual(result["convergence_radius"]["radius"], 1.0)

    def test_serie_de_taylor_de_exp(self):
        result = validity_domain_tool.compute_validity_domain(
            "series", {"expression": "exp(x)", "order": 3}
        )
        self.assertIn("x**2/2", result["series"])
        self.assertEqual(result["convergence_radius"]["radius_label"], "infinito")

    def test_serie_centrada_en_otro_punto(self):
        result = validity_domain_tool.compute_validity_domain(
            "series", {"expression": "1/(1-x)", "center": 1.0, "order": 2}
        )
        self.assertEqual(result["center"], 1.0)

    def test_radio_desde_raiz_del_denominador(self):
        result = validity_domain_tool.compute_validity_domain(
            "series", {"expression": "1/(2+x)", "order": 2}
        )
        radio = result["convergence_radius"]
        self.assertAlmostEqual(radio["radius"], 2.0, places=9)
        self.assertIn(-2.0, radio["nearest_singularities"])


class ModelTests(unittest.TestCase):
    def test_carnot_valido(self):
        result = validity_domain_tool.compute_validity_domain(
            "model", {"model": "carnot", "parameters": {"Tc_ratio": 0.5}}
        )
        self.assertTrue(result["valid"])
        self.assertTrue(result["fully_evaluated"])

    def test_poiseuille_rechaza_re_turbulento(self):
        result = validity_domain_tool.compute_validity_domain(
            "model", {"model": "poiseuille", "parameters": {"Re": 3000}}
        )
        self.assertFalse(result["valid"])
        check = result["constraint_checks"][0]
        self.assertEqual(check["status"], "fuera_de_dominio")
        self.assertEqual(check["limit"], 2300.0)

    def test_poiseuille_acepta_re_laminar(self):
        result = validity_domain_tool.compute_validity_domain(
            "model", {"model": "poiseuille", "parameters": {"Re": 1200}}
        )
        self.assertTrue(result["valid"])

    def test_parametro_ausente_queda_sin_evaluar(self):
        result = validity_domain_tool.compute_validity_domain(
            "model", {"model": "carnot"}
        )
        self.assertFalse(result["fully_evaluated"])
        self.assertEqual(result["n_pending"], 1)
        check = result["constraint_checks"][0]
        self.assertEqual(check["status"], "no_evaluado")
        self.assertFalse(check["evaluated"])

    def test_modelo_inexistente_reporta_error(self):
        with self.assertRaises(ValueError):
            validity_domain_tool.compute_validity_domain(
                "model", {"model": "modelo_que_no_existe"}
            )

    def test_pendulo_valido_a_0_05_rad(self):
        result = validity_domain_tool.compute_validity_domain(
            "model", {"model": "small_angle_pendulum", "parameters": {"theta": 0.05}}
        )
        self.assertTrue(result["valid"])


class RegistrationTests(unittest.TestCase):
    def test_validate_passes(self):
        result = validity_domain_tool.compute_validity_domain("validate", {})
        failed = [check["name"] for check in result["checks"] if not check["passed"]]
        self.assertEqual(failed, [])
        self.assertTrue(result["validation_passed"])

    def test_tool_is_registered(self):
        import tool_registry

        self.assertIn("validity_domain_tool", tool_registry.get_names())
        schema = tool_registry.get_schema("validity_domain_tool")
        self.assertEqual(schema["name"], "validity_domain_tool")
        modes = schema["inputSchema"]["properties"]["mode"]["enum"]
        for modo in ("expression", "series", "model", "validate"):
            self.assertIn(modo, modes)


if __name__ == "__main__":
    unittest.main()
