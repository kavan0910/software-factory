"""How the knowledge part works, with values that suit most teams. A factory passes its own settings, which have the
same names; anyone else can keep these in `knowledge.yaml`."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from swf_base.masking import ALL_KINDS


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rag(Strict):
    enabled: bool = True
    embedder: Literal["hash", "fastembed"] = "hash"  # fastembed: by meaning (the `semantic` extra), then reindex
    dim: int = Field(512, ge=64, le=4096)
    chunk_chars: int = Field(1200, ge=200)
    overlap_chars: int = Field(150, ge=0)
    top_k: int = Field(4, ge=1, le=20)
    min_score: float | None = Field(None, ge=0, le=1)  # none: the embedder's own floor (their scales differ)
    max_chars: int = Field(6000, ge=500)  # a ceiling on what one answer to an agent holds

    @model_validator(mode="after")
    def _overlap(self):
        if self.overlap_chars >= self.chunk_chars // 2:
            raise ValueError("overlap_chars must be under half of chunk_chars")
        return self


class Guardrails(Strict):
    """Personal data is masked before a document is stored."""

    enabled: bool = True
    kinds: list[str] = list(ALL_KINDS)
    allow: list[str] = []  # regexes (full match) that are never masked
    mask_documents: bool = True


class SystemMap(Strict):
    enabled: bool = True
    every_min: float = Field(10, ge=0)  # how often each branch is looked at; it is read again only if it moved
    max_chars: int = Field(9000, ge=1000)


class Wiki(Strict):
    """Confluence Cloud. The token is never kept here: it comes from KNOWLEDGE_CONFLUENCE_TOKEN."""

    site: str = ""  # https://yourteam.atlassian.net
    email: str = ""
    sync_every_h: float = Field(6, ge=0)  # 0: only when someone asks
    max_pages: int = Field(2000, ge=1)


class Settings(Strict):
    rag: Rag = Rag()
    guardrails: Guardrails = Guardrails()
    system_map: SystemMap = SystemMap()
    confluence: Wiki = Wiki()
