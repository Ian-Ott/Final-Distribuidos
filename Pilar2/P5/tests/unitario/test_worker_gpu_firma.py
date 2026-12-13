import json
from unittest.mock import MagicMock

import pytest

import worker

SUBTAREA = {
    "task_id": "t1",
    "difficulty": "0",
    "data": "hola",
    "start": 0,
    "end": 50000
}


@pytest.fixture
def worker_listo(monkeypatch, identidades):
    monkeypatch.setattr(worker, "node_identity", identidades["worker-gpu"])
    monkeypatch.setattr(worker, "tracer", MagicMock())
    monkeypatch.setattr(worker, "r", None)

    # El GPU server responde que encontró el nonce 7
    respuesta = MagicMock()
    respuesta.status_code = 200
    respuesta.json.return_value = {
        "stdout": "Nonce encontrado: 7\nHash resultante: 0abc"
    }
    monkeypatch.setattr(worker.requests, "post", MagicMock(return_value=respuesta))


def _metodo():
    metodo = MagicMock()
    metodo.redelivered = False
    return metodo


def test_callback_publica_solucion_firmada(worker_listo, identidades):
    canal = MagicMock()
    mensaje = identidades["trp"].sign_message(SUBTAREA)

    worker.callback(canal, _metodo(), None, json.dumps(mensaje))

    canal.basic_publish.assert_called_once()
    body = canal.basic_publish.call_args.kwargs["body"]

    node_id, solucion = identidades["nct"].verify_message(json.loads(body))

    assert node_id == "worker-gpu"
    assert solucion["nonce"] == 7


def test_callback_rechaza_subtarea_de_otro_nodo(worker_listo, identidades):
    canal = MagicMock()
    mensaje = identidades["nct"].sign_message(SUBTAREA)

    worker.callback(canal, _metodo(), None, json.dumps(mensaje))

    canal.basic_publish.assert_not_called()
    worker.requests.post.assert_not_called()


def test_callback_rechaza_firma_adulterada(worker_listo, identidades):
    canal = MagicMock()
    mensaje = identidades["trp"].sign_message(SUBTAREA)
    mensaje["payload"]["end"] = 999999

    worker.callback(canal, _metodo(), None, json.dumps(mensaje))

    canal.basic_publish.assert_not_called()
    worker.requests.post.assert_not_called()