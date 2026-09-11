# Literature review: what is already known, and what it does to our hypotheses

Companion to `doc/discovery-plan.md` and `doc/ingredients-deep-dive.md`.
Date: 2026-09-11. Sources were read directly where the full text was
reachable; items marked *abstract only* or *not reached* are flagged so the
claims here are not overstated.

## Sources consulted

| # | Source | Access | Relevance |
|---|--------|--------|-----------|
| 1 | Boudot, Gaudry, Guillevic, Heninger, Thomé, Zimmermann, *Comparing the difficulty of factorization and discrete logarithm: a 240-digit experiment*, Crypto 2020, arXiv 2006.06197 | full text | How the record team actually selects polynomials and tunes sieving |
| 2 | Bai, Brent, Thomé, *Root optimization of polynomials in the number field sieve*, Math. Comp. 84 (2015), arXiv 1212.1958 | full text | What `polyselect_ropt` does, its known blind spots |
| 3 | David, Zimmermann, *A New Ranking Function for Polynomial Selection in the Number Field Sieve*, Contemp. Math. 754 (2020) | abstract only (HAL is bot-blocked) | Direct prior art for a corrected Murphy's E |
| 4 | Bai, Bouvier, Kruppa, Zimmermann, *Better polynomials for GNFS*, Math. Comp. 85 (2016) | abstract only | Last method-level improvement to size optimization |
| 5 | Kleinjung, *On polynomial selection for the general number field sieve*, Math. Comp. 75 (2006); Kleinjung, CADO workshop slides 2008 | abstract only | Stage-1 algorithm used by CADO and msieve |
| 6 | Murphy, PhD thesis, ANU 1999 | not reached (PDF fetched as binary) | Definition and original validation of E and alpha |
| 7 | Barbulescu, Lachand, *Some mathematical remarks on the polynomial selection in NFS*, arXiv 1403.0184 | abstract only | First rigorous result linking small alpha to smoothness |
| 8 | Papadopoulos, msieve `Readme.nfs` (v1.51+) | full text | GPU stage 1, practitioner folklore on E versus sieving |
| 9 | CADO-NFS `parameters/factor/params.c90` and `params.c120` (master) | full text | What the defaults are and who wrote them |
| 10 | CADO-NFS `polyselect/CMakeLists.txt` (master) | full text | Which standalone tools exist (`score`, `alpha`, `skewness`, `polyselect3`) |
| 11 | Coxon, *On nonlinear polynomial selection for the NFS*, arXiv 1109.6398; Coxon, *Montgomery's method*, arXiv 1412.6011 | abstract only | Alternative polynomial families, out of scope |
| 12 | arXiv full-text search: "number field sieve" AND (GPU OR "machine learning" OR neural) | listing | Zero hits on learned polynomial selection |
| 13 | Ekkelkamp, relation-prediction method (cited in [2]) | via [2] | Short sieving test predicts needed relations within 2 % |

Not reached and still worth reading before any claim of novelty: the full
text of [3], the CADO-NFS mailing list archive, and the
`gitlab.inria.fr/cado-nfs/records` repository that [1] says holds the
parameter files and tooling for RSA-240 and RSA-250.

## Key insights

### 1. The record team already runs a three-tier pipeline ending in sample sieving

[1] §3 states the design principle explicitly: "the most important task in
polynomial selection is to quickly discard the less promising pairs, and
efficiently rank the promising ones with a sequence of estimators, from
coarse-grained estimators to finer-grained ones. Finally, a small-scale
sieving test can be run." They attribute this to Kleinjung.

For RSA-240 they kept 40 pairs, the top 20 by Murphy's E and the top 20 by
the modified E' of [3], then sample-sieved "a few dozen" candidates with
CADO's `random-sample` option of `las`. For DLP-240 they kept the 100 best
by E and chose by sample sieving.

Consequences for the plan:

- The trial-sieve tool in Phase 1 does not need to be written. `las` has a
  `random-sample` mode designed for exactly this, and [1] §4.3 describes
  sample sieving "over a wide q-range to deduce the projected yield, with
  duplicate relations removed on the fly". The harness needs to wire it and
  fix the sample, not invent it.
- The tiered evaluator in Phase 2 is the standard practice at record scale.
  What is new in the plan is doing it on a fixed public suite with a budget,
  and doing it for the discarded candidates, not just the finalists.

### 2. Murphy's E is known to misrank, and the size of the error is documented

[1] §3.1, on DLP-240: "although there is a clear correlation between the
efficiency of a polynomial pair and its Murphy-E value, the ranking is
definitely not perfect; in particular, the top scoring polynomial pair
according to Murphy-E finds 10% fewer relations than the above one."

[8]: "it isn't entirely clear how often the polynomial with the highest E
score really sieves the fastest. The E score was invented to reduce the
number of polynomials that had to be test-sieved."

[3] is a whole paper on why E "might fail to correctly rank polynomial
pairs" with a proposed replacement E'. The abstract does not say how E' was
validated; the full text must be read before Ingredient 1 is written up.

### 3. At the very top, the landscape is flat

