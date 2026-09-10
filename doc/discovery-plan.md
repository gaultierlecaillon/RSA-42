# Discovery plan: agents that improve real sieving yield

Status: proposal, replaces `pivot.md`.
Target hardware: AMD Ryzen 7 9800X3D (8 cores / 16 threads), 32 GB RAM, RTX 5070 Ti (only useful for hosting a local proposer model; CADO-NFS is CPU only).
Starting point: the harness in `src/rsa42/` reproduces CADO-NFS polynomial selection exactly at c60/c70/c90 and already exposes a `Strategy` interface (`src/rsa42/strategies/base.py`). The shortlist experiment in `doc/baseline.md` showed that stage-1 `exp_E` is a weak predictor of post-ropt Murphy's E and that CADO's default `nrkeep` leaves real quality on the table. That result is the seed for everything below.

---

## 0. Why the previous plan would not have worked

| Problem in `pivot.md` | Consequence | Fix in this plan |
|---|---|---|
| Test suite at 180 to 220 digits | One default polyselect run costs hundreds of core-hours; a discovery loop needs hundreds of runs per idea | Work at c100 to c120, validate at c140 |
| Objective is Murphy's E | Murphy's E is a model prediction; optimising it is optimising a proxy | Measure relations per CPU second with `las` on a fixed special-q sample |
| Every evaluation is a full run | Tens of evaluations per day at best | Cache stage-1 candidates, ropt results and sieve results; most strategies then evaluate in seconds |
| Strategy is a parameter vector | Search space cannot contain a new method | Strategy is a program that controls windows, stopping, ranking, ropt allocation, transforms and final choice |
| Four LLM roles | Overhead without benefit; the bottleneck is compute and noise, not ideas | One proposer, one deterministic evaluator, one archive |
| No holdout | Agents overfit to the training numbers | Disjoint train / holdout / validation suites, holdout never shown to the proposer |

---

## 1. Principles

1. **Fitness is measured yield.** The score of a polynomial is relations per CPU second on a fixed special-q sample of the real q range, divided by the same quantity for CADO's default polynomial on the same number. Murphy's E is stored as a diagnostic only.
2. **Budgets are CPU seconds.** For each number, measure once how many core-seconds CADO's default polyselect (stage 1 + ropt) spends. Every strategy gets exactly that budget. Everything it does counts: stage 1, ropt, custom transforms, trial sieving. Overruns are invalid.
3. **Cache everything deterministic.** Stage 1 is deterministic given its parameters. Ropt is deterministic given candidate and effort. Trial sieving is deterministic given polynomial and sample. Key all three by content hash and never recompute.
4. **Strategies are programs.** The agent edits Python that implements the `Strategy` interface. Anything expressible in that interface is fair game.
5. **Paired, gated, replicated.** A strategy is promoted only if it beats the incumbent on paired comparisons across all training numbers, then reproduces on holdout numbers it has never seen.
6. **Negative results are data.** Every proposal, its hypothesis and its outcome are stored and shown back to the proposer.

---

## 2. Phase 0: Calibrate (about 1 week)

Goal: know what one experiment costs on this machine before designing the loop around it.

Tasks:

