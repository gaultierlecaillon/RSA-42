# RSA-42 work plan: yield-grounded polynomial selection

Status: the single working document. It merges `doc/discovery-plan.md` (phases, evaluator, loop) and `doc/ingredients-deep-dive.md` (research axes) into one ordered plan, revised against `doc/literature-review.md`. Both older files are kept for history and are superseded by this one. Bracketed numbers such as [1] refer to the source table in `doc/literature-review.md`.

Hardware: AMD Ryzen 7 9800X3D (8 cores / 16 threads), 32 GB RAM, RTX 5070 Ti. CADO-NFS is CPU only; the GPU matters only for the deferred GPU track (Axis 6) and for hosting a local proposer model.

Starting point: the harness in `src/rsa42/` reproduces CADO-NFS polynomial selection bit for bit at c60/c70/c90 (`doc/baseline.md`) and exposes a `Strategy` interface (`src/rsa42/strategies/base.py`). The shortlist experiment in `doc/baseline.md` showed that stage-1 `exp_E` is a weak predictor of post-ropt Murphy's E and that CADO's default `nrkeep` cut the true optimum at c70. That result is the seed for everything below.

---

## Part A. What we are doing and why

### A.1 Background in one page

**What NFS does.** To factor N, the Number Field Sieve looks for integer pairs (a, b) such that two related values F(a, b) and G(a, b) both factor into small primes. Such pairs are relations. Enough relations plus linear algebra factor N. Collecting relations is sieving, and it is 80 to 90 % of the compute.

**What the polynomial does.** F and G come from a polynomial pair, one of degree 4 to 6 (f) and one linear (g), sharing a root modulo N. Different pairs give values of different size and arithmetic structure. Smaller values and more structure mean more relations per second. Choosing the pair is polynomial selection. It runs once, gets a few percent of the budget, and a 5 % better polynomial saves about 5 % of sieving. For RSA-240 that was 76 of about 1000 core-years spent on selection, and a good polynomial sieves 2 to 3 times faster than an average one [1, §3.1], [8].

**How CADO-NFS selects today.**

1. Stage 1 (`polyselect`) walks leading coefficients with Kleinjung's algorithm [5] and emits thousands of size-optimised candidates, each scored by `exp_E`.
2. The best `nrkeep` candidates by `exp_E` go to root optimisation (`polyselect_ropt`), a two-stage root sieve [2] that rotates each one to gain roots modulo small primes (alpha) without losing size.
3. Every polished polynomial is scored by Murphy's E, a 1999 model [6] that integrates a smoothness probability over a sieving region. Highest E wins.

**What the literature already established.** Record teams run a three-tier pipeline: coarse estimators, then Murphy's E and the corrected E' of [3], then sample sieving of a few dozen finalists with `las -random-sample` [1, §3]. E misranks: on DLP-240 the top pair by E found 10 % fewer relations than the sample-sieved winner [1, §3.1]. Among the best handful, yields were "almost identical" [1, §3.1]. Ropt's sublattice method has documented blind spots and tunes its own parameters by a short test sieve [2, §5.3, Remark 5.1]. The c100 to c140 parameter files are community contributions with no stated tuning protocol [9]. No published work applies learning or a GPU to CADO polynomial selection [12]; msieve's GPU stage 1 exists but idles below about c140 and is not bit-exact with CADO [8].

**What is genuinely open.** Nobody has measured (a) how E and E' rank the candidates *below* the shortlist cut, where `nrkeep` operates; (b) how much post-ropt quality is ropt's own search luck; (c) whether stage-1 windows are predictable beyond what `incr` already forces; (d) polynomial and sieve settings chosen jointly. And no public dataset keeps the discarded candidates. That is the gap this plan fills.

### A.2 The claim, in one sentence

Relations per core-second at equal selection budget on stated hardware against the stock CADO parameter files for that size, on a public suite of numbers. Write it down once and never move it.

### A.3 Principles

1. **Fitness is measured yield.** Score = relations per CPU second on a fixed special-q sample of the real q range, divided by the same for CADO's default polynomial on that number. Murphy's E and E' are diagnostics. Short-interval sieving is the orthodox ground truth [2, §2.1], [13], [1, §3].
2. **Budgets are CPU seconds.** Each number has a budget equal to what CADO's default polyselect spends. Everything a strategy does counts. Overruns are invalid.
3. **Cache everything deterministic.** Stage 1, ropt and trial sieving are deterministic given their inputs. Key by content hash, never recompute. This turns tens of evaluations a day into thousands.
4. **Strategies are programs.** The agent edits Python implementing the `Strategy` interface. Anything expressible there is fair game.
5. **Paired, gated, replicated.** Promotion needs a paired win across all train numbers, then reproduction on holdout numbers never shown to the proposer.
6. **Negative results are data.** Every proposal, hypothesis and outcome is stored and shown back.
7. **Measure before building.** Every axis has a cheap gate experiment. No agent time is spent on an axis whose gate failed.

