"""Create and destroy one local test cluster per invocation."""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import subprocess
import time

import psycopg

HERE = Path(__file__).parent


@contextmanager
def database(runtime=None):
    password = secrets.token_hex(24)
    env = dict(os.environ, POSTGRES_PASSWORD=password)
    container = subprocess.check_output([
        "docker", "run", "--rm", "-d", "--pull=never", "-p", "127.0.0.1::5432",
        "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_PASSWORD",
        "postgres:16-alpine"
    ], env=env, text=True).strip()
    try:
        if runtime is not None:
            (runtime / "container-id").write_text(container, encoding="ascii")
        port = subprocess.check_output(["docker", "port", container, "5432/tcp"],
                                       text=True).strip().split(":")[-1]
        dsn = f"postgresql://postgres:{password}@127.0.0.1:{port}/postgres"
        for _ in range(100):
            try:
                with psycopg.connect(dsn, connect_timeout=2) as db:
                    db.execute((HERE / "schema.sql").read_text())
                break
            except psycopg.OperationalError:
                time.sleep(.2)
        else:
            raise RuntimeError("Temporary PostgreSQL did not start")
        yield dsn
    finally:
        subprocess.run(["docker", "rm", "-f", container], check=True)
