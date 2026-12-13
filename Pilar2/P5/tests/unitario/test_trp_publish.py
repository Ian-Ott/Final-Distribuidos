from unittest.mock import MagicMock
import trp


def test_publish_chunks(monkeypatch):

    published = []

    fake_channel = MagicMock()

    fake_channel.basic_publish.side_effect = lambda **kwargs: published.append(kwargs)

    monkeypatch.setattr(trp, "channel", fake_channel)

    fake_redis = MagicMock()
    fake_redis.get.return_value = "00"

    monkeypatch.setattr(trp, "r", fake_redis)

    fake_tracer = MagicMock()
    fake_span = MagicMock()

    fake_tracer.start_as_current_span.return_value = fake_span

    monkeypatch.setattr(trp, "tracer", fake_tracer)

    fake_identity = MagicMock()
    fake_identity.sign_message.side_effect = lambda payload: {
        "node_id": "trp",
        "payload": payload,
        "signature": "firma-de-prueba"
    }

    monkeypatch.setattr(trp, "node_identity", fake_identity)

    tarea = {

        "task_id": "1",

        "difficulty": "00",

        "data": "hola",

        "start": 0,

        "end": 9999999

    }

    trp.subdivide_and_publish(tarea,fake_channel)

    assert len(published) == 4