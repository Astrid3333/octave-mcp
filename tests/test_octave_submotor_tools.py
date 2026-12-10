"""Pruebas de las tres tools con motor Octave y submotor Python opcional.

- metabolic_fba_tool : FBA con Octave+glpk sobre e_coli_core, contrastado con
                       COBRApy si el venv .venv-cobra esta disponible.
- gillespie_ssa_tool  : SSA de Gillespie en Octave, contrastada con la
                        distribucion estacionaria analitica (Poisson).
- atomic_rydberg_tool : niveles de Rydberg en Octave, contrastados con ARC
                        (.venv-arc) y con las referencias NIST.

Las tools que dependen de un venv opcional degradan con elegance: el check
correspondiente se marca como skipped y la validacion sigue pasando.
"""

import unittest

import atomic_rydberg_tool
import gillespie_ssa_tool
import metabolic_fba_tool


class MetabolicFbaTests(unittest.TestCase):
    def test_fba_returns_reference_growth(self):
        result = metabolic_fba_tool.compute_metabolic_fba("fba")
        self.assertEqual(result["status"], "optimal")
        self.assertAlmostEqual(
            result["objective_value"],
            metabolic_fba_tool.REFERENCE_GROWTH,
            places=5,
        )

    def test_fluxes_mode_lists_reactions(self):
        result = metabolic_fba_tool.compute_metabolic_fba("fluxes", top_n=5)
        self.assertEqual(result["status"], "optimal")
        self.assertIn("Biomass_Ecoli_core", result["fluxes"])
        self.assertLessEqual(len(result["top_fluxes"]), 5)
        self.assertGreater(result["n_nonzero"], 0)

    def test_validate_passes(self):
        result = metabolic_fba_tool.compute_metabolic_fba("validate")
        self.assertTrue(result["validation_passed"], result["checks"])
        self.assertEqual(result["n_passed"], result["n_checks"])

    def test_mass_balance_residual_is_small(self):
        solution = metabolic_fba_tool._octave_fba()
        residual = metabolic_fba_tool._mass_balance_residual(solution)
        self.assertLess(residual, 1e-6)

    def test_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            metabolic_fba_tool.compute_metabolic_fba("modo_inexistente")


class GillespieSsaTests(unittest.TestCase):
    def test_stationary_distribution_is_poisson(self):
        result = gillespie_ssa_tool.compute_gillespie_ssa("stationary")
        self.assertAlmostEqual(result["lambda"], 1.0, places=9)
        self.assertAlmostEqual(result["p"][0], 0.36787944117144233, places=9)
        self.assertAlmostEqual(result["p"][1], 0.36787944117144233, places=9)
        self.assertAlmostEqual(sum(result["p"]), 1.0, places=9)

    def test_simulate_returns_a_monotone_time_axis(self):
        result = gillespie_ssa_tool.compute_gillespie_ssa(
            "simulate", t_max=10.0, seed=3)
        times = result["t"]
        self.assertGreater(len(times), 2)
        self.assertEqual(times, sorted(times))
        self.assertEqual(len(result["x"]), 1)
        self.assertEqual(len(result["x"][0]), len(times))

    def test_validate_passes(self):
        result = gillespie_ssa_tool.compute_gillespie_ssa("validate")
        self.assertTrue(result["validation_passed"], result["checks"])
        self.assertEqual(result["n_passed"], result["n_checks"])

    def test_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            gillespie_ssa_tool.compute_gillespie_ssa("modo_inexistente")


class AtomicRydbergTests(unittest.TestCase):
    def test_levels_follow_one_over_n_squared(self):
        result = atomic_rydberg_tool.compute_atomic_rydberg("levels", n_max=5)
        by_n = {lvl["n"]: lvl["energy_eV"] for lvl in result["levels"]}
        for n in range(2, 6):
            self.assertAlmostEqual(by_n[n], by_n[1] / n**2, places=9)

    def test_lyman_alpha_matches_nist(self):
        result = atomic_rydberg_tool.compute_atomic_rydberg(
            "transition", n_from=2, n_to=1)
        expected = atomic_rydberg_tool.NIST_REFERENCE_WAVELENGTHS_NM[
            "Lyman-alpha_2p_1s"]
        self.assertAlmostEqual(result["wavelength_nm"], expected, delta=0.5)

    def test_transitions_respect_selection_rule(self):
        result = atomic_rydberg_tool.compute_atomic_rydberg("levels", n_max=4)
        for tr in result["transitions"]:
            self.assertEqual(abs(tr["l_from"] - tr["l_to"]), 1)

    def test_validate_passes(self):
        result = atomic_rydberg_tool.compute_atomic_rydberg("validate")
        self.assertTrue(result["validation_passed"], result["checks"])
        self.assertEqual(result["n_passed"], result["n_checks"])

    def test_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            atomic_rydberg_tool.compute_atomic_rydberg("modo_inexistente")


if __name__ == "__main__":
    unittest.main()