### A.4 What changed from the earlier plans

| Earlier assumption | Finding | Consequence |
|---|---|---|
| Work at 180 to 220 digits | Hundreds of core-hours per run | Work at c100 to c120, validate at c140 |
| Build a trial-sieve tool | `las -random-sample` exists and is what record teams use [1, §3] | Wrap it, do not write one |
| Calibrating Murphy's E is a novelty | E' exists [3] and was used for RSA-240 | Axis 3 is a measured comparison of E, E', fitted E |
| Ranking gains come from choosing among finalists | The top is flat [1, §3.1] | Gains come from *not cutting* the winner; score by fraction of exhaustive optimum captured |
| Stage-1 rankers have no ceiling | Ropt has search luck [2, §5.3] | Axis 1 measures the ceiling first |
| Coefficient design is new | `incr` and 110880 forcing are standard [1, §3.1], [9] | Axis 2 reduced to a learned window policy behind a predictability gate |
| GPU stage 1 raises the working size | Card idles below c140, not bit-exact [8] | Axis 6 deferred to the validation size |
| Agents apply free-form polynomial transforms | Ropt already covers rotation with a purpose-built sieve [2] | Custom transforms are the last expansion; ropt's own parameters replace them |
| Four LLM roles | Bottleneck is compute and noise | One proposer, one deterministic evaluator, one archive |

---

## Part B. The six research axes

Each axis is a hypothesis with a gate, an expected gain, an approach whose steps become tasks in Part C, and a kill criterion. Ordered by execution, not by ambition. Mapping to the old deep-dive numbering: Axis 1 = Ingredient 6, Axis 2 = Ingredient 4, Axis 3 = Ingredient 1, Axis 4 = Ingredient 5, Axis 5 = Ingredient 2, Axis 6 = Ingredient 3.

### Axis 1. Ropt variance and ropt's own search space

**Plain language.** Root optimisation does not try every rotation. It picks a few tiny primes, chooses the best rotation residues modulo those primes, and searches only the sublattice that agrees with that choice [2, §5]. The authors say it can discard polynomials that would have been excellent because one chosen prime scored badly [2, §5.3], and that its parameters are tuned by a short test sieve [2, Remark 5.1]. So part of a candidate's post-ropt quality is luck inside ropt, not a property of the candidate. Nobody has measured how much.

**Why first.** The measurement sets the ceiling for any stage-1 ranker (Axis 4) and decides whether budget should go to more stage-1 candidates or to repeated ropt. It needs only the installed binaries and the existing c90 nrkeep-zero candidates.

**Hypothesis.** Post-ropt E for a fixed input varies materially across `ropteffort` and sublattice parameters, and repeated ropt with varied parameters on fewer candidates beats one default run on more candidates at equal core-seconds.

**Gate experiment (task P0-4).** Top 100 c90 candidates by `exp_E`, ropt at `ropteffort` 0.2, 1, 5 and, if exposable, three sublattice parameter sets. Report per-candidate spread, between-run rank correlation, and how many of the top 10 by best-of-runs are in any single run's top 10.

**Expected benefit.** Unknown; the number is the deliverable. If spread is large: 2 to 6 % E from repeated ropt on the shortlist. If small: a high ceiling for Axis 4, which is good news there.

**Risks.** Parameters may not be command-line settable; check `ropt_param.cpp`, and a small exposing patch is acceptable and worth offering upstream. Wider rotation bounds can degrade lognorm silently; record it.

**Kill.** Spread under 1 % for a fixed input. Then ropt is effectively deterministic in quality and this axis closes as a clean negative.

### Axis 2. Stage-1 window policy

**Plain language.** Stage 1 gives every leading coefficient the same effort. Coefficients with many small prime factors are structurally better, which CADO already exploits with `incr = 60` and the record team with a forced factor of 110880 [1, §3.1], [9]. What nobody has done is learn from data whether the *remaining* per-window variance is predictable. If it is, dead windows can be skipped.

