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

# Model cost tracking — write to file for poll_finances_benchmark.py to read
MODEL_COST_FILE = Path(os.environ.get("MODEL_COST_FILE", LOG_DIR / "model_costs.json"))

def log_event(event):
    event["timestamp"] = datetime.now(timezone.utc).isoformat()
    with LOG_FILE.open("a", encoding="utf-8") as log:
        log.write(json.dumps(event, default=str) + "\n")

def write_model_costs(prompt_tokens, completion_tokens, cached_tokens, usd):
    """Write cumulative model costs to file for poll_finances_benchmark.py to read."""
    cost_data = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cached_tokens": cached_tokens,
        "usd": usd,
    }
    MODEL_COST_FILE.parent.mkdir(parents=True, exist_ok=True)
    with MODEL_COST_FILE.open("w") as f:
        json.dump(cost_data, f)

MCP_URL = "http://127.0.0.1:8990/mcp"
DEFAULT_MCP_TIMEOUT_S = 120
MCP_TOOL_TIMEOUTS_S = {
    "build_road_route": 3610,
}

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
    
    if isinstance(tool_result, dict):
        error = tool_result.get("error")
        if not isinstance(error, str):
            error = tool_result.get("reason")

        if isinstance(error, str) and error in errorMessages:
            hint = errorRecoveryHints.get(error)
            if hint is not None:
                tool_result = {**tool_result, "recovery_hint": hint}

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
            "description": "Append (do not replace) a full-load order for this station to the vehicle. To create a basic passenger route, call this for at least two distinct, road-connected stations so the vehicle can cycle between them. This only adds an order; start the vehicle separately.",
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

errorMessages = [
    "ERR_AREA_NOT_CLEAR",
    "ERR_ALREADY_BUILT",
    "ERR_FLAT_LAND_REQUIRED",
    "missing action id or op",
    "road endpoints must be adjacent valid tiles",
    "invalid stop tile",
    "invalid depot tile",
    "invalid bridge type or endpoint",
    "invalid tunnel entrance tile",
    "engine is not buildable",
    "unsupported action",
    "all tile indices must be valid map tiles"
]

errorRecoveryHints = {
    "ERR_AREA_NOT_CLEAR": "At least one tile in the construction footprint is occupied or otherwise blocked. Call `inspect_tiles` on the affected tiles and nearby alternatives. Route around houses, stations, depots, water, or other obstacles; do not retry the same segment.",
    "ERR_ALREADY_BUILT": "Inspect the tiles to confirm a road is already there.",
    "ERR_FLAT_LAND_REQUIRED": "The chosen construction site is too sloped or uneven. Inspect nearby tiles and choose a flatter site.",
    "missing action id or op": "The internal action message is malformed. This is not a map problem; don't retry with different tiles. Report it.",
    "road endpoints must be adjacent valid tiles": "One or both tile IDs are invalid, or the tiles aren't exactly one Manhattan step apart. Check the map dimensions and tile coordinates.",
    "invalid stop tile": "A stop/front tile is invalid, or the tile supplied to remove a stop is invalid. Check the tile IDs with `inspect_tiles`.",
    "invalid depot tile": "The tile supplied to remove a depot is invalid. Check the tile ID and verify that a depot is there.",
    "invalid bridge type or endpoint": "A bridge endpoint or bridge type ID is invalid. Check `game_state.bridge_types` and inspect the endpoint tiles.",
    "invalid tunnel entrance tile": "The entrance tile ID is invalid. Check the map dimensions and inspect that tile.",
    "engine is not buildable": "The selected engine cannot currently be built. Choose an engine marked `buildable: true` by `list_passenger_road_vehicles`.",
    "unsupported action": "The requested operation isn't implemented by this Executor. Use a supported tool instead; don't retry the same operation.",
    "all tile indices must be valid map tiles": "One or more tile indices are outside the valid map range. Check the map dimensions and ensure all tile IDs are within bounds."
}

client = OpenAI(
    api_key=os.environ["AZURE_OPENAI_API_KEY"],
    base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
)
deployment = os.environ["AZURE_OPENAI_DEPLOYMENT"]

project_root = Path(__file__).resolve().parents[1]
playing_skill = (
    project_root / "skills" / "playing_openttd.md"
).read_text(encoding="utf-8")

base_prompt = (
    "You are an expert in OpenTTD, a simulation game about building and managing a transportation empire. "
    f"Your goal is to maximize the value of your company over 20 years while minimizing the cost of the model. "
    "You have access to a set of tools that allow you to interact with the game. "
    "Use these tools to make decisions and take actions in the game. "
    f"Here is the skill you should use: {playing_skill}"
    "Please note that the cost of the model will be counted as a cost in the game"
    f"The current model cost for prompt tokens is {os.environ['AZURE_OPENAI_PROMPT_USD_PER_M']} per million prompt tokens, "
    f"for completion tokens is {os.environ['AZURE_OPENAI_COMPLETION_USD_PER_M']} per million completion tokens, "
    f"and for cached tokens is {os.environ['AZURE_OPENAI_CACHED_USD_PER_M']} per million cached tokens. "
    "The accumulated cost of the model will be multiplied by 100 and added to the game expenses."
    "Also, there is a limit of 128 tool calls per message."
)
starting_state = mcp_tool("game_state")
starting_year = int(starting_state["date"].split(".")[0])
starting_money = int(starting_state["companies"][0]["money"])
starting_loan = int(starting_state["companies"][0]["loan"])
starting_value = int(starting_state["companies"][0]["value"])

