"""Kafka configuration reader — reads configs/kafka.yaml."""
from __future__ import annotations

import os
from typing import Any, Dict

import yaml

from .config import get_platform_root

_cache: Dict[str, Any] = {}


def get_kafka_config() -> Dict[str, Any]:
    global _cache
    if not _cache:
        path = get_platform_root() / "configs" / "kafka.yaml"
        if path.exists():
            with open(path) as f:
                _cache = yaml.safe_load(f) or {}
        else:
            _cache = {"enabled": False}
    return _cache


def is_kafka_enabled() -> bool:
    return get_kafka_config().get("enabled", False)


def get_bootstrap_servers() -> str:
    env_val = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "").strip()
    if env_val:
        return env_val
    cfg = get_kafka_config()
    try:
        return cfg["broker"]["bootstrap_servers"]
    except KeyError:
        raise KeyError(
            "kafka.yaml is missing 'broker.bootstrap_servers'. "
            "Set KAFKA_BOOTSTRAP_SERVERS env var or add: broker:\n  bootstrap_servers: '127.0.0.1:9092'"
        )


def get_topic(name: str) -> str:
    topics = get_kafka_config().get("topics", {})
    if name not in topics:
        raise KeyError(
            f"Topic '{name}' not found in kafka.yaml under 'topics:'. "
            f"Available: {list(topics.keys())}"
        )
    return topics[name]


def get_consumer_group(name: str) -> str:
    groups = get_kafka_config().get("consumer_groups", {})
    if name not in groups:
        raise KeyError(
            f"Consumer group '{name}' not found in kafka.yaml under 'consumer_groups:'. "
            f"Available: {list(groups.keys())}"
        )
    return groups[name]


def get_retry_config() -> Dict[str, Any]:
    return get_kafka_config().get("retry", {"max_retries": 3, "backoff_seconds": [10, 30, 60]})


def get_consumer_extra_config(group_key: str) -> Dict[str, Any]:
    """Optional per-consumer-group Kafka client properties (e.g. max.poll.interval.ms)."""
    cfg = get_kafka_config().get("consumer_properties") or {}
    if not isinstance(cfg, dict):
        return {}
    extra = cfg.get(group_key)
    return dict(extra) if isinstance(extra, dict) else {}
