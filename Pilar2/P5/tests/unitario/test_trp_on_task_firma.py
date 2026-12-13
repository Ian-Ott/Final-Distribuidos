import json
from unittest.mock import MagicMock

import pytest

import trp

TAREA = {
    "task_id": "t1",
    "difficulty": "00",
    "data": "hola",
    "start": 0,
    "end": 9999999
}


@pytest.fixture
def trp_listo(monkeypatch, identidades):
    subdividir = MagicMock()
    monkeypatch.setattr(trp, "node_identity", identidades["trp"])
    monkeypatch.setattr(trp, "subdivide_and_publish", subdividir)
    monkeypatch.setattr(trp, "channel", MagicMock())
    return subdividir


def test_on_task_acepta_tarea_firmada_por_nct(trp_listo, identidades):
    ch = MagicMock()
    mensaje = identidades["nct"].sign_message(TAREA)

    trp.on_task(ch, MagicMock(), None, json.dumps(mensaje))

    trp_listo.assert_called_once()
    assert trp_listo.call_args.args[0] == TAREA
    ch.basic_ack.assert_called_once()


def test_on_task_rechaza_tarea_de_otro_nodo(trp_listo, identidades):
    ch = MagicMock()
    mensaje = identidades["worker-cpu"].sign_message(TAREA)

    trp.on_task(ch, MagicMock(), None, json.dumps(mensaje))

    trp_listo.assert_not_called()
    ch.basic_ack.assert_called_once()


def test_on_task_rechaza_firma_adulterada(trp_listo, identidades):
    ch = MagicMock()
    mensaje = identidades["nct"].sign_message(TAREA)
    mensaje["payload"]["end"] = 1

    trp.on_task(ch, MagicMock(), None, json.dumps(mensaje))

    trp_listo.assert_not_called()
    ch.basic_ack.assert_called_once()