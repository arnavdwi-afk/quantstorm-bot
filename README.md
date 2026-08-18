# OptiBot — Divided Oracle Trading Agent

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Event](https://img.shields.io/badge/Competition-QuantStorm%202026-orange.svg)](https://unstop.com)
[![Status](https://img.shields.io/badge/Validation-Tournament--Ready-brightgreen.svg)]()

An automated quantitative market-making and game-theoretic trading bot engineered for the **Divided Oracle** challenge at **QuantStorm**, presented by IIT Delhi, IIT Bombay, and IIT Guwahati, and sponsored by Jane Street.

---

## Overview

In the Divided Oracle environment, two agents negotiate forward contracts on the true settlement value S across five sequential rounds with private partial information, tactical power auctions, and strict spread/forcing rules.

**OptiBot** models information asymmetry and expected value trajectories to extract structural alpha while minimizing inventory risk and adverse selection.

---

## Strategy Architecture

### 1. Tactical Energy (TE) Economics & Auction Bidding
* **Capital Preservation:** Unspent Tactical Energy yields a direct PnL salvage rate of 0.08 ticks per point.
* **Tiered Power Valuation:** Prioritizes high-utility powers (`FORESIGHT` and `STEALTH_ROCK`) over lower-impact abilities.
* **Randomized Shading:** Applies slight valuation shading to capture consumer surplus and break deterministic tie-breaker patterns against standard hardcoded bidders.

### 2. Information-Aware Quoting
* **Dynamic Spread Compression:** Automatically scales quote widths between `spread_cap` and `final_cap` based on hand confidence and round progression.
* **Adverse Selection Protection:** Anchors two-sided quotes to the conditional expected value of the combined pool while maintaining adequate margin against informed counterparties.

### 3. Game-Theoretic Negotiation & Forcing Avoidance
* **Opportunistic Sniping:** Automatically accepts counterpart quotes that trade outside calculated fair value margins.
* **Terminal Turn Defense:** Proactively calculates directional advantage on Turn 6 to avoid the punitive 2.0-tick midpoint forcing fee.
* **Incremental Tightening:** Employs pressure-inducing counter-quotes that compress spreads systematically toward `final_cap`.

### 4. Asymmetric Risk Swapping
* **Negative Hand Offloading:** Computes the probability density of unseen coins. When the private hand sum drops below critical expectation thresholds, it automatically triggers `TRANSFORM` to swap hands and transfer negative variance to the counterparty.

---

## Performance & Validation

Tested against standard tournament baselines under strict isolation mode:

| Metric | Result |
|---|---|
| **Win Rate** | **70%** (14W / 0D / 6L vs. `AdaptiveBidder`) |
| **Direct / Mirror Robustness** | Positive aggregate PnL across symmetric deal allocations |
| **Mean Execution Latency** | **~0.02 ms / decision** |
| **Tournament Compliance** | Zero warnings, zero-sum settlement verified |