[1] on RSA-240: "After some sample sieving, two clear winners emerged, and
distinguishing between both was actually quite hard." On DLP-240: "the very
best handful of polynomials provided almost identical yields."

This is the single most important calibration point for expectations. Once
the shortlist is large enough to contain the top handful, choosing among
them by any method changes yield by very little. The gains available from
ranking are in *not missing* the top handful, which is the shortlist
question the harness already studied in `doc/baseline.md`, and in the 10 %
class of error [1] reports when E alone chooses the winner.

### 4. Polynomial selection is a small fraction of the total cost

From [1]: RSA-240 polynomial selection cost 76 core-years of roughly 1000;
DLP-240 cost 152 of roughly 3200. [8] gives the practitioner rule of thumb
as 3 to 5 % of anticipated sieving time. [8] also states the spread: "a good
polynomial can make the sieving proceed two or three times faster compared
to an average polynomial."

So a polynomial that sieves 5 % faster saves about 4.5 % of a record
computation. That is consistent with the estimates in
`doc/ingredients-deep-dive.md` and with the community caring about single
digit gains at that scale.

### 5. Coefficient design is already practiced

[1]: "We forced the leading coefficient of f1 to be divisible by 110880, to
ensure higher divisibility by 2, 3, 5, 7, 11." CADO's `incr = 60` default
does the same thing at smaller scale, and the c90 parameter file comments
say "210 is popular as well".

The structural idea behind Ingredient 4 (leading coefficients with smooth
factors give projective roots and better alpha) is therefore known and used.
What has not been published is a *learned* policy over `ad` windows, or any
measurement of how much of the per-window variance is predictable versus
noise. The c70 per-window table in `doc/baseline.md` shows real spread
(1.306e-05 to 1.890e-05) but says nothing yet about predictability.

### 6. Root optimization has documented blind spots that a strategy could target

[2] §5.3, on the two-stage sublattice method that `polyselect_ropt`
implements: "the points not on the sublattice are discarded ... However, a
polynomial could have good alpha while some p in M gives a poor p-valuation.
This often happens when some p'-valuation of p' not dividing M ... is
exceptionally good." And: "We have ignored the size property of polynomials
in the algorithms. We have assumed that polynomials rotated by similar (u,v)
have comparable size. In practice, some trials are often needed to decide
the sieving bounds (U,V)." Remark 5.1 says the sublattice parameters are
tuned by "a test root sieve in short intervals".

So ropt's own internal choices (which small primes go into M, the exponents
e_i, the rotation bounds) are heuristics with acknowledged failure modes.
`ropteffort` scales the number of sublattices but does not change these
choices. This is a concrete, bounded search space for Phase 4 that is
narrower and better motivated than "let the agent apply its own transforms".

### 7. The parameter files at working sizes are community-contributed

`params.c120` carries the header "contributed by Mike Curtis". The
polynomial selection block there (degree 5, `nq 78125`, `nrkeep 48`,
`ropteffort 5.5`) differs in kind from `params.c90` (degree 4, `nq 256`,
`nrkeep 40`, `ropteffort 0.2`), with no stated tuning protocol for either.
The c90 file's own comment on `nq` reads "Safe to leave at the default
value" while the c120 file sets it to 78125 against a binary default of 1000.

This is the strongest evidence in favour of the plan's premise. The
defaults the harness would compete with at c100 to c140 were not produced
by the core team with a measured protocol. Beating them by a few percent is
plausible. It also means "beats CADO defaults" is a weaker claim than it
sounds, and the write-up must say so.

### 8. Nobody has published learned or GPU-assisted polynomial selection for CADO

An arXiv full-text search for "number field sieve" with GPU, machine
learning or neural returns two papers, one on linear-algebra SpMV kernels
and one on HPC monitoring. No paper applies learning to polynomial
selection. The only GPU stage 1 is msieve's [8], which reports 50 to 100
times CPU throughput and notes the card sits mostly idle below about 140
digits. msieve's stage-1 hit format (`<leading coeff> R1 R0`) is shared with
GGNFS, and [8] states that the GPU code "will not in general find the same
polynomials that the CPU code does".

### 9. Trial sieving is trusted as ground truth in the literature

[2] §2.1: "A sieving experiment over short intervals is a relatively
accurate method to compare polynomial pairs." Ekkelkamp's method, cited
there, predicts the number of relations needed within 2 % from a short
sieving test plus simulation. [1] built a simulator on top of sample
sieving to predict matrix size. The plan's choice of measured yield as the
objective is therefore orthodox, not a departure.

### 10. Alpha has a rigorous basis

[7] proves that small alpha implies a high proportion of smooth values for a
binary form, the first mathematical treatment of Murphy's alpha. This does
not bear on E's calibration, but it means any learned ranker that appears to
contradict alpha should be treated as a bug until proven otherwise.

## Counterevidence, ingredient by ingredient

### Ingredient 1, calibrated objective

- *Prior art exists.* [3] already proposes a corrected ranking function, and
  the record team used it alongside E in 2019. The novelty claim must be
  narrowed to "measured comparison of E, E' and a fitted variant against
  yield on a public suite at c100 to c140". That is still unpublished.
