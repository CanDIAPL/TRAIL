import copy, importlib.util, pathlib, unittest
from unittest.mock import patch
spec=importlib.util.spec_from_file_location("gc",pathlib.Path(__file__).with_name("trail-tagged-gc-preview.py"))
gc=importlib.util.module_from_spec(spec);spec.loader.exec_module(gc)
def tag(n):return gc.TAG+f"{n:040x}"
def image(n):return "sha256:"+f"{n:064x}"
def state():
    return dict(current=tag(12),active=image(12),keep={image(i) for i in range(9,13)},refs={image(12)},free=gc.FLOOR-100,
        records={tag(i):dict(id=image(i),only_tag=True,when=i,age=50000) for i in range(1,13)})
class Tests(unittest.TestCase):
    def run_case(self, snapshots, *, apply=False, lock=lambda:True, failure=None,
                 seconds_left=lambda:float("inf"), journal=lambda _:None):
        it=iter(snapshots); calls=[]
        def cli(*args):
            calls.append(args)
            if failure=="timeout":raise TimeoutError()
            if failure=="still-tagged" and args[:2]==("image","ls"):return tag(1)
            return ""
        return gc.cleanup(lambda:next(it),cli,lock,apply,seconds_left,journal),calls
    def test_default_plan_only(self):
        out,calls=self.run_case([state()])
        self.assertEqual(out["planned"],[tag(i) for i in range(1,5)])
        self.assertEqual(calls,[])
    def test_floor(self):
        v=state();v["free"]=gc.FLOOR
        self.assertEqual(self.run_case([v],apply=True)[1],[])
    def test_exact_bounded_argv(self):
        out,calls=self.run_case([state() for _ in range(9)],apply=True)
        self.assertEqual(out["removed"],[tag(i) for i in range(1,5)])
        for i in range(4):
            self.assertEqual(calls[i*2],("image","rm","--no-prune",tag(i+1)))
            self.assertEqual(calls[i*2+1][2:4],("--filter","reference="+tag(i+1)))
    def test_reject_drift(self):
        for edit in [lambda s:s["refs"].add(image(1)),lambda s:s["keep"].add(image(1)),
                     lambda s:s["records"][tag(1)].update(id=image(99)),
                     lambda s:s["records"][tag(1)].update(only_tag=False),
                     lambda s:s.update(current=tag(11))]:
            with self.subTest(edit=edit):
                changed=state();edit(changed)
                with self.assertRaises(gc.Hold):self.run_case([state(),changed],apply=True)
    def test_hold_without_lock(self):
        with self.assertRaises(gc.Hold):self.run_case([state()],apply=True,lock=lambda:False)
    def test_no_automatic_replay(self):
        with self.assertRaises(TimeoutError):
            self.run_case([state(),state()],apply=True,failure="timeout")
    def test_exact_absence(self):
        with self.assertRaises(gc.Hold):
            self.run_case([state(),state()],apply=True,failure="still-tagged")
    def test_postcondition_checks(self):
        changed=state();changed["keep"].remove(image(9))
        with self.assertRaises(gc.Hold):self.run_case([state(),state(),changed],apply=True)
    def test_stop_at_floor(self):
        full=state();full["free"]=gc.FLOOR
        out,calls=self.run_case([state(),state(),full,full],apply=True)
        self.assertEqual(len(out["removed"]),1);self.assertEqual(len(calls),2)
    def test_critical_residual_is_a_hold(self):
        low=state();low["free"]=gc.CRITICAL-1
        for choices in ([low],[state(),low]):
            out,calls=self.run_case(choices,apply=True)
            self.assertEqual(out["state"],"critical-hold");self.assertEqual(calls,[])
    def test_slow_success_exhausts_verification_reserve(self):
        out,calls=self.run_case([state(),state()],apply=True,seconds_left=lambda:gc.POST_RESERVE-1)
        self.assertEqual(out["state"],"time-hold");self.assertEqual(calls,[])
    def test_one_success_then_budget_hold(self):
        budget=iter([gc.POST_RESERVE, gc.POST_RESERVE-1]); journal=[]
        out,calls=self.run_case([state(),state(),state(),state()],apply=True,
                               seconds_left=lambda: next(budget),journal=journal.append)
        self.assertEqual(out["state"],"time-hold")
        self.assertEqual([x["state"] for x in journal],["attempt","verified"]);self.assertEqual(len(calls),2)
    def test_uncertain_operation_has_a_receipt(self):
        journal=[]
        with self.assertRaises(TimeoutError):
            self.run_case([state(),state()],apply=True,failure="timeout",journal=journal.append)
        self.assertEqual([x["state"] for x in journal],["attempt","uncertain"])
        self.assertTrue(journal[-1]["doNotReplay"])
    def test_cli_uses_remaining_monotonic_budget(self):
        with patch.object(gc.subprocess,"run") as run:
            run.return_value.returncode=0
            run.return_value.stdout=""
            gc.docker_for(lambda:3.25)("info")
            self.assertEqual(run.call_args.kwargs["timeout"],3.25)
            with self.assertRaises(gc.Hold): gc.docker_for(lambda:.5)("info")
            self.assertEqual(run.call_count,1)
    def test_preview_cli_refuses_apply_before_host_access(self):
        with patch("sys.argv",["trail-tagged-gc-preview.py","--apply"]), patch.object(gc.os,"open") as op:
            with self.assertRaisesRegex(gc.Hold,"Automatic removal is disabled"):
                gc.main()
            op.assert_not_called()
if __name__=="__main__":unittest.main()
