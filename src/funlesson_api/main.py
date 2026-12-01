from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import storage
from .api.courses import router as courses_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    storage.init_db()
    storage.fail_interrupted_jobs()
    yield


app = FastAPI(title="funlesson-api", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(courses_router)