- Add per-subprocess CPU accounting to the harness (user+sys seconds from `resource.getrusage` on the child, or parse CADO's own `Total time` lines). Store it with every run.
- Generate 3 seeded semiprimes each at c90, c100, c110, c120, c130, c140 (two random primes of equal size, seed recorded).
- Run CADO's default polyselect on each with the harness. Record wall time, core-seconds for stage 1, core-seconds for ropt, number of stage-1 candidates, final Murphy's E.
- Run each size once with 8 threads and once with 16 to see whether SMT helps polyselect on this CPU.
- Fill in the table below.

| Size | Stage-1 core-s | Ropt core-s | Wall time (8 cores) | Stage-1 candidates |
|---|---|---|---|---|
| c90 | | | | |
| c100 | | | | |
| c110 | | | | |
| c120 | | | | |
| c130 | | | | |
| c140 | | | | |

Decision at the end of Phase 0:

- **Working size** = largest size where a full default run takes under roughly 15 minutes of wall time. Expected: c100 or c110.
- **Holdout size** = working size + 10 digits.
- **Validation size** = c140 (or c130 if c140 costs more than a few hours per run).

Compute budget reference: 8 cores × 86 400 s = about 690 000 core-seconds per day. If a working-size default run costs 5 000 core-seconds, that is about 130 uncached single-number runs per day, or about 16 uncached full-suite evaluations of 8 numbers. Uncached runs are the scarce resource; the cached tier in Phase 2 is what makes the loop viable.

---

## 3. Phase 1: Ground truth (about 2 weeks)

Goal: a trial-sieve tool, and a first answer to "how well does Murphy's E predict yield?"

### 3.1 Trial-sieve tool

For each number, once:

- Take lim0/lim1, lpb0/lpb1, mfb0/mfb1, I (or A), sqside and qmin/qmax from the stock `params.cNNN` for that size.
- Build the factor base for the sieving side with `makefb` once per polynomial (this is per polynomial, not per number, but cheap; cache it by polynomial hash).
- Define a **fixed special-q sample**: 16 to 32 intervals evenly spaced in log-q between qmin and qmax, each interval wide enough to contain about 20 to 50 special-q. Sample definition is stored per number and never changes.

For each polynomial to score:

```
las -poly P.poly -fb1 P.roots -I <I> -lim0 .. -lim1 .. -lpb0 .. -lpb1 .. -mfb0 .. -mfb1 .. \
    -sqside 1 -q0 <a> -q1 <b> -t <threads> -out rels_<k>.gz
```

for each interval k. Record per interval: number of relations, number of special-q processed, CPU seconds. Check flag names against the installed CADO build.

Yield score:

```
Y(P) = sum_k rels_k / sum_k cpu_k          (relations per core-second over the sample)
R(P, N) = Y(P) / Y(P_cado_default(N))      (yield ratio, 1.0 = CADO default)
```

Notes:

- Duplicates are ignored; at these sizes the duplicate rate differs little between polynomials.
- Relations needed for a size is fixed by lpb, so relation rate is a faithful proxy for sieving time.
- Sampling across the whole q range matters because polynomials differ in how yield decays with q.
- Expected cost at c110: a few minutes per polynomial on 8 cores. Measure it in Phase 0 style before relying on it.

### 3.2 Correlation study

Use the existing nrkeep-0 data (all candidates root-optimised) at c90 and the new c100 numbers:

- Trial-sieve the top 30 by Murphy's E plus 30 random candidates per number.
- Report Spearman correlation between Murphy's E and Y, and between `exp_E` and Y, per number and pooled.
- Report how often the Murphy's E winner is also the yield winner, and the yield gap when it is not.

Outcome decides the loop design:

- Correlation high (Spearman above about 0.8 and the winner usually agrees): Murphy's E is a valid cheap first-tier filter; sieve only finalists.
- Correlation weak: the loop must sieve more candidates, and the gap itself is a publishable result.

---

## 4. Phase 2: Candidate universe, evaluator and benchmark protocol (2 to 3 weeks)

### 4.1 Suites

Three disjoint sets of seeded semiprimes at the working size:

| Suite | Count | Who sees results |
|---|---|---|
| train | 8 | proposer, evaluator |
| holdout | 8 | evaluator only, for promoted strategies |
| validation (larger size) | 4 | final report only |

Seeds and numbers are committed to the repo.

### 4.2 Candidate universe (cache)

For every train and holdout number:

1. Run stage 1 with CADO's default parameters over the full default ad range. Store every candidate with the full feature vector polyselect prints (ad, p, i, lognorm, alpha, alpha_proj, exp_E, skew, coefficient bit sizes, degree) and the raw polynomial.
2. Run ropt on **every** candidate at default effort (the nrkeep-0 protocol from `doc/baseline.md`). Store the result, Murphy's E and CPU seconds, keyed by candidate hash and effort.
3. Trial-sieve the top 50 by post-ropt Murphy's E and 50 random others. Store Y, keyed by polynomial hash and sample id.
4. Also store CADO's default final polynomial and its Y as the reference.

Any later request for a stage-1 window, ropt job or sieve job that is already in the cache is served instantly. Requests that miss are computed, charged to the strategy's budget, and added to the cache.

Suggested SQLite schema:

```
numbers(id, digits, seed, n, suite, params_json, cado_budget_core_s, cado_default_poly_hash)
stage1_runs(id, number_id, params_hash, params_json, core_s)
candidates(hash, stage1_run_id, features_json, poly_text)
ropt_results(candidate_hash, effort, poly_hash, murphy_e, core_s)
polys(hash, poly_text, skew, murphy_e)
sieve_results(poly_hash, number_id, sample_id, rels, sq_count, core_s)
strategies(hash, code, hypothesis, parent_hash, created_at, author)
evaluations(strategy_hash, number_id, tier, yield_ratio, murphy_e, budget_used_core_s, valid, log_path)
```

### 4.3 Strategy interface

Extend `Strategy` in `src/rsa42/strategies/base.py` so a strategy controls the whole pipeline. Sketch:

```python
class Strategy:
    name: str
    hypothesis: str            # one paragraph, stored with every evaluation

    def plan_stage1(self, ctx) -> list[Stage1Job]:
        """Initial ad windows and stage-1 parameters (P, nq, incr, degree)."""

    def on_stage1_result(self, ctx, job, candidates) -> list[Stage1Job]:
        """Called after each window; return more windows or [] to stop."""

    def rank(self, ctx, candidates) -> list[Candidate]:
        """Order candidates for ropt. Full feature vectors are available."""

    def allocate_ropt(self, ctx, ranked) -> list[RoptJob]:
        """Which candidates get ropt, with what effort, in what order.
        May be called repeatedly so a strategy can allocate adaptively."""

    def transform(self, ctx, poly) -> list[Poly]:
        """Optional: extra polynomial transforms before or after ropt (Phase 4)."""

    def finalize(self, ctx, ropt_results) -> Poly:
        """Pick the winner. May call ctx.trial_sieve(poly) within budget."""
```

`ctx` exposes: number, size parameters, remaining budget in core-seconds, `ctx.stage1(job)`, `ctx.ropt(candidate, effort)`, `ctx.score(poly)` (Murphy's E via CADO's scorer), `ctx.trial_sieve(poly, fraction=1.0)` (full sample or a fraction of it), and read-only access to prior evaluations of this strategy's ancestors. Every call goes through the cache and charges the budget on a miss.

The CADO baseline is implemented as a strategy in this interface, and it must reproduce the current bit-exact baseline. That is the regression test for the harness.

### 4.4 Evaluator tiers

| Tier | What runs | Cost | Purpose |
|---|---|---|---|
| T0 cached | Strategy on train suite, cache serves everything; misses are computed lazily | Seconds if no misses | Fast screening; thousands per day |
| T1 uncached | Strategy on train suite from scratch, cache disabled, budget enforced by the OS clock | Full cost | Confirms T0 matches reality; catches budget cheating |
| T2 holdout | T1 protocol on holdout suite | Full cost | Generalisation |
| T3 validation | 5 repeats vs CADO default at the validation size | Hours per run | Final report |

Budget enforcement: cumulative child CPU seconds are polled; a strategy that exceeds 1.05 × budget is killed and its evaluation marked invalid.

### 4.5 Promotion rule

A strategy S challenges the incumbent I. With n = 8 train numbers:

- Compute the paired yield ratio r_i = R(S, N_i) / R(I, N_i).
- Promote to T2 only if S wins on at least 7 of 8 numbers (sign test, p about 0.035) **and** the geometric mean of r_i exceeds 1.02 **and** a 1000-sample bootstrap 95 % confidence interval of the geometric mean excludes 1.0.
- Promote to incumbent only if the same three conditions hold on holdout.

Ties within 0.5 % count as losses. This is deliberately strict; the loop should produce few promotions and no false ones.

### 4.6 Reporting

- Leaderboard: strategies ranked by holdout geometric mean, with train mean, budget used, parent, hypothesis.
- Per-number breakdown for any strategy: where it won, where it lost, which decision differed from the incumbent.
- Notebook: chronological list of every proposal, hypothesis, tier reached, outcome.

Success criterion for Phase 2: a script can submit a strategy file and receive a T0 score for 8 numbers in under a minute when the cache is warm, and the CADO-baseline strategy scores exactly 1.0 everywhere.

---

## 5. Phase 3: Evolutionary loop with one proposer (2 weeks to first loop, then ongoing)

### 5.1 Components

- **Proposer** (LLM, API or local). Input: interface documentation, a short primer on CADO polynomial selection, the top 10 strategies with code and scores, the incumbent's per-number breakdown, the last 50 notebook entries including failures, and the constraints. Output: one strategy file plus a hypothesis paragraph plus an expected effect. No tool access; it only writes code.
- **Evaluator**: the tiered harness from Phase 2. Deterministic, no LLM.
- **Archive**: population of scored strategies. Use a few islands (3 to 4) seeded from different starting points (CADO default, the ratio-shortlist strategy, a random-ranking strategy) with occasional migration so the search does not collapse onto one trick. Selection for parents is by T0 score with a novelty bonus (for example, distance in the space of budget split between stage 1, ropt and sieving).

### 5.2 Loop

```
repeat:
    parent  = sample from archive (score + novelty)
    child   = proposer(parent, top-k, breakdown, notebook)
    check   = static checks (imports, interface, no filesystem or network, no subprocess)
    t0      = evaluate(child, tier=0)
    archive.add(child, t0)
    if beats_incumbent(t0):  t1 = evaluate(child, tier=1)
    if beats_incumbent(t1):  t2 = evaluate(child, tier=2)
    if beats_incumbent(t2):  incumbent = child; notify human
```

Sandbox: strategies run in a subprocess with a restricted import list, no network, a temp working directory, and the CPU budget above.

### 5.3 What the agent can search in Phase 3

Restricted deliberately to what the cache serves for free, so the loop runs thousands of iterations:

- Ranking rules over the full stage-1 feature vector (this is where `doc/baseline.md` already found gains).
- Shortlist size and adaptive stopping of ropt (for example, stop when the best Murphy's E has not improved in k candidates).
- Ropt effort allocation: uniform, top-heavy, successive halving, bandit.
- Final choice: by Murphy's E, or by trial-sieving the top k finalists inside the budget.
- Learned rankers: a strategy may fit a small model (linear, gradient boosting) on cached ropt outcomes from **other** train numbers to rank candidates on the current one. Leave-one-number-out is enforced by `ctx`.

### 5.4 Kill criterion

If 50 generations pass with no strategy reaching T2, stop the loop. Study the gap between Murphy's E and measured yield on the archive instead; that is the more likely place the real signal is hiding.

---

## 6. Phase 4: Widen the search space (after Phase 3 produces at least one T1 win)

Each expansion adds real compute cost, so enable them one at a time:

1. **Stage-1 parameters and windows.** Strategies may change P, nq, incr, degree and the ad windows. Each new parameter set is a cache miss for stage 1 and is charged at full cost. Expect a few uncached windows per evaluation, not a full rerun.
2. **Custom transforms.** Strategies may translate, rotate, or re-skew polynomials themselves (Python with GMP-backed integers) and score them through `ctx.score`. This is the door to new size-optimisation or root-sieve ideas without touching CADO's C code.
3. **Yield in the loop.** Strategies may spend up to a set fraction of budget on trial sieving of intermediate candidates, not just finalists. This lets agents discover selection rules that Murphy's E cannot express.
4. **Effort split.** Strategies may reduce stage-1 effort to fund more ropt or sieving. This is the largest untested knob in CADO's defaults.

Each expansion is a new island with its own seed strategies so the archive stays diverse.

---

## 7. Phase 5: Validate and publish

- Rerun the final incumbent and every promoted ancestor 5 times at the validation size against CADO default, same budget, fixed seeds.
- Report: yield ratio per number with confidence intervals, Murphy's E for comparison, budget used, the strategy code, and a plain-language explanation of which decision produced the gain.
- Release: repo, SQLite database (candidates, ropt results, sieve results), suite definitions, the notebook of all proposals including failures, and a one-command reproduction script.
- Send the write-up to the CADO-NFS mailing list before any wider announcement.

---

## 8. Timeline and effort

| Phase | Duration | Output |
|---|---|---|
| 0 Calibrate | 1 week | Cost table, working/holdout/validation sizes chosen |
| 1 Ground truth | 2 weeks | Trial-sieve tool, Murphy's E vs yield correlation report |
| 2 Universe + evaluator | 2 to 3 weeks | Warm cache, tiered evaluator, promotion rule, leaderboard |
| 3 Loop | 2 weeks to first loop, then continuous | First promoted strategy or a documented null result |
| 4 Widen | 4+ weeks | Expanded islands, second-generation strategies |
| 5 Validate + publish | 2 weeks | Report and reproducibility package |

About three months to the first credible, replicated result.

---

## 9. Risks

| Risk | Mitigation |
|---|---|
| Murphy's E and yield disagree strongly | Phase 1 detects it early; the loop then sieves more and the finding is reported on its own |
| Trial-sieve sample too small, noisy Y | Increase interval count until the Y of the CADO polynomial is stable to 1 % across two disjoint samples |
| Proposer overfits train numbers | Holdout is never shown; strict promotion rule; leave-one-number-out for learned rankers |
| Budget gaming (strategy uses cached results it should not have) | T1 reruns with cache disabled; mismatch between T0 and T1 invalidates the strategy |
| Search collapses onto one trick | Islands, novelty bonus, separate seeds per island |
| Working size too small to transfer to c140 | Validation phase exists precisely to test this; keep holdout 10 digits above train |
| Nothing beats CADO | Kill criterion at 50 generations; the dataset and the correlation study remain valuable outputs |

---

## 10. Expected outcomes, ranked by likelihood

1. A shortlist and ropt-allocation rule that beats CADO defaults by a few percent in measured yield at equal budget, replicated on holdout.
2. A public dataset of stage-1 features, ropt outcomes and measured yields that others can train rankers on.
3. Hard numbers on how well Murphy's E predicts sieving yield in current CADO at c100 to c140.
4. A new effort split between stage 1, ropt and sieving that changes CADO's default parameter files.
5. A genuinely new selection method. Possible, not the bar.
