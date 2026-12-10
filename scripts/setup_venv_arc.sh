#!/usr/bin/env bash
# setup_venv_arc.sh — crea el venv .venv-arc con ARC (Atomic Rydberg Calculator).
#
# ARC no esta publicado en PyPI (el nombre 'arc' en PyPI es una libreria de
# longitud de arco), asi que se instala desde el tarball de GitHub:
#   https://github.com/nikolasibalic/ARC-Alkali-Rydberg-Calculator
#
# Uso:  bash scripts/setup_venv_arc.sh
#
# El venv queda en .venv-arc/ (ignorado por git).  atomic_rydberg_tool.py
# funciona sin el: la ruta de Octave es la principal y ARC es solo contraste.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$HERE/.venv-arc"
ARC_REPO="https://github.com/nikolasibalic/ARC-Alkali-Rydberg-Calculator"
ARC_TARBALL_URL="${ARC_REPO}/archive/refs/heads/master.tar.gz"

echo "[setup_venv_arc] destino: $VENV"

if [ ! -x "$VENV/bin/python3" ]; then
  echo "[setup_venv_arc] creando el venv"
  python3 -m venv "$VENV"
fi

echo "[setup_venv_arc] instalando numpy y scipy (ARC los requiere)"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet "numpy>=2.0" "scipy>=1.15"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "[setup_venv_arc] descargando ARC desde $ARC_TARBALL_URL"
curl -sSL --retry 3 --connect-timeout 30 -o "$TMP/arc.tar.gz" "$ARC_TARBALL_URL"
tar xzf "$TMP/arc.tar.gz" -C "$TMP"
ARC_SRC="$(find "$TMP" -maxdepth 1 -type d -name 'ARC-Alkali-Rydberg-Calculator-*' | head -1)"
if [ -z "$ARC_SRC" ]; then
  echo "[setup_venv_arc] ERROR: no se encontro el directorio del repo de ARC" >&2
  exit 1
fi

echo "[setup_venv_arc] instalando ARC (compila la extension C arc_c_extensions)"
"$VENV/bin/pip" install --quiet "$ARC_SRC"

echo "[setup_venv_arc] verificando"
"$VENV/bin/python" - <<'PY'
from arc import Hydrogen
atom = Hydrogen()
energy = atom.getEnergy(1, 0, 0.5)
print(f"[setup_venv_arc] ARC import OK; E(1s) = {energy:.6f} eV")
PY

echo "[setup_venv_arc] listo"
