from __future__ import annotations
import re, math
from typing import Optional
import numpy as np

IMG_EXT = ('.jpg', '.jpeg', '.png', '.bmp')

OBJECT_ALIASES = {
    # people
    'pessoa': 'person', 'humano': 'person', 'human': 'person',
    # kitchen / table
    'garrafa': 'bottle', 'copo': 'cup', 'xicara': 'cup', 'xícara': 'cup',
    'tigela': 'bowl', 'garfo': 'fork', 'faca': 'knife', 'colher': 'spoon',
    'mesa': 'dining table',
    # common @Home objects
    'cadeira': 'chair', 'sofa': 'couch', 'sofá': 'couch',
    'mochila': 'backpack', 'bolsa': 'handbag', 'mala': 'suitcase',
    'celular': 'cell phone', 'telefone': 'cell phone', 'telemovel': 'cell phone',
    'notebook': 'laptop', 'computador portatil': 'laptop', 'livro': 'book',
    'controle': 'remote', 'teclado': 'keyboard', 'mouse': 'mouse',
    'tv': 'tv', 'televisao': 'tv', 'televisão': 'tv',
    'banana': 'banana', 'maca': 'apple', 'maçã': 'apple', 'laranja': 'orange',
}


def slug(text: str) -> str:
    value = re.sub(r'[^\w\-]+', '_', text.strip(), flags=re.UNICODE).strip('_')
    return value or 'pessoa'


def unit(vec: np.ndarray) -> Optional[np.ndarray]:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return None
    norm = float(np.linalg.norm(arr))
    if not math.isfinite(norm) or norm <= 1e-12:
        return None
    return (arr / norm).astype(np.float32)



def topk_similarity(query: np.ndarray, samples: np.ndarray, top_k: int = 5) -> float:
    if query is None or samples is None or samples.size == 0:
        return 0.0
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[None, :]
    if arr.shape[1] != query.shape[0]:
        return 0.0
    sims = arr @ query
    k = min(max(1, top_k), len(sims))
    if k == len(sims):
        return float(np.mean(sims))
    idx = np.argpartition(sims, -k)[-k:]
    return float(np.mean(sims[idx]))


def stamp_seconds(msg) -> float:
    return float(msg.header.stamp.sec) + float(msg.header.stamp.nanosec) * 1e-9


def normalize_object_name(text: str) -> str:
    value = text.strip().lower().replace('_', ' ')
    value = re.sub(r'\s+', ' ', value)
    return OBJECT_ALIASES.get(value, value)



