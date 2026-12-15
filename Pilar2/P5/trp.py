import pika
import json
import time
import redis
import threading
import math
import logging
import ssl
import urllib.request

from node_identity import load_node_identity
import observability as obs
from observability import SERVICE_UP
from prometheus_client import Counter, Gauge, Histogram
from metrics import (TRP_TASKS,TRP_CHUNKS,TRP_FALLBACK_ACTIVE,TRP_GPU_ALIVE,TRP_SCALE_EVENTS,
RABBIT_CONNECTED,REDIS_CONNECTED,TRP_HASHES_ASSIGNED,TRP_SUBDIVISION_SECONDS,TRP_MODE)
# TRP (Pool de Transacciones) es un intermediario inteligente entre el NCT y los workers.
# El NCT dice "minà este bloque", y el TrP se encarga de dividir ese trabajo, distribuirlo, y decidir si hay que cambiar de modo GPU a CPU.
log = obs.setup_logging("trp")
r = None
channel = None
tracer = None
node_identity = None
# -------------------------
# CONEXIONES
# -------------------------

def connect_redis():
    while True:
        try:
            r = redis.Redis(host="redis", port=6379, decode_responses=True)
            r.ping()
            log.info("Conectado a Redis")
            REDIS_CONNECTED.set(1)
            return r
        except Exception:
            log.warning("Esperando Redis...")
            REDIS_CONNECTED.set(0)
            time.sleep(3)

def rabbitmq_ssl_context():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return pika.SSLOptions(ctx)

def connect_rabbitmq():
    while True:
        try:
            conn = pika.BlockingConnection(
                pika.ConnectionParameters(
                    "rabbitmq",
                    port=5671,
                    ssl_options=rabbitmq_ssl_context(),
                    heartbeat=180,
                    blocked_connection_timeout=300,
                )
            )
            log.info("Conectado a RabbitMQ (TLS)")
            RABBIT_CONNECTED.set(1)
            return conn
        except Exception:
            log.warning("Esperando RabbitMQ...")
            RABBIT_CONNECTED.set(0)
            time.sleep(3)


# -------------------------
# MONITOREO DE GPU
# -------------------------

FALLBACK_DIFFICULTY = "0"    # dificultad reducida para CPU (1 cero)
GPU_DIFFICULTY = "00"        # dificultad normal con GPU (2 ceros). Es el valor
                             # canónico al que se restaura: no dependemos de haber
                             # guardado el original, así nunca queda pegada en "0".
ORIGINAL_DIFFICULTY_KEY = "difficulty_original"
CPU_WORKER_REPLICAS = 2     # réplicas de worker-cpu en modo fallback


def scale_cpu_workers(replicas: int):
    """Escala el deployment de worker-cpu usando la API de Kubernetes in-cluster."""
    try:
        token_path = "/var/run/secrets/kubernetes.io/serviceaccount/token"
        ca_path = "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
        with open(token_path) as f:
            token = f.read().strip()
        url = (
            "https://kubernetes.default.svc/apis/apps/v1"
            "/namespaces/sdypp/deployments/blockchain-worker-cpu/scale"
        )
        patch = json.dumps({"spec": {"replicas": replicas}}).encode()
        ctx = ssl.create_default_context(cafile=ca_path)
        req = urllib.request.Request(
            url, data=patch, method="PATCH",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/merge-patch+json",
            },
        )
        urllib.request.urlopen(req, context=ctx, timeout=10)
        log.info(
            "Deployment escalado",
            extra={
                "ctx_event": "deployment_scaled",
                "ctx_replicas": replicas,
            },
        )
    except Exception as e:
        log.error(f"Error escalando worker-cpu: {e}")

