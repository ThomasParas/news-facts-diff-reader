from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.config import Settings
from app.llm.base import CostGuard, ProviderConfigError
from app.llm.providers import make_provider


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.db.session() as session:
        yield session


SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionDep = Annotated[Session, Depends(get_session)]


def reader_llm(settings: Settings) -> CostGuard:
    """The configured provider with the configured cap, or a 400 that says what to change."""
    try:
        return CostGuard(make_provider(settings), settings.max_cost_per_run_usd)
    except ProviderConfigError as err:
        raise HTTPException(400, str(err)) from err
