from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.core.config import settings
from app.routers import auth, import_, transactions, analytics, ai
from fastapi.templating import Jinja2Templates

templates = Jinja2Templates(directory="frontend")

app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

@app.get("/")
def home(request: Request):
    return templates.TemplateResponse(
        "google_login.html",
        {"request": request},
    )



app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"success": False, "data": None, "message": str(exc)},
    )


app.include_router(auth.router)
app.include_router(import_.router)
app.include_router(transactions.router)
app.include_router(analytics.router)
app.include_router(ai.router)


@app.get("/health")
async def health():
    return {"success": True, "data": {"status": "ok"}, "message": "PayLens API is running"}
