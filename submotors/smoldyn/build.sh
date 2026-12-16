#!/usr/bin/env bash
# Compila el submotor Smoldyn desde el codigo fuente oficial y deja el
# ejecutable en submotors/smoldyn/bin/smoldyn.
#
# Uso:  submotors/smoldyn/build.sh [tag]
# Ej.:  submotors/smoldyn/build.sh v2.76
set -euo pipefail

TAG="${1:-v2.76}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${SMOLDYN_BUILD_DIR:-/tmp/smoldyn-build}"
SRC_TARBALL="${WORK}/smoldyn-${TAG}.tar.gz"
SRC_DIR="${WORK}/Smoldyn-${TAG#v}"
BUILD_DIR="${WORK}/build"

mkdir -p "${WORK}" "${HERE}/bin"

if [ ! -f "${SRC_TARBALL}" ]; then
  echo "Descargando Smoldyn ${TAG}..."
  curl -fsSL -o "${SRC_TARBALL}" \
    "https://github.com/ssandrews/Smoldyn/archive/refs/tags/${TAG}.tar.gz"
fi

if [ ! -d "${SRC_DIR}" ]; then
  echo "Extrayendo ${SRC_TARBALL}..."
  tar xzf "${SRC_TARBALL}" -C "${WORK}"
fi

echo "Configurando (sin OpenGL, sin modulo Python)..."
cmake -S "${SRC_DIR}" -B "${BUILD_DIR}" \
  -DCMAKE_BUILD_TYPE=Release \
  -DOPTION_USE_OPENGL=OFF \
  -DOPTION_PYTHON=OFF

echo "Compilando..."
cmake --build "${BUILD_DIR}" -j "$(nproc 2>/dev/null || echo 2)"

cp "${BUILD_DIR}/smoldyn" "${HERE}/bin/smoldyn"
chmod +x "${HERE}/bin/smoldyn"
echo "Listo: ${HERE}/bin/smoldyn"
"${HERE}/bin/smoldyn" -v 2>/dev/null | head -3 || true
