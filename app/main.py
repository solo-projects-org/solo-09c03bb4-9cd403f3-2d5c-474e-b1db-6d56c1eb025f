"""FastAPI 入口：钻孔岩芯箱目录补录服务。"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from . import service
from .database import DbConn, init_db
from .graph import CyclicError
from .schemas import (
    BoxList,
    ManifestAck,
    ManifestIn,
    ManifestSummary,
    PositionReport,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="钻孔岩芯箱目录补录服务",
    version="1.0.0",
    description=(
        "按钻孔接收岩芯箱清单，合并各清单的由浅到深关系；"
        "成环则整份退回；按孔查询箱子在所有相容箱序中的最早/最晚排位。"
    ),
    lifespan=lifespan,
)


@app.exception_handler(CyclicError)
def _cyclic_handler(request, exc: CyclicError) -> JSONResponse:
    # 取路径参数用于提示
    bh = request.path_params.get("borehole_id", "")
    mn = request.path_params.get("manifest_no", "")
    return JSONResponse(
        status_code=409,
        content={
            "error": "cyclic_order",
            "borehole_id": bh,
            "manifest_no": mn,
            "cycle": exc.cycle,
            "cycle_provenance": exc.provenance,
            "message": (
                "各清单先后关系合并后成环，本次报送已退回，现行清单状态不变；"
                "环上每条关系及来源清单见 cycle_provenance"
            ),
        },
    )


@app.exception_handler(service.NotFoundError)
def _not_found_handler(request, exc: service.NotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"error": "not_found", "message": str(exc)})


@app.exception_handler(service.ConflictError)
def _conflict_handler(request, exc: service.ConflictError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"error": "conflict", "message": str(exc)})


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post(
    "/boreholes/{borehole_id}/manifests/{manifest_no}",
    response_model=ManifestAck,
    status_code=201,
    summary="接收一份清单",
)
def create_manifest(
    borehole_id: str, manifest_no: str, payload: ManifestIn, conn: DbConn
) -> dict:
    if payload.manifest_no != manifest_no:
        return JSONResponse(
            status_code=422,
            content={
                "error": "manifest_no_mismatch",
                "message": "路径中的清单号与报文体不一致",
            },
        )
    return service.submit_manifest(
        conn, borehole_id, manifest_no, payload.box_nos, allow_replace=False
    )


@app.put(
    "/boreholes/{borehole_id}/manifests/{manifest_no}",
    response_model=ManifestAck,
    summary="按清单号整份换报（不存在则新建）",
)
def replace_manifest(
    borehole_id: str, manifest_no: str, payload: ManifestIn, conn: DbConn
) -> dict:
    if payload.manifest_no != manifest_no:
        return JSONResponse(
            status_code=422,
            content={
                "error": "manifest_no_mismatch",
                "message": "路径中的清单号与报文体不一致",
            },
        )
    return service.submit_manifest(
        conn, borehole_id, manifest_no, payload.box_nos, allow_replace=True
    )


@app.get(
    "/boreholes/{borehole_id}/boxes/{box_no}/position",
    response_model=PositionReport,
    summary="查询某箱在所有相容箱序中的最早/最晚排位",
)
def box_position(borehole_id: str, box_no: str, conn: DbConn) -> dict:
    return service.get_position(conn, borehole_id, box_no)


@app.get(
    "/boreholes/{borehole_id}/boxes",
    response_model=BoxList,
    summary="列出该孔现行清单中全部箱子的排位区间",
)
def borehole_boxes(borehole_id: str, conn: DbConn) -> dict:
    return service.list_boxes(conn, borehole_id)


@app.get(
    "/boreholes/{borehole_id}/manifests",
    response_model=list[ManifestSummary],
    summary="列出该孔现行清单及各自箱序（留档查看）",
)
def borehole_manifests(borehole_id: str, conn: DbConn) -> list[dict]:
    return service.list_manifests(conn, borehole_id)