**Hypothesis.** Expected best-candidate quality per window is predictable from coefficient magnitude, factorisation and hit count beyond the size effect.

**Gate experiment (task P0-5).** On existing c90 nrkeep-zero data, regress best `exp_E` and best post-ropt E per window on log magnitude, distinct small prime factors, multiplicities of 2, 3, 5, 7, 11, 13, and hit count. One afternoon.

**Expected benefit.** 1.3x to 2x effective stage 1 if predictable, 1 to 3 % final E at equal budget. The likely concrete output is a data-backed `incr` and `P` table per size.

**Counterevidence.** With `incr` forcing a smooth factor, windows are structurally similar; the c70 per-window spread in `doc/baseline.md` may be dominated by the random prime pairs of g, which a window policy cannot see.

**Kill.** R-squared under 0.05 at c90 and c110. Then `incr = 60` is right and Axis 2 is dropped.

### Axis 3. Yield ground truth and objective calibration

**Plain language.** Murphy's E has three parameters describing the sieve (area, Bf, Bg) and ignores special-q, cofactorisation rules, and how yield decays along q. E' [3] corrects some of this. With measured yields for hundreds of polynomials you can compare E, E' and a fitted variant, and find out where the ranking actually breaks.

**Prior art.** E' exists and was used for RSA-240 [1, §3.1]; the only published misranking figure is 10 % on one pick [1, §3.1]; the top is flat [1, §3.1]; the E flags reach ropt's final scoring only, not its search [2]. So the claim is a measurement on a public suite, below the top handful, which nobody has published.

**Hypothesis.** Yield ranking is improved over stock E by E', by fitted (area, Bf, Bg), and by a small learned correction, with the gain concentrated just below the shortlist cut.

**Gate experiment (task P1-3).** Correlation study: top 30 by E plus 30 random candidates per number, sieved; Spearman of E, E', `exp_E` against yield, reported separately for the top 10 and ranks 10 to 60.

**Expected benefit.** 1 to 3 % if E already ranks well; 3 to 8 % if Spearman is 0.6 to 0.9, mostly from not cutting the true winner; if below 0.6, this becomes the main result.

**Kill.** E ranks with Spearman above 0.95 at top and below, E' does no better, fitted parameters match defaults. Report it; the measurement is still the first public one at these sizes.

### Axis 4. Interpretable ranker and shortlist rule

**Plain language.** An optimiser tunes numbers. A language model can read a table of ten thousand candidates with features and outcomes and write "candidates with poor projective alpha and skew above X never recover after ropt" as a short testable program. Scored by a deterministic evaluator on cached ground truth and fed back, the loop finds rules humans missed, as FunSearch did. Rules that survive holdout are readable and publishable.

**Prior art.** Practitioners already sort size-optimised results and polish only the top few hundred [8]. Alpha's effect is rigorously established [7]; a rule that contradicts alpha is a bug until proven otherwise. No learned ranker is published [12]. The ceiling comes from Axis 1.

**Hypothesis.** Short ranking programs over the full stage-1 feature vector capture a materially larger fraction of the exhaustive optimum than `exp_E` ordering at equal shortlist size, and transfer to holdout and one size up.

**Expected benefit.** Fraction of optimum captured at one tenth of CADO's shortlist from roughly 70 to 80 % to above 90 %, capped by the Axis 1 ceiling; 3x to 10x less ropt at equal quality; 2 to 5 % final E when the freed budget goes to stage 1.

**Kill.** No rule beats `exp_E` on holdout by more than a few points at any shortlist size, and symbolic regression (PySR) finds nothing either. Then stage-1 features do not carry the information.

### Axis 5. Joint pair selection: polynomial and sieve settings together

**Plain language.** The sieve has knobs (`lim`, `lpb`, `mfb`, `lambda`, `I`, `sqside`, `qmin`). CADO fixes them per size and picks the polynomial that wins under them. Record teams tune them rigorously, but after the polynomial is fixed [1, §4.3]. A polynomial with unusual side balance may lose under defaults and win under settings that suit it.

**Prior art.** Sample sieving with on-the-fly duplicate removal and a matrix-size simulator exist [1, §4.3, §8]; check `gitlab.inria.fr/cado-nfs/records` before building a sweep. The mid-size defaults are weakly tuned [9]. A purist will call most of this a parameter result [1]; split the two gains in every table.

**Hypothesis.** Parameter tuning alone improves on the stock files by a double-digit percentage of sieving time at these sizes on this CPU; joint choice adds a further few percent.

