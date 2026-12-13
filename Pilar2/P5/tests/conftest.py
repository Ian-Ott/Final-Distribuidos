import os
import sys

import pytest
import pika

BASE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..")
)

sys.path.insert(0, BASE)

@pytest.fixture
def rabbitmq_channel():
    connection = pika.BlockingConnection(
        pika.ConnectionParameters(
            host="localhost",
            port=5672
        )
    )

    channel = connection.channel()

    yield channel

    connection.close()

@pytest.fixture
def rabbitmq_channel():
    connection = pika.BlockingConnection(
        pika.ConnectionParameters(
            host="localhost",
            port=5672,
            credentials=pika.PlainCredentials("guest", "guest")
        )
    )

    channel = connection.channel()

    # Limpiar colas de ejecuciones anteriores.
    for queue in ("tareas_pool", "tareas", "soluciones"):
        channel.queue_declare(queue=queue)
        channel.queue_purge(queue=queue)

    yield channel

    for queue in ("tareas_pool", "tareas", "soluciones"):
        channel.queue_purge(queue=queue)

    connection.close()