BENCHMARK_COMPANY_ID = 0
MAX_HISTORY_TURNS = 2
history_turns = []
messages = [
    {"role": "system", "content": base_prompt},
]
prompt_tokens_total = 0
completion_tokens_total = 0
cached_tokens_total = 0

mcp_tool("unpause")

print(f"Starting benchmark at {starting_state['date']}")
print(f"Starting company value: ${starting_value:,}")

try:
    for step in range(10000):  # Large number; will run until externally stopped or paused
        
        state = mcp_tool("game_state")
        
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

        response = client.chat.completions.create(
            model=deployment,
            temperature=0,
            messages=messages,
            tools=tools,
            tool_choice="auto",
        )

        # Track token usage and costs
        usage = response.usage
        prompt_tokens = usage.prompt_tokens
        completion_tokens = usage.completion_tokens
        cached_tokens = getattr(
            getattr(usage, "prompt_tokens_details", None),
            "cached_tokens",
            0,
        ) or 0
        
        prompt_tokens_total += prompt_tokens
        completion_tokens_total += completion_tokens
        cached_tokens_total += cached_tokens
        
        # Calculate cumulative cost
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
        total_cost_usd = prompt_cost + completion_cost + cached_cost
        
        # Write model costs to file for poll_finances_benchmark.py
        write_model_costs(prompt_tokens_total, completion_tokens_total, cached_tokens_total, total_cost_usd)
        
        log_event({
            "step": "model_response",
            "model": deployment,
            "game_date": state.get("date"),
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cached_tokens": cached_tokens,
            },
            "cumulative_cost_usd": total_cost_usd,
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
            time.sleep(10)
            continue

        # Preserve the assistant's tool-call request in the conversation.
        current_turn.append(message.model_dump(exclude_none=True))

        # Limit tool calls per turn to avoid Azure OpenAI's 128 limit
        max_tools_per_turn = 128
        execution_limit = min(len(message.tool_calls), max_tools_per_turn)
        calls_to_check = message.tool_calls[:execution_limit]

        if len(calls_to_check) > 50:
            call_keys = [
                (
                    call.function.name,
                    json.dumps(
                        json.loads(call.function.arguments),
                        sort_keys=True,
                    ),
                )
                for call in calls_to_check
            ]
            repeat_ratio = 1.0 - len(set(call_keys)) / len(call_keys)

            if repeat_ratio > 0.8:
                top_call = max(set(call_keys), key=call_keys.count)
                print(
                    f"Loop detected: {top_call[0]} with arguments "
                    f"{top_call[1]} appears {call_keys.count(top_call)} times"
                )
                history_turns = []
                execution_limit = min(execution_limit, 5)

        for index, call in enumerate(message.tool_calls):
            if index >= execution_limit:
                result = {
                    "ok": False,
                    "error": "Tool call skipped due to the per-turn or loop limit",
                }
            elif call.function.name not in allowed:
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

except KeyboardInterrupt:
    print("\nBenchmark interrupted by user.")
except Exception as e:
    print(f"Benchmark error: {e}")
    raise
finally:
    # Try to get final state
    try:
        final_state = mcp_tool("game_state")
        final_company = next(
            (c for c in final_state["companies"] if c.get("id") == BENCHMARK_COMPANY_ID),
            None,
        )
        
        if final_company:
            final_value = int(final_company["value"])
            final_money = int(final_company["money"])
            final_loan = int(final_company["loan"])
            
            # Calculate final metrics
            company_value_change = final_value - starting_value
            loan_adjusted_cash_flow = (final_money - starting_money) - (final_loan - starting_loan)
            
            # Calculate final cost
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
            total_cost_usd = prompt_cost + completion_cost + cached_cost
            
            report = {
                "run_id": RUN_ID,
                "start_date": starting_state["date"],
                "end_date": final_state["date"],
                "start_year": starting_year,
                "end_year": int(final_state["date"].split(".")[0]),
                "starting_company_value": starting_value,
                "ending_company_value": final_value,
                "company_value_change": company_value_change,
                "loan_adjusted_cash_flow": loan_adjusted_cash_flow,
                "total_prompt_tokens": prompt_tokens_total,
                "total_completion_tokens": completion_tokens_total,
                "total_cached_tokens": cached_tokens_total,
                "azure_cost_usd": total_cost_usd,
                "prompt_cost_usd": prompt_cost,
                "completion_cost_usd": completion_cost,
                "cached_cost_usd": cached_cost,
            }
            
            Path("benchmark/results").mkdir(parents=True, exist_ok=True)
            Path(LOG_DIR / "benchmark.json").write_text(
                json.dumps(report, indent=2)
            )
            
            print(f"\nBenchmark complete!")
            print(f"  Start value: ${starting_value:,}")
            print(f"  End value: ${final_value:,}")
            print(f"  Change: ${company_value_change:,}")
            print(f"  Total cost: ${total_cost_usd:.4f}")
            print(f"  Results: {LOG_DIR / 'benchmark.json'}")
        else:
            print("Could not get final company state")
    except Exception as e:
        print(f"Error getting final state: {e}")