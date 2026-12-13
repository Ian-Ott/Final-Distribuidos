
import base64
import json
import re
import os

from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


NODE_ID_PATTERN = re.compile(r"^[a-z0-9-]+$")


def canonicalize(data: dict) -> bytes:
    """
    Genera una representación JSON determinista.
    El emisor y el receptor deben producir exactamente los mismos bytes.
    """
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False
    ).encode("utf-8")


def validate_node_id(node_id: str):
    if not isinstance(node_id, str) or not NODE_ID_PATTERN.fullmatch(node_id):
        raise ValueError("Identificador de nodo inválido")


def load_private_key(path: str):
    """
    Carga una clave privada PEM ECDSA P-256.
    """
    with open(path, "rb") as file:
        private_key = serialization.load_pem_private_key(
            file.read(),
            password=None
        )

    if not isinstance(private_key, ec.EllipticCurvePrivateKey):
        raise ValueError("La clave privada no es ECDSA")

    if not isinstance(private_key.curve, ec.SECP256R1):
        raise ValueError("La clave privada no utiliza P-256")

    return private_key


def load_public_key(node_id: str, public_keys_dir: str):
    """
    Carga la clave pública correspondiente al identificador del nodo.
    """
    validate_node_id(node_id)

    path = Path(public_keys_dir) / f"{node_id}.pem"

    if not path.is_file():
        raise ValueError(f"No existe la clave pública del nodo {node_id}")

    with open(path, "rb") as file:
        public_key = serialization.load_pem_public_key(file.read())

    if not isinstance(public_key, ec.EllipticCurvePublicKey):
        raise ValueError("La clave pública no es ECDSA")

    if not isinstance(public_key.curve, ec.SECP256R1):
        raise ValueError("La clave pública no utiliza P-256")

    return public_key


class NodeIdentity:

    def __init__(
        self,
        node_id: str,
        private_key_path: str,
        public_keys_dir: str
    ):
        validate_node_id(node_id)

        self.node_id = node_id
        self.private_key = load_private_key(private_key_path)
        self.public_keys_dir = public_keys_dir

    def sign_message(self, payload: dict) -> dict:
        """
        Firma el contenido del mensaje y devuelve un sobre firmado.
        """

        if not isinstance(payload, dict):
            raise ValueError("El payload debe ser un diccionario")

        signed_content = {
            "node_id": self.node_id,
            "payload": payload
        }

        signature = self.private_key.sign(
            canonicalize(signed_content),
            ec.ECDSA(hashes.SHA256())
        )

        return {
            **signed_content,
            "signature": base64.b64encode(signature).decode("ascii")
        }

    def verify_message(self, message: dict):
        """
        Verifica la firma y devuelve (node_id, payload).
        Lanza ValueError si el mensaje no es confiable.
        """

        if not isinstance(message, dict):
            raise ValueError("Mensaje inválido")

        if set(message.keys()) != {
            "node_id",
            "payload",
            "signature"
        }:
            raise ValueError("Estructura del mensaje inválida")

        node_id = message["node_id"]
        payload = message["payload"]
        signature_b64 = message["signature"]

        validate_node_id(node_id)

        if not isinstance(payload, dict):
            raise ValueError("Payload inválido")

        if not isinstance(signature_b64, str):
            raise ValueError("Firma inválida")

        try:
            signature = base64.b64decode(
                signature_b64,
                validate=True
            )
        except Exception as exc:
            raise ValueError("La firma no tiene formato Base64 válido") from exc

        public_key = load_public_key(
            node_id,
            self.public_keys_dir
        )

        signed_content = {
            "node_id": node_id,
            "payload": payload
        }

        try:
            public_key.verify(
                signature,
                canonicalize(signed_content),
                ec.ECDSA(hashes.SHA256())
            )
        except InvalidSignature as exc:
            raise ValueError("Firma criptográfica inválida") from exc

        return node_id, payload

    def load_node_identity():
    """
    Carga la identidad del servicio desde variables de entorno.
    Falla si faltan las claves: nunca inicia sin identidad.
    """
    node_id = os.environ["NODE_ID"]
    private_key_path = os.environ["NODE_PRIVATE_KEY_PATH"]
    public_keys_dir = os.environ["NODE_PUBLIC_KEYS_DIR"]

    return NodeIdentity(
        node_id=node_id,
        private_key_path=private_key_path,
        public_keys_dir=public_keys_dir
    )