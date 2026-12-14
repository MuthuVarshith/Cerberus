#!/usr/bin/env python3
"""
Power analysis for the fixed 25-instance SWE-bench Verified subset (CERBERUS X, Phase 0).

Question: what is the smallest gain in ACR (admitted-and-correct / eligible) that a paired
baseline-vs-treatment comparison on this subset detects with 80% power at alpha = 0.05,
two-sided?

Pre-registered design assumed here (state it before any run):
  * Same instances, same order, both arms ("paired").
  * k = 1: one run per instance per arm; exact McNemar test (exact conditional binomial on
    the discordant pairs, two-sided, p = min(1, 2 * P[X <= min(n01, n10)])).
  * k = 3: three runs per instance per arm; the unit of analysis is the INSTANCE, never the
    run (runs on one instance are correlated). Statistic: mean over instances of
    d_i = rate_B,i - rate_A,i with rate in {0, 1/3, 2/3, 1}; two-sided sign-flip permutation
    test (paired randomization test).

Outcome model (an assumption, not a measurement):
  logit P(success | instance i, arm A) = mu + u_i
  logit P(success | instance i, arm B) = mu + beta + u_i
  u_i ~ Normal(0, sigma^2), independent across instances; runs are independent given u_i.
  mu is set so that the baseline ACR E[expit(mu + u)] equals p_A (0.2 or 0.4);
  beta is set so that the marginal gain E[expit(mu+beta+u)] - p_A equals the target gain.
  sigma controls instance heterogeneity and hence DISCORDANCE:
    sigma = 0   -> arms independent within an instance (most discordance, least power)
    sigma = 1.5 -> moderate heterogeneity
    sigma = 3   -> strong heterogeneity (most instances always/never solved; little discordance)
  Two textbook McNemar bounds for k = 1 are also reported:
    "no-loss":   p10 = 0, p01 = gain (treatment never breaks a solved instance; best case)
    "independent": p10 = pA(1-pB), p01 = (1-pA)pB (same as sigma = 0)

Everything is deterministic (fixed seeds). Requires numpy only.
Run:  python docs/cerberus-x/power_analysis.py
"""
from __future__ import annotations

import math
import sys

import numpy as np

ALPHA = 0.05
TARGET_POWER = 0.80
BASELINES = (0.2, 0.4)
SIGMAS = (0.0, 1.5, 3.0)
NS = (25, 20)
GAIN_STEP = 0.01

# Gauss-Hermite nodes for integrating over u ~ N(0, sigma^2).
_GH_X, _GH_W = np.polynomial.hermite_e.hermegauss(80)
_GH_W = _GH_W / _GH_W.sum()


def expit(x):
    return 1.0 / (1.0 + np.exp(-x))


def logit(p: float) -> float:
    return math.log(p / (1.0 - p))


def marginal(mu: float, sigma: float) -> float:
    return float(np.sum(_GH_W * expit(mu + sigma * _GH_X)))


def solve_mu(target: float, sigma: float) -> float:
    lo, hi = -30.0, 30.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if marginal(mid, sigma) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def pair_probs(pa: float, gain: float, sigma: float):
    """(p11, p10, p01, p00) for one run per arm, under the latent model."""
    mu = solve_mu(pa, sigma)
    mu_b = solve_mu(pa + gain, sigma)
    a = expit(mu + sigma * _GH_X)
    b = expit(mu_b + sigma * _GH_X)
    p11 = float(np.sum(_GH_W * a * b))
    p10 = float(np.sum(_GH_W * a * (1 - b)))
    p01 = float(np.sum(_GH_W * (1 - a) * b))
    return p11, p10, p01, 1.0 - p11 - p10 - p01


# ------------------------------------------------------------------ k = 1: exact McNemar

def _binom_cdf_table(dmax: int):
    """cdf[d][x] = P(Binomial(d, 1/2) <= x)."""
    table = []
    for d in range(dmax + 1):
        pmf = [math.comb(d, x) / 2 ** d for x in range(d + 1)]
        table.append(np.cumsum(pmf))
    return table


def mcnemar_reject(n10: int, n01: int, cdf) -> bool:
    d = n10 + n01
    if d == 0:
        return False
    p = min(1.0, 2.0 * cdf[d][min(n10, n01)])
    return p <= ALPHA


