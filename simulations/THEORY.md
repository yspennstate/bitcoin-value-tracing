# What is proved, and what is only observed

Everything below is about random models and about bookkeeping rules applied to
abstract transaction graphs. Nothing here is a statement about particular
addresses, owners or real transactions.

The arguments are elementary, and some of the statements may well be known. The
closest relatives are the averaging process (Aldous and Lanoue),
Dirichlet/Gamma independence, and first-order perturbation theory for Markov
chains with rare events (Keller and Liverani). Full references and a table of
notation are at the end.

<a id="setting"></a>
## Setting

A *coin* has a value. <a id="def-values"></a>A *transaction* spends coins of values
v_1, ..., v_k, listed in order, and creates coins of values w_1, ..., w_m with the
same total S (fees are ignored; they can be sent to a sink coin). Some of the
initial value is *marked*. A *conserving rule* decides how much marked value each
output receives, so that the outputs receive exactly the marked value of the
inputs.

<a id="def-rules"></a>

- **FIFO**: the units of the inputs are laid end to end and cut into the outputs
  in order.
- **LIFO**: the same, but the outputs take units from the far end. In a graph
  this is FIFO with the outputs listed in reverse order, so in any random model in
  which the law of the whole labelled graph is unchanged when the output list of
  every transaction is reversed (later spending following the relabelled coins),
  the two have the same law. They differ for accounts, where a balance keeps a
  history. Some authors reverse only the order of the inputs; if that order is
  uniform and independent of everything else, this variant also has the law of
  FIFO.
- **Proportional** (haircut): every output has the marked fraction of the pooled
  inputs.
- **Largest-first**: inputs and outputs are both sorted by size, largest first,
  and then matched as in FIFO. For accounts: the largest lot held is spent first.
- **Marked-to-largest** ("taint in, highest out"): the marked value fills the
  largest output, then the next.
- **Poison** (not conserving): if any input is marked, every output is marked in
  full.

Under FIFO and LIFO a coin is an ordered string of units, each marked or not; the
order is kept when the coin is spent, and the positions in partly marked initial
coins are part of the data.

<a id="s1"></a>
## 1. Proportional mixing only decreases spread (proved, any graph)

<a id="def-p"></a>For every convex function f on [0,1], the sum over unspent coins
of v f(p), where p is the marked fraction, never increases under the
proportional rule. A transaction replaces the inputs by outputs with total value
S that all have the fraction q = (sum v_i p_i)/S, and S f(q) <= sum v_i f(p_i)
by Jensen.

This is the usual averaging step (compare Chatterjee, Diaconis, Sly and Zhang).

No such monotonicity holds under FIFO: splitting a coin of value 2 whose first
unit is marked into two coins of value 1 raises the sum, for strictly convex f,
from 2 f(1/2) to f(1) + f(0). Such a coin arises by merging a marked and an
unmarked coin.

<a id="s2"></a>
## 2. Proportional is the average of rotated FIFO (proved, any graph)

Before cutting the pooled inputs of a transaction into outputs, rotate them: start
at a uniformly random unit of the pooled sequence and wrap around.<a id="def-rot"></a> Choose the
rotations independently of each other and of the graph. Then for every coin,

    E[marked value under rotated FIFO] = marked value under the proportional rule.

<a id="def-output"></a>*Proof.* Given the marked units of the inputs, each unit lands in output j with
probability w_j/S, so the conditional expectation of output j is (w_j/S) times
the marked value of the inputs. That map is linear, so induction over the graph
in order of creation gives the claim. []

A random order of the inputs without rotation is not enough: with inputs of value
1 (marked) and 3 and outputs of value 1 and 3, the first output expects 1/2 under
a random order and 1/4 under the proportional rule.

<a id="s3"></a>
## 3. FIFO and LIFO are the two extremes at a source (proved, any history)

<a id="def-source"></a>Let an account hold T marked units and nothing else at
time 0. Afterwards it receives only unmarked money and makes payments, in any
order and of any size. Write B_s for its balance, O_t for the total paid out by
time t and R_t for the marked value it still holds. Payments never exceed the
balance. A rule chooses the marked amount m carried by a payment x from a balance
B holding R marked, with max(0, x - (B - R)) <= m <= min(x, R). (Poison is not
such a rule.) Under **every** rule,

    max(T - O_t, 0)  <=  R_t  <=  min(T, min_{s<=t} B_s),

FIFO attains the left side at all times, and LIFO attains the right side at all
times.

