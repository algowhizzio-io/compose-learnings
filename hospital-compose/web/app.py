import logging
import os
import time

import pika
import psycopg2
import redis
from flask import Flask, jsonify


app = Flask(__name__)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DATABASE_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ["REDIS_URL"]
RABBITMQ_URL = os.environ["RABBITMQ_URL"]


def retry(operation, attempts=3, delay=0.5):
    """Retry short-lived dependency failures without hiding the final error."""
    last_error = None
    for attempt in range(attempts):
        try:
            return operation()
        except Exception as error:
            last_error = error
            if attempt < attempts - 1:
                time.sleep(delay)
    raise last_error


@app.get("/")
def index():
    return jsonify(status="ok", service="web")


@app.get("/db-check")
def db_check():
    try:
        def query():
            with psycopg2.connect(DATABASE_URL, connect_timeout=3) as connection:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1")
                    return cursor.fetchone()[0]

        result = retry(query)
        return jsonify(db="connected", result=result)
    except psycopg2.Error as error:
        logger.error("PostgreSQL check failed: %s", error.__class__.__name__)
        return jsonify(
            db="unavailable",
            error="Unable to connect to PostgreSQL",
        ), 503


@app.get("/cache-check")
def cache_check():
    try:
        def cache_operation():
            client = redis.Redis.from_url(
                REDIS_URL,
                socket_connect_timeout=3,
                decode_responses=True,
            )
            client.set("ping", "pong", ex=60)
            return client.get("ping")

        value = retry(cache_operation)
        return jsonify(cache="connected", value=value)
    except redis.RedisError as error:
        logger.error("Redis check failed: %s", error.__class__.__name__)
        return jsonify(
            cache="unavailable",
            error="Unable to connect to Redis",
        ), 503


@app.get("/queue-check")
def queue_check():
    connection = None
    channel = None
    try:
        def queue_operation():
            nonlocal connection, channel
            connection = pika.BlockingConnection(
                pika.URLParameters(RABBITMQ_URL + "?socket_timeout=3")
            )
            channel = connection.channel()
            channel.queue_declare(queue="test_queue", durable=True)

        retry(queue_operation)
        return jsonify(queue="connected")
    except (pika.exceptions.AMQPError, OSError) as error:
        logger.error("RabbitMQ check failed: %s", error.__class__.__name__)
        return jsonify(
            queue="unavailable",
            error="Unable to connect to RabbitMQ",
        ), 503
    finally:
        if channel is not None and channel.is_open:
            channel.close()
        if connection is not None and connection.is_open:
            connection.close()


@app.post("/records")
def create_record():
    """Insert a record used by the persistence exercise."""
    try:
        with psycopg2.connect(DATABASE_URL, connect_timeout=3) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "CREATE TABLE IF NOT EXISTS demo_records "
                    "(id SERIAL PRIMARY KEY, message TEXT NOT NULL)"
                )
                cursor.execute(
                    "INSERT INTO demo_records (message) VALUES (%s) "
                    "RETURNING id, message",
                    ("This record survives container recreation",),
                )
                row = cursor.fetchone()
        return jsonify(id=row[0], message=row[1]), 201
    except psycopg2.Error as error:
        logger.error("Record insert failed: %s", error.__class__.__name__)
        return jsonify(
            db="unavailable",
            error="Unable to write to PostgreSQL",
        ), 503


@app.get("/records")
def list_records():
    try:
        with psycopg2.connect(DATABASE_URL, connect_timeout=3) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "CREATE TABLE IF NOT EXISTS demo_records "
                    "(id SERIAL PRIMARY KEY, message TEXT NOT NULL)"
                )
                cursor.execute(
                    "SELECT id, message FROM demo_records ORDER BY id"
                )
                records = [
                    {"id": row[0], "message": row[1]}
                    for row in cursor.fetchall()
                ]
        return jsonify(records=records)
    except psycopg2.Error as error:
        logger.error("Record read failed: %s", error.__class__.__name__)
        return jsonify(
            db="unavailable",
            error="Unable to read from PostgreSQL",
        ), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