- *The ceiling is bounded by the flat top.* [1] reports 10 % between E's top
  pick and the sample-sieved winner on DLP-240, and "almost identical
  yields" among the best handful. Expect recalibration to recover errors of
  that order on single polynomials, not to shift the whole distribution.
- *Rerunning ropt with calibrated flags may do little.* `area`, `Bf`, `Bg`
  enter the *final scoring* in ropt; the root sieve itself optimizes alpha
  under a size constraint ([2] §3 to §5). Changing the E parameters changes
  which rotated candidate is reported, not how the sieve searches. Check
  `ropt_stage2.cpp` before assuming otherwise.

### Ingredient 2, joint polynomial and sieve-parameter selection

- *The record team tunes parameters extensively, but sequentially.* [1] §4.3
  describes a rigorous parameter search with sample sieving and simulation,
  done *after* the polynomial was fixed. Nothing in [1] reports a joint
  search, so the idea stands, but the tools to do it (sample sieving with
  duplicate removal, matrix-size simulator) already exist in or around CADO.
- *The `records` repository may already contain most of the tooling.* It
  should be checked before building a parameter sweep from scratch.
- *A purist will call this a sieving-parameter result.* [1] attributes most
  of its own savings to "algorithmic variants and well-chosen parameters",
  not to polynomial choice. The write-up must split the two gains, as
  `doc/discovery-plan.md` already requires.

### Ingredient 3, GPU stage 1

- *Feasible and known* ([8]), so it is engineering, not research.
- *Different polynomials.* The GPU path is not bit-exact with CADO's stage 1,
  so the baseline reproduction in `doc/baseline.md` does not carry over. The
  cached candidate universe would need a separate GPU-sourced pool with its
  own reference.
- *Below c140 the card idles* ([8]). At the plan's working sizes the GPU
  buys less than the deep dive assumed; its value is at the validation size
  and above.
- *Integration point is unclear.* msieve emits raw stage-1 hits; CADO's
  `polyselect` does size optimization inline. Whether CADO's size optimizer
  can be fed external hits (the `sopt` tool Zimmermann mentions for the
  RSA-1024 polynomial suggests yes) must be verified on the installed build.

### Ingredient 4, stage-1 window policy and coefficient design

- *Coefficient design is standard practice* ([1], `incr`). The novelty is
  only in learning a policy, and only if per-window quality is predictable.
- *With `incr` forcing a smooth factor, windows are structurally similar.*
  The remaining per-window variance may be dominated by the random prime
  pairs of `g`, which a window policy cannot see. This is testable on the
  existing c90 data before any code is written, and the deep dive's
  "testable this week" ordering is right.

### Ingredient 5, interpretable ranker from stage-1 features

- *Supported* by [8] and by the exp_E result in `doc/baseline.md`.
- *Ceiling caveat from [2].* After size optimization "many polynomials can
  have comparable size"; the post-ropt score then depends on the root
  sieve's sublattice choices, which have acknowledged blind spots (§5.3).
  Part of the post-ropt outcome is therefore search luck inside ropt, not a
  function of stage-1 features. A ranker cannot recover that part; the
  achievable rank correlation has a ceiling that should be measured with
  repeated ropt runs at different `ropteffort` before judging the ranker.
- *`nrkeep` as a knob is already understood by practitioners.* [8]
  recommends sorting size-optimized results and root-optimizing "only the
  top few (dozens, hundreds, perhaps thousands)". The contribution is the
  measurement and the rule, not the idea.

## What changes in the plan

1. Phase 1 uses `las -random-sample` (name to confirm on the installed
   build) rather than a hand-built special-q sampler, and reproduces the
   duplicate-removal described in [1] §4.3.
2. Phase 1's correlation study compares three rankers, E, E' from [3], and
   the fitted variant, so Ingredient 1 is positioned as a measurement of
   existing proposals plus one new one.
3. Phase 4 adds a narrow, well-motivated island: ropt's sublattice
   parameters (the primes and exponents in M, rotation bounds) as a
   strategy-controlled search space, justified by [2] §5.3.
4. The GPU track is deferred until the validation size, per [8]'s idle-card
   observation, and is scoped as "external stage-1 pool with its own
   reference", not as a drop-in replacement.
5. Before Ingredient 4 gets any agent time, run the predictability test on
   the c90 data: does the best exp_E of a window correlate with anything
   observable before sieving that window.
6. The related-work section of any write-up cites [1] for the three-tier
   pipeline and the 10 % misranking, [3] for E', [2] for ropt's blind spots,
   [8] for the folklore, and states plainly that the c120 defaults are
   community-contributed.

## Open questions the literature does not settle

- How well does E rank *below* the top handful, where the shortlist cut
  operates. [1] only reports the top. This is exactly what the nrkeep-zero
  dataset answers.
- Whether E' from [3] is better than E on measured yield at any size. The
  abstract argues it should be; no validation numbers were reachable.
- How much of post-ropt quality is determined by stage-1 features versus
  ropt's internal search. Nobody has measured it.
- Whether the c100 to c140 parameter files are near-optimal for anything.
  Their provenance suggests not; nobody has published a check.