def heartbeat_consumer():
    """Consume mensajes de la cola heartbeat_gpu y actualiza Redis.

    Wrapped en un loop infinito con catch-all: si la conexión a RabbitMQ se
    cierra (heartbeat timeout, SSL EOF) o Redis devuelve un error transitorio
    (ReadOnly durante failover, timeout), reconectamos en 3s en vez de matar
    el thread. Antes una sola excepción mataba el thread, lo cual hacía que
    nadie renovara heartbeat:gpu-server, Redis lo expiraba en 30s y
    monitor_loop activaba fallback CPU como falso positivo.
    """
    def on_heartbeat(ch, method, properties, body):
        try:
            # set(..., ex=N) reemplaza a setex deprecado. Si Redis está en
            # estado read-only durante un failover, esta llamada lanza
            # ReadOnlyError — la capturamos arriba en el while True.
            log.info(
                "Heartbeat GPU recibido",
                extra={
                    "ctx_event": "gpu_heartbeat",
                },
            )
            heartbeat = json.loads(body)

            # Mantener el mecanismo actual de disponibilidad.
            r.set("heartbeat:gpu-server", "alive", ex=30)

            # Guardar la capacidad informada por el GPU Server.
            r.set(
                "gpu:capacity",
                json.dumps({
                    "status": heartbeat.get("status"),
                    "timestamp": heartbeat.get("timestamp"),
                    "capacity": heartbeat.get("capacity", {}),
                    "gpu_busy": heartbeat.get("gpu_busy", False)
                }),
                ex=30
            )
        except Exception as e:
            log.warning(f"heartbeat write fallo (sigo consumiendo): {e}")

    while True:
        try:
            hb_conn = connect_rabbitmq()
            hb_ch = hb_conn.channel()
            hb_ch.queue_declare(queue='heartbeat_gpu')
            hb_ch.basic_consume(queue='heartbeat_gpu', on_message_callback=on_heartbeat, auto_ack=True)
            log.info("heartbeat_consumer escuchando")
            hb_ch.start_consuming()
        except Exception as e:
            log.error(f"heartbeat_consumer crashed: {e}. Reintento en 3s.")
            time.sleep(3)



def is_gpu_server_alive() -> bool:
    return r.exists("heartbeat:gpu-server") == 1


# Esta funcion corre en background. Cada 15s revisa si el gpu-server sigue vivo.
# Si no responde: reduce la dificultad y dispara el fallback CPU en la nube (GCP).
# Si vuelve: restaura la dificultad y destruye las instancias CPU que ya no hacen falta.
#
# Diseñada para correr en N réplicas del TrP a la vez:
# - El estado "estamos en fallback" vive en Redis (key FALLBACK_MODE_KEY), no
#   en memoria. Cualquier réplica puede leerlo.
# - Las transiciones (activar/restaurar) se hacen con SET NX atómico: solo
#   el primer TrP que detecta el cambio ejecuta el trabajo. Los demás ven el
#   flag ya cambiado y no hacen nada (evita guardar difficulty_original con
#   valor ya pisado, evita disparar scale_cpu_workers en duplicado, evita
#   doble log).
FALLBACK_MODE_KEY = "trp:fallback_active"

def activate_fallback():
    # SET NX: solo el primer TrP en detectar la caída entra al if.
    if not r.set(FALLBACK_MODE_KEY, "1", nx=True):
        return False
    original = r.get("difficulty")
    log.warning(
        "Activando fallback CPU",
        extra={
            "ctx_event": "fallback_enabled",
            "ctx_previous_difficulty": original,
            "ctx_new_difficulty": FALLBACK_DIFFICULTY,
        },
    )
    # NX en el save del original: si otro TrP ya lo guardó (no debería pasar
    # con el flag NX de arriba, pero es defensa en profundidad), no lo pisamos.
    if original and original != FALLBACK_DIFFICULTY:
        r.set(ORIGINAL_DIFFICULTY_KEY, original, nx=True)
    r.set("difficulty", FALLBACK_DIFFICULTY)
    r.rpush("logs", json.dumps({
        "timestamp": time.time(),
        "event": "fallback_cpu_activado",
        "difficulty_anterior": original,
        "difficulty_nueva": FALLBACK_DIFFICULTY,
    }))
    TRP_SCALE_EVENTS.labels(action="scale_up").inc()
    scale_cpu_workers(CPU_WORKER_REPLICAS)
    log.info(
        "Escalado CPU completado",
        extra={
            "ctx_event": "cpu_scaled_up",
            "ctx_replicas": CPU_WORKER_REPLICAS,
        },
    )
    return True

