"""Local Flask UI for one-at-a-time LinkedIn job review."""

from __future__ import annotations

import argparse

from dotenv import load_dotenv
from flask import Flask, render_template, request

from .manual_review import DIMENSION_LABELS, ManualReviewError, ManualReviewService
from .settings import DiscoverySettings, SettingsError


def create_app(service) -> Flask:
    app = Flask(__name__)

    @app.route("/", methods=["GET", "POST"])
    def index():
        result = None
        error = None
        submitted_url = ""
        if request.method == "POST":
            submitted_url = request.form.get("url", "").strip()
            try:
                result = service.review(submitted_url)
            except ManualReviewError as exc:
                error = str(exc)
            except Exception as exc:
                app.logger.exception("Unexpected manual review failure")
                error = f"Unexpected review failure ({type(exc).__name__})."
        return render_template(
            "review.html",
            result=result,
            error=error,
            submitted_url=submitted_url,
            dimension_labels=DIMENSION_LABELS,
        )

    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Launch the local LinkedIn job review UI")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--headed-browser",
        action="store_true",
        help="show the LinkedIn retrieval browser (normally it stays headless)",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    # Per user policy, load .env into the process without directly inspecting it.
    load_dotenv()
    try:
        settings = DiscoverySettings.from_environment()
    except SettingsError as exc:
        parser.error(str(exc))
    app = create_app(ManualReviewService(settings, headed_browser=args.headed_browser))
    print(f"Open http://127.0.0.1:{args.port} in your Windows browser.")
    app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False)
