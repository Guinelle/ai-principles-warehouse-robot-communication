"""Command line entry points for experiments and replay."""

from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import sleep
import json

from .fleet import FleetCase
from .runner import DEFAULT_CONFIG, RunSpec, collect_runs, load_config, simulate, write_csv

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
    situation = (f"  B entering={row['b_enter_s']}" if row["b_enter_s"] is not None
                 else f"  backlog={row['backlog']}")
    print(f"{row['run_id']:22} orders={row['completed_orders']}/{row['released_orders']}"
          f"  bits={row['sent_bits']:7}{situation}"
          f"  safety={'PASS' if row['safety_pass'] else 'FAIL'}", flush=True)


def fleet_batch(args, parser):
    settings = json.loads(args.config.read_text(encoding="utf-8"))
    cases = args.case or list(settings["cases"])
    if args.workers < 1 or not cases or any(name not in settings["cases"] for name in cases):
        parser.error("Fleet cases must be defined in the config and --workers must be positive")
    periods = dict.fromkeys(settings["periods"])
    seeds = dict.fromkeys(args.seed or settings["seeds"])
    if not seeds or any(period < 1 for period in periods):
        parser.error("A fleet batch needs at least one seed and positive broadcast periods")
    config = load_config(args.config.parent / settings["base_config"])
    config.update(duration_steps=settings["duration_steps"], fleet=settings)
    strategies = [("F", 1), *(("P", period) for period in periods), ("E", 1), ("U", 1)]
    jobs = []
    for name in dict.fromkeys(cases):
        case = settings["cases"][name]
        fleet = FleetCase(name, case["vehicles"], case["release_period_steps"], settings["release_jitter_steps"],
                          args.request_point)
        for seed in seeds:
            for policy, period in strategies:
                if args.policy is None or args.policy == policy:
                    jobs.append((RunSpec(name, policy, seed, period, case.get("profile", {})), fleet))
    runs = []
    if args.workers == 1:
        for spec, fleet in jobs:
            row = simulate(config, spec, args.out / spec.identifier, fleet=fleet, trace=args.trace)
            runs.append(row)
            display(row)
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(simulate, config, spec, args.out / spec.identifier,
                                   fleet=fleet, trace=args.trace) for spec, fleet in jobs]
            for future in futures:
                row = future.result()
                runs.append(row)
                display(row)
    collect_runs(args.out, runs)
    if any(not row["safety_pass"] for row in runs):
        raise SystemExit(1)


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

    fleet = commands.add_parser("fleet", help="run continuous-order trials with variable fleet size and demand")
    fleet.add_argument("--config", type=Path, default=DEFAULT_CONFIG.with_name("c1_fleet.json"))
    fleet.add_argument("--out", type=Path, default="outputs/fleet")
    fleet.add_argument("--case", action="append")
    fleet.add_argument("--policy", choices=("F", "P", "E", "U"))
    fleet.add_argument("--seed", type=int, action="append")
    fleet.add_argument("--workers", type=int, default=1)
    fleet.add_argument("--trace", action="store_true")
    fleet.add_argument("--request-point", choices=("bay", "gate"), default="bay")

    timing = commands.add_parser("timing", help="split fleet corridor reservations into measured stages")
    timing.add_argument("--runs", type=Path, action="append", required=True)
    timing.add_argument("--out", type=Path, default="outputs/timing")
    timing.add_argument("--case", action="append", default=[])
    timing.add_argument("--policy", choices=("F", "P", "E", "U"), default="E")

    blockage = commands.add_parser("e12", help="compare a blocked road with local observation and with sharing")
    blockage.add_argument("--config", type=Path, default=DEFAULT_CONFIG.with_name("e12_demo.json"))
    blockage.add_argument("--out", type=Path, default="outputs/e12")

    render = commands.add_parser("render", help="render paired C1 demonstrator or E12 traces in a side-by-side MP4")
    render.add_argument("--left", default="outputs/demo/normal", type=Path)
    render.add_argument("--right", default="outputs/demo/hold-b", type=Path)
    render.add_argument("--out", default="outputs/demo/c1-comparison.mp4", type=Path)
    args = parser.parse_args()

    if args.command == "fleet":
        fleet_batch(args, parser)
        return
    if args.command == "timing":
        from .timing import analyze_timing

        groups, pairs = analyze_timing(args.runs, args.out, cases=args.case, policy=args.policy)
        print(f"Exported {len(groups)} timing groups and {len(pairs)} request-point pairs to {args.out}")
        return
    if args.command == "e12":
        from .blockage import run_blockage

        config = json.loads(args.config.read_text(encoding="utf-8"))
        outcomes = [run_blockage(config, shared, args.out / name)
                    for shared, name in ((False, "local-only"), (True, "shared"))]
        write_csv(args.out / "runs.csv", outcomes, tuple(outcomes[0]))
        local, shared = outcomes
        if local["transport_complete"] and shared["transport_complete"]:
            difference = {
                "method": "shared", "reference": "local-only",
                "reroute_delta_s": round(shared["rerouted_s"] - local["rerouted_s"], 6),
                "delivery_delta_s": round(shared["order_completed_s"] - local["order_completed_s"], 6),
                "distance_delta_m": round(shared["distance_m"] - local["distance_m"], 6),
                "sent_bits_delta": shared["sent_bits"] - local["sent_bits"],
            }
            write_csv(args.out / "paired.csv", [difference], tuple(difference))
        for row in outcomes:
            print(f"{row['case_id']}: reroute={row['rerouted_s']} s, delivery={row['order_completed_s']} s,"
                  f" distance={row['distance_m']} m, send={row['sent_bits']} bits")
        if any(not row["safety_pass"] or not row["transport_complete"] for row in outcomes):
            raise SystemExit(1)
        return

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
