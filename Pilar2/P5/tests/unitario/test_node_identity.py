import pytest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from node_identity import NodeIdentity


def create_test_key_pair(private_path, public_path):

    private_key = ec.generate_private_key(ec.SECP256R1())

    private_path.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption()
        )
    )

    public_path.write_bytes(
        private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )


@pytest.fixture
def identities(tmp_path):

    private_dir = tmp_path / "private"
    public_dir = tmp_path / "public"

    private_dir.mkdir()
    public_dir.mkdir()

    for node_id in ["nct", "worker-cpu"]:
        create_test_key_pair(
            private_dir / f"{node_id}.pem",
            public_dir / f"{node_id}.pem"
        )

    nct = NodeIdentity(
        "nct",
        str(private_dir / "nct.pem"),
        str(public_dir)
    )

    worker = NodeIdentity(
        "worker-cpu",
        str(private_dir / "worker-cpu.pem"),
        str(public_dir)
    )

    return nct, worker


def test_valid_signature(identities):

    nct, worker = identities

    payload = {
        "task_id": "abc123",
        "nonce": 12345,
        "hash": "00abcdef"
    }

    message = worker.sign_message(payload)

    node_id, received_payload = nct.verify_message(message)

    assert node_id == "worker-cpu"
    assert received_payload == payload


def test_modified_message_is_rejected(identities):

    nct, worker = identities

    message = worker.sign_message({
        "task_id": "abc123",
        "nonce": 12345,
        "hash": "00abcdef"
    })

    message["payload"]["nonce"] = 99999

    with pytest.raises(ValueError):
        nct.verify_message(message)


def test_unknown_node_is_rejected(identities):

    nct, worker = identities

    message = worker.sign_message({
        "task_id": "abc123"
    })

    message["node_id"] = "unknown-node"

    with pytest.raises(ValueError):
        nct.verify_message(message)


def test_invalid_signature_is_rejected(identities):

    nct, worker = identities

    message = worker.sign_message({
        "task_id": "abc123"
    })
    # Firma válida en Base64, pero de OTRO mensaje: debe rechazarse
    otra = worker.sign_message({
        "task_id": "otro"
    })

    message["signature"] = otra["signature"]

    with pytest.raises(ValueError):
        nct.verify_message(message)
