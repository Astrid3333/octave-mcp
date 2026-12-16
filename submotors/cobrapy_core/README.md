# Submotor COBRApy

Analisis de flujo balanceado (FBA) sobre el modelo `e_coli_core` (el modelo
"textbook" que COBRApy trae embebido). Se usa desde
`tools/cobrapy_fba_tool.py`, que invoca `run_fba.py` por `subprocess` con
JSON por stdin/stdout.

COBRApy **no** se instala en el venv principal del servidor MCP: vive en un
venv propio del submotor, porque arrastra `optlang`, `swiglpk`,
`python-libsbml`, `sympy`, `pandas` y demas, que no hacen falta para el resto
de tools.

## Instalacion

```bash
python3 -m venv submotors/cobrapy_core/.venv
submotors/cobrapy_core/.venv/bin/python -m pip install --upgrade pip setuptools wheel
submotors/cobrapy_core/.venv/bin/python -m pip install \
    "git+https://github.com/opencobra/cobrapy.git@devel"
```

Version instalada y probada: COBRApy 0.32.1 (`opencobra/cobrapy`, rama
`devel`), con `optlang` 1.9.1 sobre `swiglpk` 5.0.13 y Python 3.12.

El modelo se carga desde los datos que trae el propio paquete
(`cobra.io.load_model("textbook")`), asi que no hace falta red ni ficheros
adicionales.

## Protocolo

```bash
echo '{"aerobic": true, "knockouts": [], "top_fluxes": 12}' \
  | submotors/cobrapy_core/.venv/bin/python submotors/cobrapy_core/run_fba.py
```

Respuesta (JSON por stdout): `status`, `objective_value`, `objective_reaction`,
`fluxes` (los N de mayor magnitud), `all_fluxes`, `mass_balance` y `model`.

## Detalles del solver (importantes)

- Con COBRApy 0.32 + optlang 1.9 el flujo de una reaccion se lee como
  `variable_directa - variable_inversa`; los ids de las variables inversas
  llevan un sufijo propio del modelo (p. ej. `EX_o2_e_reverse_efa94`), asi que
  hay que usar `reaction.forward_variable` y `reaction.reverse_variable`.
- Para cerrar un exchange hay que poner **ambos** bounds a cero
  (`bounds = (0, 0)`). Poner solo `upper_bound = 0` deja abierta la uptake.
- El medio por defecto del modelo ya es el minimo classico: glucosa 10
  mmol/gDW/h, con O2, CO2, H, H2O, NH4 y Pi abiertos y el resto de exchanges
  cerrados.

## Referencias usadas en `validate`

| Magnitud | Referencia | Valor medido |
|---|---|---|
| Crecimiento WT aerobico | 0.8739215069684305 h^-1 (e_coli_core) | 0.8739215069684279 (dif 2.6e-15) |
| Balance de masa | desbalance maximo ~0 | 6.3e-13 (peor: `h2o_c`) |
| KO `b2926` (PGK) | sin crecimiento | 0.0 |
| KO `b4025` (PGI) | via PPP oxidativa salva la deleccion | 0.8631595522084152 |
| Crecimiento anaerobico (O2 cerrado) | menor que el aerobico | 0.21166294973531258 |

El crecimiento anaerobico es un valor **medido** con este modelo y este medio,
no un valor de bibliografia: se usa solo para la comprobacion relativa
("anaerobico < aerobico"), mientras que el valor duro contra el que se
compara es el aerobico publicado.

El check `control_negativo_detecta_referencia_erronea` compara el
crecimiento aerobico contra la referencia anaerobica y exige que el detector
lo rechace: un check que solo sabe decir "ok" cuando todo encaja no prueba
nada.
