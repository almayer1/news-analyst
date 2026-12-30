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
- include a perspective that disagrees with the main view when the searches found one
- only state facts and numbers from the search results, and keep what they refer to
- list every page you used in "sources"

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
            if action.tool == "search_web":
                check_search(action, state)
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

def must_write(state: AgentState) -> bool:
    # Out of steps or searches, so the next action has to be the report
    return state.iteration >= settings.max_iterations or len(state.history) >= settings.max_searches

def check_search(action: Action, state: AgentState):
    if len(state.history) >= settings.max_searches:
        raise ValueError("no searches left, use write_report")

    query = str(action.args.get("query", "")).strip().lower()
    if query in [search.query.strip().lower() for search in state.history]:
        raise ValueError("you already ran this search, try a different angle")

def check_report(report: Report, state: AgentState) -> Report:
    if len(state.history) < settings.min_searches and not must_write(state):
        raise ValueError(f"run at least {settings.min_searches} searches before writing a report")

    # Only keep sources that came from the searches
    found = {url_key(result.url): result for search in state.history for result in search.results}
    if not found:
        raise ValueError("search the web before writing a report")

    keys = dict.fromkeys(url_key(source.url) for source in report.sources)
    sources = [Source(url=found[key].url, title=found[key].title) for key in keys if key in found]
    if not sources:
        raise ValueError("sources must use URLs from the search results")

    report.goal = state.goal
    report.sources = sources
    return report

def url_key(url: str) -> str:
    # LLMs often drop "www." or add a final slash, so ignore those when comparing
    return url.strip().split("://")[-1].removeprefix("www.").rstrip("/").lower()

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

    # Tell the LLM where it is in the research
    if history and must_write(state):
        messages.append({"role": "user", "content": "You have no searches left. Respond with write_report now, using the data from all of your searches."})
    elif history and len(history) < settings.min_searches:
        messages.append({"role": "user", "content": f"You have run {len(history)} of at least {settings.min_searches} searches. Respond with search_web, using a different angle or an opposing viewpoint."})

    # Try 3 attempts
    last_error = None
    for attempt in range(3):
        # Get response
        response = ollama.chat(
            model=settings.llm_model,
            messages=messages,
            options={"num_ctx": settings.context_tokens}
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
