"""
Factor Plugin Interface + Registry — V2.1
Adding a new factor: create class + register. Zero changes to pipeline.
"""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from data.features import FeatureStore

logger = logging.getLogger(__name__)


@dataclass
class FactorResult:
    """Standard output from a factor."""
    score: float        # [-1.0, +1.0]
    reason: str = ""    # Human-readable explanation
    details: dict = field(default_factory=dict)  # Sub-scores, raw values


class BaseFactor(ABC):
    """Plugin interface. All factors implement this."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique factor name."""
        ...

    @property
    @abstractmethod
    def group(self) -> str:
        """Group this factor belongs to: trend, momentum, positioning, mean_reversion"""
        ...

    @abstractmethod
    def score(self, features: FeatureStore, regime: str) -> FactorResult:
        """
        Score the market based on features.
        Factors MUST NOT compute indicators — read from FeatureStore only.
        Regime is passed for regime-adaptive behavior.
        """
        ...


class FactorRegistry:
    """
    Central registry for factor plugins.
    Adding a factor: FactorRegistry.register(MyFactor())
    """
    _factors: dict[str, list[BaseFactor]] = {}

    @classmethod
    def register(cls, factor: BaseFactor):
        """Register a factor plugin."""
        group = factor.group
        if group not in cls._factors:
            cls._factors[group] = []

        # Prevent duplicate registration
        existing_names = [f.name for f in cls._factors[group]]
        if factor.name not in existing_names:
            cls._factors[group].append(factor)
            logger.debug(f"Registered factor: {factor.name} → group: {group}")

    @classmethod
    def get_group(cls, group: str) -> list[BaseFactor]:
        """Get all factors in a group."""
        return cls._factors.get(group, [])

    @classmethod
    def all_groups(cls) -> dict[str, list[BaseFactor]]:
        """Get all registered groups and their factors."""
        return dict(cls._factors)

    @classmethod
    def score_group(
        cls, group: str, features: FeatureStore, regime: str,
    ) -> tuple[float, dict]:
        """
        Score all factors in a group and aggregate to 1 group score.
        Returns (group_score, details_dict).
        """
        factors = cls.get_group(group)
        if not factors:
            return 0.0, {}

        total_score = 0.0
        weight_per_factor = 1.0 / len(factors)
        details = {}

        for factor in factors:
            result = factor.score(features, regime)
            total_score += result.score * weight_per_factor
            details[factor.name] = {
                "score": result.score,
                "reason": result.reason,
                **result.details,
            }

        # Clamp to [-1, 1]
        group_score = max(-1.0, min(1.0, total_score))
        return round(group_score, 4), details

    @classmethod
    def reset(cls):
        """Clear registry (for testing)."""
        cls._factors = {}
