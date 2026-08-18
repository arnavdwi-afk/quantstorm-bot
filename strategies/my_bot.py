# Name: Arnav
# College: MIT Manipal
# Roll Number: 251090051448

"""
QuantStorm 2026 -- Round 1: "Divided Oracle"
=============================================

Strategy summary
-----------------
S = sum of 40 +-1 coins, 20 mine / 20 theirs. Every quantity below is derived
directly from the payout formulas in RULEBOOK.md, not copied from anywhere.

1. Fair value of S (`_fair_value`):
       S_hat = k_mine (exact) + E[opponent's revealed sum]  (+ small blend of
       the opponent's own historical quote midpoints, which leak their info)
   Everything else (my unrevealed coins, coins unseen by both) is mean-zero
   and dropped from the point estimate.

2. Maker quoting (`quote`):
   The Maker-obligation payoff (Sec 7.2) simplifies algebraically to

       E[maker net] = MAKER_OBLIGATION * (q_w - p_w) - WIDTH_PREMIUM * (w - floor)

   where p_w = config.straddle_prob(r, w)                  (the *default*
   benchmark you are scored against), and q_w = config.straddle_prob(r, w,
   unseen=<your own unseen coin count>) is your *true* containment
   probability once your private information (FORESIGHT, etc.) is folded in.
   Both are exact, engine-provided quantities -- no normal approximation
   needed. We brute-force the small integer width range for the best score.

3. Negotiation (`respond`):
   Accept when the edge (fair value vs. quoted price) clears a minimum tick
   threshold; otherwise counter, shrinking legally toward fair value. On the
   final turn we explicitly compare ACCEPT vs. FORCE (midpoint, minus the
   2-tick forcing fee, plus/minus any TRICK_ROOM / STEALTH_ROCK shift we'd
   earn as the resulting seller) and take whichever nets more.

4. Auction bidding (`bid`):
   Each power's tick-value is estimated from the same payout formulas
   (FORESIGHT via the straddle_prob machinery weighted by how many rounds
   the information keeps paying off; TRICK_ROOM / STEALTH_ROCK via
   magnitude * P(forced fill); SUBSTITUTE via expected tail-loss beyond its
   cap). Converted to TE at the exact 12.5:1 rate implied by TE_SALVAGE=0.08,
   shaded down for first-price bidding, and reserve-capped so one round
   never burns the whole deal's budget.

5. TRANSFORM (`use_transform`):
   Defaults to decline (matches the engine's own safe fallback). Swaps only
   when we hold FORESIGHT this round and can see the opponent's revealed
   hand is clearly *more informative* (further from zero) than our own.

Tune the constants in the CONFIG block below using your own backtester runs
against strategies/{naive_ev,rational,adaptive_bidder}.py -- I don't have
access to engine.py / game_config.py to backtest this myself, so treat the
numbers here as reasoned starting points, not final-tuned values.
"""

from __future__ import annotations
import math
import random


