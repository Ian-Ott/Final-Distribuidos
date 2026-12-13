import json
from unittest.mock import MagicMock

import pytest

import worker_cpu

SUBTAREA = {
    "task_id": "t1",
    "difficulty": "0",
    "data": "hola",
    "start": 0,
    "end": 50000
}


@pytest.fixture
def worker_listo(monkeypatch, identidades):
    canal = MagicMock()
    monkeypatch.setattr(worker_cpu, "channel", canal)
    monkeypatch.setattr(worker_cpu, "node_identity", identidades["worker-cpu"])
    monkeypatch.setattr(worker_cpu, "tracer", MagicMock())
    monkeypatch.setattr(worker_cpu, "r", None)
    return canal


def _metodo():
    metodo = MagicMock()
    metodo.redelivered = False
    return metodo


def test_callback_publica_solucion_firmada(worker_listo, identidades):
    mensaje = identidades["trp"].sign_message(SUBTAREA)

    worker_cpu.callback(MagicMock(), _metodo(), None, json.dumps(mensaje))

    worker_listo.basic_publish.assert_called_once()
    body = worker_listo.basic_publish.call_args.kwargs["body"]

    node_id, solucion = identidades["nct"].verify_message(json.loads(body))

    assert node_id == "worker-cpu"
    assert solucion["task_id"] == "t1"


def test_callback_rechaza_subtarea_de_otro_nodo(worker_listo, identidades):
    # Firma válida, pero emitida por el NCT y no por el TrP
    mensaje = identidades["nct"].sign_message(SUBTAREA)

    worker_cpu.callback(MagicMock(), _metodo(), None, json.dumps(mensaje))

    worker_listo.basic_publish.assert_not_called()


def test_callback_rechaza_firma_adulterada(worker_listo, identidades):
    mensaje = identidades["trp"].sign_message(SUBTAREA)
    mensaje["payload"]["end"] = 999999

    worker_cpu.callback(MagicMock(), _metodo(), None, json.dumps(mensaje))

    worker_listo.basic_publish.assert_not_called()