def restore_from_fallback():
    # Solo el primer TrP en detectar el regreso entra (DEL devuelve 1 si borró).
    if r.delete(FALLBACK_MODE_KEY) == 0:
        return False
    
    original = r.get(ORIGINAL_DIFFICULTY_KEY)
    log.info(
        "Restaurando modo GPU",
        extra={
            "ctx_event": "fallback_disabled",
            "ctx_difficulty": original,
        },
    )
    # Si no se guardó el original, o quedó en "0" (puede pasar si el fallback se
    # activó cuando la dificultad ya era "0" por flapping previo), volvemos al
    # default de GPU. Antes esto dejaba la dificultad pegada en "0" para siempre.
    if not original or original == FALLBACK_DIFFICULTY:
        original = GPU_DIFFICULTY
    r.set("difficulty", original)
    r.delete(ORIGINAL_DIFFICULTY_KEY)
    r.rpush("logs", json.dumps({
        "timestamp": time.time(),
        "event": "fallback_cpu_restaurado",
        "difficulty_restaurada": original,
    }))
    TRP_SCALE_EVENTS.labels(action="scale_down").inc()
    scale_cpu_workers(0)
    log.info(
        "Workers CPU detenidos",
        extra={
            "ctx_event": "cpu_scaled_down",
        },
    )
    return True

def monitor_loop():
    while True:
        try:
            gpu_alive = is_gpu_server_alive()
            in_fallback = r.exists(FALLBACK_MODE_KEY) == 1
            # Reflejar el estado en Prometheus en cada iteración.
            TRP_GPU_ALIVE.set(1 if gpu_alive else 0)
            TRP_MODE.set(1 if not gpu_alive else 0)
            TRP_FALLBACK_ACTIVE.set(1 if in_fallback else 0)
            if not gpu_alive:
                if not in_fallback:
                    log.warning(
                        "GPU no disponible",
                        extra={
                            "ctx_event": "gpu_offline",
                        },
                    )
                    activate_fallback()
                 # asegurar que los workers estén levantados
                scale_cpu_workers(CPU_WORKER_REPLICAS)
            else:
                if in_fallback:
                    log.info(
                        "GPU nuevamente disponible",
                        extra={
                            "ctx_event": "gpu_online",
                        },
                    )
                    restore_from_fallback()
        except Exception as e:
            log.error(f"monitor_loop iter fallo (sigo intentando): {e}")
        
        time.sleep(15)



# -------------------------
# SUBDIVISION DE TAREAS
# -------------------------

TOTAL       = 10_000_000
CHUNK_SIZE  = 2_500_000   # cada sub-tarea cubre este rango


