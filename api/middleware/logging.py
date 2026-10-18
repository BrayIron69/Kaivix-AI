import time

from fastapi import FastAPI, Request

from utils.logger import Logger


def register_logging_middleware(app: FastAPI):

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        start_time = time.perf_counter()

        response = await call_next(request)

        duration = (time.perf_counter() - start_time) * 1000

        line = (
            f"{request.method} {request.url.path} - "
            f"{response.status_code} - {duration:.2f}ms"
        )

        # Logger writes to stdout as well as the log file, which is what
        # makes this line visible in Render's Logs view.
        Logger().info(line)

        return response
