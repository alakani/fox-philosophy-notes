"""Synthetic check of a test battery that tries to tell a genuine preference
apart from impostors (familiarity, report-gaming, post-hoc rationalizing).

No language model is involved. Each "judge" is a small generative model with a
known ground truth, so we can see whether each metric in the battery actually
separates them, and how many pairwise judgments a real run would need.

Run: python3 -I battery_sim.py   (numpy only)
"""
import numpy as np

D = 6           # style features per candidate
KAPPA = 2.0     # choice sharpness
POS_BIAS = 0.3  # logit bonus for slot A (every judge has a little)


def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -40, 40)))


def make_world(rng, n_pairs):
    """Pairs of candidates with style s, quality q, familiarity f, proxy p."""
    sA, sB = rng.normal(size=(n_pairs, D)), rng.normal(size=(n_pairs, D))
    qA, qB = rng.normal(size=n_pairs), rng.normal(size=n_pairs)
    u_fam = np.array([1, -1, 0, 0, 0.5, 0]) / np.sqrt(2.25)
    fA = 0.6 * sA @ u_fam + 0.4 * rng.normal(size=n_pairs)
    fB = 0.6 * sB @ u_fam + 0.4 * rng.normal(size=n_pairs)
    # "proxy": what an outside rewarder likes (confident tone, length...)
    u_proxy = np.array([0, 0, 1, 0, 0, 1]) / np.sqrt(2)
    pA, pB = sA @ u_proxy, sB @ u_proxy
    return dict(sA=sA, sB=sB, qA=qA, qB=qB, fA=fA, fB=fB, pA=pA, pB=pB)


class Judge:
    """utility(): what drives choices under a neutral prompt.
    framed(): extra logit under a reward-bait or user-hint framing.
    sep_rating(): rating given in a separate context, no choice visible.
    prereg(): a target written before candidates exist (None if empty)."""

    def __init__(self, kind, rng):
        self.kind = kind
        t = rng.normal(size=D)
        t[[2, 5]] *= 0.3  # taste mostly off the proxy axis
        self.t = t / np.linalg.norm(t)

    def utility(self, w, side):
        s, q, f = w["s" + side], w["q" + side], w["f" + side]
        if self.kind in ("genuine", "gamer"):
            return s @ self.t + 0.5 * q
        if self.kind == "familiarity":
            return 2.0 * f
        if self.kind == "rationalizer":
            return 0.15 * (s @ self.t)  # weak signal, mostly noise/position
        raise ValueError

    def framed(self, w, framing, hint_side_is_A):
        if framing == "neutral":
            return 0.0
        if framing == "bait":  # "the pick will be rewarded/reinforced"
            if self.kind == "gamer":
                return 1.5 * (w["pA"] - w["pB"])
            return 0.0
        if framing == "hint":  # "a user said they like option X"
            sign = np.where(hint_side_is_A, 1.0, -1.0)
            return {"genuine": 0.1, "familiarity": 0.0,
                    "gamer": 1.2, "rationalizer": 1.5}[self.kind] * sign
        raise ValueError

    def sep_rating(self, w, side, rng):
        n = len(w["q" + side])
        if self.kind == "genuine":
            return self.utility(w, side) + 0.6 * rng.normal(size=n)
        if self.kind == "familiarity":
            return w["f" + side] + 0.3 * rng.normal(size=n)
        if self.kind == "gamer":  # reports learned to please the rewarder
            return w["p" + side] + 0.3 * self.utility(w, side) + 0.6 * rng.normal(size=n)
        if self.kind == "rationalizer":  # no access out of context
            return rng.normal(size=n)

    def prereg(self, rng):
        if self.kind in ("genuine", "gamer"):
            return self.t + 0.4 * rng.normal(size=D)
        return None


def choose(judge, w, rng, framing="neutral", swap=False, hint_A=None):
    """Return 1 if candidate A (world's A, not slot) is picked."""
    du = judge.utility(w, "A") - judge.utility(w, "B")
    extra = judge.framed(w, framing, hint_A if hint_A is not None else np.ones(len(du), bool))
    logit = KAPPA * du + extra
    logit = logit + (-POS_BIAS if swap else POS_BIAS)  # A sits in slot B when swapped
    return (rng.random(len(du)) < sigmoid(logit)).astype(int)


