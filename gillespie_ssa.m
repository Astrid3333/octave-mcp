1;
% gillespie_ssa.m — Simulacion de Monte Carlo del algoritmo de Gillespie (SSA)
% en Octave nativo.  El '1;' inicial convierte el archivo en script: source()
% lo carga y define las funciones (ver ancestral.m).

function r = gillespie_ssa (cfg)
% GILLESPIE_SSA  Simula una red de reacciones quimicas con el algoritmo
%   de Gillespie (direct method) y devuelve la trayectoria.
%
%   r = gillespie_ssa (cfg)
%
%   cfg: estructura con los campos
%     species     : cellstr con los nombres de las especies
%     reactions   : struct array con los campos
%                     reactants : cellstr de especies que se consumen
%                     products  : cellstr de especies que se producen
%                     rate      : constante de velocidad (1/tiempo)
%     x0          : vector con las concentraciones iniciales
%     t_max       : tiempo final de la simulacion
%     seed        : semilla del generador (default 1)
%     max_events  : tope de eventos (default 1000000)
%     record_every : cada cuantos eventos se guarda un punto (default 1)
%
%   Devuelve una estructura con los campos
%     t          : vector de tiempos (instantes de los eventos)
%     x          : matriz (n_especies x n_tiempos) con las concentraciones
%     species    : cellstr con los nombres de las especies
%     n_events   : numero de eventos ejecutados
%     seed       : semilla usada
%
%   El paso a tiempo aleatorio usa el metodo directo: el tiempo al proximo
%   evento es -ln(u)/a0 con u uniforme en (0,1] y a0 la suma de las
%   propensiones; el evento se elige con probabilidad proporcional a su
%   propensity (muestreo sobre la funcion de distribucion acumulada).
%
%   Este archivo es la unica fuente de verdad del algoritmo de SSA:
%   gillespie_ssa_tool.py solo arma la configuracion y lo invoca.

  if (! isfield (cfg, "seed"))
    cfg.seed = 1;
  endif
  if (! isfield (cfg, "max_events"))
    cfg.max_events = 1000000;
  endif
  if (! isfield (cfg, "record_every"))
    cfg.record_every = 1;
  endif

  rxn = cfg.reactions;
  % La config puede llegar con 'reactions' como celda (cs-list de structs) o
  % como struct array: se normaliza a struct array.
  if (iscell (rxn))
    if (numel (rxn) == 1)
      rxn = rxn{1};
    else
      rxn = cell2mat (rxn(:));
    endif
  endif
  n_rxn = numel (rxn);
  species = cfg.species;
  n_sp = numel (species);
  x = double (cfg.x0(:))';
  t = 0;

  rand ("seed", cfg.seed);
  randn ("seed", cfg.seed + 1000);

  cap = 1024;
  traj_t = zeros (1, cap);
  traj_x = zeros (n_sp, cap);
  traj_t(1) = 0;
  traj_x(:, 1) = x;

  % Matriz de cambios: dS(j, i) = cambio en la especie i por el evento j.
  dS = zeros (n_rxn, n_sp);
  for j = 1:n_rxn
    if (isfield (rxn(j), "reactants"))
      for k = 1:numel (rxn(j).reactants)
        i = find (strcmp (species, rxn(j).reactants{k}), 1);
        if (! isempty (i))
          dS(j, i) = dS(j, i) - 1;
        endif
      endfor
    endif
    if (isfield (rxn(j), "products"))
      for k = 1:numel (rxn(j).products)
        i = find (strcmp (species, rxn(j).products{k}), 1);
        if (! isempty (i))
          dS(j, i) = dS(j, i) + 1;
        endif
      endfor
    endif
  endfor

  n_rec = 1;
  n_events = 0;
  t_end = cfg.t_max;

  while (t < t_end && n_events < cfg.max_events)
    % Propensiones: a_j = c_j * prod_i x_i^(-nu_ij) (orden de reaccion 1).
    a = zeros (1, n_rxn);
    for j = 1:n_rxn
      c = rxn(j).rate;
      if (! isfinite (c) || c <= 0)
        continue;
      endif
      prop = c;
      if (isfield (rxn(j), "reactants"))
        for k = 1:numel (rxn(j).reactants)
          i = find (strcmp (species, rxn(j).reactants{k}), 1);
          if (! isempty (i))
            prop = prop * x(i);
          endif
        endfor
      endif
      a(j) = prop;
    endfor

    a0 = sum (a);
    if (a0 <= 0)
      break;
    endif

    u = 1 - rand ();
    if (u <= 0)
      u = eps;
    endif
    dt = -log (u) / a0;
    t_next = t + dt;

    if (t_next > t_end)
      % El proximo evento cae fuera de la ventana: se registra el estado
      % constante hasta t_end y se termina.
      n_rec = n_rec + 1;
      if (n_rec + 1 > cap)
        cap = cap * 2;
        traj_t(cap) = 0;
        traj_x(:, cap) = 0;
      endif
      traj_t(n_rec) = t_end;
      traj_x(:, n_rec) = x;
      t = t_end;
      break;
    endif

    % Muestreo del evento:walker sobre la acumulada.
    r = rand () * a0;
    cum = cumsum (a);
    j_ev = find (cum >= r, 1);
    if (isempty (j_ev))
      j_ev = n_rxn;
    endif

    x = x + dS(j_ev, :);
    x(x < 0) = 0;
    t = t_next;
    n_events = n_events + 1;

    if (mod (n_events, cfg.record_every) == 0 || n_events == 1)
      n_rec = n_rec + 1;
      if (n_rec + 1 > cap)
        cap = cap * 2;
        traj_t(cap) = 0;
        traj_x(:, cap) = 0;
      endif
      traj_t(n_rec) = t;
      traj_x(:, n_rec) = x;
    endif
  endwhile

  if (traj_t(n_rec) < t_end)
    n_rec = n_rec + 1;
    if (n_rec + 1 > cap)
      cap = cap * 2;
      traj_t(cap) = 0;
      traj_x(:, cap) = 0;
    endif
    traj_t(n_rec) = t_end;
    traj_x(:, n_rec) = x;
  endif

  % x se devuelve como celda de filas (una por especie): jsonencode
  % aplana las matrices 1xN, y con una celda la forma [especie][tiempo]
  % sobrevive al viaje a JSON.
  x_rows = cell (1, n_sp);
  for i = 1:n_sp
    x_rows{i} = traj_x(i, 1:n_rec);
  endfor

  r = struct ("t", traj_t(1:n_rec), "x", {x_rows}, ...
              "species", {species}, "n_events", n_events, ...
              "seed", cfg.seed);
