"""Red/white public-information baseline. Run with the pinned repro93 environment."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import platform
from time import perf_counter

from jackdaw.env.action_space import ActionType, FactoredAction as F
from jackdaw.env.game_interface import DirectAdapter
from jackdaw.env.gymnasium_wrapper import BalatroGymnasiumEnv


def environment():
    if version("jackdaw") != "1.3.0":
        raise RuntimeError("Jackdaw 1.3.0 required")
    return BalatroGymnasiumEnv(DirectAdapter, back_keys=["b_red"], stakes=[1],
                               max_steps=2000, end_on_win=True)


def swaps(current, target, left, pinned=()):
    work = list(current)
    if sorted(work) != sorted(target) or len(set(work)) != len(work):
        raise ValueError("expected a permutation of public ids")
    moves = []
    for dst, key in enumerate(target):
        src = work.index(key)
        while src > dst:
            if work[src] in pinned or work[src-1] in pinned:
                raise ValueError("pinned joker")
            moves.append(F(left, entity_target=src))
            work[src-1], work[src] = work[src], work[src-1]
            src -= 1
    return moves


class Wrapper:
    def __init__(self, env):
        self.env = env
        self.counts = Counter()
        self.phases = Counter()
        self.done = False
        self.actions = []

    def reset(self, seed):
        self.__init__(self.env)
        self.env.reset(seed=seed)
        self.view = self.env.player_view()
        self.env.view_game()  # activate native ViewTracker for all later atomic steps
        self.info = {}
        self.terminated = self.truncated = False
        self.high = 1
        return self.view

    def atomic(self, action):
        if self.done or not self.env.offers(action):
            raise ValueError(f"not offered: {action} at {self.view['phase']}")
        _, reward, self.terminated, self.truncated, self.info = self.env.step_factored(action)
        self.done = self.terminated or self.truncated
        self.counts[ActionType(action.action_type).name] += 1
        self.actions.append(action)
        self.view = self.env.player_view()
        self.high = max(self.high, self.view["game"]["ante"])
        return reward

    def step(self, action, joker_order=None, hand_order=None):
        phase = self.view["phase"]
        if action.action_type in range(15, 19) or phase == "round_eval":
            raise ValueError("wrapper-only action")
        self.phases[phase] += 1
        reward = 0
        if hand_order is not None or joker_order is not None:
            if action.action_type != 0:
                raise ValueError("ordering requires PlayHand")
            selected = {self.view["hand"][i]["id"] for i in action.card_target}
            moves = []
            for area, order, left in (("jokers", joker_order, 15), ("hand", hand_order, 17)):
                if order is not None:
                    zone = self.view[area]
                    fixed = {c["id"] for c in zone if (c["stickers"] or {}).get("pinned")}
                    moves += swaps([c["id"] for c in zone], order, left, fixed)
            for move in moves:
                reward += self.atomic(move)
                if self.done:
                    return reward
            indices = tuple(i for i,c in enumerate(self.view["hand"]) if c["id"] in selected)
            if len(indices) != len(selected):
                raise RuntimeError("lost selected card")
            action = F(0, card_target=indices)
        reward += self.atomic(action)
        while not self.done and self.view["phase"] == "round_eval":
            reward += self.atomic(F(4))
        return reward


RANK = {str(i): i for i in range(2,11)}
RANK.update(Jack=11, Queen=12, King=13, Ace=14)


def hand_action(v):
    hand = v["hand"]
    ranks, suits = defaultdict(list), defaultdict(list)
    forced = []
    for i,c in enumerate(hand):
        if c["forced"]:
            forced.append(i)
        if c["rank"] and not c["debuff"]:
            ranks[RANK[c["rank"]]].append(i)
            suits[c["suit"]].append(i)
    groups = sorted(ranks.values(), key=lambda g:(len(g),RANK[hand[g[0]]["rank"]]), reverse=True)
    flush = max(suits.values(), key=len, default=[])
    pair = [g for g in groups if len(g)>=2]
    straight = next(([ranks[j][0] for j in range(r,r-5,-1)]
                     for r in range(14,5,-1) if all(j in ranks for j in range(r,r-5,-1))), [])
    play = True
    if pair and len(pair[0])>=4:
        chosen = pair[0][:5]
    elif len(pair)>=2 and len(pair[0])==3:
        chosen = pair[0]+pair[1][:2]
    elif len(flush)>=5:
        chosen = sorted(flush,key=lambda i:RANK[hand[i]["rank"]],reverse=True)[:5]
    elif straight:
        chosen = straight
    elif (len(pair)>=2 or (pair and len(pair[0])==3)) and len(flush)<4:
        chosen = sum(pair[:2],[])[:5]
    elif v["current_round"]["discards_left"]>0 and len(hand)>1:
        keep = flush if len(flush)>=3 else (pair[0] if pair else [])
        chosen = [i for i in range(len(hand)) if i not in keep][:5]
        play = not chosen
    else:
        chosen = sum(pair[:2],[])[:5] or (groups[0] if groups else [0])
    targets = list(dict.fromkeys(forced + chosen))[:5] or [0]
    return F(0 if play else 1, card_target=tuple(sorted(targets)))


def decide(v, shop_steps):
    phase = v["phase"]
    if phase == "blind_select":
        return F(2)
    if phase == "selecting_hand":
        return hand_action(v)
    room = len(v["jokers"]) < v["game"]["joker_slots"]
    if phase == "pack_opening":
        for i,c in enumerate(v["pack"]["cards"]):
            if room and (c["key"] or "").startswith("j_"):
                return F(14, entity_target=i)
        return F(7)
    if phase != "shop":
        raise ValueError(phase)
    if room and shop_steps < 29:
        for area, prefix, kind in (("jokers","j_",8),("boosters","p_buffoon",13)):
            for i,c in enumerate(v["shop"][area]):
                if (c["key"] or "").startswith(prefix) and c["cost"] <= v["game"]["dollars"]:
                    return F(kind, entity_target=i)
    return F(6)


def episode(w, seed):
    start = perf_counter()
    shop_steps = 0
    w.reset(seed)
    while not w.done:
        a = decide(w.view, shop_steps)
        shop_steps = shop_steps + 1 if w.view["phase"] in ("shop","pack_opening") else 0
        w.step(a)
    return dict(seed=seed, won=int(w.info["balatro/won"]), beaten=w.info["balatro/rounds_beaten"],
                skipped=w.counts["SkipBlind"], ante=w.high, truncated=int(w.truncated),
                refused=int("balatro/refused" in w.info), atomic=len(w.actions),
                decisions=w.phases.total(), tactical=w.phases["selecting_hand"],
                cash=w.counts["CashOut"], packs=w.counts["OpenBooster"],
                buys=w.counts["BuyCard"], seconds=round(perf_counter()-start,6))


def batch(seeds):
    w = Wrapper(environment())
    try:
        rows = []
        for seed in seeds:
            try:
                rows.append(episode(w, seed))
            except Exception as exc:
                raise RuntimeError(f"seed={seed}, step={len(w.actions)}") from exc
        return rows
    finally:
        w.env.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=int, default=71000000)
    p.add_argument("--n", type=int, default=1000)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    start = perf_counter()
    seeds = range(args.start,args.start+args.n)
    with ProcessPoolExecutor(args.workers) as pool:
        rows = [r for part in pool.map(batch,[seeds[i::args.workers] for i in range(args.workers)]) for r in part]
    elapsed = perf_counter()-start
    rows.sort(key=lambda r:r["seed"])
    n = len(rows)
    totals = {k:sum(r[k] for r in rows) for k in rows[0] if k not in ("seed","seconds","ante")}
    win = totals["won"]/n
    z = 1.959964
    radius = z*math.sqrt(win*(1-win)/n+z*z/(4*n*n))
    ci = [(win+z*z/(2*n)+sign*radius)/(1+z*z/n) for sign in (-1,1)]
    report = dict(jackdaw=version("jackdaw"),gymnasium=version("gymnasium"),python=platform.python_version(),
                  cpu=platform.processor(),logical_cpus=os.cpu_count(),workers=args.workers,
                  start=args.start,n=n,seconds=elapsed,totals=totals,win_rate=win,wilson95=ci,
                  mean_beaten=totals["beaten"]/n,episodes_s=n/elapsed,
                  rates={k:totals[k]/elapsed for k in ("atomic","decisions","tactical")})
    print(json.dumps(report,indent=2))
    if args.out:
        args.out.mkdir(parents=True,exist_ok=False)
        with (args.out/"episodes.csv").open("w",newline="") as f:
            writer = csv.DictWriter(f,fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        (args.out/"summary.json").write_text(json.dumps(report,indent=2))


if __name__ == "__main__":
    main()
