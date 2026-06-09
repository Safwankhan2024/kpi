import os

from kpijazan.celery import app


if __name__ == "__main__":
    loglevel = os.environ.get("CELERY_LOGLEVEL", "info")
    app.worker_main(["worker", f"--loglevel={loglevel}"])
