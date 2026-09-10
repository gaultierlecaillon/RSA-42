# Five ingredients, deep dive

Companion to `doc/discovery-plan.md`. Each section starts with a plain-language explanation for engineers who have never touched the Number Field Sieve (NFS), then goes into mechanism, expected benefit, risks, approach, effort, and things you did not ask for but should know.

Estimates are my judgement, not measurements. Every number below is a hypothesis for Phase 0 and Phase 1 to confirm or kill.

---

## Shared background in one page

**What NFS does.** To factor a big number N, NFS looks for many pairs of integers (a, b) such that two related values, F(a, b) and G(a, b), both factor completely into small primes. Such pairs are called relations. Collect enough relations, do some linear algebra, and N falls apart. Collecting relations is called sieving, and it is 80 to 90 percent of the total compute.

**What the polynomial does.** F and G come from a pair of polynomials, one of degree 5 or 6 (call it f) and one linear (call it g), chosen so they share a root modulo N. Different pairs produce F and G values of different sizes and with different arithmetic structure. Smaller values and more structure mean more relations per second. Picking the pair is polynomial selection. It runs once, before sieving, and typically gets a few percent of the total budget. But a 5 percent better polynomial means 5 percent less sieving, which for a record-size job is many core-years.

**How CADO-NFS picks it today.**

1. Stage 1 walks through candidate leading coefficients and uses Kleinjung's algorithm to find polynomials whose top coefficients are small. Output: thousands of raw candidates.
2. Size optimisation shifts and rotates each candidate to make its values smaller.
3. A shortlist of the best-looking candidates (the `nrkeep` parameter) goes to root optimisation (ropt), which rotates each one to gain arithmetic structure (many roots modulo small primes, measured by a quantity called alpha) without losing size.
4. Every polished polynomial is scored by Murphy's E, a 1999 formula that estimates relation yield by integrating a smoothness probability over a sieving region. The highest E wins.

