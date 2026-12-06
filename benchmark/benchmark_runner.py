import json
import os
import time
import urllib.request
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI
from datetime import datetime, timezone

load_dotenv()

print(os.environ["AZURE_OPENAI_PROMPT_USD_PER_M"])
print(os.environ["AZURE_OPENAI_COMPLETION_USD_PER_M"])
print(os.environ["AZURE_OPENAI_CACHED_USD_PER_M"])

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
BENCHMARK_START_DATE = os.environ.get("BENCHMARK_START_DATE", "")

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
    {
        "type": "function",
        "function": {
            "name": "build_road_segment",
            "description": "Build exactly one road segment between adjacent map tiles.",
            "parameters": {"type": "object", "properties": {
                "from": {"type": "integer", "description": "The starting tile of the road segment"},
                "to": {"type": "integer", "description": "The ending tile of the road segment"},
            }, "required": ["from", "to"]},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "build_bus_stop",
            "description": "Build a bus stop at tile, facing the adjacent front tile.",
            "parameters": {"type": "object", "properties": {
                "tile": {"type": "integer", "description": "Bus stop tile"},
                "front": {"type": "integer", "description": "Adjacent road tile in front of the stop"},
            }, "required": ["tile", "front"]},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "build_depot",
            "description": "Build a road vehicle depot at tile, facing the adjacent front tile.",
            "parameters": {"type": "object", "properties": {
                "tile": {"type": "integer", "description": "Depot tile"},
                "front": {"type": "integer", "description": "Adjacent road tile in front of the depot"},
            }, "required": ["tile", "front"]},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "buy_bus",
            "description": "Buy one bus of engine ID engine at depot tile.",
            "parameters": {"type": "object", "properties": {
                "depot": {"type": "integer", "description": "Depot tile"},
                "engine": {"type": "integer", "description": "Buildable bus engine ID"},
            }, "required": ["depot", "engine"]},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "clone_bus",
            "description": "Clone vehicle into depot, keeping its orders.",
            "parameters": {"type": "object", "properties": {
                "depot": {"type": "integer", "description": "Depot tile"},
                "vehicle": {"type": "integer", "description": "Existing vehicle ID to clone"},
            }, "required": ["depot", "vehicle"]},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "add_full_load_order",
            "description": "Append a full-load order for station to vehicle.",
            "parameters": {"type": "object", "properties": {
                "vehicle": {"type": "integer", "description": "Vehicle ID"},
                "station": {"type": "integer", "description": "Station ID"},
            }, "required": ["vehicle", "station"]},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "start_stop_vehicle",
            "description": "Start or stop a vehicle.",
            "parameters": {"type": "object", "properties": {
                "vehicle": {"type": "integer", "description": "Vehicle ID"},
            }, "required": ["vehicle"]},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "send_vehicle_to_depot",
            "description": "Send a vehicle to its depot.",
            "parameters": {"type": "object", "properties": {
                "vehicle": {"type": "integer", "description": "Vehicle ID"},
            }, "required": ["vehicle"]},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "sell_vehicle",
            "description": "Sell a vehicle while it is in a depot.",
            "parameters": {"type": "object", "properties": {
                "vehicle": {"type": "integer", "description": "Vehicle ID"},
            }, "required": ["vehicle"]},
        }
    },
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

def parse_game_date(date):
    if not date:
        raise RuntimeError("Game state has no date")
    year, month = map(int, date.split(".", 1))
    return year, month

