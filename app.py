from fastapi import FastAPI, HTTPException
from ollama import ResponseError

from models import RequestResearch
from agent import run
from exceptions import IterationLimitReached
from store import init_db, save_report, get_reports

app = FastAPI()
init_db()

@app.post("/research")
def research(request: RequestResearch):
    try:
        report = run(request.goal)
    except ConnectionError:
        raise HTTPException(status_code=503, detail="Could not reach Ollama. Check that it is running.")
    except (IterationLimitReached, ResponseError, ValueError) as e:
        raise HTTPException(status_code=502, detail=str(e))

    save_report(report)
    return report
    
@app.get("/reports")
def reports():
    reports = get_reports()
    return reports
