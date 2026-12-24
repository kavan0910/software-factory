"""How the security part works, with values that suit most teams. A factory passes its own settings, which have the same
names; anyone else can keep these in `security.yaml`."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Settings(Strict):
    enabled: bool = True
    block: list[Literal["critical", "high", "medium", "low"]] = ["critical", "high"]
    changed_routes: bool = True  # also attack the routes a change can reach, for flaws nobody has reported yet
    scan_after_risky_merge: bool = False  # run the scanners when a merge touched routes, dependencies or the build
    attackers: int = Field(1, ge=1, le=6)  # how many attack at once, sharing one request budget
    scan_every_h: float = Field(0, ge=0)  # 0: only when asked
    scan_review: bool = False  # let a scheduled scan review the source with a model too (paid)
    scan_max_usd: float = Field(5, gt=0)