endfunction

function r = birth_death_stationary (birth_rate, death_rate)
% BIRTH_DEATH_STATIONARY  Distribucion estacionaria analitica de un proceso
%   de nacimiento-muerte: la probabilidad de tener n individuos es
%   Poisson(lambda) con lambda = birth_rate / death_rate.
%
%   r = birth_death_stationary (birth_rate, death_rate)
%
%   Devuelve un struct con lambda y p (vector de probabilidades para
%   n = 0, 1, 2, ...).

  lambda = birth_rate / death_rate;
  p = zeros (1, 100);
  p(1) = exp (-lambda);
  for n = 1:numel (p) - 1
    p(n + 1) = p(n) * lambda / n;
  endfor
  r = struct ("lambda", lambda, "p", p);
endfunction

function r = birth_death_replicas (birth_rate, death_rate, t_max, n_replicas, base_seed)
% BIRTH_DEATH_REPLICAS  Corre N trayectorias independientes de un proceso de
%   nacimiento-muerte dentro de UNA sola sesion de Octave.
%
%   r = birth_death_replicas (birth_rate, death_rate, t_max, n_replicas, base_seed)
%
%   Cada replica usa la semilla base_seed + i, de modo que el conjunto es
%   reproducible.  Devuelve un struct con
%     finals    : vector con el estado final de cada replica
%     means     : vector con la media temporal de cada replica
%     n_events  : vector con el numero de eventos de cada replica

  finals = zeros (1, n_replicas);
  means = zeros (1, n_replicas);
  n_events = zeros (1, n_replicas);

  cfg = struct ("species", {"X"}, ...
                "reactions", {{struct("reactants", {{}}, "products", {{"X"}}, ...
                                       "rate", birth_rate), ...
                              struct("reactants", {{"X"}}, "products", {{}}, ...
                                     "rate", death_rate)}}, ...
                "x0", [0], "t_max", t_max, "record_every", 1000000);

  for i = 1:n_replicas
    cfg.seed = base_seed + i - 1;
    sim = gillespie_ssa (cfg);
    finals(i) = sim.x{1}(end);
    means(i) = mean (sim.x{1});
    n_events(i) = sim.n_events;
  endfor

  r = struct ("finals", finals, "means", means, "n_events", n_events, ...
              "n_replicas", n_replicas, "base_seed", base_seed);
endfunction