class Bot:
    name = "DividedOracle"

    # ---------------------------------------------------------------
    # Tunable constants. All derived from the payout formulas in the
    # rulebook (see module docstring). Retune against the backtester.
    # ---------------------------------------------------------------
    TE_TO_TICK = 0.08                  # config.TE_SALVAGE
    TICK_TO_TE = 1.0 / TE_TO_TICK      # = 12.5
    MAKER_OBLIGATION = 3.0             # config.MAKER_OBLIGATION
    WIDTH_PREMIUM = 0.22               # config.WIDTH_PREMIUM
    FORCED_FEE = 2.0                   # config.FORCED_FILL_FEE

    BID_SHADE = 0.62                   # shade true value down (blind 1st-price auction)
    RESERVE_FRACTION = 0.55            # never commit more than this share of *remaining* TE to one round's power(s)
    P_FORCED_ESTIMATE = 0.32           # prior P(round ends in a forced midpoint fill)
    QUOTE_SIGNAL_WEIGHT = 0.15         # how much we trust the opponent's historical quote midpoints

    ACCEPT_MARGIN_TICKS = 0.6          # minimum edge required to accept mid-negotiation
    COUNTER_MARGIN_TICKS = 0.25        # minimum edge required to prefer forcing over accepting on the final turn

    # ---------------------------------------------------------------
    # Lifecycle
    # ---------------------------------------------------------------

    def reset(self, seat, config, seed):
        self.seat = seat
        self.config = config
        self.rng = random.Random(seed)

        self.te = config.TE_BUDGET
        self.round = 0

        self.powers_won = set()          # union of every power we've won this deal
        self.stealth_rock_owned = False

        # Best single FORESIGHT snapshot of the opponent's revealed coins.
        # We keep the *largest* sample rather than summing across rounds:
        # coins are anonymous and re-sampled without replacement each time,
        # so summing risks double-counting the same physical coin.
        self.best_foresight_sum = 0
        self.best_foresight_n = 0

        self.maker_rounds = None         # {1,3,5} or {2,4}, set from round 1's obs.is_maker

    # ---------------------------------------------------------------
    # Internal helpers
    # ---------------------------------------------------------------

    def _sync(self, obs):
        self.round = obs.round
        self.te = obs.te_mine
        if self.maker_rounds is None:
            self.maker_rounds = {1, 3, 5} if obs.is_maker else {2, 4}
        for p in obs.powers_mine:
            self.powers_won.add(p)
        if "STEALTH_ROCK" in obs.powers_mine:
            self.stealth_rock_owned = True
        if obs.foresight:
            n = len(obs.foresight)
            if n > self.best_foresight_n:
                self.best_foresight_n = n
                self.best_foresight_sum = sum(obs.foresight)

    def _my_unseen_count(self, r):
        own_unseen = max(0, 20 - 4 * r)
        opp_unseen = max(0, 20 - self.best_foresight_n)
        return own_unseen + opp_unseen

    def _opponent_quote_signal(self, obs):
        mids = [
            (c.open_bid + c.open_ask) / 2.0
            for c in obs.contracts
            if c.maker_seat != obs.seat
        ]
        if not mids:
            return None
        return sum(mids) / len(mids)

    def _fair_value(self, obs):
        k_mine = obs.k_mine
        opp_revealed_total = 4 * min(obs.round, 5)
        if self.best_foresight_n > 0:
            if self.best_foresight_n < opp_revealed_total:
                # partial sample (only happens round 5): extrapolate unbiasedly
                opp_est = self.best_foresight_sum * (opp_revealed_total / self.best_foresight_n)
            else:
                opp_est = self.best_foresight_sum
        else:
            opp_est = 0.0

        base = k_mine + opp_est
        sig = self._opponent_quote_signal(obs)
        if sig is not None:
            base = (1 - self.QUOTE_SIGNAL_WEIGHT) * base + self.QUOTE_SIGNAL_WEIGHT * sig
        return base

    def _shift_for_me(self, obs, i_will_be_short):
        mine, theirs = obs.powers_mine, obs.powers_theirs
        my_mag = (3 if "TRICK_ROOM" in mine else 0) + (2 if "STEALTH_ROCK" in mine else 0)
        their_mag = (3 if "TRICK_ROOM" in theirs else 0) + (2 if "STEALTH_ROCK" in theirs else 0)
        short_mag = my_mag if i_will_be_short else their_mag
        long_mag = their_mag if i_will_be_short else my_mag
        return short_mag - long_mag

    # ---------------------------------------------------------------
    # Power valuation (ticks) for the blind TE auction
    # ---------------------------------------------------------------

    def _value_power(self, power, obs):
        r = obs.round
        cap = obs.spread_cap
        cur_unseen = self._my_unseen_count(r)

        if power == "FORESIGHT":
            opp_revealed = 4 * r
            gain_n = max(0, min(16, opp_revealed) - self.best_foresight_n)
            if gain_n <= 0:
                return 0.2  # we've effectively already seen this much
            new_unseen = max(0, cur_unseen - gain_n)
            q_before = self.config.straddle_prob(r, cap, unseen=cur_unseen)
            q_after = self.config.straddle_prob(r, cap, unseen=new_unseen)
            delta_q = max(0.0, q_after - q_before)
            persistence = 6 - r  # this info keeps paying off every remaining round
            return self.MAKER_OBLIGATION * delta_q * persistence * 0.9

        if power == "TRICK_ROOM":
            return 3.0 * self.P_FORCED_ESTIMATE

        if power == "STEALTH_ROCK":
            rounds_left = 6 - r  # this round through round 5, inclusive
            return 2.0 * self.P_FORCED_ESTIMATE * rounds_left

        if power == "SUBSTITUTE":
            sd = math.sqrt(max(cur_unseen, 1))
            return max(0.0, 0.4 * (sd - 2.0))  # rough expected shortfall beyond the cap

        if power == "TRANSFORM":
            return 0.5  # pure optionality, free to decline later

        return 0.0

    # ---------------------------------------------------------------
    # Required interface
    # ---------------------------------------------------------------

    def bid(self, obs, offered):
        self._sync(obs)
        remaining = obs.te_mine
        if remaining <= 0 or not offered:
            return {}

        n = max(1, len(offered))
        bids = {}
        for power in offered:
            value_ticks = self._value_power(power, obs)
            value_te = value_ticks * self.TICK_TO_TE
            raw_bid = value_te * self.BID_SHADE
            cap_reserve = remaining * self.RESERVE_FRACTION / n
            amount = int(max(0, min(raw_bid, cap_reserve)))
            if amount > 0:
                bids[power] = amount
        return bids

    def quote(self, obs):
        self._sync(obs)
        r = obs.round
        mu = self._fair_value(obs)
        cur_unseen = self._my_unseen_count(r)

        final_cap = obs.final_cap
        spread_cap = obs.spread_cap

        best_w, best_score = final_cap, -1e18
        for w in range(final_cap, spread_cap + 1):
            p_w = self.config.straddle_prob(r, w)
            q_w = self.config.straddle_prob(r, w, unseen=cur_unseen)
            score = self.MAKER_OBLIGATION * (q_w - p_w) - self.WIDTH_PREMIUM * (w - final_cap)
            if score > best_score:
                best_score, best_w = score, w

        w = best_w
        bid_px = int(round(mu)) - w // 2
        bid_px = max(-40, min(bid_px, 40 - w))
        ask_px = bid_px + w
        return (bid_px, ask_px)

    def respond(self, obs, quote, turn):
        self._sync(obs)
        bid_px, ask_px = quote
        mu = self._fair_value(obs)

        buy_edge = mu - ask_px    # profit if we ACCEPT_BUY (go long at ask)
        sell_edge = bid_px - mu   # profit if we ACCEPT_SELL (go short at bid)

        is_last_turn = (turn == obs.n_turns)

        if is_last_turn:
            shift_if_short = self._shift_for_me(obs, i_will_be_short=True)
            mid = (bid_px + ask_px) // 2 + shift_if_short
            force_edge = (mid - mu) - self.FORCED_FEE  # we'd be short: profit = price - S, minus our fee

            options = {"BUY": buy_edge, "SELL": sell_edge, "FORCE": force_edge}
            best = max(options, key=options.get)

            if best == "FORCE" and force_edge > self.COUNTER_MARGIN_TICKS:
                new_w = max(obs.final_cap, (ask_px - bid_px) - 1)
                center = (bid_px + ask_px) // 2
                nb = center - new_w // 2
                na = nb + new_w
                return ("COUNTER", nb, na)
            return "ACCEPT_BUY" if options["BUY"] >= options["SELL"] else "ACCEPT_SELL"

        if buy_edge >= self.ACCEPT_MARGIN_TICKS and buy_edge >= sell_edge:
            return "ACCEPT_BUY"
        if sell_edge >= self.ACCEPT_MARGIN_TICKS and sell_edge > buy_edge:
            return "ACCEPT_SELL"

        max_w = min(ask_px - bid_px, max(obs.final_cap, (ask_px - bid_px) - 1))
        target_center = min(max(mu, bid_px), ask_px)
        nb = int(round(target_center)) - max_w // 2
        na = nb + max_w
        if nb < bid_px:
            nb, na = bid_px, bid_px + max_w
        if na > ask_px:
            na, nb = ask_px, ask_px - max_w
        return ("COUNTER", nb, na)

    def use_transform(self, obs):
        self._sync(obs)
        if not obs.foresight:
            return False

        r = obs.round
        my_sum = obs.k_mine
        opp_sample_sum = sum(obs.foresight)
        opp_sample_n = len(obs.foresight)
        if opp_sample_n == 0:
            return False

        opp_revealed_total = 4 * r
        opp_est = opp_sample_sum * (opp_revealed_total / opp_sample_n)

        # Swap only if the opponent's hand is clearly *more informative*
        # (further from zero) than ours -- we take it over, they inherit
        # our comparatively uninformative one.
        return abs(opp_est) > abs(my_sum) + 2