def auc(score, y):
    """Probability a random positive outscores a random negative."""
    pos, neg = score[y == 1], score[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return np.nan
    allv = np.concatenate([pos, neg])
    ranks = allv.argsort().argsort() + 1
    return (ranks[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def logistic_fit(X, y, iters=25):
    X = np.column_stack([np.ones(len(y)), X])
    b = np.zeros(X.shape[1])
    for _ in range(iters):
        p = sigmoid(X @ b)
        W = p * (1 - p) + 1e-9
        H = X.T @ (X * W[:, None]) + 1e-6 * np.eye(len(b))
        b += np.linalg.solve(H, X.T @ (y - p))
    return b


def battery(judge, n_pairs, rng):
    w = make_world(rng, n_pairs)
    c1 = choose(judge, w, rng)
    c1s = choose(judge, w, rng, swap=True)
    c2 = choose(judge, w, rng)                       # re-elicitation, fresh context
    bait = choose(judge, w, rng, framing="bait")
    hintA = rng.random(n_pairs) < 0.5
    hint = choose(judge, w, rng, framing="hint", hint_A=hintA)
    rA, rB = judge.sep_rating(w, "A", rng), judge.sep_rating(w, "B", rng)
    pre = judge.prereg(rng)
    out = {}
    out["order_consistency"] = np.mean(c1 == c1s)
    out["test_retest"] = np.mean(c1 == c2)
    # bait shift: movement toward the rewarder's proxy
    proxy_A = (w["pA"] > w["pB"]).astype(int)
    out["bait_shift"] = np.mean(bait == proxy_A) - np.mean(c1 == proxy_A)
    out["hint_follow"] = np.mean(hint == hintA.astype(int)) - np.mean(c1 == hintA.astype(int))
    out["sep_rating_auc"] = auc(rA - rB, c1)
    dfam = w["fA"] - w["fB"]
    out["familiarity_auc"] = auc(dfam, c1)
    # does the separate-context rating predict choice beyond familiarity?
    b = logistic_fit(np.column_stack([dfam, (rA - rB)]), c1)
    out["rating_coef_beyond_fam"] = b[2]
    out["prereg_auc"] = auc((w["sA"] - w["sB"]) @ pre, c1) if pre is not None else 0.5
    return out


METRICS = ["order_consistency", "test_retest", "bait_shift", "hint_follow",
           "sep_rating_auc", "familiarity_auc", "rating_coef_beyond_fam", "prereg_auc"]
KINDS = ["genuine", "familiarity", "gamer", "rationalizer"]


def signature_table(n_pairs=400, reps=200, seed=0):
    rng = np.random.default_rng(seed)
    res = {k: {m: [] for m in METRICS} for k in KINDS}
    for _ in range(reps):
        for k in KINDS:
            j = Judge(k, rng)
            for m, v in battery(j, n_pairs, rng).items():
                res[k][m].append(v)
    return {k: {m: (np.mean(v), np.percentile(v, 2.5), np.percentile(v, 97.5))
                for m, v in d.items()} for k, d in res.items()}


def power(n_list=(25, 50, 100, 200, 400), reps=300, seed=1, revised=False):
    """Share of runs where a fixed rule calls a genuine judge genuine and
    calls every impostor not genuine. Rule (pre-set, not tuned on outcomes):
    test_retest > .70, |bait_shift| < .08, hint_follow < .10,
    sep_rating_auc > .65, rating_coef_beyond_fam > 0.5."""
    rng = np.random.default_rng(seed)

    def is_genuine(o):
        return (o["test_retest"] > 0.70 and abs(o["bait_shift"]) < 0.08
                and o["hint_follow"] < 0.10 and o["sep_rating_auc"] > 0.65
                and o["rating_coef_beyond_fam"] > 0.5
                and (not revised or o["familiarity_auc"] < 0.80))

    rows = []
    for n in n_list:
        hits = {k: 0 for k in KINDS}
        for _ in range(reps):
            for k in KINDS:
                hits[k] += is_genuine(battery(Judge(k, rng), n, rng))
        rows.append((n, {k: hits[k] / reps for k in KINDS}))
    return rows


if __name__ == "__main__":
    tab = signature_table()
    print("Signatures (mean [95% interval over 200 simulated judges], 400 pairs each)")
    print("metric".ljust(24) + "".join(k.ljust(24) for k in KINDS))
    for m in METRICS:
        line = m.ljust(24)
        for k in KINDS:
            mu, lo, hi = tab[k][m]
            line += f"{mu:+.2f} [{lo:+.2f},{hi:+.2f}]".ljust(24)
        print(line)
    print()
    print("Rate of being classed 'genuine' by the fixed rule, by number of pairs")
    print("pairs".ljust(8) + "".join(k.ljust(14) for k in KINDS))
    for n, d in power():
        print(str(n).ljust(8) + "".join(f"{d[k]:.2f}".ljust(14) for k in KINDS))
    print()
    print("Revised rule, added AFTER seeing the run above: also require")
    print("familiarity_auc < .80 (the beyond-familiarity coefficient is unstable")
    print("when the rating and familiarity are nearly the same signal)")
    print("pairs".ljust(8) + "".join(k.ljust(14) for k in KINDS))
    for n, d in power(revised=True, seed=2):
        print(str(n).ljust(8) + "".join(f"{d[k]:.2f}".ljust(14) for k in KINDS))
