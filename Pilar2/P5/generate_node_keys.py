import argparse
import os

from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


NODE_IDS = [
    "nct",
    "trp",
    "worker-cpu",
    "worker-gpu"
]


def generate_key_pair(private_path: Path, public_path: Path):

    private_key = ec.generate_private_key(
        ec.SECP256R1()
    )

    private_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption()
    )

    public_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo
    )

    private_path.write_bytes(private_bytes)
    public_path.write_bytes(public_bytes)

    try:
        os.chmod(private_path, 0o600)
    except OSError:
        pass

    print(f"Identidad generada: {private_path.stem}")


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--out-dir",
        default=".local/node-identity",
        help="Directorio donde guardar las claves"
    )

    args = parser.parse_args()

    base_dir = Path(args.out_dir)

    private_dir = base_dir / "private"
    public_dir = base_dir / "public"

    private_dir.mkdir(parents=True, exist_ok=True)
    public_dir.mkdir(parents=True, exist_ok=True)

    # No sobrescribir identidades existentes accidentalmente.
    for node_id in NODE_IDS:
        private_path = private_dir / f"{node_id}.pem"
        public_path = public_dir / f"{node_id}.pem"

        if private_path.exists() or public_path.exists():
            raise FileExistsError(
                f"La identidad {node_id} ya existe. "
                "No se sobrescribirán las claves."
            )

    for node_id in NODE_IDS:
        generate_key_pair(
            private_dir / f"{node_id}.pem",
            public_dir / f"{node_id}.pem"
        )

    print("\nClaves generadas correctamente.")
    print(f"Privadas: {private_dir}")
    print(f"Públicas: {public_dir}")


if __name__ == "__main__":
    main()