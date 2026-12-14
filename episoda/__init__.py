"""Episoda: governed, episode-native memory engine for Python."""
from __future__ import annotations

from .episode import Episode, RawEvent, Block, parse_anchors
from .episode_format import render_body, require_episode, check_episode
from .minimal.hybrid import hybrid_recall
from .minimal.recall import read_time_decay, recall
from .stance import Stance
from .store import Store
from .workspace import init_workspace

__version__ = "0.2.0"

__all__ = [
    "__version__",
    "Block",
    "Episode",
    "RawEvent",
    "Stance",
    "Store",
    "check_episode",
    "hybrid_recall",
    "init_workspace",
    "parse_anchors",
    "read_time_decay",
    "recall",
    "render_body",
    "require_episode",
]
