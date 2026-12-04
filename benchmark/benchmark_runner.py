import json
import os
import time
import urllib.request
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI
from datetime import datetime, timezone

load_dotenv()

RUN_ID = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
LOG_DIR = Path("benchmark/results") / RUN_ID
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "tool_calls.jsonl"

def log_event(event):
    event["timestamp"] = datetime.now(timezone.utc).isoformat()
    with LOG_FILE.open("a", encoding="utf-8") as log:
        log.write(json.dumps(event, default=str) + "\n")

MCP_URL = "http://127.0.0.1:8990/mcp"
END_YEAR = None
BENCHMARK_YEARS = int(os.environ.get("BENCHMARK_YEARS", "30"))

def mcp_tool(name, arguments=None):
    arguments = arguments or {}

    log_event({
        "step": "tool_request",
        "tool": name,
        "arguments": arguments,
    })

    request = {
        "jsonrpc": "2.0",
        "id": int(time.time_ns()),
        "method": "tools/call",
        "params": {
            "name": name,
            "arguments": arguments,
        },
    }

    req = urllib.request.Request(
        MCP_URL,
        data=json.dumps(request).encode(),
        headers={"Content-Type": "application/json"},
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read())
    except Exception as exc:
        log_event({
            "step": "tool_error",
            "tool": name,
            "arguments": arguments,
            "error": str(exc),
        })
        raise

    if "error" in result:
        log_event({
            "step": "tool_error",
            "tool": name,
            "arguments": arguments,
            "error": result["error"],
        })
        raise RuntimeError(result["error"])

    content = result["result"]["content"][0]["text"]
    tool_result = json.loads(content)

    log_event({
        "step": "tool_response",
        "tool": name,
        "arguments": arguments,
        "result": tool_result,
    })

    return tool_result

tools = [
    # {
    #     "type": "function",
    #     "function": {
    #         "name": "game_state",
    #         "description": "Read the live OpenTTD state.",
    #         "parameters": {"type": "object", "properties": {}},
    #     },
    # },
    {
        "type": "function",
        "function": {
            "name": "list_towns",
            "description": "List top towns by population in the game, with x/y tile coordinates.",
            "parameters": {"type": "object", "properties": {
                "limit": {"type": "integer", "description": "Max towns to return", "default": 100},
            }},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "dispatch_route",
            "description": "Dispatch a bus route blueprint. The distance between towns should be larger than 6 tiles and smaller than 60 tiles. ",
            "parameters": {
                "type": "object",
                "properties": {
                    "from_town": {"type": "string"},
                    "to_town": {"type": "string"},
                    "job_id": {"type": "integer"},
                },
                "required": ["from_town", "to_town"],
            },
        },
    }
]

client = OpenAI(
    api_key=os.environ["AZURE_OPENAI_API_KEY"],
    base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
)
deployment = os.environ["AZURE_OPENAI_DEPLOYMENT"]

def get_year(state):
    date = state.get("date")
    if not date:
        raise RuntimeError(f"Game state has no date: {state}")
    return int(date.split(".", 1)[0])


starting_state = mcp_tool("game_state")
starting_year = get_year(starting_state)

# Select the benchmark AI company rather than assuming company zero.
BENCHMARK_COMPANY_ID = int(
    os.environ.get("BENCHMARK_COMPANY_ID", "0")
)

starting_company = next(
    company
    for company in starting_state["companies"]
    if company.get("id") == BENCHMARK_COMPANY_ID
)
starting_value = starting_company["value"]

for step in range(1000):
    mcp_tool("pause")

    state = mcp_tool("game_state")
    elapsed_years = get_year(state) - starting_year

    if elapsed_years >= BENCHMARK_YEARS:
        mcp_tool("pause")
        break
    
    log_event({
        "step": "model_request",
        "model": deployment,
        "game_date": state.get("date"),
    })

    response = client.chat.completions.create(
        model=deployment,
        temperature=0,
        messages=[
            {
                "role": "system",
                "content": (
                    "You manage one OpenTTD company. "
                    f"Maximize {BENCHMARK_YEARS}-year company value while minimizing model cost."
                    "dispatch route at least once per year."
                    "Use the list_towns tool to find towns to connect with bus routes."
                    "The distance between towns should be larger than 6 tiles and smaller than 60 tiles."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(state),
            },
        ],
        tools=tools,
        tool_choice="auto",
    )

    # Usage is billed by Azure, independent of OpenTTD.
    usage = response.usage
    prompt_tokens = usage.prompt_tokens
    completion_tokens = usage.completion_tokens
    cached_tokens = getattr(
        getattr(usage, "prompt_tokens_details", None),
        "cached_tokens",
        0,
    ) or 0
    
    log_event({
        "step": "model_response",
        "model": deployment,
        "game_date": state.get("date"),
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cached_tokens": cached_tokens,
        },
    })

    allowed = {"dispatch_route", "list_towns"}
    message = response.choices[0].message

    for call in message.tool_calls or []:
        if call.function.name not in allowed:
            continue

        arguments = json.loads(call.function.arguments)
        tool_result = mcp_tool(call.function.name, arguments)

        print("Tool:", call.function.name)
        print("Result:", json.dumps(tool_result))

    mcp_tool("unpause")
    time.sleep(10)
    
prompt_cost = prompt_tokens / 1_000_000 * float(
    os.environ["AZURE_OPENAI_PROMPT_USD_PER_M"]
)
completion_cost = completion_tokens / 1_000_000 * float(
    os.environ["AZURE_OPENAI_COMPLETION_USD_PER_M"]
)
cached_cost = cached_tokens / 1_000_000 * float(
    os.environ["AZURE_OPENAI_CACHED_USD_PER_M"]
)

azure_cost_usd = prompt_cost + completion_cost + cached_cost

final_state = mcp_tool("game_state")
final_company = next(
    company for company in final_state["companies"]
    if company.get("id") == BENCHMARK_COMPANY_ID
)
final_value = final_company["value"]

report = {
    "benchmark_years": BENCHMARK_YEARS,
    "start_date": starting_state["date"],
    "end_date": final_state["date"],
    "start_year": starting_year,
    "end_year": get_year(final_state),
    "starting_company_value": starting_value,
    "ending_company_value": final_value,
    "open_ttd_profit": final_value - starting_value,
    "azure_cost_usd": azure_cost_usd,
}

Path("benchmark/results").mkdir(parents=True, exist_ok=True)
Path(LOG_DIR / "benchmark.json").write_text(
    json.dumps(report, indent=2)
)