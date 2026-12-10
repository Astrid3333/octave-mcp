1;
% atomic_rydberg.m — Niveles energeticos de hidrogeno y transiciones atomicas
% en Octave nativo.  El '1;' inicial convierte el archivo en script: source()
% lo carga y define las funciones (ver ancestral.m).

function r = rydberg_levels (cfg)
% RYDBERG_LEVELS  Niveles de energia de un atomo hidrogenoide por la formula
%   de Rydberg y las transiciones permitidas entre ellos.
%
%   r = rydberg_levels (cfg)
%
%   cfg: estructura con los campos
%     Z          : carga nuclear (default 1)
%     n_max      : principal quantum number maximo (default 6)
%     species    : 'H' (default), 'H-like' o un elemento alcalino
%     l_values   : vector con los orbitales angulares a incluir (default 0..n-1)
%
%   Devuelve una estructura con los campos
%     levels     : struct array con n, l, j, energy_eV, energy_cm_1 y
%                  energy_eV_formula (mismo valor, referencia explicita)
%     transitions : struct array con n_from, n_to, l_from, l_to, j_from,
%                  j_to, energy_eV y wavelength_nm
%     Z, n_max    : parametros usados
%     rydberg_constant_eV : constante de Rydberg usada (con masa reducida)
%
%   La energia se calcula con la formula de Rydberg para atomos hidrogenoides:
%       E_n = -R_H * Z^2 / n^2
%   y la longitud de onda de una transicion con la formula de Balmer-Rydberg:
%       1/lambda = R_H * Z^2 * (1/n_f^2 - 1/n_i^2)
%
%   Para el hidrógeno (Z=1) se usa la constante de Rydberg con masa reducida
%   R_H = R_infinito / (1 + m_e/m_p), que da una energia de ionizacion de
%   13.598433 eV (el valor de referencia NIST para el hidrógeno).  Para
%   Z>1 el nucleo se trata como infinitamente masivo y se usa R_infinito.
%
%   Para el hidrógeno (Z=1) la dependencia de l es nula: todos los estados
%   con el mismo n tienen la misma energia (degeneracion accidental).  Para
%   Z>1 el modelo hidrogenoide mantiene la misma dependencia.
%
%   Este archivo es la unica fuente de verdad del algoritmo de Octave:
%   atomic_rydberg_tool.py arma la configuracion y lo invoca.

  if (! isfield (cfg, "Z"))
    cfg.Z = 1;
  endif
  if (! isfield (cfg, "n_max"))
    cfg.n_max = 6;
  endif
  if (! isfield (cfg, "l_values"))
    cfg.l_values = [];
  endif

  Z = cfg.Z;
  n_max = cfg.n_max;
  [R_eV, R_cm] = rydberg_constant (Z);

  if (isempty (cfg.l_values))
    l_values = 0:(n_max - 1);
  else
    l_values = cfg.l_values;
  endif

  levels = struct ("n", {}, "l", {}, "j", {}, "energy_eV", {}, ...
                   "energy_cm_1", {}, "binding_energy_eV", {});
  for n = 1:n_max
    for l = l_values
      if (l > n - 1)
        continue;
      endif
      E = -R_eV * Z^2 / n^2;
      j_values = l + 0.5;
      if (l > 0)
        j_values = [l - 0.5, l + 0.5];
      endif
      for j = j_values
        levels(end + 1) = struct ("n", n, "l", l, "j", j, ...
                                  "energy_eV", E, ...
                                  "energy_cm_1", E * 8065.543937349, ...
                                  "binding_energy_eV", -E);
      endfor
    endfor
  endfor

  transitions = struct ("n_from", {}, "n_to", {}, "l_from", {}, "l_to", {}, ...
                        "j_from", {}, "j_to", {}, "energy_eV", {}, ...
                        "wavelength_nm", {});
  for i = 1:numel (levels)
    for k = 1:numel (levels)
      ni = levels(i).n;
      nk = levels(k).n;
      if (nk >= ni)
        continue;
      endif
      % Regla de seleccion electrico: Delta l = +-1.
      if (abs (levels(i).l - levels(k).l) != 1)
        continue;
      endif
      dE = levels(i).energy_eV - levels(k).energy_eV;
      lambda_nm = 1e9 * 1.2398419843320026 / dE;
      transitions(end + 1) = struct ("n_from", ni, "n_to", nk, ...
                                     "l_from", levels(i).l, ...
                                     "l_to", levels(k).l, ...
                                     "j_from", levels(i).j, ...
                                     "j_to", levels(k).j, ...
                                     "energy_eV", dE, ...
                                     "wavelength_nm", lambda_nm);
    endfor
  endfor

  r = struct ("levels", levels, "transitions", transitions, ...
              "Z", Z, "n_max", n_max, ...
              "rydberg_constant_eV", R_eV, ...
              "rydberg_constant_cm_1", R_cm);
endfunction

function [R_eV, R_cm] = rydberg_constant (Z)
% RYDBERG_CONSTANT  Constante de Rydberg con correccion de masa reducida.
%
%   [R_eV, R_cm] = rydberg_constant (Z)
%
%   R_infinito = 109737.31568160 cm^-1 (13.605693122994 eV).  Para Z=1 el
%   electron gira alrededor de un proton y la masa reducida corrige el valor:
%   R_H = R_infinito / (1 + m_e/m_p) = 109677.5834 cm^-1, que corresponde a
%   una energia de ionizacion de 13.598433 eV (referencia NIST).  Para Z>1 el
%   nucleo es mucho mas masivo y se usa R_infinito.

  R_inf_cm = 109737.31568160;
  R_inf_eV = 13.605693122994;
  me_over_mp = 1 / 1836.15267343;
  if (Z == 1)
    factor = 1 / (1 + me_over_mp);
  else
    factor = 1;
  endif
  R_cm = R_inf_cm * factor;
  R_eV = R_inf_eV * factor;
endfunction

function r = rydberg_transition_wavelength (n_from, n_to, Z)
% RYDBERG_TRANSITION_WAVELENGTH  Longitud de onda de una transicion
%   n_from -> n_to por la formula de Rydberg.
%
%   r = rydberg_transition_wavelength (n_from, n_to, Z)
%
%   Devuelve un struct con energy_eV y wavelength_nm.

  [R_eV, R_cm] = rydberg_constant (Z);
  dE_cm = R_cm * Z^2 * (1 / n_to^2 - 1 / n_from^2);
  dE_eV = R_eV * Z^2 * (1 / n_to^2 - 1 / n_from^2);
  r = struct ("energy_eV", dE_eV, "energy_cm_1", dE_cm, ...
              "wavelength_nm", 1e7 / dE_cm);
endfunction