**The analogy for engineers.** Think of picking a hash function for a job that will run on a cluster for a year. Today the pipeline picks it by a synthetic benchmark (Murphy's E) that was designed for a different sieve implementation decades ago, and never runs the real workload before committing. Trial sieving is running the real workload for a few minutes. Everything below is about using that real signal, and the compute needed to get it, more cleverly than anyone has bothered to.

**What the repo already has.** A harness that reproduces CADO's pipeline exactly, a strategy interface, and one real finding in `doc/baseline.md`: the score used to build the shortlist (exp_E) is a poor predictor of the final score, and CADO's default shortlist size drops good candidates.

---

## Ingredient 1: Calibrate the objective, then let CADO optimise the calibrated objective

### Plain language

Murphy's E has three tuning parameters that are supposed to describe the sieving setup: the size of the region searched and the smoothness bounds on each side. CADO fills them from coarse per-size defaults. If they are wrong, root optimisation is aiming at the wrong target, and so is the final pick. Once you have real yield measurements for a few hundred polynomials, you can fit those three parameters, plus a small correction, so the score tracks reality. Then you rerun root optimisation with the fitted values. You changed what the compiled C optimiser is aiming at without touching C.

### Mechanism

Murphy's E integrates ρ(u_f) × ρ(u_g) around an ellipse, where ρ is the Dickman function (probability that a number is smooth), u_f = (log|F| + alpha_f) / log Bf, and the ellipse has a fixed area and the polynomial's skew. The three knobs are area, Bf and Bg. `polyselect_ropt` takes them as `-area`, `-Bf`, `-Bg`. They influence ropt in two places: ranking of rotation candidates inside ropt's final stage, and the final choice among ropt outputs. The root sieve itself optimises alpha under a size bound and is not affected.

Things Murphy's E ignores that the real sieve cares about:

- Special-q. Lattice sieving divides one side by a prime q on every sieve step. E models no q at all, so its balance between sides is systematically off.
- Cofactorisation bounds and thresholds (mfb, lambda). Relations with two or three large primes on a side are accepted or rejected by rules E does not model.
- The q range. Yield decays with q. Two polynomials can cross over: one better early, one better late. E is a single number.
- Bucket sieving costs. Time per sieve step depends on the polynomial only weakly through the factor base, but not zero.

### Hypothesis

Yield ranking among the top candidates is improved by (a) fitting area, Bf, Bg to maximise rank correlation with measured yield, and (b) a learned multiplicative correction over polynomial features. Rerunning ropt with the fitted objective produces polynomials that sieve faster than those chosen under stock E.

### Expected benefit

| Scenario after Phase 1 correlation study | Likely gain in yield |
|---|---|
| Stock E already ranks the top 30 with Spearman above 0.9 | 1 to 3 percent, mostly from final choice |
| Spearman between 0.6 and 0.9 | 3 to 8 percent |
| Spearman below 0.6 | E is broken for modern sieving and this ingredient becomes the main result |

Confidence that there is at least a measurable effect: moderate to high. The special-q omission alone is a systematic bias.

### Challenges and risks

- Data volume. Fitting three continuous parameters plus a correction needs a few hundred sieved polynomials per size. At a few minutes each that is tens of hours of sieving, which is fine, but it must be spread across numbers or the fit learns one number's quirks.
- Overfitting the correction. Use leave-one-number-out, and cap the correction to a handful of features.
- Ropt only partially honours the objective. If the root sieve's alpha-first logic dominates, calibrated E only changes the final pick. Still a gain, but smaller.
- Size transfer. The fitted parameters will differ per size. Fit at c100, c110, c120 and look for a trend before extrapolating.

### Approach

1. Reimplement Murphy's E in Python (Dickman ρ is a short numerical routine) so you can score thousands of polynomials under thousands of parameter triples in seconds. Validate against CADO's scorer to several digits.
2. From the Phase 1 dataset, for each size, grid-search (area, Bf, Bg) to maximise the mean Spearman correlation with yield across numbers. Report the fitted values against the stock ones.
3. Fit a correction: log(yield) = log(E_fitted) + w · features, features being alpha, projective alpha, lognorm, skew, degree, the ratio of the two sides' typical norms, and number of real roots. Ridge, leave-one-number-out. Report which features carry weight.
4. Rerun ropt on the cached shortlist with the fitted flags. Trial-sieve the new winners. Compare against stock winners, paired per number.
5. Optional: extend E with a special-q term (divide one side's norm by a representative q before applying ρ) and check whether the fit improves. If yes, that is a proper research note.

### Effort and difficulty

Low to medium. Two to three weeks after the trial-sieve tool exists. No C changes. Main cost is sieving time, which the cache absorbs.

### Beyond what you asked

- **Yield-versus-q curves as a first-class object.** Store per-interval yield, not just the total. Some polynomials will be better in the first half of the q range. Choose the polynomial for the q range the job will actually use, and consider switching polynomials mid-job for very large factorisations. Nobody does this.
- **Attribution report.** For every winner, decompose its yield advantage into size, alpha, and unmodelled residual. That turns a number into an explanation and is what specialists will ask for first.
- **A modern E.** If the special-q extension fits better, propose it upstream as an option in CADO's scorer. Small patch, high visibility.

### What kills it

Stock E already ranks top candidates with Spearman above 0.95 at all three sizes and the fitted parameters match the defaults. Then move on and say so.

---

## Ingredient 2: Select the pair, not the polynomial

### Plain language

The sieve has its own knobs: how large the factor bases are on each side, how big a large prime may be, how big the sieve region is, which side carries the special-q. CADO sets them once per digit size and then picks the polynomial that wins under those settings. But the polynomial and the settings interact. A polynomial with unusual balance between its two sides may lose under default settings and win under settings that suit it. Searching both together finds the true optimum. It has never been done systematically because each trial is minutes of real sieving, and humans do not run thousands of those.

### Mechanism

Sieving parameters in CADO: `lim0`, `lim1` (factor base bounds), `lpb0`, `lpb1` (large prime bounds), `mfb0`, `mfb1` (cofactor bounds), `lambda0`, `lambda1` (sieve thresholds), `I` or `A` (region size), `sqside`, `qmin`, `ncurves0`, `ncurves1`. Each changes relation rate. Some also change how many relations are needed: raising `lpb` raises rate but raises the relation target, the duplicate rate, and linear algebra cost. So the fair objective is estimated total sieving time, not raw rate, whenever `lpb` or `mfb` move.

Two versions of the search, in increasing ambition:

- **Rate-only.** Fix `lpb` and `mfb`, which fixes the relation target. Vary `lim0`, `lim1`, `I`, `sqside`, `lambda`. Objective is relations per core-second. Clean and fair.
- **Full cost model.** Also vary `lpb` and `mfb`. Objective is (relations needed under a fixed formula, CADO's own) divided by rate, plus an estimate of duplicate rate from the sample. Linear algebra cost as a penalty term. Messier, more upside.

### Hypothesis

Parameter tuning alone improves on CADO defaults by a double-digit percentage at these sizes. Joint tuning with a shortlist of finalists adds a further few percent because the best polynomial changes once the settings change.

### Expected benefit

| Component | Likely gain in sieving time |
|---|---|
| Parameters only, CADO's default polynomial | 10 to 25 percent, because per-size defaults are coarse and hardware-dependent |
| Additional gain from choosing the polynomial jointly | 2 to 6 percent |
| Ranking changes among finalists | In roughly one number in three, a different finalist wins under tuned settings |

Confidence: high for the first row, moderate for the second. This is the largest lever in the whole plan, and it is also the one a purist will call a parameter result rather than a polynomial result. It still saves the same core-years.

### Challenges and risks

- Combinatorial space. Five to ten parameters times ten finalists times eight numbers times minutes per trial. Needs a surrogate model and successive halving, not a grid.
- Noise. Small sample sieves are noisy at the 1 to 2 percent level. Fix the special-q sample and reuse it, so comparisons are paired.
- Fairness. Comparing tuned settings to CADO defaults must use CADO's relation-target formula and the same duplicate treatment. Publish the formula.
- Size transfer. Optimal `lim` and `I` at c100 say little about c180. Present per-size results, and look for structure (for example, how `lim1` scales with the polynomial's side balance) rather than raw values.
- RAM. Larger `I` and `lim` grow the factor base and bucket memory. 32 GB is ample through c140 but record the footprint.

### Approach

1. Parameters-only first. On CADO's default polynomial for each train number, run a surrogate-guided search (random forest or Gaussian process over the parameter vector) for relations per core-second at fixed `lpb` and `mfb`. Budget about 40 trials per number. Report the gain over defaults. This alone is a publishable table.
2. Joint. Take the top 10 finalists per number from the cache. Warm-start each from the tuned settings, allow a short local search per finalist. Record which finalist wins and by how much.
3. Full cost model. Allow `lpb` and `mfb` to move under CADO's relation-target formula. Compare against the rate-only optimum.
4. Feed the result into the strategy interface as `ctx.tune(poly, budget)` so evolved strategies can call it inside their budget.

### Effort and difficulty

Medium. Three to five weeks. No C changes. Compute is the main cost: roughly 8 numbers times 40 trials times 3 minutes for step 1, about 16 hours of wall time on 8 cores, then similar for step 2.

### Beyond what you asked

- **Auto-generated parameter files.** The output of step 1 is a `params.cNNN` tuned for this CPU. CADO's defaults were tuned on other hardware years ago. A script that regenerates them for any machine in a few hours is something every CADO user would want.
- **Side balance as a polynomial feature.** The ratio of typical norms between f and g predicts which side should carry the special-q and how to split `lim`. If the relationship is clean, it becomes a rule that ropt can target, closing the loop with Ingredient 1.
- **Linear algebra is not free.** For sizes above c150, the matrix step is days. A cost model that includes it changes the optimal `lpb`. Adding an empirical linear algebra cost curve makes the objective honest for large jobs.
- **Q range planning.** Tuned settings and yield-versus-q curves together give the optimal `qmin` and `qmax` for a job, which CADO also sets by rule of thumb.

### What kills it

Parameters-only tuning gains under 3 percent over defaults. That would mean CADO's tables are already near-optimal for this CPU, which would surprise me, and would itself be worth reporting.

---

## Ingredient 3: Multiply the candidate pool with the GPU

### Plain language

Stage 1 is an enormous search over leading coefficients and prime pairs, with almost no dependencies between work items. That is what GPUs are built for. msieve, the other major NFS implementation, has had a CUDA stage 1 since 2011, and for years the recipe for big factorisations was: msieve on the GPU to find candidates, CADO to polish them. Your RTX 5070 Ti has 8960 CUDA cores and does nothing in the current plan. Getting that path working turns the GPU into a candidate firehose and moves the whole project's operating point up by 20 to 40 digits.

### Mechanism

Kleinjung's stage 1 searches for a leading coefficient and a product of two primes such that the second coefficient becomes small. The search is dominated by generating and matching huge lists of residues, which msieve implements on the GPU with a sort-and-match kernel. Output is a list of hits (leading coefficient, prime product, root). msieve's size optimisation (`-nps`) turns them into full polynomials, and a few lines of Python convert those to CADO's `.poly` format, which `polyselect_ropt` accepts.

Relative cost: at c100 CADO's CPU stage 1 is already fast, so the GPU adds little at the working size. At c130 and above stage 1 dominates polyselect cost and the GPU is the difference between a day and an hour.

### Hypothesis

A working msieve GPU stage 1 on the 5070 Ti yields stage-1 throughput one to one and a half orders of magnitude above 8 CPU cores at c140 and above, and the enlarged candidate pool improves the best final polynomial by a measurable margin at equal wall time.

### Expected benefit

| Effect | Estimate |
|---|---|
| Stage-1 throughput at c140+ | 10x to 30x versus 8 cores, to be measured |
| Best final Murphy's E from a 10x larger pool | 2 to 5 percent, because the tail of the candidate distribution is where winners live |
| Project operating point | Working size can move from c110 to c130, validation to c160, which makes findings more credible |

Confidence in the engineering: moderate. Confidence in the downstream gain: moderate; larger pools help, but the ranking bottleneck (Ingredient 5) becomes the limit.

### Challenges and risks

- Build. msieve's CUDA code predates Blackwell (compute capability 12.0, needs CUDA 12.8 or later). Expect kernel and build-system fixes. There are community forks; a coding agent is well suited to this task.
- WSL2. CUDA works under WSL2, but check that the driver exposes the card and that pinned memory limits are sane.
- Two candidate sources. msieve's stage 1 uses different tunables and produces a different candidate distribution than CADO's. The harness must tag provenance, and ranking rules learned on CADO candidates may not transfer.
- Budget accounting. GPU-seconds and CPU-seconds are not comparable. Define the comparison in wall-clock on this machine at a stated power draw, and report both.
- Alternative path if msieve fights back. Write a CUDA or Numba port of the residue-generation step of CADO's own stage 1. That is weeks, not days, but a coding agent makes it tractable.

### Approach

1. Clone msieve, build with CUDA for sm_120, run `-np1 -nps` on a c120 number, time it against CADO's stage 1 on 8 cores.
2. Write the `.ms` to `.poly` converter and push the candidates through CADO's `polyselect_ropt`. Compare best final E against CADO's own pipeline at equal wall time.
3. Register msieve stage 1 as a `Stage1Job` backend in the strategy interface with its own parameter set.
4. Batch Murphy's E and alpha scoring on the GPU too (trivial kernels) so millions of raw candidates can be scored before any CPU work.

### Effort and difficulty

Medium to high engineering, low research. One to three weeks depending on how much the build resists. Isolated from the rest of the plan; a parallel track.

### Beyond what you asked

- **The ranking problem gets worse, on purpose.** Ten times more candidates with the same CPU for ropt and sieving means the ranker decides everything. That is the strongest argument for doing Ingredients 4 and 5 well, and the GPU makes them matter more.
- **Historical context.** The msieve GPU plus CADO ropt recipe was how most large factorisations from about 2012 to 2018 were done. Reviving it on modern hardware and documenting it is a service on its own.
- **Stage 1 for degree 6.** At c180 and above, degree 6 becomes competitive, and stage 1 for degree 6 is even more expensive. The GPU is the only way this box ever produces meaningful degree-6 data.

### What kills it

msieve cannot be made to build on Blackwell in a reasonable time and the CADO port is judged too expensive. Then shelve it and keep the working size at c110.

---

## Ingredient 4: Learn where stage 1 is wasted

### Plain language

Stage 1 walks leading coefficients in fixed steps, giving every coefficient the same effort. But some coefficients are structurally better: those with many small prime factors let the final polynomial have more roots modulo small primes, which is exactly the arithmetic structure that makes values smooth. CADO already encodes one crude version of this rule by stepping in multiples of 60. A model trained on the cache can predict, for each coefficient window, how good its best candidate will be, and skip the windows that never produce winners. Skipping half the dead windows doubles the effective stage-1 budget for free.

### Mechanism

For each leading coefficient, stage 1 produces some number of hits with a distribution of size and alpha. Quality per coefficient depends on its size (bigger coefficient, worse size) and its factorisation (more small prime factors and higher multiplicities, better projective alpha and better chance of good rotations). The step parameter `incr` is the only lever today; folklore says 60, 210, 420, or 2310 for bigger jobs, with no published comparison.

Also relevant: the choice of prime range `P` and count `nq` per coefficient. Not all primes produce equally good hits.

### Hypothesis

The expected best candidate quality per coefficient window is predictable from the coefficient's factorisation and magnitude. Reallocating stage-1 effort by that prediction raises the best exp_E, and therefore the best final E, at equal stage-1 budget.

### Expected benefit

| Effect | Estimate |
|---|---|
| Effective stage-1 throughput | 1.3x to 2x |
| Best final E at equal budget | 1 to 3 percent |
| Certainty of a measurable, reportable result | High, because it is exhaustively testable at c90 today |

The likeliest concrete outcome is a data-backed answer to "which `incr` should I use at which size", plus a per-window predictor that beats any fixed `incr`.

### Challenges and risks

- The signal may be small. If quality per coefficient is nearly homogeneous once the size effect is removed, the model rediscovers `incr = 60` and stops.
- Effort model. Skipping windows only helps if stage-1 cost per window is roughly constant, which it is, but confirm.
- Interaction with adaptive stopping. Once you can predict per-window quality, the natural next step is to stop stage 1 early, which trades stage-1 budget for ropt budget and belongs to the strategy layer.

### Approach

1. Exhaustive experiment on the existing c90 nrkeep-0 data: for every coefficient window, record the best exp_E and the best post-ropt E. Regress on coefficient features: log magnitude, number of distinct small prime factors, multiplicities of 2, 3, 5, 7, 11, 13, and the count of hits. One afternoon.
2. If R-squared is meaningful, repeat at c100 and c110 from the cache.
3. Implement as a `plan_stage1` policy: score all windows up front, run the top fraction, compare best E against uniform walking at equal core-seconds.
4. Add `P` and `nq` to the study: does hit quality vary with the prime range, and does a per-size `P` rule emerge.

### Effort and difficulty

Low. One to two weeks. Pure data analysis on top of existing runs, then a small policy class.

### Beyond what you asked

- **Optimal stopping.** With a per-window quality predictor and the observed best-so-far, the decision "keep searching or start polishing" becomes a textbook optimal stopping problem. That is a strategy the evolutionary loop can find, but seeding it with the right formulation saves many generations.
- **A published `incr` table.** If the answer is "use 420 above c120", say it with numbers. The community currently guesses.
- **Coefficient design, not selection.** If small-prime structure matters as much as expected, the leading coefficient can be constructed rather than searched: choose factorisations with the highest predicted quality and enumerate only those. That is a small change with a possibly large effect and would be a genuine method contribution.

### What kills it

R-squared of the per-window predictor under 0.05 at both c90 and c110. Then coefficient choice is noise beyond the size effect and CADO's `incr = 60` is right.

---

## Ingredient 5: Use the language model for interpretable rule discovery

### Plain language

A Bayesian optimiser can tune numbers. It cannot look at a table of ten thousand candidates with all their features and outcomes and write "candidates with poor projective alpha and skew above X never recover after root optimisation" as a short, testable program. Language models can, and when the program is scored by a deterministic evaluator and the best programs are fed back, the loop finds rules humans missed. That is exactly how FunSearch found new mathematical constructions in 2023. Here the evaluator is your cache: rank the candidates, polish the top k, sieve the winner, score. Rules that survive holdout are readable, which means they are publishable and can be argued with.

### Mechanism

The stage-1 shortlist problem has exhaustive ground truth at the working size: you know the post-ropt E and the yield for every candidate. So the score of a ranking rule at shortlist size k is "fraction of the exhaustive optimum captured" and it costs nothing to evaluate. That makes the loop run thousands of proposals per day on cached data. The same machinery, pointed at ropt outputs, learns which polished polynomials will sieve well, which is a program-shaped version of Ingredient 1's correction.

The compounding effect is the real payoff: if a rule captures 95 percent of the optimum with a shortlist 10 times smaller than CADO's default, the ropt budget saved can go to stage 1, which enlarges the pool, which the rule then mines. Ranking quality converts directly into effective budget.

### Hypothesis

Short, interpretable ranking programs over the full stage-1 feature vector capture a materially larger fraction of the exhaustive optimum than exp_E ordering at equal shortlist size, and the rules transfer to holdout numbers and one size up.

### Expected benefit

| Effect | Estimate |
|---|---|
| Fraction of optimum captured at a shortlist one tenth of CADO's default | From roughly 70 to 80 percent with exp_E, to above 90 percent |
| Ropt budget saved at equal final quality | 3x to 10x |
| Final E after reallocating the saved budget to stage 1 | 2 to 5 percent |
| Interpretable rules worth publishing | Likely a handful |

Confidence: moderate to high for the ranking gain, because `doc/baseline.md` already shows the incumbent ordering is weak. The size of the downstream gain depends on how much stage 1 benefits from extra budget, which Ingredient 4 measures.

### Challenges and risks

- Overfitting. The model will happily propose rules that memorise the training numbers. Leave-one-number-out inside the evaluator, a hard holdout, and a length cap on programs.
- Leakage. Never show holdout results in the notebook the proposer reads.
- Sandboxing. Proposed code runs in a subprocess with a restricted import list, no filesystem, no network, and a CPU limit.
- Convergence to one trick. Islands, novelty pressure, and periodic reseeding from random rules.
- Feature semantics. The proposer needs a glossary explaining what each feature means physically, or it treats them as opaque columns and produces nonsense.

### Approach

1. Define the rule language: a pure function from a candidate feature table to a score, numpy allowed, at most about 30 lines, no learned weights above a small count.
2. Seed islands with exp_E ordering, post-sopt lognorm ordering, alpha ordering, and a random rule.
3. Prompt: interface, feature glossary, the top 10 rules with scores, the incumbent's worst misses (candidates ranked low that were in the true top 5), and the last 50 proposals with outcomes. Ask for a hypothesis paragraph and a program.
4. Evaluate on cached ground truth at k equal to 5, 10 and 20 percent of candidates. Promote by the paired rule in the plan. Reconfirm winners with an uncached run and sieving.
5. Run a symbolic regression baseline (for example PySR) on the same data. If the language model does not beat it, use the cheaper tool and say so.
6. Ablate every promoted rule automatically: remove each term and rescore. Ship the ablation table with the rule.

### Effort and difficulty

Medium. Two weeks to a first loop once the cache exists, then it runs continuously. The hard parts are the evaluator and the anti-overfitting discipline, not the model.

### Beyond what you asked

- **A field guide.** The set of surviving rules, with ablations and examples, is a document titled something like "what makes a stage-1 candidate worth polishing". That document does not exist today and would be read by every polyselect maintainer.
- **Point the same loop at ropt scheduling.** Rules that decide how much ropt effort each candidate gets, and when to stop polishing one and move on, are the same shape and the same cache. That is where adaptive allocation ideas will appear.
- **Rules as features for Ingredient 1.** Surviving rank rules are candidate correction terms for the calibrated objective. The two ingredients feed each other.
- **Counterfactual reports.** For each train number, show the polynomial CADO picked, the one the rule picked, and the sieved difference. Concrete cases persuade specialists more than averages.

### What kills it

No rule beats exp_E ordering on holdout by more than a few points at any shortlist size, and symbolic regression finds nothing either. Then the stage-1 features simply do not contain the information, and the money should go to Ingredients 1 and 2.

---

## How they fit together

```
GPU stage 1 (3)  ──>  bigger candidate pool
                          │
learned window policy (4) ─┤  cheaper stage 1
                          ▼
interpretable ranker (5) ──>  small, high-quality shortlist  ──>  ropt budget freed
                          │
calibrated objective (1) ──>  ropt and final choice aim at real yield
                          │
joint pair selection (2) ──>  polynomial and sieve settings chosen together
                          ▼
                    measured relations per core-second
```

Gains do not simply add. A rough compounding story if everything works at the median estimate: ranking and window policy free budget worth a few percent of final E, calibration adds a few percent of yield, joint tuning adds double digits mostly through settings. A total in the 15 to 30 percent range of sieving time against CADO defaults on this hardware is the optimistic but not fantastical outcome. The pessimistic outcome is a set of clean negative results and a public dataset.

## Summary table

| Ingredient | Difficulty | Effort | Likely gain | Confidence | Needs |
|---|---|---|---|---|---|
| 1 Calibrated objective | Low to medium | 2 to 3 weeks | 1 to 8 percent yield | Moderate to high | Trial-sieve tool, sieved dataset |
| 2 Joint pair selection | Medium | 3 to 5 weeks | 10 to 25 percent sieving time, 2 to 6 from the joint part | High for settings, moderate for joint | Trial-sieve tool, surrogate search |
| 3 GPU stage 1 | Medium to high engineering | 1 to 3 weeks | 10x to 30x stage-1 throughput at c140+ | Moderate | CUDA build for sm_120, converter |
| 4 Stage-1 window policy | Low | 1 to 2 weeks | 1.3x to 2x effective stage 1 | High that there is a result | Existing c90 data only |
| 5 Interpretable ranker | Medium | 2 weeks to first loop | 3x to 10x less ropt for same quality | Moderate to high | Warm cache, sandbox |

## Recommended order

1. Ingredient 4, this week. It needs nothing that does not exist and produces the first plot.
2. Trial-sieve tool from the plan, then Ingredient 1's correlation study. This decides how much everything else is worth.
3. Ingredient 5 on the cache, as the first evolutionary island.
4. Ingredient 2, parameters-only first, then joint.
5. Ingredient 3 as a parallel engineering track for a coding agent, merged when the working size moves up.

## Things to decide early

- **What counts as the claim.** Relations per core-second at equal selection budget on stated hardware. Write it down once and never move it.
- **How GPU time is accounted.** Wall-clock on this machine plus a stated power figure. Decide before Ingredient 3 produces numbers.
- **Where results go.** The CADO-NFS mailing list first, an arXiv note second, a blog post last. Specialists will engage with a reproducible table; they will not engage with a claim.
