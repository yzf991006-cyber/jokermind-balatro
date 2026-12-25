"""Only fixtures and differential tests may access the underlying game."""
import itertools
import unittest

from jackdaw.core import Game, GameBuilder
from jackdaw.engine.actions import SelectBlind, PlayHand, CashOut, RedeemVoucher
from jackdaw.env.action_space import factored_to_engine_action as convert, get_action_mask

from baseline import F, DirectAdapter, Wrapper, environment, episode, hand_action, swaps


class Contract(unittest.TestCase):
    def setUp(self):
        self.env = environment()
        self.addCleanup(self.env.close)
        self.w = Wrapper(self.env)
        self.w.reset(70000001)

    def test_table_bypass(self):
        self.w.step(F(2))
        offered = {a.card_target for a in self.env._action_table if a.action_type == 0}
        all_sets = {c for n in range(1,6) for c in itertools.combinations(range(8),n)}
        self.assertEqual((len(offered),len(all_sets)),(200,218))
        for c in all_sets:
            self.assertTrue(self.env.offers(F(0,c)))
        self.assertFalse(self.env.offers(F(0,(1,0))))
        self.w.step(F(0,min(all_sets-offered)))
        self.assertEqual(self.w.counts["PlayHand"],1)

    def test_hand_identity(self):
        self.w.step(F(2))
        ids = [c["id"] for c in self.w.view["hand"]]
        target = ids[1:3]+ids[:1]+ids[3:]
        self.w.step(F(0,(0,3)),hand_order=target)
        self.assertEqual(self.w.actions[1:4],[F(17,entity_target=1),F(17,entity_target=2),F(0,(2,3))])
        self.assertEqual(self.w.phases.total(),2)

    def test_jokers_and_pins(self):
        with self.assertRaises(ValueError):
            swaps([0,1,2],[2,1,0],15,{1})
        for seed in range(70000000,70000010):
            self.w.reset(seed)
            from baseline import decide
            while not self.w.done:
                v = self.w.view
                if v["phase"]=="selecting_hand" and len(v["jokers"])>=2:
                    ids = [j["id"] for j in v["jokers"]]
                    before = len(self.w.actions)
                    self.w.step(F(0,(0,)),joker_order=ids[1::-1]+ids[2:])
                    self.assertEqual(self.w.actions[before],F(15,entity_target=1))
                    self.assertTrue(self.env.offers(F(9,entity_target=0)))
                    self.w.step(F(9,entity_target=0))
                    return
                self.w.step(decide(v,0))
        self.fail("missing two-joker fixture")

    def test_shortest(self):
        for p in itertools.permutations(range(5)):
            moves = swaps(range(5),p,17)
            self.assertEqual(len(moves),sum(a>b for a,b in itertools.combinations(p,2)))

    def test_forced_and_default(self):
        g = Game.new("b_red",1,"B02USE3")
        g.apply_setup({"op":"force_boss","key":"bl_final_bell"})
        g.step(SelectBlind())
        g.debug_add("c_strength")
        g.debug_add("j_joker")
        mask = get_action_mask(g)
        forced = mask.forced_card
        self.assertIsNotNone(forced)
        self.assertIn(forced,hand_action(g.player_view(123)).card_target)
        self.assertTrue(all(mask.type_mask[i] for i in (9,10,11,19,20)))
        use = convert(F(11,entity_target=0),g)
        self.assertEqual(use.target_indices,(forced,))
        g.step(use)

    def test_vouchers(self):
        for voucher in ("v_hieroglyph","v_petroglyph"):
            g = GameBuilder("b_red",seed="M1VCHR01").select_blind().money(100).chips(9999).build()
            g.step(PlayHand((0,)))
            snap = g.to_dict()
            snap["current_round"]["voucher"] = voucher
            g.replace_state(snap)
            g.step(CashOut())
            self.assertEqual(g.player_view(123)["shop"]["vouchers"][0]["key"],voucher)
            before = g.ante
            g.step(RedeemVoucher(0))
            self.assertEqual(g.ante,before-1)

    def test_replay(self):
        seed = 71000147
        row = episode(self.w,seed)
        self.assertEqual((row["won"],row["beaten"],row["cash"]),(1,24,23))
        self.assertEqual(row["atomic"],row["decisions"]+row["cash"])
        self.assertNotIn("round_eval",self.w.phases)
        direct = DirectAdapter()
        direct.reset("b_red",1,str(seed))
        for a in self.w.actions:
            direct.step(convert(a,direct.game))
        self.assertEqual(direct.game.state_hash(),self.env.game.state_hash())

    def test_pack_and_auto_cash(self):
        for seed in range(70000000,70000012):
            row = episode(self.w,seed)
            self.assertEqual(row["atomic"],row["decisions"]+row["cash"])
            if row["packs"]:
                self.assertTrue({"shop","blind_select","pack_opening","selecting_hand"} <= self.w.phases.keys())
                self.assertGreater(row["cash"],0)
                return
        self.fail("missing pack fixture")


if __name__ == "__main__":
    unittest.main(verbosity=2)
