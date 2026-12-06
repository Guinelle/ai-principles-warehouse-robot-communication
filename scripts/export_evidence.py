"""Copy the report evidence from generated runs, or verify a checked-out bundle."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"
OUTPUTS = ROOT / "outputs"

FILES = {
    "c1-demo/runs.csv": "demo/runs.csv",
    "c1-policies/runs.csv": "batch/runs.csv",
    "c1-policies/paired.csv": "batch/paired.csv",
    "c1-fleet/runs.csv": "fleet/runs.csv",
    "c1-fleet/paired.csv": "fleet/paired.csv",
    "c1-gate/original-timing.csv": "timing-baseline/stages.csv",
    "c1-gate/bay-runs.csv": "gate-study/bay/runs.csv",
    "c1-gate/gate-runs.csv": "gate-study/gate/runs.csv",
    "c1-gate/stages.csv": "gate-study/timing/stages.csv",
    "c1-gate/crossings.csv": "gate-study/timing/crossings.csv",
    "c1-gate/paired.csv": "gate-study/timing/paired.csv",
    "e12/runs.csv": "e12/runs.csv",
    "e12/paired.csv": "e12/paired.csv",
    "media/c1-comparison.mp4": "demo/c1-comparison.mp4",
    "media/c1-comparison.png": "demo/c1-comparison.png",
    "media/e12-comparison.mp4": "e12/e12-comparison.mp4",
    "media/e12-comparison.png": "e12/e12-comparison.png",
    "media/c1-gate-summary.png": "gate-study/timing/summary.png",
    **{f"c1-demo/{case}/{name}": f"demo/{case}/{name}"
       for case in ("normal", "hold-b", "lose-b", "block-b")
       for name in ("manifest.json", "actions.csv", "packets.csv", "deliveries.csv")},
    **{f"e12/{case}/{name}": f"e12/{case}/{name}"
       for case in ("local-only", "shared")
       for name in ("manifest.json", "actions.csv", "packets.csv", "deliveries.csv")},
}


def describe(name, source, content):
    return {"path": name, "source": f"outputs/{source}", "bytes": len(content),
            "sha256": sha256(content).hexdigest()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check the published evidence without generated outputs")
    args = parser.parse_args()
    manifest = EVIDENCE / "manifest.json"
    items = sorted(FILES.items())
    expected = {"schema_version": 1, "files": []}
    if args.check:
        for name, source in items:
            expected["files"].append(describe(name, source, (EVIDENCE / name).read_bytes()))
        if json.loads(manifest.read_text(encoding="utf-8")) != expected:
            raise SystemExit("Exported evidence differs from its manifest.")
        print(f"Verified {len(items)} evidence files.")
        return

    missing = [f"outputs/{source}" for _, source in items if not (OUTPUTS / source).is_file()]
    if missing:
        raise SystemExit("Generate the missing experiment files first:\n" + "\n".join(missing))
    for name, source in items:
        content = (OUTPUTS / source).read_bytes()
        target = EVIDENCE / name
        if target.suffix in (".csv", ".json"):
            content = content.replace(b"\r\n", b"\n")
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(content)
        expected["files"].append(describe(name, source, content))
    manifest.write_text(json.dumps(expected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Exported {len(items)} evidence files to {EVIDENCE}.")


if __name__ == "__main__":
    main()
