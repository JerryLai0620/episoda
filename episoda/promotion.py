"""Pure policy objects for promoting reviewed drafts into Episodes."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
from typing import Any, Mapping

from .situations import coerce_situation_class

_PROTOCOL_FIELDS = frozenset({"review_decision", "control_actor", "control_action"})


def _is_group_chat(chat: str) -> bool:
    low = chat.strip().lower()
    return low.startswith(("group:", "grp_")) or "-group" in low


@dataclass(frozen=True)
class PromotionPolicy:
    """Defaults for a reviewed draft becoming an Episode."""

    source: str = "draft_brief"
    kind: str = "conversation"
    owner: str = "episoda"
    situation_class: str = "對話"
    tags: tuple[str, ...] = ("group", "reviewed")
    confidence: str = "observed"
    episode_prefix: str = "ep_draft_"
    review_prefix: str = "rev_promote_"
    review_decision: str = "approved"
    meters_source: str = "stance:promote_draft"
    control_actor: str = "stance"
    control_action: str = "promote_draft"
    transcript: str = "{sender}: {text}"

    def for_draft(self, draft: Mapping[str, Any]) -> "PromotionPolicy":
        policy = self.for_chat(str(draft.get("chat") or ""))
        overrides = draft.get("promotion") or {}
        if not isinstance(overrides, Mapping):
            raise ValueError("draft.promotion must be a mapping")
        requested = set(overrides)
        protected = requested & _PROTOCOL_FIELDS
        if protected:
            raise ValueError(f"promotion overrides cannot change protocol fields: {sorted(protected)}")
        unknown = requested - {item.name for item in fields(type(self))}
        if unknown:
            raise ValueError(f"unsupported promotion overrides: {sorted(unknown)}")
        normalized: dict[str, Any] = {}
        for key, value in overrides.items():
            if key == "tags":
                if isinstance(value, str) or not isinstance(value, (list, tuple)):
                    raise ValueError("promotion.tags must be a list of strings")
                tags = tuple(str(item).strip() for item in value if str(item).strip())
                if not tags:
                    raise ValueError("promotion.tags must not be empty")
                normalized[key] = tags
                continue
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"promotion.{key} must be a non-empty string")
            normalized[key] = value.strip()
        policy = replace(policy, **normalized)
        if "{sender}" not in policy.transcript or "{text}" not in policy.transcript:
            raise ValueError("promotion.transcript must contain {sender} and {text}")
        if not policy.episode_prefix or not policy.review_prefix:
            raise ValueError("promotion id prefixes must not be empty")
        if policy.kind == "conversation":
            policy = replace(
                policy, situation_class=coerce_situation_class(policy.situation_class)
            )
        return policy

    def for_chat(self, chat: str) -> "PromotionPolicy":
        if _is_group_chat(chat):
            return self
        tags = tuple("dm" if tag == "group" else tag for tag in self.tags)
        if "dm" not in tags:
            tags = tags + ("dm",)
        return replace(self, tags=tags)

    def episode_id(self, draft_id: str) -> str:
        return f"{self.episode_prefix}{draft_id}"

    def review_id(self, draft_id: str) -> str:
        return f"{self.review_prefix}{draft_id}"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