*Proof.* At most O_t marked units have left, which gives the left bound. R_t is at
most B_t and never increases, which gives the right one. Under FIFO the marked
units are the oldest and leave first. Under LIFO they lie at the bottom of the
stack and are touched only when the balance falls below what remains of them. []

So the proportional rule, largest-first and any other choice lie between the two,
path by path. The right-hand bound is the lowest intermediate balance rule of the
law of trusts (*James Roscoe (Bolton) Ltd v Winder* [1915] 1 Ch 62).

Once marked value can come back to the account, R_t >= T - O_t still holds, but
FIFO need not attain the left side, the right bound can fail, and the order of the
rules can reverse. Suppose the account holds 1 marked unit, receives 1 unmarked,
pays 1 to B and then 1 to C, and B pays back what it received. It then holds 1
marked unit under FIFO, 1/2 under the proportional rule and 0 under LIFO, although
its balance has been 0.

<a id="s4"></a>
## 4. Three rates of release, and a limit law for LIFO (proved)

<a id="def-steps"></a>Take the account of section 3 and let each step be, with
probability 1/2 each, a deposit of an Exp(1) amount of unmarked money, or a
payment of a fraction beta of the balance, where 1 - beta = U^(1/b) with U
uniform on (0,1) and 0 < b < 2 (b = 1 is a uniform fraction). All draws are
independent.

- <a id="def-release"></a>FIFO releases everything in finite time. With D_t the total deposited by time t,
  the account has paid out T + D_t - B_t, so R_t = max(B_t - D_t, 0), which is 0
  from the first time D_t >= B_t on. The deposits grow like t/2 while a large
  initial balance decays like T exp(-t/(2b)), so this time is (1 + o(1)) 2b log T
  in probability as T -> infinity. (At t = (1-d) 2b log T the balance is still of
  order a positive power of T; at t = (1+d) 2b log T the part of the balance left
  from T is negligible and the rest is bounded in probability.)
- Proportional releases geometrically: R_t = T times the product of (1 - beta)
  over the payments, so (1/t) log R_t tends to -1/(2b). The mean falls more
  slowly: a step is a payment with probability 1/2 and E[1 - beta] = b/(b+1), so
  by independence E[R_t] = T ((2b+1)/(2b+2))^t.
- <a id="def-limit"></a>LIFO releases only polynomially:

      t^(2/b) R_t  ->  W   in distribution,   P(W > x) = exp(-kappa x^(b/2) / 4),

  where kappa = E[Y^(-b/2)] and Y is the stationary balance just after a deposit.
  Y is Gamma(1 + b/2) with rate 1/2, so kappa = 2^(-b/2) / Gamma(1 + b/2), and
  E[t^(2/b) R_t] -> Gamma(1 + 2/b) (4/kappa)^(2/b). For b = 1 this reads
  P(W > x) = exp(-sqrt(x) / (2 sqrt(2 pi))) and t^2 E[R_t] -> 16 pi.

<a id="def-chain"></a>*Proof of the LIFO statement.* Let Z_n be the balance just
before the n-th deposit and n_t the number of deposits up to time t. By section 3,
R_t is the smaller of T and the running minimum of the balance. The balance only
falls between deposits, so

    min(Z_1, ..., Z_{n_t+1})  <=  R_t  <=  min(Z_1, ..., Z_{n_t}),

and n_t = t/2 + o(t^(2/3)) with probability tending to 1. Next,
Z_{n+1} = (Z_n + D_n) P_n, where D_n is the n-th deposit and P_n is the product of
G factors U^(1/b), G being geometric with P(G = g) = 2^(-g-1). Hence
P(P_n = 1) = 1/2 and P(P_n <= x) = x^(b/2)/2 for x < 1. Consequently, as
eps -> 0,

    p_eps(z) := P(Z_{n+1} <= eps | Z_n = z) = (eps^(b/2)/2) (h(z) + o(1)),
    h(z) = E[(z + D)^(-b/2)] <= Gamma(1 - b/2),

uniformly in z, with D an Exp(1) variable: the event z + D <= eps has probability
at most eps = o(eps^(b/2)) and contributes o(1) to h(z), because b < 2.