def mcnemar_power(n: int, p10: float, p01: float) -> float:
    """Exact power: enumerate all (n10, n01) under the trinomial(n; p10, p01, rest)."""
    cdf = _binom_cdf_table(n)
    rest = max(0.0, 1.0 - p10 - p01)
    power = 0.0
    for n10 in range(n + 1):
        for n01 in range(n - n10 + 1):
            if not mcnemar_reject(n10, n01, cdf):
                continue
            k = n - n10 - n01
            coef = math.factorial(n) / (math.factorial(n10) * math.factorial(n01) * math.factorial(k))
            power += coef * (p10 ** n10) * (p01 ** n01) * (rest ** k)
    return power


def min_gain_k1(n: int, pa: float, model: str, sigma: float = 0.0):
    g = GAIN_STEP
    while pa + g < 1.0 - 1e-9:
        if model == "no-loss":
            p10, p01 = 0.0, g
        else:
            _, p10, p01, _ = pair_probs(pa, g, sigma)
        pw = mcnemar_power(n, p10, p01)
        if pw >= TARGET_POWER:
            return round(g, 2), pw
        g += GAIN_STEP
    return None, None


# ------------------------------------------------------- k = 3: sign-flip permutation test

def power_k3(n: int, pa: float, gain: float, sigma: float, sims: int = 1000, flips: int = 999,
             seed: int = 20261214) -> float:
    rng = np.random.default_rng(seed)  # common random numbers across gains
    mu = solve_mu(pa, sigma)
    mu_b = solve_mu(pa + gain, sigma)
    u = rng.standard_normal((sims, n)) * sigma
    ua = rng.random((sims, n, 3))
    ub = rng.random((sims, n, 3))
    ra = (ua < expit(mu + u)[..., None]).mean(axis=2)
    rb = (ub < expit(mu_b + u)[..., None]).mean(axis=2)
    d = rb - ra                                         # (sims, n)
    t_obs = np.abs(d.mean(axis=1))
    signs = rng.choice((-1.0, 1.0), size=(flips, n))     # same flip set for every sim
    rejected = 0
    for start in range(0, sims, 100):
        block = d[start:start + 100]                     # (b, n)
        t_perm = np.abs(block @ signs.T) / n             # (b, flips)
        ge = (t_perm >= t_obs[start:start + 100, None] - 1e-12).sum(axis=1)
        pvals = (1 + ge) / (flips + 1)
        # all-zero differences carry no evidence
        pvals[np.all(block == 0, axis=1)] = 1.0
        rejected += int((pvals <= ALPHA).sum())
    return rejected / sims


def min_gain_k3(n: int, pa: float, sigma: float):
    g = GAIN_STEP
    while pa + g < 1.0 - 1e-9:
        pw = power_k3(n, pa, g, sigma)
        if pw >= TARGET_POWER:
            return round(g, 2), pw
        g += GAIN_STEP
    return None, None


def fmt(res):
    g, pw = res
    return "not reachable (gain would exceed ACR = 1)" if g is None else f"+{g:.2f}  (power {pw:.3f})"


def main() -> int:
    print(f"alpha = {ALPHA} two-sided, target power = {TARGET_POWER}, gain grid step = {GAIN_STEP}")
    print(f"numpy {np.__version__}, python {sys.version.split()[0]}")
    print()
    print("Smallest detectable ACR gain (absolute, treatment - baseline)")
    print("=" * 78)
    for n in NS:
        for pa in BASELINES:
            print(f"\nn = {n} eligible instances, baseline ACR = {pa:.1f}")
            print(f"  k=1 exact McNemar, no-loss bound (p10 = 0):           {fmt(min_gain_k1(n, pa, 'no-loss'))}")
            for s in SIGMAS:
                label = "independent arms" if s == 0 else f"sigma = {s}"
                print(f"  k=1 exact McNemar, latent model {label:<17}:   {fmt(min_gain_k1(n, pa, 'latent', s))}")
            for s in SIGMAS:
                label = "independent arms" if s == 0 else f"sigma = {s}"
                print(f"  k=3 sign-flip test, latent model {label:<17}:  {fmt(min_gain_k3(n, pa, s))}")
    print()
    print("Discordance implied by the latent model at the k=1 detectable gain is printed below")
    print("so the assumption can be compared with the first real paired run:")
    for pa in BASELINES:
        for s in SIGMAS:
            g, _ = min_gain_k1(25, pa, "latent", s)
            if g is None:
                continue
            p11, p10, p01, p00 = pair_probs(pa, g, s)
            print(f"  n=25 pA={pa:.1f} sigma={s}: gain {g:+.2f} -> p10={p10:.3f} p01={p01:.3f} "
                  f"(expected discordant pairs {25 * (p10 + p01):.1f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
