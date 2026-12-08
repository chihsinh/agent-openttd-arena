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
DEFAULT_MCP_TIMEOUT_S = 120
# The route tool's MCP wait is 600 seconds; leave time for its response.
MCP_TOOL_TIMEOUTS_S = {
    "build_road_route": 3610,
}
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
        timeout_s = MCP_TOOL_TIMEOUTS_S.get(name, DEFAULT_MCP_TIMEOUT_S)
        with urllib.request.urlopen(req, timeout=timeout_s) as response:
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
            "name": "list_vehicles",
            "description": "Get a page of vehicle details including age, recent profits, depot/running status, location and orders. The result includes total fleet size and next offset.",
            "parameters": {
                "type": "object",
                "properties": {
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                },
                "additionalProperties": False,
            },
        }
    },
    {
        "type": "function",
        "function": {
            "name": "company_finances",
            "description": "Get company cash, loan, estimated borrowing headroom and interval, plus per-company road-vehicle limit and usage.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_passenger_road_vehicles",
            "description": "List passenger-capable road engines with buildability, price, default capacity/cargo, speed in km/h and refit information.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "station_demand",
            "description": "Get passenger waiting counts and passenger cargo ratings for all stations.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_tiles",
            "description": "Inspect 1-64 tile indices for buildability, roads, water, terrain, height, ownership, stations, depots, bridges, houses, trees and obstacles. Tile index is y * map.sizeX + x.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tiles": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 1,
                        "maxItems": 64,
                    },
                },
                "required": ["tiles"],
                "additionalProperties": False,
            },
        }
    },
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
            "name": "build_road_route",
            "description": "Find and build a road route between two map tiles using SuperLib RoadBuilder. Endpoints do not need to be adjacent.",
            "parameters": {"type": "object", "properties": {
                "from": {"type": "integer", "description": "Starting tile index"},
                "to": {"type": "integer", "description": "Destination tile index"},
            }, "required": ["from", "to"], "additionalProperties": False},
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
    {
        "type": "function",
        "function": {
            "name": "expand_bus_stop",
            "description": "Add a new bus-stop tile to an existing station.",
            "parameters": {"type": "object", "properties": {
                "tile": {"type": "integer", "description": "New bus-stop tile"},
                "front": {"type": "integer", "description": "Adjacent road tile in front of the stop"},
                "station": {"type": "integer", "description": "Existing station ID to expand"},
            }, "required": ["tile", "front", "station"], "additionalProperties": False},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "remove_bus_stop",
            "description": "Remove one bus-stop tile.",
            "parameters": {"type": "object", "properties": {
                "tile": {"type": "integer", "description": "Bus-stop tile"},
            }, "required": ["tile"], "additionalProperties": False},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "remove_depot",
            "description": "Remove a road vehicle depot.",
            "parameters": {"type": "object", "properties": {
                "tile": {"type": "integer", "description": "Depot tile"},
            }, "required": ["tile"], "additionalProperties": False},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_loan",
            "description": "Set the company loan to a target amount. OpenTTD validates loan limit, interval and available cash; 0 repays the loan.",
            "parameters": {"type": "object", "properties": {
                "loan": {"type": "integer", "description": "Target loan amount in game currency"},
            }, "required": ["loan"], "additionalProperties": False},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "build_road_bridge",
            "description": "Build a road bridge of a listed bridge type between aligned endpoint tiles.",
            "parameters": {"type": "object", "properties": {
                "bridge_type": {"type": "integer", "description": "Bridge type ID from game_state.bridge_types"},
                "from": {"type": "integer", "description": "First bridge endpoint tile"},
                "to": {"type": "integer", "description": "Second aligned endpoint tile"},
            }, "required": ["bridge_type", "from", "to"], "additionalProperties": False},
        }
    },
    {
        "type": "function",
        "function": {
            "name": "build_road_tunnel",
            "description": "Build a road tunnel from a valid entrance tile; the game determines the exit.",
            "parameters": {"type": "object", "properties": {
                "tile": {"type": "integer", "description": "Tunnel entrance tile"},
            }, "required": ["tile"], "additionalProperties": False},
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

project_root = Path(__file__).resolve().parents[1]
playing_skill = (
    project_root / "skills" / "playing_openttd.md"
).read_text(encoding="utf-8")

base_prompt = (
    "You are an expert in OpenTTD, a simulation game about building and managing a transportation empire. "
    f"Your goal is to maximize the value of your company over {BENCHMARK_YEARS} years while minimizing the cost of the model. "
    "You have access to a set of tools that allow you to interact with the game. "
    "Use these tools to make decisions and take actions in the game. "
    f"Here is the skill you should use: {playing_skill}"
)

MAX_HISTORY_TURNS = 6
history_turns = []
messages = [
    {"role": "system", "content": base_prompt},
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

    current_turn = [{
        "role": "user",
        "content": json.dumps(state),
    }]

    messages = [{"role": "system", "content": base_prompt}]
    for turn in history_turns[-MAX_HISTORY_TURNS:]:
        messages.extend(turn)
    messages.extend(current_turn)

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
        current_turn.append({
            "role": "assistant",
            "content": message.content or "",
        })
        history_turns.append(current_turn)
        history_turns = history_turns[-MAX_HISTORY_TURNS:]
        continue

    # Preserve the assistant's tool-call request in the conversation.
    current_turn.append(message.model_dump(exclude_none=True))

    for call in message.tool_calls:
        if call.function.name not in allowed:
            result = {
                "ok": False,
                "error": f"Tool not allowed: {call.function.name}",
            }
            print("Tool call not allowed:", call.function.name)
        else:
            result = mcp_tool(
                call.function.name,
                json.loads(call.function.arguments),
            )

        current_turn.append({
            "role": "tool",
            "tool_call_id": call.id,
            "content": json.dumps(result),
        })

        print("Tool:", call.function.name)
        print("Result:", json.dumps(result))

    history_turns.append(current_turn)
    history_turns = history_turns[-MAX_HISTORY_TURNS:]

    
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