def wait_for_start_date(target_date, poll_interval_s=1, timeout_s=3600):
    target_year, target_month = parse_game_date(target_date)

    if target_month not in (1, 4, 7, 10):
        raise ValueError(
            "BENCHMARK_START_DATE must be a quarter boundary: "
            "YYYY.01, YYYY.04, YYYY.07, or YYYY.10"
        )

    target_index = target_year * 12 + target_month
    state = mcp_tool("game_state")
    current_year, current_month = parse_game_date(state["date"])
    current_index = current_year * 12 + current_month

    if current_index > target_index:
        raise RuntimeError(
            f"Target start date {target_date} has passed; "
            f"current game date is {state['date']}"
        )

    if current_index == target_index:
        if state["date"] != target_date:
            raise RuntimeError(
                f"Expected {target_date} when synchronizing, got {state['date']}"
            )
        return state

    mcp_tool("unpause")
    deadline = time.monotonic() + timeout_s

    while time.monotonic() < deadline:
        time.sleep(poll_interval_s)
        state = mcp_tool("game_state")
        current_year, current_month = parse_game_date(state["date"])
        current_index = current_year * 12 + current_month

        if current_index > target_index:
            mcp_tool("pause")
            raise RuntimeError(
                f"Game skipped target start date {target_date}; "
                f"current game date is {state['date']}"
            )

        if current_index == target_index:
            if state["date"] != target_date:
                raise RuntimeError(
                    f"Expected {target_date} when synchronizing, got {state['date']}"
                )
            return state

    mcp_tool("pause")
    raise TimeoutError(
        f"Timed out waiting for game date {target_date}; "
        f"last observed date was {state['date']}"
    )

def quarter_key(date):
    year, month = parse_game_date(date)
    return year, (month - 1) // 3 + 1


def previous_quarter_key(date):
    year, quarter = quarter_key(date)
    if quarter == 1:
        return year - 1, 4
    return year, quarter - 1


def elapsed_months(start_date, end_date):
    start_year, start_month = parse_game_date(start_date)
    end_year, end_month = parse_game_date(end_date)
    return (end_year - start_year) * 12 + end_month - start_month


def get_benchmark_company(state):
    company = next(
        (c for c in state["companies"]
         if c.get("id") == BENCHMARK_COMPANY_ID),
        None,
    )
    if company is None:
        raise RuntimeError(
            f"Benchmark company {BENCHMARK_COMPANY_ID} missing from game state"
        )
    return company


def record_completed_quarter(state, records):
    company = get_benchmark_company(state)
    for field in ("income", "expense"):
        if field not in company:
            raise RuntimeError(f"Company state is missing {field!r}")

    # The GameScript requests economy quarter 1: the previous completed quarter.
    records[previous_quarter_key(state["date"])] = {
        "income": int(company["income"]),
        "expense": int(company["expense"]),
    }


def benchmark_quarters(start_date, end_date):
    start_year, start_month = parse_game_date(start_date)
    end_year, end_month = parse_game_date(end_date)

    if start_month not in (1, 4, 7, 10) or end_month not in (1, 4, 7, 10):
        raise RuntimeError(
            "Quarterly profit requires benchmark start/end dates "
            "on quarter boundaries"
        )

    current = quarter_key(start_date)
    end = quarter_key(end_date)
    quarters = []

    while current < end:
        quarters.append(current)
        year, quarter = current
        current = (year + 1, 1) if quarter == 4 else (year, quarter + 1)

    return quarters


if not BENCHMARK_START_DATE:
    raise RuntimeError("Set BENCHMARK_START_DATE, for example 1950.04")

starting_state = wait_for_start_date(BENCHMARK_START_DATE)
starting_year = get_year(starting_state)

# Select the benchmark AI company rather than assuming company zero.
BENCHMARK_COMPANY_ID = int(
    os.environ.get("BENCHMARK_COMPANY_ID", "0")
)

starting_company = get_benchmark_company(starting_state)
starting_value = starting_company["value"]
starting_money = int(starting_company["money"])
starting_loan = int(starting_company["loan"])

quarter_records = {}
record_completed_quarter(starting_state, quarter_records)

