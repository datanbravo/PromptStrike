import os
from dotenv import load_dotenv
import psycopg

load_dotenv()


def get_connection():
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL missing. Copy .env.example to .env")
    return psycopg.connect(url, connect_timeout=5)
