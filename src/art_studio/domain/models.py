from enum import StrEnum


class Category(StrEnum):
    OFFICIAL = "official_assets"
    ENVIRONMENT = "generated_environments"
    COMPOSITION = "composition_assets"
    VARIATION = "servant_variations"


class Source(StrEnum):
    OFFICIAL = "official"
    USER = "user_supplied"
    GENERATED = "generated"


class JobState(StrEnum):
    DRAFT = "draft"
    QUEUED = "queued"
    SUBMITTED = "submitted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    UNKNOWN = "unknown"


class Review(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class Rights(StrEnum):
    UNKNOWN = "unknown"
    PRIVATE = "private"
    DISTRIBUTION = "verified_distribution"


class Publication(StrEnum):
    PRIVATE = "private"
    PUBLISHED = "published"


REVIEW_TRANSITIONS = {
    Review.PENDING: {Review.APPROVED, Review.REJECTED, Review.ARCHIVED},
    Review.APPROVED: {Review.PENDING, Review.ARCHIVED},
    Review.REJECTED: {Review.PENDING, Review.ARCHIVED},
    Review.ARCHIVED: {Review.PENDING},
}