messages = [
    {"role": "system", "content":  (
                    "You manage one OpenTTD company using the available Executor tools. "
                    f"Maximize {BENCHMARK_YEARS}-year company value while minimizing model cost."
                    "Each tool performs one primitive action and waits for its result; keep the game unpaused "
                    "while the Executor runs. Use tool calls to take useful actions, using exact IDs and tiles "
                    "from the game state and respecting each action's prerequisites."
                )},
]
prompt_tokens_total = 0
completion_tokens_total = 0
cached_tokens_total = 0

mcp_tool("unpause")

for step in range(1000):
    
    state = mcp_tool("game_state")
    record_completed_quarter(state, quarter_records)

    if elapsed_months(starting_state["date"], state["date"]) >= BENCHMARK_YEARS * 12:
        mcp_tool("pause")
        break
    
    log_event({
        "step": "model_request",
        "model": deployment,
        "game_date": state.get("date"),
    })

    messages.append({
        "role": "user",
        "content": json.dumps(state),
    })

    # for _ in range(6):  # Limit tool-call rounds
    response = client.chat.completions.create(
        model=deployment,
        temperature=0,
        messages=messages,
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
    
    prompt_tokens_total += usage.prompt_tokens
    completion_tokens_total += usage.completion_tokens
    cached_tokens_total += (
        getattr(
            getattr(usage, "prompt_tokens_details", None),
            "cached_tokens",
            0,
        ) or 0
    )
    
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

    allowed = {tool["function"]["name"] for tool in tools}
    message = response.choices[0].message

    if not message.tool_calls:
        messages.append({
            "role": "assistant",
            "content": message.content or "",
        })
        continue

    # Preserve the assistant's tool-call request in the conversation.
    messages.append(message.model_dump(exclude_none=True))

    for call in message.tool_calls:
        if call.function.name not in allowed:
            print("Tool call not allowed:", call.function.name)
            continue

        result = mcp_tool(
            call.function.name,
            json.loads(call.function.arguments),
        )
        messages.append({
            "role": "tool",
            "tool_call_id": call.id,
            "content": json.dumps(result),
        })
        
        print("Tool:", call.function.name)
        print("Result:", json.dumps(result))
    # else:
    #     raise RuntimeError("Model exceeded the tool-call round limit")

    
prompt_cost = (
    (prompt_tokens_total - cached_tokens_total)
    / 1_000_000
    * float(os.environ["AZURE_OPENAI_PROMPT_USD_PER_M"])
)
completion_cost = (
    completion_tokens_total
    / 1_000_000
    * float(os.environ["AZURE_OPENAI_COMPLETION_USD_PER_M"])
)
cached_cost = (
    cached_tokens_total
    / 1_000_000
    * float(os.environ["AZURE_OPENAI_CACHED_USD_PER_M"])
)

azure_cost_usd = prompt_cost + completion_cost + cached_cost

final_state = mcp_tool("game_state")
record_completed_quarter(final_state, quarter_records)
final_company = get_benchmark_company(final_state)

expected_quarters = benchmark_quarters(
    starting_state["date"],
    final_state["date"],
)
missing_quarters = [
    quarter for quarter in expected_quarters
    if quarter not in quarter_records
]
if missing_quarters:
    raise RuntimeError(
        f"Missing quarterly financial data for: {missing_quarters}"
    )

# Expenses are signed negative in the GameScript state.
# These API fields cover recurring income/expenses, not one-off purchases.
recurring_operating_result = sum(
    quarter_records[quarter]["income"] + quarter_records[quarter]["expense"]
    for quarter in expected_quarters
)

loan_adjusted_cash_flow = (
    (int(final_company["money"]) - starting_money)
    - (int(final_company["loan"]) - starting_loan)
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
    "company_value_change": final_value - starting_value,
    "recurring_operating_result": recurring_operating_result,
    "loan_adjusted_cash_flow": loan_adjusted_cash_flow,
    "azure_cost_usd": azure_cost_usd,
}

Path("benchmark/results").mkdir(parents=True, exist_ok=True)
Path(LOG_DIR / "benchmark.json").write_text(
    json.dumps(report, indent=2)
)