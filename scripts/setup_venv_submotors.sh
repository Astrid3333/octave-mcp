#!/usr/bin/env bash
# setup_venv_submotors.sh — crea los venv de los submotores Python opcionales.
#
# Las tres tools con motor Octave funcionan SIN estos venv (Octave es el motor
# principal); los venv solo habilitan el contraste con la libreria de Python:
#
#   .venv-cobra    -> COBRApy 0.32.1   (metabolic_fba_tool)
#   .venv-gillespy -> gillespy2 1.8.3   (gillespie_ssa_tool)
#   .venv-arc      -> ARC 3.10.2        (atomic_rydberg_tool)
#
# Uso:  bash scripts/setup_venv_submotors.sh [cobra|gillespy|arc|todos]
#
# ARC no esta en PyPI, asi que se instala desde el tarball de GitHub; ese
# paso vive en scripts/setup_venv_arc.sh.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${1:-todos}"

install_cobra() {
  local venv="$HERE/.venv-cobra"
  echo "[setup] COBRApy -> $venv"
  [ -x "$venv/bin/python3" ] || python3 -m venv "$venv"
  "$venv/bin/pip" install --quiet --upgrade pip
  "$venv/bin/pip" install --quiet "cobra==0.32.1" "pandas<3.0"
  "$venv/bin/python" - <<'PY'
from cobra.io import load_model
model = load_model("textbook")
solution = model.optimize()
print(f"[setup] COBRApy OK; crecimiento = {solution.objective_value:.9f} h^-1")
PY
}

install_gillespy() {
  local venv="$HERE/.venv-gillespy"
  echo "[setup] gillespy2 -> $venv"
  [ -x "$venv/bin/python3" ] || python3 -m venv "$venv"
  "$venv/bin/pip" install --quiet --upgrade pip
  "$venv/bin/pip" install --quiet "gillespy2==1.8.3"
  "$venv/bin/python" -c "import gillespy2; print('[setup] gillespy2 OK', gillespy2.__version__)"
}

install_arc() {
  echo "[setup] ARC -> $HERE/.venv-arc"
  bash "$HERE/scripts/setup_venv_arc.sh"
}

case "$TARGET" in
  cobra) install_cobra ;;
  gillespy) install_gillespy ;;
  arc) install_arc ;;
  todos)
    install_cobra
    install_gillespy
    install_arc
    ;;
  *)
    echo "uso: $0 [cobra|gillespy|arc|todos]" >&2
    exit 2
    ;;
esac

echo "[setup] listo"
