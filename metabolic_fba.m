1;
% metabolic_fba.m — Flux Balance Analysis con GLPK (funcion glpk de Octave).
% El '1;' inicial convierte el archivo en script: source() lo carga y define
% la funcion, en vez de ejecutar su cuerpo (ver ancestral.m).

function r = metabolic_fba (model_json, opts)
% METABOLIC_FBA  Flux Balance Analysis resuelto con GLPK via la funcion glpk de Octave.
%
%   r = metabolic_fba (model_json, opts)
%
%   model_json: estructura (ya jsondecode'd) con los campos
%     metabolites : cellstr de identificadores de metabolitos
%     reactions   : struct array con id, name, lb, ub, stoich (struct
%                   metabolito -> coeficiente) y obj (coeficiente del objetivo)
%
%   opts: estructura opcional con campos
%     objective       : 'max' (default) o 'min'
%     reaction_filter : cellstr de ids de reacciones a activar; vacio = todas
%                       las reacciones del modelo
%
%   Devuelve una estructura con los campos
%     status       : 'optimal' | 'infeasible' | 'error'
%     objective_value : valor del objetivo (maximizado o minimizado)
%     fluxes       : vector de flujos, una entrada por reaccion
%     reaction_ids : cellstr con los ids, en el mismo orden que fluxes
%     n_reactions  : numero de reacciones del modelo
%     n_metabolites : numero de metabolitos del modelo
%
%   El LP se formula como min c'x con S'x = 0 (balances de masa de TODOS los
%   metabolitos, incluidos los externos, que se balancean a traves de las
%   reacciones de intercambio), lb <= x <= ub.  Para maximizar se minimiza -c'x.
%   El signo de los flujos sigue la convencion de COBRA: en una reaccion de
%   intercambio EX_ el flujo negativo es uptake (consumo del nutriente).
%
%   Este archivo es la unica fuente de verdad del algoritmo de FBA de Octave:
%   metabolic_fba_tool.py solo arma el LP y lo invoca.

  if (nargin < 2)
    opts = struct ();
  endif
  if (! isfield (opts, "objective"))
    opts.objective = "max";
  endif
  if (! isfield (opts, "reaction_filter"))
    opts.reaction_filter = {};
  endif

  rxn = model_json.reactions;
  n_rxn = numel (rxn);
  mets = model_json.metabolites;
  n_met = numel (mets);

  r = struct ("status", "error", "objective_value", NaN, "fluxes", [], ...
              "reaction_ids", {{}}, "n_reactions", n_rxn, ...
              "n_metabolites", n_met);

  if (n_rxn == 0)
    r.status = "error";
    r.error = "el modelo no tiene reacciones";
    return;
  endif

  active = true (1, n_rxn);
  if (! isempty (opts.reaction_filter))
    keep = false (1, n_rxn);
    for i = 1:numel (opts.reaction_filter)
      idx = find (strcmp ({rxn.id}, opts.reaction_filter{i}), 1);
      if (! isempty (idx))
        keep(idx) = true;
      endif
    endfor
    active = keep;
  endif

  S = zeros (n_met, n_rxn);
  for j = 1:n_rxn
    if (! isfield (rxn(j), "stoich_mets"))
      continue;
    endif
    mets_j = rxn(j).stoich_mets;
    coefs_j = rxn(j).stoich_coefs;
    if (ischar (mets_j))
      mets_j = {mets_j};
    endif
    for k = 1:numel (mets_j)
      i = find (strcmp (mets, mets_j{k}), 1);
      if (! isempty (i))
        S(i, j) = double (coefs_j(k));
      endif
    endfor
  endfor

  lb = zeros (1, n_rxn);
  ub = zeros (1, n_rxn);
  c = zeros (1, n_rxn);
  for j = 1:n_rxn
    lb(j) = rxn(j).lb;
    ub(j) = rxn(j).ub;
    c(j) = rxn(j).obj;
    if (! active(j))
      lb(j) = 0;
      ub(j) = 0;
    endif
  endfor

  A = S;
  b = zeros (n_met, 1);

  if (strcmp (opts.objective, "min"))
    sense = 1;
  else
    sense = 1;
    c = -c;
  endif

  ctype = repmat ("S", 1, n_met);
  vartype = repmat ("C", 1, n_rxn);
  param = struct ("msglev", 0, "dual", 2);

  [xopt, fval, errnum] = glpk (c(:), A, b, lb(:), ub(:), ctype, vartype, sense, param);

  if (errnum != 0 || any (isnan (xopt)))
    r.status = "infeasible";
    r.error = sprintf ("glpk devolvio errnum=%d", errnum);
    return;
  endif

  r.fluxes = xopt(:)';
  r.reaction_ids = {rxn.id};
  if (strcmp (opts.objective, "min"))
    r.objective_value = fval;
  else
    r.objective_value = -fval;
  endif
  r.status = "optimal";
endfunction