<a id="def-kernel"></a>The kernel K of the chain Z satisfies
E[V(Z_{n+1}) | Z_n = z] <= r V(z) + 1 with V(z) = 1 + z and
r = E[P_n] = 1/2 + b/(2(b+2)) < 1, and K(z, dy) >= (1/2) e^(-y) dy on y > R for
every z in [0, R]. So K is geometrically ergodic on the space of functions with
finite norm sup |f|/V, and 1 is a simple eigenvalue isolated from the rest of the
spectrum. Let K_eps be K restricted to jumps into (eps, infinity). The norm of
K - K_eps is at most (1 + eps) sup p_eps, which tends to 0. By perturbation
theory K_eps has a simple eigenvalue lambda_eps near 1, with an eigen-measure
pi_eps of mass 1 that tends to the stationary law pi of Z, and

    P(Z_2, ..., Z_{n+1} > eps) = lambda_eps^n (1 + o(1))      (eps -> 0),

uniformly in n and in Z_1 from a compact set. Applying
pi_eps K_eps = lambda_eps pi_eps to the constant function gives
lambda_eps = 1 - pi_eps(p_eps) (compare Keller and Liverani). Since
pi(h) = E[Y^(-b/2)] = kappa, this is
lambda_eps = 1 - (eps^(b/2)/2) (kappa + o(1)). Now take eps = x t^(-2/b). Then
Z_1 > eps with probability tending to 1, and t^(2/3) eps^(b/2) -> 0, so both
bounds on R_t give P(t^(2/b) R_t > x) -> exp(-kappa x^(b/2)/4).

<a id="def-phi"></a>It remains to identify the law of Y. Whether the next step is a deposit does not
depend on the balance, so Z has in stationarity the law of the stationary balance
B of the step-by-step chain. The transform phi(l) = E[e^(-l B)] satisfies

    phi(l) = phi(l) / (2(1+l)) + (b / (2 l^b)) integral_0^l phi(s) s^(b-1) ds.

Differentiating, g(l) = phi(l) l^b (1+2l) / (2(1+l)) has
g'/g = b(1+l) / (l(1+2l)) = b/l - b/(1+2l), and phi(0) = 1 then gives
phi(l) = (1+l)(1+2l)^(-1-b/2). The balance just after a deposit is B plus an
independent Exp(1) amount, with transform (1+2l)^(-1-b/2).

