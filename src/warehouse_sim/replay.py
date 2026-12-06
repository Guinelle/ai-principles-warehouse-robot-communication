"""Render an evidence-backed comparison from recorded MuJoCo poses."""

from collections import defaultdict
from hashlib import sha256
from math import radians, tan
import csv
import json

from imageio_ffmpeg import write_frames
from PIL import Image, ImageDraw, ImageFont
import mujoco

from .backend_mujoco import Backend
from .runner import ROOT

PANEL_WIDTH, SCENE_HEIGHT = 688, 360
WIDTH, HEIGHT = 1440, 616
BG, PANEL, WHITE, DIM = "#0a111a", "#151f2a", "#edf3f7", "#a2b5c3"
COLORS = {"A": "#65baff", "B": "#ff856d", "C": "#6fe2ad", "C1": "#f0c170"}
STATE = {
    "ready": "Ready", "approach": "To entry", "waiting": "Waiting for grant",
    "authorized": "Granted / merging", "crossing": "In C1", "departing": "C1 cleared",
    "bypass": "On bypass", "delivered": "Delivered",
    "observing": "Observing E12", "to_branch": "Approaching junction", "probing": "Checking E12",
    "backtracking": "Returning to junction", "detour": "On alternate route",
}


def rows(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


class RecordedRun:
    def __init__(self, directory):
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("fleet"):
            raise ValueError("Comparison video accepts the three-vehicle C1 demonstrator and E12")
        self.case = manifest["case_id"]
        self.scenario = manifest.get("scenario", "C1")
        self.dt = manifest["decision_dt_s"]
        hold = manifest.get("profile", {}).get("hold_b_grant_steps", 0)
        self.title = f"B GRANT DELAY  /  +{hold * self.dt:.1f} s" if hold else self.case.upper()
        model_path = directory / manifest["model_file"] if "model_file" in manifest else ROOT / manifest["model"]
        expected_hash = manifest.get("model_sha256")
        if expected_hash and sha256(model_path.read_bytes()).hexdigest() != expected_hash:
            raise ValueError(f"MJCF has changed since recording {directory}")
        self.backend = Backend(model_path, manifest["agents"])
        if self.scenario == "E12":
            self.title = "A SHARES BLOCKAGE" if self.case == "shared" else "LOCAL OBSERVATION ONLY"
        self.poses = defaultdict(dict)
        for row in rows(directory / "trajectory.csv"):
            self.poses[int(row["decision_step"])][row["agent"]] = row
        if not self.poses:
            raise ValueError(f"No trajectory poses in {directory}")
        self.summary = rows(directory / "runs.csv")[0]
        packets = {row["msg_id"]: row for row in rows(directory / "packets.csv")}
        deliveries = rows(directory / "deliveries.csv")
        events = (
            (int(row["delivered_step"]), packets[row["msg_id"]]["type"],
             packets[row["msg_id"]]["sender"], row["receiver"])
            for row in deliveries
            if row["disposition"] == "protocol" and packets[row["msg_id"]]["type"] != "REQUEST"
        )
        self.events = sorted(events, key=lambda event: (event[0], event[1] == "GRANT"))
        finish = [int(row["decision_step"]) for row in rows(directory / "actions.csv")
                  if row["event"] == "order_completed"]
        self.last_step = max(self.poses)
        if self.summary["transport_complete"] == "True":
            self.last_step = min(self.last_step, max(finish) + round(1.2 / self.dt))

    def scene(self, step, renderer):
        frame = self.poses[min(step, max(self.poses))]
        model, data = self.backend.model, self.backend.data
        for name, row in frame.items():
            for joint, axis in zip(self.backend.joints[name], "xy", strict=True):
                data.qpos[joint.qposadr[0]] = float(row[axis])
        data.time = step * self.dt
        mujoco.mj_forward(model, data)
        renderer.update_scene(data, camera="overview")
        return Image.fromarray(renderer.render()), frame

    def project(self, point):
        model, data = self.backend.model, self.backend.data
        camera = model.camera("overview").id
        local = data.cam_xmat[camera].reshape(3, 3).T @ (point - data.cam_xpos[camera])
        scale = 0.5 * SCENE_HEIGHT / (-local[2] * tan(radians(model.cam_fovy[camera]) * 0.5))
        return PANEL_WIDTH * 0.5 + local[0] * scale, SCENE_HEIGHT * 0.5 - local[1] * scale


def badge(draw, x, y, label, color, font):
    width = round(draw.textlength(label, font=font)) + 14
    draw.rounded_rectangle((x - width / 2, y - 11, x + width / 2, y + 11),
                           radius=6, fill=color, outline="#101820", width=1)
    draw.text((x, y), label, anchor="mm", font=font, fill="#0a111a")


def paint_panel(canvas, run, renderer, step, origin, title, accent, fonts):
    _, label, small = fonts
    x, y = origin
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((x, y, x + PANEL_WIDTH, y + 484), radius=12, fill=PANEL)
    draw.text((x + 16, y + 13), title, font=label, fill=accent)
    image, frames = run.scene(step, renderer)
    base_y = y + 44
    canvas.paste(image, (x, base_y))
    for name, row in frames.items():
        px, py = run.project((float(row["x"]), float(row["y"]), 0.46))
        badge(draw, x + px, base_y + py, name, COLORS[name], small)
    if run.scenario == "E12":
        obstacle = run.backend.model.geom("e12_blocker").pos
        ox, oy = run.project((float(obstacle[0]), float(obstacle[1]), 1.05))
        badge(draw, x + ox, base_y + oy, "E12 BLOCKED", COLORS["B"], small)
    else:
        radio_x, radio_y = run.project((0.0, -0.58, 0.92))
        badge(draw, x + radio_x, base_y + radio_y, "C1", COLORS["C1"], small)
    for index, name in enumerate(frames):
        dx = x + 16 + index * 223
        draw.text((dx, y + 416), name, font=label, fill=COLORS[name])
        draw.text((dx + 23, y + 419), STATE[frames[name]["state"]], font=small, fill=WHITE)
    draw.line((x + 16, y + 445, x + PANEL_WIDTH - 16, y + 445), fill="#314151")
    most_recent = next((event for event in reversed(run.events) if event[0] <= step), None)
    caption = "LAST ROAD REPORT" if run.scenario == "E12" else "LAST CONTROL DELIVERY"
    draw.text((x + 16, y + 459), caption, font=small, fill=DIM)
    if most_recent:
        sent, kind, sender, receiver = most_recent
        name = f"{sent * run.dt:5.1f} s   {sender} > {receiver}   {kind}"
        draw.text((x + PANEL_WIDTH - 16, y + 459), name, font=small, fill=accent, anchor="ra")


def render_comparison(left_path, right_path, output):
    left, right = (RecordedRun(path) for path in (left_path, right_path))
    if left.dt != right.dt or left.scenario != right.scenario:
        raise ValueError("Both traces must use the same scenario and decision timestep")
    output.parent.mkdir(exist_ok=True, parents=True)
    video = write_frames(str(output.resolve()), (WIDTH, HEIGHT), fps=1 / left.dt,
                         codec="libx264", quality=7, pix_fmt_out="yuv420p",
                         macro_block_size=2, ffmpeg_log_level="error", output_params=["-movflags", "+faststart"])
    fonts = tuple(ImageFont.load_default(size=size) for size in (28, 19, 15))
    if left.scenario == "E12":
        comparison_step = round((max(float(run.summary["rerouted_s"] or "0") for run in (left, right)) + .6) / left.dt)
        heading = "WAREHOUSE E12"
        subtitle = "Blocked road   /   Recorded MuJoCo trajectory"
        footer = "A observes the obstruction   /   B carries the same order in both runs"
        note = "Upper lane is the alternate route"
    else:
        comparison_step = round((float(left.summary["b_grant_s"] or "0") + 0.9) / left.dt)
        heading = "WAREHOUSE C1"
        subtitle = "Narrow-lane handoff   /   Recorded MuJoCo trajectory"
        footer = "A and B share C1   /   C carries an independent order on the bypass"
        note = "Yellow bars mark C1 boundaries"
    colors = ("#7fdcca", "#ffc078")
    video.send(None)
    try:
        with (
            mujoco.Renderer(left.backend.model, SCENE_HEIGHT, PANEL_WIDTH) as left_renderer,
            mujoco.Renderer(right.backend.model, SCENE_HEIGHT, PANEL_WIDTH) as right_renderer,
        ):
            for step in range(max(left.last_step, right.last_step) + 1):
                canvas = Image.new("RGB", (WIDTH, HEIGHT), BG)
                draw = ImageDraw.Draw(canvas)
                draw.text((24, 15), heading, font=fonts[0], fill=WHITE)
                draw.text((24, 54), subtitle, font=fonts[2], fill=DIM)
                draw.text((WIDTH - 24, 31), f"{step * left.dt:05.1f} s",
                          anchor="ra", font=fonts[0], fill=WHITE)
                paint_panel(canvas, left, left_renderer, step, (24, 86), left.title, colors[0], fonts)
                paint_panel(canvas, right, right_renderer, step, (728, 86), right.title, colors[1], fonts)
                draw.text((24, 585), footer, font=fonts[2], fill=DIM)
                draw.text((WIDTH - 24, 585), note, anchor="ra", font=fonts[2], fill=DIM)
                video.send(canvas.tobytes())
                if step == comparison_step:
                    canvas.save(output.with_suffix(".png"))
    finally:
        video.close()
    print(f"Saved {output}")
