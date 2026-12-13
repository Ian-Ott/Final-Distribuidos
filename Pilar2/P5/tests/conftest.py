import os
import sys

import pytest
import pika

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


BASE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..")
)
NODOS_TEST = ("nct", "trp", "worker-cpu", "worker-gpu")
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

    for queue in ("tareas_pool", "tareas", "soluciones"):
        channel.queue_declare(queue=queue)
        channel.queue_purge(queue=queue)

    yield channel

    for queue in ("tareas_pool", "tareas", "soluciones"):
        channel.queue_purge(queue=queue)

    connection.close()

def _crear_par_de_claves(private_dir, public_dir, node_id):
    key = ec.generate_private_key(ec.SECP256R1())

    (private_dir / f"{node_id}.pem").write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption()
        )
    )

    (public_dir / f"{node_id}.pem").write_bytes(
        key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )


@pytest.fixture
def identidades(tmp_path):
    """Devuelve {'nct': NodeIdentity, 'trp': ..., 'worker-cpu': ..., 'worker-gpu': ...}"""
    from node_identity import NodeIdentity

    private_dir = tmp_path / "private"
    public_dir = tmp_path / "public"
    private_dir.mkdir()
    public_dir.mkdir()

    for node_id in NODOS_TEST:
        _crear_par_de_claves(private_dir, public_dir, node_id)

    return {
        node_id: NodeIdentity(
            node_id,
            str(private_dir / f"{node_id}.pem"),
            str(public_dir)
        )
        for node_id in NODOS_TEST
    }