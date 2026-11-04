from typing import Literal

from pydantic import Field, field_validator, model_validator

from .schemas import Input


class CharacterInput(Input):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=6000)
    personality: str = Field(default="", max_length=4000)
    scenario: str = Field(default="", max_length=4000)
    first_mes: str = Field(default="", max_length=4000)
    mes_example: str = Field(default="", max_length=6000)
    mode: Literal["companion", "roleplay"] = "roleplay"
    is_default: bool = False


class CharacterPatch(Input):
    revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=6000)
    personality: str | None = Field(default=None, max_length=4000)
    scenario: str | None = Field(default=None, max_length=4000)
    first_mes: str | None = Field(default=None, max_length=4000)
    mes_example: str | None = Field(default=None, max_length=6000)
    mode: Literal["companion", "roleplay"] | None = None
    is_default: bool | None = None
    archived: bool | None = None


class WorldbookInput(Input):
    name: str = Field(min_length=1, max_length=100)
    scan_depth: int = Field(default=8, ge=1, le=50)
    token_budget: int = Field(default=1200, ge=1, le=8000)
    enabled: bool = True


class WorldbookPatch(Input):
    revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    scan_depth: int | None = Field(default=None, ge=1, le=50)
    token_budget: int | None = Field(default=None, ge=1, le=8000)
    enabled: bool | None = None


def clean_keywords(values):
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise ValueError("Keywords must be strings")
    cleaned = list(dict.fromkeys(value.strip() for value in values if value.strip()))
    if any(len(value) > 120 for value in cleaned):
        raise ValueError("Keyword too long")
    return cleaned


class EntryInput(Input):
    title: str = Field(min_length=1, max_length=120)
    keywords: list[str] = Field(default_factory=list, max_length=30)
    content: str = Field(min_length=1, max_length=6000)
    enabled: bool = True
    constant: bool = False
    priority: int = Field(default=100, ge=-10000, le=10000)

    @field_validator("keywords", mode="before")
    @classmethod
    def keywords_clean(cls, value):
        return clean_keywords(value)

    @model_validator(mode="after")
    def needs_keyword(self):
        if not self.constant and not self.keywords:
            raise ValueError("Nonconstant entries need at least one keyword")
        return self


class EntryPatch(Input):
    revision: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    keywords: list[str] | None = Field(default=None, max_length=30)
    content: str | None = Field(default=None, min_length=1, max_length=6000)
    enabled: bool | None = None
    constant: bool | None = None
    priority: int | None = Field(default=None, ge=-10000, le=10000)

    @field_validator("keywords", mode="before")
    @classmethod
    def keywords_clean(cls, value):
        return clean_keywords(value) if value is not None else None


class BindingInput(Input):
    revision: int = Field(ge=1)
    worldbook_ids: list[str] = Field(default_factory=list, max_length=20)


class PersonaPatch(Input):
    revision: int = Field(ge=1)
    name: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=4000)


class CardImport(Input):
    card: dict

    @field_validator("card")
    @classmethod
    def bounded_card(cls, value):
        import json

        if len(json.dumps(value, ensure_ascii=False)) > 150000:
            raise ValueError("Card too large")
        return value
