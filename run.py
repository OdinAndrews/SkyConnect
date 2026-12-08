"""Start the SkyConnect prototype: `python run.py` then open http://127.0.0.1:5000

Creates the databases with synthetic data on first run. To reset the demo data,
run `python run.py --reset`.
"""
import sys
from pathlib import Path

from skyconnect import create_app
from skyconnect.db import get_db
from skyconnect.seed import seed
from skyconnect.services.events import dispatch_pending

app = create_app()


def prepare_demo(reset=False):
    if reset or not Path(app.config["DATABASE"]).exists():
        for key in ("DATABASE", "SABRE_DATABASE"):
            for suffix in ("", "-wal", "-shm"):
                Path(app.config[key] + suffix).unlink(missing_ok=True)
        day = seed(app.config["DATABASE"], app.config["SABRE_DATABASE"])
        print(f"Demo data created (flights on {day} and the day after).")
    with app.app_context():
        dispatch_pending(get_db())


if __name__ == "__main__":
    prepare_demo(reset="--reset" in sys.argv)
    app.run(host="127.0.0.1", port=5000, debug=False)
