"""Command line entry points for experiments and replay."""

from argparse import ArgumentParser
from pathlib import Path
from time import sleep

from .runner import DEFAULT_CONFIG, RunSpec, collect_runs, load_config, simulate

DEMO_CASES = {
    "normal": {},
    "hold-b": {"hold_b_grant_steps": 20},
    "lose-b": {"drop_first_b_grant": True},
    "block-b": {"block_b_grant": True},
}


class LiveViewer:
    def __init__(self):
        self.handle = None

    def is_running(self):
        return self.handle is None or self.handle.is_running()

    def update(self, backend, decision_dt):
        if self.handle is None:
            from mujoco import mjtCamera, viewer

            self.handle = viewer.launch_passive(backend.model, backend.data)
            with self.handle.lock():
                self.handle.cam.type = mjtCamera.mjCAMERA_FIXED
                self.handle.cam.fixedcamid = backend.model.camera("overview").id
        if self.handle.is_running():
            self.handle.sync()
            sleep(decision_dt)

    def close(self):
        if self.handle:
            self.handle.close()


def display(row):
    print(f"{row['run_id']:22} orders={row['completed_orders']}/{row['released_orders']}"
          f"  bits={row['sent_bits']:7}  C irrelevant={row['c_irrelevant_received']:3}"
          f"  B entering={row['b_enter_s']}  safety={'PASS' if row['safety_pass'] else 'FAIL'}")


def main():
    parser = ArgumentParser(description="Warehouse corridor C1 simulations")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="run one simulation")
    run.add_argument("--policy", default="E", choices=("F", "P", "E", "U"))
    run.add_argument("--period", type=int, default=10)
    run.add_argument("--seed", type=int, default=11)
    run.add_argument("--case", default="normal", choices=DEMO_CASES)
    run.add_argument("--viewer", action="store_true")
    run.add_argument("--out", default="outputs/run", type=Path)
    demo = commands.add_parser("demo", help="produce normal and injected-grant counterfactual traces")
    demo.add_argument("--out", default="outputs/demo", type=Path)
    batch = commands.add_parser("batch", help="compare paired communication policies across seeds")
    batch.add_argument("--out", default="outputs/batch", type=Path)
    for command in (run, demo, batch):
        command.add_argument("--config", type=Path, default=DEFAULT_CONFIG)

    render = commands.add_parser("render", help="render two saved decision traces in a side-by-side MP4")
    render.add_argument("--left", default="outputs/demo/normal", type=Path)
    render.add_argument("--right", default="outputs/demo/hold-b", type=Path)
    render.add_argument("--out", default="outputs/demo/c1-comparison.mp4", type=Path)
    args = parser.parse_args()

    if args.command == "render":
        from .replay import render_comparison

        render_comparison(args.left, args.right, args.out)
        return

    config = load_config(args.config)
    if args.command == "run":
        if args.period < 1:
            parser.error("--period must be positive")
        spec = RunSpec(args.case, args.policy, args.seed, args.period, DEMO_CASES[args.case])
        viewer = LiveViewer() if args.viewer else None
        try:
            row = simulate(config, spec, args.out, trace=True, viewer=viewer)
        finally:
            if viewer:
                viewer.close()
        display(row)
        if not row["safety_pass"]:
            raise SystemExit(1)
        return

    runs = []
    if args.command == "demo":
        jobs = [RunSpec(case, "E", 11, 10, profile) for case, profile in DEMO_CASES.items()]
    else:
        settings = config["experiments"]
        strategies = [("F", 1), *(("P", period) for period in settings["periods"]), ("E", 1), ("U", 1)]
        jobs = [
            RunSpec(case, policy, seed, period, profile, settings["start_jitter_steps"])
            for case, profile in settings["profiles"].items()
            for seed in settings["seeds"]
            for policy, period in strategies
        ]
    for spec in jobs:
        path = args.out / (spec.case if args.command == "demo" else spec.identifier)
        row = simulate(config, spec, path, trace=args.command == "demo")
        display(row)
        runs.append(row)
    collect_runs(args.out, runs)
    if any(not row["safety_pass"] for row in runs):
        raise SystemExit(1)
