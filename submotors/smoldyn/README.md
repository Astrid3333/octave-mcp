# Submotor Smoldyn

Simulador particulado de difusion y reacciones en volumen. Se usa desde
`tools/smoldyn_diffusion_tool.py`, que arma el archivo de configuracion,
invoca el binario por `subprocess` y parsea las salidas (`molcount` para
series temporales, `molcountspace` para perfiles).

El binario **no** se versiona: se compila desde el codigo fuente oficial.

## Fuente

- Proyecto: <https://github.com/ssandrews/Smoldyn> (Smoldyn 2.x, LGPL-3.0)
- Tag usado: `v2.76` (el binario reporta `2.77.dev...` porque el tag ya
  apunta a la rama de desarrollo)
- Descarga: <https://github.com/ssandrews/Smoldyn/archive/refs/tags/v2.76.tar.gz>

## Compilacion

```bash
submotors/smoldyn/build.sh
```

El script descarga el tarball, compila con CMake y deja el ejecutable en
`submotors/smoldyn/bin/smoldyn`. Flags usados:

```
cmake -S <fuente> -B <build> -DCMAKE_BUILD_TYPE=Release \
      -DOPTION_USE_OPENGL=OFF -DOPTION_PYTHON=OFF
cmake --build <build> -j
```

- `OPTION_USE_OPENGL=OFF`: la caja no tiene GLUT instalado y Smoldyn solo lo
  necesita para la visualizacion grafica (no para el calculo).
- `OPTION_PYTHON=OFF`: no se construye el modulo `_smoldyn`; la tool usa el
  ejecutable de linea de comandos, asi que no hace falta tocar el venv.

Equivalente manual (por si se quiere evitar la descarga automatica):

```bash
curl -L -o /tmp/smoldyn.tar.gz \
  https://github.com/ssandrews/Smoldyn/archive/refs/tags/v2.76.tar.gz
tar xzf /tmp/smoldyn.tar.gz -C /tmp
cmake -S /tmp/Smoldyn-2.76 -B /tmp/smoldyn-build \
      -DCMAKE_BUILD_TYPE=Release -DOPTION_USE_OPENGL=OFF -DOPTION_PYTHON=OFF
cmake --build /tmp/smoldyn-build -j
cp /tmp/smoldyn-build/smoldyn submotors/smoldyn/bin/smoldyn
```

Dependencias del sistema: `gcc`, `make`, `cmake`. No hay dependencias de
Python: el venv principal del servidor MCP no se toca.

## Uso desde la tool

```jsonc
{
  "mode": "diffusion",          // "diffusion" | "reaction" | "validate"
  "dim": 3,
  "length": 10.0,               // lado de la caja
  "diffusion_coefficient": 1.0, // D en unidades^2/tiempo
  "n_molecules": 10000,
  "time_stop": 1.0,
  "time_step": 0.001,
  "profile_bins": 40,
  "seed": 20260909
}
```

La simulacion es reproducible: el `random_seed` del archivo de configuracion
fija la secuencia de numeros aleatorios.

## Referencias fisicas usadas en `validate`

| Magnitud | Referencia | Valor medido (semilla 20260909) |
|---|---|---|
| Varianza del paquete (1 eje) | `2 D t = 2.0` | 2.0185 (error 0.93 %) |
| Conservacion de moleculas (difusion pura) | 10000 -> 10000 | 10000 -> 10000 |
| Media del perfil | centro de la caja = 5.0 | 5.0029 |
| Decaimiento `A -> B`, k = 0.5, T = 1 | `A0 exp(-kT) = 6065` | 6124 (1.20 sigma binomial) |

La varianza se corrige por el ancho del bin del histograma
(`sigma_bin^2 / 12`), porque `molcountspace` devuelve conteos por bin, no
posiciones.

El check `control_negativo_detecta_modelo_defectuoso` simula con `D = 2D` y
compara contra `2 D t`: el detector debe rechazar el resultado. Sin ese
control, un check que solo sabe comparar contra el caso bueno no demuestra
nada.
