"""Render an offline terminal walkthrough from the bundled fixture."""

from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont

from leadflow.config import Settings
from leadflow.core.pipeline import Pipeline


def render() -> None:
    with TemporaryDirectory() as root:
        cfg = Settings(
            data_dir=Path(root),
            ai_enabled=False,
            web_enabled=False,
            live_hubspot=False,
            existing_contacts=Path("sample_data/existing.json"),
        )
        pipe = Pipeline(cfg)
        key = pipe.start(Path("sample_data/summit.csv"), "Colombo AI Summit")["run_id"]
        stages = pipe.resume(key)["stages"]
    ready = stages["validate_leads"]
    plan = stages["plan_upload"]
    lines = [
        ("$ leadflow run sample_data/summit.csv 'Colombo AI Summit'", "#92c9ff"),
        (
            f"Read {stages['start_run']['rows']} rows    /    {stages['clean_leads']['junk']} rejected by cleaning",
            "#d5dfe9",
        ),
        (f"Merged {stages['merge_duplicates']['merged']} duplicate rows", "#d5dfe9"),
        (
            f"{ready['ready']} ready     {ready['review']} for review     {ready['rejected']} rejected",
            "#f8cb85",
        ),
        (f"Create {plan['create']}     Update {plan['update']}     Skip {plan['skip']}", "#79e6bb"),
        ("Dry run complete. No CRM writes.", "#79e6bb"),
    ]
    frames = []
    for count in range(1, len(lines) + 1):
        frame = Image.new("RGB", (850, 370), "#0c141d")
        draw = ImageDraw.Draw(frame)
        draw.rounded_rectangle((18, 18, 832, 352), 16, fill="#13212f", outline="#304358")
        draw.text(
            (45, 40),
            "LEADFLOW    /    OFFLINE DEMO",
            font=ImageFont.load_default(size=17),
            fill="#8ba3b9",
        )
        for i, (line, color) in enumerate(lines[:count]):
            draw.text((45, 88 + i * 41), line, font=ImageFont.load_default(size=22), fill=color)
        frames.append(frame)
    frames[0].save(
        "docs/demo.gif",
        save_all=True,
        append_images=frames[1:],
        loop=0,
        duration=[900, 700, 700, 900, 900, 3500],
    )


if __name__ == "__main__":
    render()
