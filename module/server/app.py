# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from contextlib import asynccontextmanager

import argparse
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from module.logger import logger
from module.server.api_logger import ensure_api_logger
from module.server.home_router import home_app
from module.server.log_router import log_app
from module.server.script_router import script_app
from module.server.stats_router import stats_app
from module.server.tool_router import tool_app
from module.server.chesslineup_router import chesslineup_app
from module.server.android_router import android_app
from module.server.auth import LanAuthMiddleware
from module.server import web_gui_updater
from starlette import status
from starlette.responses import JSONResponse
from module.server.setting import State
from module.server.main_manager import mm



@asynccontextmanager
async def lifespan(app: FastAPI):
    await on_startup()
    yield
    await on_shutdown()

app = FastAPI(
    title='OAS',
    description='OAS web service',
    version='0.0.0',
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)

app.include_router(home_app)
app.include_router(script_app)
app.include_router(stats_app)
app.include_router(log_app)
app.include_router(tool_app)
app.include_router(chesslineup_app)
app.include_router(android_app)

app.mount('/tool/chesslineup/static', StaticFiles(directory=str(
    Path(__file__).resolve().parent / 'web/chesslineup/static')), name='chesslineup_static')

annotator_static_dir = Path(__file__).resolve().parent / "web" / "annotator" / "static"
if annotator_static_dir.exists():
    app.mount("/tool/annotator/static", StaticFiles(directory=str(annotator_static_dir)), name="annotator_static")


class _NoCacheStaticFiles(StaticFiles):
    """网页控制台静态资源：响应强制不缓存，避免热更后命中旧资源。"""

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(
            full_path, stat_result, scope, status_code=status_code
        )
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response


# 网页控制台（OASX web）：构建时打进 web/gui，存在才挂载，缺失时容器照常启动。
# Web console (OASX web): bundled into web/gui at build time; mounted only when present.
oasx_web_dir = Path(__file__).resolve().parent / "web" / "gui"
if (oasx_web_dir / "index.html").exists():
    app.mount(
        "/gui",
        _NoCacheStaticFiles(directory=str(oasx_web_dir), html=True),
        name="oasx_web",
    )


async def on_startup():
    """
    app.state 的生命周期在定义app的时候就有了
    :return:
    """
    ensure_api_logger()
    web_gui_updater.start_background_check()
    logger.info('OAS web service startup done')
    if app.state.script_instances:
        await mm.restart_processes(app.state.script_instances)


async def on_shutdown():
    logger.info('OAS web service shutdown done')


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Internal Server Error: ", exc_info=True)

    message = ', '.join(str(arg) for arg in exc.args) if exc.args else str(exc)

    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            'message': message
        },
    )


def fastapi_app():
    parser = argparse.ArgumentParser(description="OAS web service")
    parser.add_argument(
        "-k", "--key", type=str, help="Password of OAS. No password by default"
    )
    parser.add_argument(
        "--cdn",
        action="store_true",
        help="Use jsdelivr cdn for pywebio static files (css, js). Self host cdn by default.",
    )
    parser.add_argument(
        "--run",
        nargs="+",
        type=str,
        help="Run OAS by config names on startup",
    )
    args, _ = parser.parse_known_args()
    # ------------------------------------------------------------------------------------------------------------------

    runs = None
    if args.run:
        runs = args.run
    elif State.deploy_config.Run:
        # TODO: refactor poor_yaml_read() to support list
        tmp = State.deploy_config.Run.split(",")
        runs = [l.strip(" ['\"]") for l in tmp if len(l)]
    # ------------------------------------------------------------------------------------------------------------------
    app.state.script_instances = runs

    # 局域网监听时补上口令校验；回环来源（App 自身）不受影响
    app.add_middleware(LanAuthMiddleware, password=State.deploy_config.Password)

    return app
