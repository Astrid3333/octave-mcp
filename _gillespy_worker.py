"""
_gillespy_worker.py

Worker JSON de gillespy2 para gillespie_ssa_tool.  Corre en el venv
`.venv-gillespy` (submotor opcional) y se comunica por stdin/stdout con un
unico objeto JSON, igual que _dft_worker.py y _fba_worker.py.

Entrada (stdin):
    {"birth_rate": 1.0, "death_rate": 1.0, "t_max": 200.0, "seed": 1}

Salida (stdout, ultima linea):
    {"mean": 0.98, "variance": 1.03, "final": 1, "n_events": 402}
    o {"error": "..."}

Este archivo NUNCA se importa desde server.py: solo se ejecuta como
subproceso con el interprete del venv.
"""

import json
import sys


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"stdin no es JSON: {exc}"}))
        return

    birth_rate = float(payload.get("birth_rate", 1.0))
    death_rate = float(payload.get("death_rate", 1.0))
    t_max = float(payload.get("t_max", 200.0))
    seed = int(payload.get("seed", 1))

    try:
        import gillespy2
    except ImportError as exc:
        print(json.dumps({"error": f"gillespy2 no disponible: {exc}"}))
        return

    try:
        model = gillespy2.Model(name="birth_death")
        model.add_parameter(gillespy2.Parameter(name="birth_rate",
                                                expression=str(birth_rate)))
        model.add_parameter(gillespy2.Parameter(name="death_rate",
                                                expression=str(death_rate)))
        model.add_species(gillespy2.Species(name="X", initial_value=0))
        model.add_reaction(gillespy2.Reaction(
            rate="birth_rate", reactants={}, products={"X": 1}))
        model.add_reaction(gillespy2.Reaction(
            rate="death_rate", reactants={"X": 1}, products={}))
        # gillespy2 1.8.x exige un timespan en el modelo (o increment en run).
        model.timespan(gillespy2.TimeSpan.arange(1.0, t_max))
        solver = gillespy2.NumPySSASolver(model=model)
        solver.run(seed=seed)
        # En 1.8.x solver.result es una lista de Trayectorias; cada una es un
        # dict con las especies y 'time'.
        trajectory = solver.result[0]["X"]
        times = solver.result[0]["time"]
    except Exception as exc:
        print(json.dumps({"error": f"la simulacion fallo: {exc}"}))
        return

    values = [float(v) for v in trajectory]
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / len(values)
    print(json.dumps({
        "mean": mean,
        "variance": variance,
        "final": values[-1],
        "n_steps": len(values),
        "n_events": len(times),
    }))


if __name__ == "__main__":
    main()
