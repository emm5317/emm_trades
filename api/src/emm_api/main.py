from fastapi import FastAPI

app = FastAPI(title="emm_trades API")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