**Expected benefit.** 10 to 25 % from settings, 2 to 6 % from the joint part; in roughly one number in three a different finalist wins under tuned settings.

**Two versions.** Rate-only (fix `lpb`, `mfb`; vary `lim`, `I`, `sqside`, `lambda`; objective relations per core-second) is clean. Full cost model (also move `lpb`, `mfb`; objective relations needed under CADO's formula divided by rate, plus duplicate and linear algebra terms) has more upside and more ways to be unfair.

**Kill.** Parameters-only gains under 3 %. That would mean the files [9] are near-optimal for this CPU, which is itself worth reporting.

### Axis 6. GPU stage 1 (deferred engineering track)

**Plain language.** Stage 1 is embarrassingly parallel and msieve has run it on CUDA since about 2011 at 50 to 100 times its CPU throughput [8]. But the card idles below about 140 digits and the GPU path does not find the same polynomials as the CPU path [8]. At the working size it buys nothing; at the validation size and above it moves the operating point up 20 digits.

**Scope.** Separate candidate pool with its own reference run, provenance tagged, wall-clock plus power accounting. Starts only when validation at c140 or above is scheduled.

**Kill.** msieve cannot be built for Blackwell (sm_120, CUDA 12.8+) in reasonable time and a CADO port is judged too expensive. Then the validation size stays at c140.

### How the axes compose

```
window policy (2)       ──>  cheaper stage 1
                                 │
ranker (4)              ──>  small, high-quality shortlist  ──>  ropt budget freed
                                 │
ropt search space (1)   ──>  freed budget spent on repeated ropt with varied M
                                 │
calibrated objective (3)──>  E vs E' vs fitted; final choice aims at real yield
                                 │
joint pair selection (5)──>  polynomial and sieve settings chosen together
                                 ▼
                       measured relations per core-second
GPU stage 1 (6)         ──>  bigger pool, validation size only
```

Gains do not add. Optimistic compound outcome: 15 to 30 % of sieving time against the stock files on this hardware, most of it attributed to settings [1]. Pessimistic outcome: clean negative results and a public dataset.

---

## Part C. Phases and ordered tasks

Task IDs are `P<phase>-<n>`. Each task lists its deliverable and, where it is a gate, the decision it drives. Tasks within a phase are in execution order; tasks marked "parallel" can overlap.

### Phase 0. Calibrate and gate on existing data (week 1)

Goal: know what an experiment costs on this machine, and settle the two gates that need no new tooling.

| ID | Task | Deliverable | Gate or decision |
|---|---|---|---|
| P0-1 | Add per-subprocess CPU accounting to the harness (`resource.getrusage` on the child, or parse CADO's `Total time` lines); store core-seconds with every run | Column in SQLite, shown in `rsa42` output | Prerequisite for every budget |
| P0-2 | Generate 3 seeded semiprimes each at c90, c100, c110, c120, c130, c140; commit seeds and numbers | `suites/calibration.json` | |
| P0-3 | Run CADO's default polyselect on each through the harness, once at 8 threads and once at 16; record stage-1 core-s, ropt core-s, wall, candidate count, best E | Cost table below, filled | **Working size** = largest with a default run under about 15 min wall (expected c100 or c110). **Holdout size** = working + 10. **Validation size** = c140, or c130 if c140 costs more than a few hours |
| P0-4 | **Axis 1 gate.** Ropt variance study on the c90 nrkeep-zero top 100 (`ropteffort` 0.2, 1, 5; alternative sublattice sets if `polyselect_ropt` exposes them, else note what `ropt_param.cpp` would need) | Per-candidate spread, between-run rank correlation, top-10 overlap, one plot | Spread comparable to between-candidate spread: Axis 1 island moves to the front of Phase 4 and Axis 4's target becomes best-of-k. Spread under 1 %: Axis 1 closes |
| P0-5 | **Axis 2 gate.** Per-window predictability regression on the c90 nrkeep-zero data | R-squared table, one plot | R-squared under 0.05: drop Axis 2. Otherwise it becomes a Phase 4 island |
| P0-6 | Confirm on the installed build: `las` random-sample flags, duplicate removal option, `makefb` flags, whether `score` exposes E', which ropt parameters are settable | Short notes file | Feeds P1-1 and P0-4 |

Cost table to fill (P0-3):

| Size | Stage-1 core-s | Ropt core-s | Wall (8 cores) | Wall (16 threads) | Stage-1 candidates |
|---|---|---|---|---|---|
| c90 | | | | | |
| c100 | | | | | |
| c110 | | | | | |
| c120 | | | | | |
| c130 | | | | | |
| c140 | | | | | |

Compute reference: 8 cores × 86 400 s = about 690 000 core-seconds per day. A working-size default run at 5 000 core-seconds allows about 130 uncached single-number runs per day, or 16 full-suite evaluations of 8 numbers. Uncached runs are the scarce resource.

### Phase 1. Ground truth (weeks 2 to 3)

Goal: a wired-up yield measurement and the first answer to how E, E' and `exp_E` rank against real yield.

| ID | Task | Deliverable | Gate or decision |
|---|---|---|---|
| P1-1 | Wrap `las -random-sample` [1, §3] as `rsa42 sieve-sample`: per number, take `lim`, `lpb`, `mfb`, `I`/`A`, `sqside`, `qmin`/`qmax` from the stock `params.cNNN`; define a fixed sample of 16 to 32 intervals evenly spaced in log q, each with about 20 to 50 special-q; `makefb` once per polynomial, cached by hash; duplicates removed on the fly if supported [1, §4.3] | Command, stored sample definitions, `sieve_results` rows per interval | |
| P1-2 | Noise check: Y of the CADO default polynomial on two disjoint samples must agree within 1 %; increase interval count until it does | Stability number per size | Sets the sample size used everywhere |
| P1-3 | **Axis 3 gate.** Correlation study on c90 nrkeep-zero and the new c100 numbers: sieve top 30 by E plus 30 random per number; Spearman of E, E', `exp_E` against Y, per number and pooled, separately for top 10 and ranks 10 to 60; winner agreement and yield gap (reference: 10 % on DLP-240 [1, §3.1]) | Report with tables and plots | Spearman above 0.8 and winners agree: E is a valid first-tier filter, sieve finalists only. Weak: the loop must sieve more, and the gap is a result. E' better than E: adopt E' as diagnostic and report the first public validation of [3] |
| P1-4 | Python reimplementation of Murphy's E (Dickman ρ) validated against CADO's `score` tool [10] to several digits; E' once the full text of [3] is read | `rsa42.scoring` module, test against fixtures | Needed for Axis 3 fitting and for scoring in the sandbox |

Yield definitions used from here on:

```
Y(P)    = sum_k rels_k / sum_k cpu_k        relations per core-second over the fixed sample
R(P, N) = Y(P) / Y(P_cado_default(N))       yield ratio; 1.0 is the CADO default
```

Per-interval Y is stored, not only the total, so yield-versus-q curves are available later.

### Phase 2. Candidate universe, evaluator and benchmark protocol (weeks 4 to 6)

Goal: a script can submit a strategy file and get a cached score on 8 numbers in under a minute, and the CADO-baseline strategy scores exactly 1.0 everywhere.

| ID | Task | Deliverable |
|---|---|---|
| P2-1 | Suites at the working size: train 8, holdout 8, validation 4 at the validation size. Seeds and numbers committed | `suites/*.json` |
| P2-2 | Cache build for every train and holdout number: full default stage 1 with every candidate and its full feature vector; ropt on **every** candidate at default effort plus repeated runs on the top 100 (P0-4 protocol); trial-sieve top 50 by post-ropt E plus 50 random; store CADO's default final polynomial and its Y as reference | Warm SQLite cache |
| P2-3 | Cache-through execution: any stage-1 window, ropt job or sieve job already cached is served instantly; misses are computed, charged to the budget, and cached | `rsa42.cache` |
| P2-4 | Extend `Strategy` (sketch below) and implement the CADO baseline as a strategy; it must reproduce the bit-exact baseline of `doc/baseline.md` | Interface, baseline strategy, regression test |
| P2-5 | Evaluator tiers T0 to T3 with CPU-budget enforcement (kill at 1.05 × budget) and sandbox (subprocess, restricted imports, no network, temp dir) | `rsa42 evaluate` |
| P2-6 | Promotion rule and reporting: leaderboard, per-number breakdown, notebook of every proposal | `rsa42 leaderboard`, `rsa42 notebook` |
| P2-7 | Axis 3 fitting on the cache: grid-search (area, Bf, Bg) for mean Spearman against Y; ridge correction over features with leave-one-number-out; optional special-q term in E; rerun ropt with fitted flags on the shortlist and sieve the winners | Fitted parameters per size versus stock, feature weights, paired comparison |

Suggested schema:

```
numbers(id, digits, seed, n, suite, params_json, cado_budget_core_s, cado_default_poly_hash)
stage1_runs(id, number_id, params_hash, params_json, core_s)
candidates(hash, stage1_run_id, features_json, poly_text)
ropt_results(candidate_hash, effort, ropt_params_hash, run_seed, poly_hash, murphy_e, murphy_e_prime, core_s)
polys(hash, poly_text, skew, murphy_e, murphy_e_prime)
sieve_results(poly_hash, number_id, sample_id, interval_idx, q0, q1, rels, rels_unique, sq_count, core_s)
strategies(hash, code, hypothesis, parent_hash, created_at, author)
evaluations(strategy_hash, number_id, tier, yield_ratio, murphy_e, budget_used_core_s, valid, log_path)
```

Strategy interface sketch:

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
        May be called repeatedly. A RoptJob may carry RoptParams
        (sublattice primes and exponents, rotation bounds) once Phase 4
        enables it; see [2, s5]."""

    def transform(self, ctx, poly) -> list[Poly]:
        """Optional custom transforms (Phase 4, last expansion)."""

    def finalize(self, ctx, ropt_results) -> Poly:
        """Pick the winner. May call ctx.trial_sieve(poly) within budget."""
```

`ctx` exposes the number, size parameters, remaining budget, `ctx.stage1(job)`, `ctx.ropt(candidate, effort, params=None)`, `ctx.score(poly)` (E and E'), `ctx.trial_sieve(poly, fraction=1.0)`, and read-only access to prior evaluations of the strategy's ancestors. Every call goes through the cache and charges the budget on a miss. Leave-one-number-out is enforced by `ctx` for any learned component.

Evaluator tiers:

| Tier | What runs | Cost | Purpose |
|---|---|---|---|
| T0 cached | Train suite, cache serves everything, misses computed lazily | Seconds if warm | Screening, thousands per day |
| T1 uncached | Train suite from scratch, cache disabled, OS-clock budget | Full | Confirms T0 matches reality, catches budget cheating |
| T2 holdout | T1 protocol on holdout | Full | Generalisation |
| T3 validation | 5 repeats versus CADO default at the validation size | Hours per run | Final report |

Promotion rule, with n = 8 train numbers and paired ratio r_i = R(S, N_i) / R(I, N_i) against the incumbent I:

- To T2: S wins on at least 7 of 8 numbers (sign test, p about 0.035) **and** geometric mean of r_i above 1.02 **and** a 1000-sample bootstrap 95 % interval of that mean excludes 1.0.
- To incumbent: the same three conditions on holdout.
- Ties within 0.5 % count as losses.

Scoring note: because the top of the candidate distribution is flat [1, §3.1], strategies are also reported as *fraction of the exhaustive optimum captured*, which rewards not cutting the winner rather than choosing among near-equals.

### Phase 3. Evolutionary loop with one proposer (weeks 7 to 8, then continuous)

Goal: first promoted strategy or a documented null result. This phase is Axis 4 in operation.

| ID | Task | Deliverable |
|---|---|---|
| P3-1 | Proposer: an LLM (API or local) given the interface, a CADO primer, a feature glossary, the top 10 strategies with code and scores, the incumbent's per-number breakdown and worst misses, the last 50 notebook entries including failures, and the constraints. Output: one strategy file, a hypothesis paragraph, an expected effect. No tool access | `rsa42 propose` |
| P3-2 | Archive with 3 to 4 islands seeded from CADO default, the ratio-shortlist strategy, `exp_E` / lognorm / alpha orderings, and a random rule; parent selection by T0 score plus a novelty bonus on budget split | `rsa42.archive` |
| P3-3 | Loop driver: propose, static checks, T0, archive, T1 if it beats the incumbent, T2 if T1 does, notify human on promotion | `rsa42 loop` |
| P3-4 | Symbolic regression baseline (PySR) on the same cached data; if the LLM does not beat it, use the cheaper tool and say so | Comparison table |
| P3-5 | Automatic ablation of every promoted rule: remove each term and rescore | Ablation table shipped with each rule |
| P3-6 | Counterfactual report per train number: CADO's pick, the rule's pick, the sieved difference | Report template |

Search space in Phase 3, deliberately restricted to what the cache serves free:

- Ranking rules over the full stage-1 feature vector; target is best-of-runs ropt outcome from P0-4 so the ranker is not penalised for ropt's variance [2, §5.3]. Rule language: pure function from feature table to score, numpy allowed, about 30 lines, few learned weights.
- Shortlist size and adaptive stopping of ropt.
- Ropt effort allocation: uniform, top-heavy, successive halving, bandit.
- Final choice: by E, E', or trial sieving of the top k finalists inside the budget.
- Learned rankers trained on other train numbers only.

Kill criterion: 50 generations without a strategy reaching T2. Stop, and study the E-versus-yield gap on the archive instead.

### Phase 4. Widen the search space (weeks 9 to 12+, one island at a time, after at least one T1 win)

Each expansion adds real compute cost. Order is by gate result and expected value.

| ID | Expansion | Axis | Gate |
|---|---|---|---|
| P4-1 | **Ropt internal parameters**: per-job sublattice primes and exponents (M), rotation bounds (U, V), effort. Repeated ropt with varied M on fewer candidates versus one run on more, at equal budget; sieve both winners | 1 | P0-4 showed spread that matters; parameters exposable or patched (discuss with maintainers first) |
| P4-2 | **Effort split**: strategies may cut stage-1 effort to fund ropt or sieving. The largest untested knob in the stock files [9] | 1, 4 | Always on once P4-1 is |
| P4-3 | **Stage-1 parameters and windows**: P, nq, incr, degree and window choice; charged at full cost on cache miss | 2 | P0-5 showed signal beyond the size effect |
| P4-4 | **Yield in the loop**: up to a set fraction of budget on trial sieving of intermediate candidates | 3 | P1-3 showed E is weak below the top |
| P4-5 | **Sieve parameter tuning, parameters-only**: surrogate-guided search (about 40 trials per number, fixed `lpb` and `mfb`) on CADO's default polynomial; about 16 h wall on 8 cores; output a `params.cNNN` tuned for this CPU | 5 | `records` repository checked for existing tooling |
| P4-6 | **Joint pair selection**: top 10 finalists per number warm-started from tuned settings with a short local search each; then the full cost model with `lpb` and `mfb` free under CADO's relation-target formula; expose as `ctx.tune(poly, budget)` | 5 | P4-5 gain above 3 % |
| P4-7 | **Custom transforms** in Python scored through `ctx.score` | last | Only if P4-1 to P4-6 are exhausted; ropt already covers rotation [2] and the last size-optimisation advance was method-level from the core group [4] |

Each expansion is a new island with its own seeds so the archive stays diverse.

### Phase 5. Validate and publish (2 weeks after the last promotion)

| ID | Task |
|---|---|
| P5-1 | Rerun the final incumbent and every promoted ancestor 5 times at the validation size against CADO default, same budget, fixed seeds |
| P5-2 | Report: yield ratio per number with confidence intervals; E and E' for comparison; budget used; strategy code; a plain-language explanation of which decision produced the gain; one table for polynomial quality at fixed sieve settings and one for total sieving time with tuned settings, with the share of each stated |
| P5-3 | State the baseline's provenance: the c100 to c140 files are community contributions without a published protocol [9]; "beats CADO defaults" means "beats those files on this hardware" |
| P5-4 | Related work: three-tier pipeline and the 10 % misranking [1, §3]; E' [3]; root sieve and its blind spots [2]; size optimisation [4]; Kleinjung's stage 1 [5]; Murphy's thesis [6]; alpha's rigorous basis [7]; practitioner folklore and GPU stage 1 [8]; trial sieving as predictor [13]. Read the full text of [3], the CADO-NFS mailing list archive, and `cado-nfs/records` before any novelty claim |
| P5-5 | Release: repo, SQLite database, suite definitions, notebook of all proposals including failures, one-command reproduction script; the field guide of surviving rules with ablations; the ropt variance number; replacement polyselect blocks for c100 to c140 with a stated protocol, offered upstream as small pull requests |
| P5-6 | Send to the CADO-NFS mailing list first, arXiv note second, blog post last. Frame as a measurement campaign; agents are the method section |

### Phase 6. GPU track (Axis 6, after Phase 5 or when validation moves above c140)

| ID | Task |
|---|---|
| P6-1 | Build msieve with CUDA for sm_120; run `-np1 -nps` on a c140 number; time against CADO stage 1 on 8 cores |
| P6-2 | Converter from msieve `.ms` hits to CADO input; verify CADO's size optimiser (`sopt`, see [4]) accepts external hits; push through `polyselect_ropt`; compare best E at equal wall time |
| P6-3 | Register as a `Stage1Job` backend with provenance tag and its own reference run in the cache; wall-clock plus power accounting |
| P6-4 | Optional: batch E and alpha scoring on the GPU for millions of raw candidates |

---

## Part D. Schedule and dependencies

| Week | Phase | Tasks | Milestone |
|---|---|---|---|
| 1 | 0 | P0-1 to P0-6 | Cost table, sizes chosen, Axis 1 and Axis 2 gates decided |
| 2 to 3 | 1 | P1-1 to P1-4 | Yield tool wired, noise bound known, E vs E' vs yield report |
| 4 to 6 | 2 | P2-1 to P2-7 | Warm cache, evaluator, baseline strategy scores 1.0, Axis 3 fit |
| 7 to 8 | 3 | P3-1 to P3-6 | Loop running, first T1 win or null result |
| 9 to 12+ | 4 | P4-1 onward in gate order | Second-generation strategies, tuned parameter files |
| after | 5 | P5-1 to P5-6 | Validation at c140, release, mailing list post |
| after | 6 | P6-1 to P6-4 | GPU pool at the validation size |

About three months to the first credible, replicated result.

Hard dependencies:

- P0-1 before any budget. P0-3 before suites (P2-1). P0-6 before P1-1 and P4-1.
- P1-1 and P1-2 before any sieved score (P1-3, P2-2, P2-7).
- P2-2 to P2-6 before P3-1. P2-4's baseline regression test is a permanent CI gate.
- P0-4 decides P4-1's position; P0-5 decides whether P4-3 exists; P1-3 decides P4-4; P4-5 decides P4-6.
- Nothing in Phase 6 blocks anything else.

Parallelisable: P0-4, P0-5 and P0-6 with P0-3; P1-4 with P1-1; P2-7 with P3-1; P4-5 with any Phase 4 island; all of Phase 6.

---

## Part E. Risks

| Risk | Mitigation |
|---|---|
| Murphy's E and yield disagree strongly | P1-3 detects it early; the loop sieves more and the gap is reported on its own |
| The top is flat, so no rule shows a gain among finalists | Expected from [1, §3.1]; measure below the top; score by fraction of exhaustive optimum captured |
| Ropt variance caps every stage-1 ranker | P0-4 measures it first; if large, budget moves to repeated ropt and P4-1 |
| Prior art already covers a claim | E' [3], sample sieving [1], coefficient design [1, 9], GPU stage 1 [8] are cited and positioned; claims are measurements on a public suite |
| Trial-sieve noise | P1-2 grows the sample until the CADO polynomial's Y is stable to 1 % across disjoint samples |
| Proposer overfits train numbers | Holdout never shown; strict promotion rule; leave-one-number-out in `ctx`; length cap on rules |
| Budget gaming | T1 reruns with cache disabled; T0/T1 mismatch invalidates the strategy |
| Search collapses onto one trick | Islands, novelty bonus, separate seeds per island, periodic reseeding |
| Working size does not transfer to c140 | Validation phase exists for this; holdout is 10 digits above train |
| Ropt parameters not exposable | Small C patch, discussed with maintainers, offered upstream |
| Nothing beats CADO | Kill at 50 generations; dataset, correlation study and variance number remain the outputs |

---

## Part F. Expected outcomes, ranked by likelihood

1. A public dataset of stage-1 features, repeated ropt outcomes and measured yields per special-q interval at c100 to c140. Nothing like it is public; record papers report only finalists [1].
2. Hard numbers on how E and E' [3] rank against yield below the top handful where [1] stops.
3. The ropt variance number [2, §5.3] and the budget rule that follows from it.
4. A shortlist and ropt-allocation rule beating the stock files [9] by 2 to 5 % measured yield at equal budget, replicated on holdout. Bounded by the flat top [1, §3.1].
5. Per-machine tuned sieve parameters worth 10 to 20 % of sieving time, and replacement polyselect blocks for c100 to c140 with a stated protocol, offered upstream.
6. A genuinely new selection method. Possible, not the bar [2, 4].

---

## Part G. Decisions to make before starting

- **The claim.** Relations per core-second at equal selection budget on stated hardware against the stock files. Fixed now.
- **Proposer model.** API or local on the 5070 Ti. Local removes cost pressure on thousands of T0 proposals; API gives a stronger model. Decide before P3-1.
- **GPU accounting.** Wall-clock plus a stated power figure. Decide before P6-1 produces numbers.
- **Upstream contact.** When to post the existing `doc/baseline.md` shortlist finding to the CADO-NFS mailing list. Recommended: after P1-3, with the correlation numbers attached, so the first contact carries a measurement.
- **Where results go.** Mailing list, then arXiv note, then blog post.
