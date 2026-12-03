"""Send the exact saved JPEGs, with their detections, through SubmitEvidence."""
import math
from pathlib import Path
import queue
import time

from sensor_msgs.msg import CompressedImage
from rosie_evidence_interfaces.srv import SubmitEvidence


MAX_JPEG_BYTES = 4 * 1024 * 1024


class SavedEvidenceSender:
    """Worker threads enqueue paths; only the ROS executor calls the client."""
    def __init__(self, node, *, receiver, timeout=5., retry_seconds=2., max_attempts=3, queue_size=256):
        if (not all(math.isfinite(v) and v > 0 for v in (timeout, retry_seconds))
                or max_attempts < 1 or queue_size < 1):
            raise ValueError('Prazos, tentativas e tamanho da fila de evidências devem ser positivos.')
        self.node = node
        self.timeout, self.retry_seconds, self.max_attempts = timeout, retry_seconds, max_attempts
        self.queue = queue.Queue(maxsize=queue_size)
        self.current = None
        self.closed = False
        self.client = node.create_client(SubmitEvidence, receiver)
        self.timer = node.create_timer(.1, self.tick)

    def enqueue(self, path, record):
        """Called after the image and its sidecar have been saved successfully."""
        if self.closed:
            return
        path = Path(path)
        # The receiver validates one (name, class, ID) per box drawn in the JPEG.
        names, classes, ids = (list(record[key]) for key in ('names', 'classes', 'ids'))
        if not len(names) == len(classes) == len(ids) or not all(ids):
            raise ValueError('Evidência sem nome, classe e ID por detecção.')
        item = dict(path=path, evidence_id=record['evidence_id'], kind=record['kind'],
                    label=record['label'], names=names, classes=classes, ids=ids,
                    frame_id=record['frame_id'], stamp=dict(record['stamp']),
                    request=None, future=None, attempts=0, next_attempt=0.)
        try:
            self.queue.put_nowait(item)
        except queue.Full:
            self.node.get_logger().warning(
                f'Fila de envio cheia; evidência permanece somente no disco: {path}', throttle_duration_sec=5.)

    @staticmethod
    def _request(item):
        # No resize, new annotation or recompression: bytes must match the file.
        with item['path'].open('rb') as stream:
            jpeg = stream.read(MAX_JPEG_BYTES + 1)
        if not 0 < len(jpeg) <= MAX_JPEG_BYTES:
            raise ValueError('JPEG vazio ou maior que o limite de 4 MiB do receptor.')
        image = CompressedImage(format='jpeg', data=jpeg)
        image.header.frame_id = item['frame_id']
        image.header.stamp.sec = item['stamp']['sec']
        image.header.stamp.nanosec = item['stamp']['nanosec']
        return SubmitEvidence.Request(evidence_id=item['evidence_id'], kind=item['kind'],
                                      label=item['label'], annotated=True, image=image,
                                      names=item['names'], classes=item['classes'], ids=item['ids'])

    def _retry(self, now, message):
        item = self.current
        item['future'] = None
        if item['attempts'] >= self.max_attempts:
            self.node.get_logger().warning(
                f'Envio sem confirmação após {item["attempts"]} tentativas; arquivo preservado: '
                f'{item["path"]} (evidence_id={item["evidence_id"]}). {message}')
            self.current = None
        else:
            item['next_attempt'] = now + self.retry_seconds
            self.node.get_logger().warning(
                f'Envio de {item["path"].name} será repetido com o mesmo evidence_id: {message}')

    def tick(self):
        if self.closed:
            return
        if self.current is None:
            try:
                self.current = self.queue.get_nowait()
            except queue.Empty:
                return
        item, now = self.current, time.monotonic()
        future = item['future']
        if future is not None:
            if future.done():
                try:
                    response = future.result()
                    if response.success:
                        self.node.get_logger().info(f'Evidência enviada: {item["path"].name}')
                        self.current = None
                    else:
                        self._retry(now, response.message)
                except Exception as exc:
                    self._retry(now, str(exc))
            elif now-item['started'] >= self.timeout:
                self.client.remove_pending_request(future)
                future.cancel()
                # The receiver may already have persisted it; its deduplication
                # contract explicitly allows retrying the same evidence_id.
                self._retry(now, 'Tempo de resposta esgotado.')
            return
        if now < item['next_attempt']:
            return
        if not self.client.service_is_ready():
            self.node.get_logger().warning(
                'Service de evidências da Interaction indisponível; aguardando com os arquivos na fila.',
                throttle_duration_sec=5.)
            return
        if item['request'] is None:
            try:
                item['request'] = self._request(item)
            except (OSError, ValueError) as exc:
                self.node.get_logger().warning(f'Evidência não enviada: {item["path"]}: {exc}')
                self.current = None
                return
        item['attempts'] += 1
        try:
            item['future'] = self.client.call_async(item['request'])
            item['started'] = now
        except Exception as exc:
            self._retry(now, str(exc))

    def close(self):
        self.closed = True
        self.timer.cancel()
        if self.current is not None and self.current['future'] is not None:
            future = self.current['future']
            if not future.done():
                self.client.remove_pending_request(future)
                future.cancel()
        pending = self.queue.qsize() + int(self.current is not None)
        if pending:
            self.node.get_logger().warning(
                f'Encerrando com {pending} evidência(s) sem confirmação de envio; arquivos locais preservados.')
