from fastapi import FastAPI

from clip_factory.infrastructure.database import Database

from .figures import QualityFigures, quality_figures


def register_quality_routes(app: FastAPI, database: Database) -> None:
    @app.get("/v1/quality")
    def get_quality() -> QualityFigures:
        return quality_figures(database)
