"""Group articles about the same event, offline, with TF-IDF and agglomerative clustering."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import numpy as np
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_distances

# Average cosine distance below which two groups of articles are the same story.
DISTANCE_THRESHOLD = 0.84
WINDOW_HOURS = 48
# Only the opening counts. It says what happened; background further down matches unrelated stories.
BODY_CHARS = 800
_NEVER_MERGE = 1e3


@dataclass(frozen=True)
class ClusterItem:
    id: str
    outlet_name: str
    headline: str
    body: str
    published_at: datetime


def cluster_articles(
    items: Sequence[ClusterItem],
    *,
    threshold: float = DISTANCE_THRESHOLD,
    window_hours: float = WINDOW_HOURS,
    min_outlets: int = 2,
) -> list[list[str]]:
    """Return lists of article ids, one per story covered by at least `min_outlets` outlets."""
    if len(items) < 2:
        return []
    # The headline is repeated because it names the event more directly than the body does.
    docs = [f"{i.headline}. {i.headline}. {i.body[:BODY_CHARS]}" for i in items]
    try:
        vectors = TfidfVectorizer(stop_words="english", sublinear_tf=True, strip_accents="unicode").fit_transform(docs)
    except ValueError:  # nothing but stop words
        return []
    distance = cosine_distances(vectors)
    hours = np.array([i.published_at.timestamp() for i in items]) / 3600
    distance[np.abs(hours[:, None] - hours[None, :]) > window_hours] = _NEVER_MERGE
    np.fill_diagonal(distance, 0)

    labels = AgglomerativeClustering(
        n_clusters=None, metric="precomputed", linkage="average", distance_threshold=threshold
    ).fit_predict(distance)

    groups: dict[int, list[ClusterItem]] = {}
    for item, label in zip(items, labels):
        groups.setdefault(int(label), []).append(item)
    return [
        [i.id for i in group]
        for group in groups.values()
        if len({i.outlet_name for i in group}) >= min_outlets
    ]
