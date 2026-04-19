from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TopicPair:
    majority: str
    minority: str


TOPIC_PAIRS: list[TopicPair] = [
    TopicPair(majority="テレビ番組", minority="映画"),
    TopicPair(majority="コーヒー", minority="紅茶"),
    TopicPair(majority="犬", minority="猫"),
    TopicPair(majority="電車", minority="バス"),
    TopicPair(majority="海", minority="山"),
    TopicPair(majority="ラーメン", minority="うどん"),
]
