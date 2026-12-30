import ollama
from json_repair import repair_json
import json

from config import settings
from models import Report, Action, AgentState, Source
from tools import TOOLS
from exceptions import IterationLimitReached

SYSTEM_PROMPT = """
BACKGROUND: You are a News Analyst. You evaluate all perspectives based on evidence, not assumption. When given a topic you research the topic using the 'search web' tool. Keep searching the web until you feel you have sufficient data then write a report

RULES:
- only use URLs from collected data as sources
- represent each perspective accurately based on the weight of evidence behind it
- search with diverse angles and opposing viewpoints, not just different queries on the same angle.

TOOLS:
- "search_web", Allows you to search the web
    - {"tool": "search_web", "args": {"query": "..."}}
- "write_report", Write a report based on researched data
    - {"tool": "write_report", "args": {"goal": "...", "perspectives": [{"name": "...", "summary": "..."}, ...], "conclusion": "...", "sources": [{"url": "...", "title": "..."}, ...]}}

RESPONSE:
- respond only in JSON
- response format: {"tool": tool_name, "args": arguments}
- only respond with your next needed tool, there can only be one next needed tool
"""

def run(goal: str) -> Report:
    state = AgentState(
        goal=goal,
        history=[],
        iteration=0,
    )
    error = ""
    # while not done and iteration are less than 10
    while not state.done and state.iteration < settings.max_iterations:
        # Count every step, including failed ones, so the loop always ends
        state.iteration += 1

        # Think
        action = think(state, error)

        # Act
        try:
            result = TOOLS[action.tool](**action.args)
            if action.tool == "write_report":
                result = check_report(result, state)
            error = ""
        except Exception as e:
            # Tell the LLM what went wrong on its next step
            error = f"{action.tool} failed: {type(e).__name__}: {e}"
            continue

        #Observe
        if action.tool == "write_report":
            return result
        elif action.tool == "search_web":
            state.history.append(result)

    message = f"Agent used all {settings.max_iterations} steps without writing a report"
    if error:
        message += f" (last error: {error})"
    raise IterationLimitReached(message)

def check_report(report: Report, state: AgentState) -> Report:
    # Only keep sources that came from the searches
    found = {result.url: result.title for search in state.history for result in search.results}
    if not found:
        raise ValueError("search the web before writing a report")

    urls = dict.fromkeys(source.url for source in report.sources if source.url in found)
    if not urls:
        raise ValueError("sources must use URLs from the search results")

    report.goal = state.goal
    report.sources = [Source(url=url, title=found[url]) for url in urls]
    return report

def think(state: AgentState, error: str = "") -> Action:
    messages=[
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Goal: {state.goal}"}
    ]

    # History
    history = state.history
    for result in history:
        assitant = {"role": "assistant", "content": json.dumps({"tool": "search_web", "args": {"query": result.query}})}
        user = {"role": "user", "content": f"{json.dumps(result.model_dump())}"}
        messages.append(assitant)
        messages.append(user)

    if error:
        messages.append({"role": "user", "content": f"Your last step failed. {error}. Fix the problem or try a different step."})

    # Last step, so ask for the report
    if history and state.iteration == settings.max_iterations:
        messages.append({"role": "user", "content": "This is your last step. Respond with write_report now, using the data you have collected."})

    # Try 3 attempts
    last_error = None
    for attempt in range(3):
        # Get response
        response = ollama.chat(
            model=settings.llm_model,
            messages=messages
        )
        try:
            action = json.loads(response.message.content)
            # LLM responds with correct JSON
            return Action(**action)
        except Exception as e:
            try:
                # Try to repair
                fixed = repair_json(response.message.content)
                return Action(**json.loads(fixed))
            except Exception:
                # Try again
                last_error = e
                continue

    raise ValueError(f"LLM returned invalid response: {last_error}")
