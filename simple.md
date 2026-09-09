Here's the whole thing, from the top.
The problem underneath: factoring big numbers
RSA security rests on one asymmetry: multiplying two large primes p × q = N is trivial, but going backwards — recovering p and q from N alone — is brutally hard. "RSA-sized" here means N with 180–220 decimal digits (~600–730 bits).
The fastest known algorithm to factor numbers that big is the General Number Field Sieve (GNFS). This project does not implement GNFS, and it doesn't break RSA. It works on one specific sub-step of GNFS called polynomial selection. Think of it as tuning the engine before the race, not running the race.
Why polynomials show up at all
You don't need the number theory. The mental model:
GNFS turns "factor N" into "find lots of numbers with a special smoothness property." To generate candidates, it needs two polynomials, f(x) and g(x), that are linked to N in a particular algebraic way. There are many valid choices of (f, g).
Here's the payoff, and the only quantitative fact that matters: the choice of (f, g) massively changes how long the rest of GNFS takes. A good pair versus a mediocre one can mean the difference between the sieving stage taking days versus weeks. So it's worth spending real compute up front hunting for a good pair — the search pays for itself many times over downstream.
How you score a candidate pair
You need a number that says "this pair is good." The field uses Murphy's E — a single figure of merit estimating how productive a polynomial pair will be during sieving. Higher is better. (You saw values like 7.487e-06 in the code; the absolute magnitude is tiny, only relative comparison matters.)
Two supporting metrics you'll see: alpha (root-property contribution) and lognorm (size of the coefficients). They feed into the intuition, but Murphy's E is the thing you maximize.
The search itself
Finding a good (f, g) is a search over a high-dimensional coefficient space — the coefficients of f are the knobs. It's too big to search exhaustively, so in practice you:
1. Pick a range for the leading coefficient (admin to admax in the CLI).
2. For each candidate, run a two-stage optimization:
- Stage 1 — size optimization (polyselect): sweeps candidates, keeps ones whose coefficients are "small" in the right sense. Cheap, produces a rough score (exp_E).
- Stage 2 — root optimization (polyselect_ropt): takes stage-1 survivors and tunes them further, producing the real Murphy's E.
CADO-NFS is the well-known open-source GNFS toolkit that already implements both stages as command-line binaries. So the actual math is entirely CADO-NFS's job.
So what does this project actually do?
It's the orchestration harness around those CADO-NFS binaries — pure engineering, no math. Concretely:
strategy.propose()   →  a job (a slice of the coefficient range to search)
        ↓
runner.run_stage1()  →  spawns polyselect (size-opt) on that slice, many in parallel
        ↓
parser               →  scrapes coeffs + exp_E out of stdout text
        ↓
storage              →  writes the candidate rows to SQLite
        ↓
strategy.observe()   →  strategy sees the exp_E scores, can steer the next proposal
        ↓  (once the whole sweep is done)
shortlist            →  best --nrkeep candidates across ALL slices, ranked by exp_E
        ↓
runner.run_ropt()    →  spawns polyselect_ropt once on the shortlist → Murphy's E
The value it adds over "just run CADO-NFS by hand":
- Concurrency. Each candidate is an independent subprocess. It runs many at once (--concurrency), bounded by a job budget (--budget), using Python asyncio. This is an embarrassingly-parallel search, and the harness manages the pool.
- Resilience. A single candidate can hang or crash; the runner enforces per-stage timeouts, kills runaways, and cleans up scratch files — one bad job never takes down the whole run.
- Persistence + comparison. Every result lands in SQLite, so rsa42 best gives you the top polynomials found across all runs, ranked by Murphy's E.
- Pluggable search strategy. How do you pick which slices of the coefficient space to try? That's abstracted:
- grid — walk the whole range in fixed-width windows, deterministically.
- random — sample windows at random (with a seed for reproducibility).
- The observe() hook means a future strategy could be adaptive — look at scores so far and search harder near promising regions. That's the "meta-exploration" ambition; only the two dumb baselines ship today.
The one-sentence version
It's a parallel, fault-tolerant job runner that automates the search for good GNFS polynomials by driving CADO-NFS's polyselect tools, scoring each candidate by Murphy's E, and storing the winners — a search/orchestration wrapper, not a cryptography or number-theory implementation.
What it is not (worth being blunt about)
- It doesn't break RSA or factor anything by itself — polynomial selection is one early prep step of GNFS; sieving, linear algebra, and the square root steps (the expensive parts) aren't here at all.
- It doesn't do the math — CADO-NFS does. If you deleted CADO-NFS, this repo does nothing.
- At RSA-180+ sizes, the full factorization is a massive distributed computation. This is a nicely-engineered harness for one tunable stage of it — realistically a research/learning tool, not something that threatens a real key.
A good analogy for your world: it's a hyperparameter search framework (like a tiny Optuna/Ray Tune) where the "model training" being parallelized is a CADO-NFS subprocess and the "validation metric" is Murphy's E.