<a id="def-tail"></a>The tail of W gives E[W]. For the convergence of the means we check uniform
integrability of t^(2/b) R_t. On the event n_t < t/4, which has exponentially
small probability, use R_t <= T; the contribution tends to 0. On n_t >= t/4, put
eps = x t^(-2/b). There are eps_0, c, C > 0 with
P(Z_2, ..., Z_{n+1} > eps) <= C (1 - c eps^(b/2))^n for all eps <= eps_0 and
Z_1 <= T, which at n near t/4 is at most C exp(-c x^(b/2)/4). For eps > T the
probability that R_t > eps is zero, and for eps_0 < eps <= T it is at most its
value at eps_0, a bound of the same form with a smaller c depending on T. So the
tails are bounded by C exp(-c' x^(b/2)), uniformly in t. []

<a id="s5"></a>
## 5. Exact decay of the proportional rule in the mixing model (proved)

<a id="def-mix"></a>N coins have values V times a Dirichlet(a, ..., a) vector. At
each step k coins, chosen uniformly, are merged and split into k coins with
Dirichlet(a, ..., a) shares. Here a > 0 and 2 <= k <= N, the rule is the
proportional one, the chosen coins and new shares are drawn independently of the
past, and the initial marked fractions p_i are fixed numbers, or random but
independent of the initial values (then D_0 in (ii) is E[D_0]). Then:

(i) at every time the vector of marked fractions is independent of the vector of
values, and it evolves as a *value-free* averaging process: the k chosen coins all
receive sum w_i p_i, with fresh weights w ~ Dirichlet(a, ..., a);

<a id="def-D"></a>(ii) with D = N sum p_i^2 - (sum p_i)^2,

    E[D_t] = D_0 lambda^t,    lambda = 1 - k(k-1)(Na+1) / ((ka+1) N (N-1)).

With equal values and equal shares (the limit a -> infinity),
lambda = 1 - (k-1)/(N-1). For k = N and any a, lambda = 0.

<a id="def-chosen"></a>*Proof.* (i) Let I be the chosen set and w = v_I / S its composition, S the total.
For a Dirichlet vector, w is Dirichlet(a, ..., a) and independent of S and of the
other values. Suppose the past compositions are independent of the current values.
Then they, the new composition w, and (S, other values) are mutually independent,
and the new values S times a fresh Dirichlet vector, together with the others, are
again Dirichlet and independent of all compositions used so far. The new fraction
of each chosen coin is sum w_i p_i.

(ii) Put q = sum w_i p_i over I. One has E[w_i^2] = (a+1)/(k(ka+1)) and
E[w_i w_j] = a/(k(ka+1)). This gives, with Q = sum over I of (p_i - mean_I p)^2,

    E[change of sum p^2]   = -(a k/(ka+1)) Q,
    E[change of (sum p)^2] =  (k/(ka+1)) Q.

Averaging over I, E[Q] = (k-1) D / (N(N-1)). Combine. []

The computation in (ii) is made at fixed p, so D_t / lambda^t is a nonnegative
martingale for the value-free process when lambda > 0. Its mean stays at D_0;
this does not say that a typical path stays near the mean.

<a id="def-generation"></a>At large N one *generation* (N/k transactions)
multiplies the spread by exp(-(k-1)a/(ka+1)).

For a = infinity and k = 2 this is the uniform averaging process (Aldous and
Lanoue); averaging over hyperedges is treated by Spiro.

<a id="s6"></a>
## 6. FIFO mixes only algebraically (conjecture, with a heuristic)

<a id="def-energy"></a>In the same model write
E = sum (t_i - theta v_i)^2 / v_i / (V theta (1 - theta)), with t_i the marked
value of coin i and theta the marked share; E = 1 when every coin starts wholly
marked or wholly unmarked. The inputs are taken in uniformly random order, each
initial coin is wholly marked with probability theta in (0,1) independently of its
value, and E is understood in expectation.

**Conjecture.** As N -> infinity and then tau -> infinity (tau in generations),
FIFO has E ~ (2k/(k-1)) / tau, the same constant for every a in (0, infinity).

<a id="def-pair"></a>*Why.* Follow two units at distance d inside one coin. A transaction separates
them only if one of its k-1 cuts falls between them, probability about (k-1)d/S.
The coin holding a given unit is size biased, the pooled value then is
Gamma(ka+1) with rate a, and E[1/S] = 1/k. So the pair survives tau generations
with probability about exp(-tau d (k-1)/k), and integrating over d (with
E[1/v] = 1 for the size-biased coin) gives 2k/((k-1) tau). What this leaves out is
a proof. The probability (k-1)d/S is exact at each position only for a = 1; for
other a it is an average over the position of the pair, and positions at
successive transactions are correlated, so one needs an ergodic average along the
history of a unit and a uniform integrability bound.

The limit a -> infinity is singular: with equal values the cuts fall exactly
between the old coins, and when all coins start wholly marked or unmarked FIFO
never mixes at all (the number of wholly marked coins is constant, E = 1 forever),
while the proportional rule mixes at the rate of section 5. The same is true of
largest-first and of marked-to-largest, since here too every output receives the
value of one whole input coin or is filled completely. So the limits
a -> infinity and tau -> infinity should not commute, with the number of
generations needed to see the constant growing with a.

<a id="s7"></a>
## 7. Poison in the mixing model (standard)

<a id="def-poison"></a>The number K of marked coins is a Markov chain: if J >= 1
of the k chosen coins are marked, K increases by k - J. It does not depend on
values. If the initial marked share tends to y_0 > 0 as N grows, the marked share
after tau generations tends in probability to the solution of
dy/dtau = (1-y) - (1-y)^k, y(0) = y_0, the logistic equation when k = 2 (Kurtz's
law of large numbers). This is the susceptible-infected epidemic.

## References

Sources of the rules. Poison and proportional ("haircut") tracing: M. Moser,
R. Bohme and D. Breuker, Towards risk scoring of Bitcoin transactions, in
*Financial Cryptography and Data Security*, LNCS 8438 (2014) 16-32,
doi:10.1007/978-3-662-44774-1_2. FIFO for Bitcoin: R. Anderson, I. Shumailov and
M. Ahmed, Making Bitcoin legal, in *Security Protocols XXVI*, LNCS 11286 (2018)
243-253, doi:10.1007/978-3-030-03251-7_29. Taint-in, highest-out and comparisons
of orderings: T. Tironsakkul, M. Maarek, A. Eross and M. Just, Probing the mystery
of cryptocurrency theft: an investigation into methods for taint analysis,
arXiv:1906.05754.

Mathematics.

- D. Aldous and D. Lanoue, A lecture on the averaging process, *Probability
  Surveys* 9 (2012) 90-102.
- S. Chatterjee, P. Diaconis, A. Sly and L. Zhang, A phase transition for
  repeated averages, *Annals of Probability* 50 (2022) 1-17, arXiv:1911.02756.
- G. Keller and C. Liverani, Rare events, escape rates and quasistationarity:
  some exact formulae, *Journal of Statistical Physics* 135 (2009) 519-534.
- T. G. Kurtz, Solutions of ordinary differential equations as limits of pure
  jump Markov processes, *Journal of Applied Probability* 7 (1970) 49-58.
- S. Spiro, An averaging process on hypergraphs, *Journal of Applied
  Probability* 59 (2022) 495-504, doi:10.1017/jpr.2021.67, arXiv:2004.13935.

## Notation

| symbol or name | meaning | section | defined at |
|---|---|---|---|
| v_i, w_j, S | input values, output values, their common total | [Setting](#setting) | [here](#def-values) |
| k, m (setting) | number of inputs, number of outputs | [Setting](#setting) | [here](#def-values) |
| FIFO, LIFO, proportional, largest-first, marked-to-largest, poison | tracing rules | [Setting](#setting) | [here](#def-rules) |
| p, p_i | marked fraction of a coin | [1](#s1) | [here](#def-p) |
| f, q | convex test function, pooled marked fraction of a transaction | [1](#s1) | [here](#def-p) |
| j | index of an output | [2](#s2) | [here](#def-output) |
| T | marked units held by the account at time 0 | [3](#s3) | [here](#def-source) |
| B_s, O_t, R_t | balance, total paid out, marked value still held | [3](#s3) | [here](#def-source) |
| m (section 3), x, B, R | marked amount in a payment x from balance B holding R marked | [3](#s3) | [here](#def-source) |
| beta, U, b | paid fraction, uniform variable, shape of the payment law | [4](#s4) | [here](#def-steps) |
| D_t (section 4) | total deposited by time t | [4](#s4) | [here](#def-release) |
| d (section 4) | small positive number | [4](#s4) | [here](#def-release) |
| W, kappa, Y | limit variable, its constant, stationary balance after a deposit | [4](#s4) | [here](#def-limit) |
| Z_n, n_t | balance before the n-th deposit, number of deposits | [4](#s4) | [here](#def-chain) |
| D_n, D, P_n, G | deposit, an Exp(1) variable, product of payment factors, their number | [4](#s4) | [here](#def-chain) |
| eps, p_eps, h | level, probability of falling below it in one step, its profile | [4](#s4) | [here](#def-chain) |
| K (section 4), K_eps, V(z), r, R (proof) | kernel of Z, its restriction, weight, drift rate, size of the small set | [4](#s4) | [here](#def-kernel) |
| lambda_eps, pi_eps, pi | leading eigenvalue and eigen-measure of K_eps, stationary law of Z | [4](#s4) | [here](#def-kernel) |
| B (end of section 4), phi, g, l, s | stationary balance, its Laplace transform, auxiliary function, variables | [4](#s4) | [here](#def-phi) |
| N, a, V | number of coins, Dirichlet parameter, total value | [5](#s5) | [here](#def-mix) |
| I, w, w_i, Q | chosen set, its composition or weights, spread inside it | [5](#s5) | [here](#def-chosen) |
| D, D_t (section 5) | spread of the marked fractions, after t transactions | [5](#s5) | [here](#def-D) |
| lambda | factor by which E[D] falls per transaction | [5](#s5) | [here](#def-D) |
| generation, tau | N/k transactions, time in generations | [5](#s5) | [here](#def-generation) |
| E (energy), t_i, theta | value-weighted spread, marked value of coin i, marked share | [6](#s6) | [here](#def-energy) |
| t, n | time in steps, number of deposit intervals | [4](#s4) | [here](#def-chain) |
| z, y (section 4) | starting and next balance of the chain | [4](#s4) | [here](#def-kernel) |
| eps_0, c, c', C | constants of the tail bound | [4](#s4) | [here](#def-tail) |
| E[...] | expectation | [2](#s2) | [here](#def-rot) |
| d (section 6) | distance between two units in a coin | [6](#s6) | [here](#def-pair) |
| K, J (section 7) | number of marked coins, marked coins among those chosen | [7](#s7) | [here](#def-poison) |
| y, y_0 | limiting marked share and its initial value | [7](#s7) | [here](#def-poison) |