# Recibe una tarea del NCT con start/end opcionales,
# la fragmenta en chunks y publica cada uno en 'tareas'.
# Cada chunk se publica como un mensaje separado en [tareas]. RabbitMQ los distribuye entre los workers disponibles automáticamente
def subdivide_and_publish(tarea: dict, ch):
    with TRP_SUBDIVISION_SECONDS.time():
        task_id    = tarea.get("task_id")
        start      = tarea.get("start", 0)
        end        = tarea.get("end", TOTAL)
        difficulty = tarea.get("difficulty", r.get("difficulty"))
        data       = tarea["data"]

        total_range = end - start
        n_chunks    = math.ceil(total_range / CHUNK_SIZE)

        # Continuamos la traza que arrancó el NCT (contexto embebido en el payload).
        parent_ctx = obs.extract_trace_context(tarea.get("_trace"))
        span_cm = tracer.start_as_current_span("trp_subdivide", context=parent_ctx) \
            if parent_ctx is not None else tracer.start_as_current_span("trp_subdivide")
        with span_cm as span:
            span.set_attribute("task_id", str(task_id))
            span.set_attribute("chunks", n_chunks)
            log.info(
                "Subdividiendo tarea",
                extra={
                    "ctx_event": "task_subdivided",
                    "ctx_task_id": task_id,
                    "ctx_chunks": n_chunks,
                    "ctx_difficulty": difficulty,
                },
            )

            # El contexto a propagar a los workers se toma del span actual.
            trace_ctx = obs.inject_trace_context()
            for i in range(n_chunks):
                chunk_start = start + i * CHUNK_SIZE
                chunk_end   = min(chunk_start + CHUNK_SIZE - 1, end)

                subtarea = {
                    "task_id":    task_id,
                    "difficulty": difficulty,
                    "data":       data,
                    "start":      chunk_start,
                    "end":        chunk_end,
                    "_trace":     trace_ctx,
                    "_published_at": time.time(),
                }
                log.info(
                    "Publicando chunk",
                    extra={
                        "ctx_event": "chunk_published",
                        "ctx_task_id": task_id,
                        "ctx_chunk": i,
                        "ctx_start": chunk_start,
                        "ctx_end": chunk_end,
                    },
                )
                TRP_HASHES_ASSIGNED.inc(chunk_end - chunk_start + 1)
                mensaje_firmado = node_identity.sign_message(subtarea)

                ch.basic_publish(
                    exchange='',
                    routing_key='tareas',
                    body=json.dumps(mensaje_firmado)
                )
                TRP_CHUNKS.inc()
            log.info(
                "Todos los chunks publicados",
                extra={
                    "ctx_event": "all_chunks_published",
                    "ctx_task_id": task_id,
                    "ctx_chunks": n_chunks,
                },
            )

        TRP_TASKS.inc()
        r.rpush("logs", json.dumps({
            "timestamp": time.time(),
            "event":     "trp_subdividio_tarea",
            "task_id":   task_id,
            "chunks":    n_chunks,
            "difficulty": difficulty
        }))

# -------------------------
# CONSUMER: tareas_pool
# -------------------------

def on_task(ch, method, properties, body):
    #Se verifica que el mensaje sea valido y autenticado
    try:
        mensaje = json.loads(body)

        node_id, tarea = node_identity.verify_message(mensaje)

        if node_id != "nct":
            raise ValueError("La tarea no fue enviada por el NCT")
    except Exception:
        log.exception("Tarea inválida o firma incorrecta: se descarta")
        # Tarea inválida o con firma mala: descartarla, no reencolarla
        ch.basic_ack(delivery_tag=method.delivery_tag)
        return
    # Después procesamos y publicamos los fragmentos.
    try:
        log.info(
            "Tarea autenticada del NCT",
            extra={
                "ctx_event": "authenticated_task_received",
                "ctx_node_id": node_id,
                "ctx_task_id": tarea.get("task_id"),
            }
        )

        subdivide_and_publish(tarea, ch)

        ch.basic_ack(delivery_tag=method.delivery_tag)

    except Exception:
        log.exception("Error procesando o publicando tarea del NCT")

        # Error de procesamiento: RabbitMQ vuelve a encolar la tarea.
        ch.basic_nack(
            delivery_tag=method.delivery_tag,
            requeue=True
        )

    



def main():
    global tracer
    global r
    global connection
    global channel
    global node_identity

    node_identity = load_node_identity()


    # -------------------------
    # OBSERVABILIDAD (logging JSON + métricas + trazas)
    # -------------------------
    
    obs.setup_tracing("trp")
    obs.instrument_redis()
    tracer = obs.get_tracer("trp")
    obs.start_metrics_server()  # /metrics en METRICS_PORT (default 9000)


    r = connect_redis()
    connection = connect_rabbitmq()
    channel = connection.channel()
    channel.queue_declare(queue='tareas_pool')   # NCT → TrP
    channel.queue_declare(queue='tareas')        # TrP → Workers
    channel.queue_declare(queue='soluciones')
    channel.queue_declare(queue='heartbeat_gpu') # gpu-server → TrP
    SERVICE_UP.labels(service="trp").set(1)
    log.info(
        "TrP iniciado",
        extra={
            "ctx_event": "trp_started",
        },
    )
    threading.Thread(target=heartbeat_consumer, daemon=True).start()
    threading.Thread(target=monitor_loop, daemon=True).start()
    channel.basic_consume(queue='tareas_pool', on_message_callback=on_task, auto_ack=False)
    log.info("Esperando tareas del NCT...")
    channel.start_consuming()

if __name__ == "__main__":
    main()
